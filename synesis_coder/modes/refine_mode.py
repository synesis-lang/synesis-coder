"""Modo refine: re-extração com feedback em loop (fase opcional do pipeline ACT).

Diferentemente do `incorporate` (determinístico, aplica a sugestão do crítico via
substituição textual), o `refine` devolve a GERAÇÃO ao gerador: para cada ITEM
suspeito, o crítico aponta o erro e o extrator raciocina de novo sobre o
texto-fonte, produzindo uma nova anotação. É o padrão Self-Refine/Reflexion.

É opt-in explícito (subcomando próprio) — o `incorporate` determinístico permanece
o caminho padrão, preservando reprodutibilidade metodológica.

Fluxo por ITEM:
    1. source_text = _get_source_text(item, bibref, ctx)          [reuso critique]
    2. score inicial via critique                                 [reuso critique]
    3. loop (até MAX_ITER, enquanto score >= threshold):
        a. tags = critique(current, source)                       [reuso critique]
        b. candidate = re_extrair(source, feedback=tags)          [NOVO]
        c. validate_and_fix_async(candidate)                      [reuso validator]
        d. rejeita se inválido / ponto-fixo / oscilação / regressão de score
        e. aceita apenas versão com score ESTRITAMENTE menor
    4. emite SEMPRE a melhor versão observada (nunca uma intermediária pior)

Segurança (cláusulas do estudo §3):
    - Não-regressão: só aceita candidate com score < best_score.
    - MAX_ITER rígido + detecção de ponto-fixo e oscilação (histórico normalizado).
    - Crítico != gerador (clients/modelos distintos) contra viés de auto-validação.
    - Validação estrutural obrigatória antes de aceitar.
    - Rastreabilidade: trace de score por iteração no cabeçalho de métricas.
"""

from __future__ import annotations

import asyncio
import datetime
import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from synesis_coder.anchor_check import count_items
from synesis_coder.block_assembler import assemble_items
from synesis_coder.item_structure import item_label, one_opening_per_line, with_item_label
from synesis_coder.llm_client import LLMClient, get_critique_connection, get_critique_model
from synesis_coder.modes.critique_mode import (
    _critique_tags,
    _extract_item_blocks_with_bibrefs,
    _get_source_text,
    _resolve_project,
    _score_or_none,
)
from synesis_coder.progress import BatchProgress
from synesis_coder.project_loader import load_project
from synesis_coder.prompt_builder import (
    build_item_refinement_prompt,
    build_item_refinement_values_prompt,
)
from synesis_coder.revision_vocab import reserved_field_collisions
from synesis_coder.run_state import RunReport, summary_line
from synesis_coder.runtime_info import runtime_banner
from synesis_coder.schema_builder import build_item_schema
from synesis_coder.synr_io import _END_ITEM, _ITEM_START, safe_write_output
from synesis_coder.validator import make_json_fix_async, validate_and_fix_async

_log = logging.getLogger(__name__)

# Defaults (sobrescrevíveis por env / CLI)
DEFAULT_REFINE_MAX_ITER = 2
DEFAULT_SUSPICION_THRESHOLD = 0.20


# ---------------------------------------------------------------------------
# Estruturas de dados
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class IterationRecord:
    """Score de suspeição observado numa iteração do loop de refino."""

    iteration: int
    score: float


@dataclass
class RefineResult:
    """Resultado do refino de um único ITEM (na ordem de aparecimento)."""

    bibref: str
    final_block: str
    final_score: float
    initial_score: float
    trace: list[IterationRecord] = field(default_factory=list)
    improved: bool = False
    # O crítico falhou ou não deu nota legível (no início ou num candidato): a
    # versão mantida é a última julgada, e o ITEM não conta como avaliado.
    inconclusive: bool = False


# ---------------------------------------------------------------------------
# Normalização para detecção de ponto-fixo / oscilação
# ---------------------------------------------------------------------------


_WS_RE = re.compile(r"\s+")


def _normalize_block(block: str) -> str:
    """Chave de comparação de blocos ITEM robusta a ruído de espaçamento/caixa.

    Usada apenas para detectar ausência de progresso (ponto-fixo) e oscilação —
    NUNCA altera o texto emitido. Colapsa whitespace e normaliza caixa para que
    duas versões semanticamente idênticas com formatação distinta não sejam
    tratadas como "progresso".
    """
    return _WS_RE.sub(" ", block.strip().lower())


# ---------------------------------------------------------------------------
# Re-extração informada por feedback (uma iteração de geração)
# ---------------------------------------------------------------------------


async def _re_extract(
    ctx: dict,
    bibref: str,
    source_text: str,
    prev_item_block: str,
    critique_tags: dict,
    refine_client: LLMClient,
    thinking_budget: int,
) -> str:
    """Gera uma nova versão do ITEM corrigindo os campos apontados pelo crítico.

    Prefere o caminho JSON (valores → assembler) quando o backend suporta
    json_schema, espelhando _generate_item_syn do modo item; cai para texto
    livre caso contrário. A validação estrutural é responsabilidade do chamador.
    """
    if refine_client.supports_json_schema():
        schema = build_item_schema(ctx)
        messages = build_item_refinement_values_prompt(
            ctx, bibref, source_text, prev_item_block, critique_tags
        )
        data = await refine_client.call_json_async(messages, schema, temperature=0.0)
        if data is not None:
            return assemble_items(ctx, bibref, data)

    # Fallback: texto livre. thinking só é honrado se budget > 0 (§4.5).
    messages = build_item_refinement_prompt(
        ctx, bibref, source_text, prev_item_block, critique_tags
    )
    return await refine_client.call_async(
        messages,
        temperature=0.0,
        thinking=thinking_budget > 0,
        thinking_budget=thinking_budget or None,
    )


# ---------------------------------------------------------------------------
# Loop de refino de um único ITEM
# ---------------------------------------------------------------------------


async def _refine_single_item(
    item_block: str,
    bibref: str,
    ctx: dict,
    critique_client: LLMClient,
    refine_client: LLMClient,
    semaphore: asyncio.Semaphore,
    suspicion_threshold: float,
    max_iter: int,
    thinking_budget: int,
) -> RefineResult:
    """Executa o loop de re-extração com feedback para um bloco ITEM.

    Retorna SEMPRE a melhor versão observada (a de menor suspicion_score),
    nunca uma intermediária pior — cláusula de não-regressão (§3.1).
    """
    async with semaphore:
        source_text = _get_source_text(item_block, bibref, ctx)

        # Score inicial (baseline). Sem julgamento legível, o ITEM fica como está e
        # inconclusivo: antes, a falha virava nota 0,0, isto é, "sem suspeita".
        initial_tags = await _critique_tags(
            item_block, bibref, ctx, critique_client, source_text=source_text
        )
        initial = _score_or_none(initial_tags)
        if initial is None:
            _log.warning(
                "ITEM @%s: the critique failed or gave no readable score — kept as is, inconclusive",
                bibref,
            )
            return RefineResult(
                bibref=bibref, final_block=item_block, final_score=0.0,
                initial_score=0.0, trace=[], improved=False, inconclusive=True,
            )
        initial_score = initial

        best_block = item_block
        best_score = initial_score
        current = item_block
        current_tags = initial_tags
        history = {_normalize_block(item_block)}
        trace = [IterationRecord(0, initial_score)]
        inconclusive = False

        for it in range(1, max_iter + 1):
            if best_score < suspicion_threshold:
                break  # convergiu — abaixo do limiar de suspeição

            tags = current_tags
            if tags is None:
                break  # falha de critique — para com a melhor versão atual

            candidate = await _re_extract(
                ctx, bibref, source_text, current, tags, refine_client, thinking_budget
            )
            json_fix = None
            if refine_client.supports_json_schema():
                json_fix = make_json_fix_async(
                    refine_client,
                    build_item_refinement_values_prompt(
                        ctx, bibref, source_text, current, tags
                    ),
                    build_item_schema(ctx),
                    lambda data: assemble_items(ctx, bibref, data),
                )
            candidate, ok = await validate_and_fix_async(
                candidate, ctx, refine_client, scope="item", json_fix=json_fix,
            )
            if not ok:
                _log.warning(
                    "ITEM @%s iter %d: invalid re-extraction — keeping the previous version",
                    bibref, it,
                )
                break

            # O rótulo do ITEM (`AS`) é da pessoa: volta à versão reescrita, sem o que o modelo
            # tenha posto no lugar. Antes da comparação, ou a perda dele contaria como progresso.
            candidate = with_item_label(one_opening_per_line(candidate), item_label(item_block))

            norm = _normalize_block(candidate)
            if norm in history:
                _log.info(
                    "ITEM @%s iter %d: fixed point/oscillation detected — stopping",
                    bibref, it,
                )
                break
            history.add(norm)

            cand_tags = await _critique_tags(
                candidate, bibref, ctx, critique_client, source_text=source_text
            )
            judged = _score_or_none(cand_tags)
            if judged is None:
                _log.warning(
                    "ITEM @%s iter %d: the critique of the candidate failed or gave no readable "
                    "score — keeping the previous version, inconclusive",
                    bibref, it,
                )
                inconclusive = True
                break
            cand_score = judged
            trace.append(IterationRecord(it, cand_score))

            if cand_score >= best_score:
                _log.info(
                    "ITEM @%s iter %d: score %.2f does not improve on %.2f — stopping (non-regression)",
                    bibref, it, cand_score, best_score,
                )
                break

            best_block, best_score, current = candidate, cand_score, candidate
            current_tags = cand_tags

        # Depois do laço, porque só aqui se sabe qual versão ficou: a dividida pode ter sido descartada.
        label, kept = item_label(item_block), count_items(best_block)
        if label and kept > 1 and best_block != item_block:
            _log.warning(
                "ITEM @%s AS %s: the new version has %d ITEMs in its place — only the first keeps the label",
                bibref, label, kept,
            )

        return RefineResult(
            bibref=bibref,
            final_block=best_block,
            final_score=best_score,
            initial_score=initial_score,
            trace=trace,
            improved=_normalize_block(best_block) != _normalize_block(item_block),
            inconclusive=inconclusive,
        )


# ---------------------------------------------------------------------------
# Reconstrução do .syn a partir dos resultados
# ---------------------------------------------------------------------------


def _reassemble_syn(content: str, results: list[RefineResult]) -> str:
    """Substitui cada bloco ITEM pelo final_block correspondente, em ordem.

    Espelha o walk de blocos de incorporate_mode._process_item_blocks: preserva
    tudo que não é ITEM (SOURCE, comentários, linhas em branco) e troca cada
    bloco ITEM pela sua versão refinada na mesma posição.
    """
    lines = content.splitlines(keepends=True)
    out: list[str] = []
    item_idx = 0
    i = 0

    while i < len(lines):
        stripped = lines[i].rstrip("\r\n")
        if _ITEM_START.match(stripped):
            # Consumir o bloco ITEM inteiro (até END ITEM, inclusive).
            i += 1
            while i < len(lines) and not _END_ITEM.match(lines[i].rstrip("\r\n")):
                i += 1
            if i < len(lines):
                i += 1  # linha END ITEM

            if item_idx < len(results):
                block = results[item_idx].final_block.rstrip("\n")
                out.append(block + "\n")
            item_idx += 1
        else:
            out.append(lines[i])
            i += 1

    return "".join(out)


# ---------------------------------------------------------------------------
# Cabeçalho de métricas (rastreabilidade §3.5)
# ---------------------------------------------------------------------------


def _build_metrics_header(
    results: list[RefineResult],
    syn_path: Path,
    critique_model: str,
    refine_model: str,
    max_iter: int,
    suspicion_threshold: float,
) -> str:
    """Constrói o cabeçalho # $metrics.refine.* do .syn final.

    Documenta as métricas agregadas com fórmulas explícitas (molde de
    incorporate_mode._build_metrics_header) e, por ITEM, o trace de score por
    iteração — preservando a rastreabilidade que a re-extração introduz um LLM
    no caminho de correção.
    """
    total = len(results)
    inconclusive = sum(1 for r in results if r.inconclusive)
    # Só os ITEMs com nota inicial legível (trace não vazio) entram nas médias.
    judged = [r for r in results if r.trace]
    entered = sum(1 for r in judged if r.initial_score >= suspicion_threshold)
    improved = sum(1 for r in results if r.improved)
    iters = [len(r.trace) - 1 for r in judged]  # nº de re-extrações executadas
    iters_mean = (sum(iters) / len(judged)) if judged else 0.0
    reductions = [r.initial_score - r.final_score for r in results if r.improved]
    reduction_mean = (sum(reductions) / len(reductions)) if reductions else 0.0
    now = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    lines: list[str] = [
        "# --- Stage R: Refine (re-extraction with feedback, LLM) ---",
        f"# $metrics.source: {syn_path.name}",
        f"# $metrics.timestamp: {now}",
        f"# $metrics.refine.critique_model: {critique_model}",
        f"# $metrics.refine.refine_model: {refine_model}",
        f"# $metrics.refine.max_iter: {max_iter}",
        f"# $metrics.refine.threshold: {suspicion_threshold}",
        f"# $metrics.refine.items_total: {total}",
        "# $metrics.refine.items_total.formula: total ITEM blocks in the input .syn",
        f"# $metrics.refine.items_entered_loop: {entered}",
        "# $metrics.refine.items_entered_loop.formula: ITEMs com score inicial >= threshold",
        f"# $metrics.refine.items_improved: {improved}",
        "# $metrics.refine.items_improved.formula: ITEMs whose best version differs from the original",
        f"# $metrics.refine.items_inconclusive: {inconclusive}",
        "# $metrics.refine.items_inconclusive.formula: ITEMs whose critique failed or gave no readable score (kept at the last judged version)",
        f"# $metrics.refine.iterations_mean: {iters_mean:.3f}",
        "# $metrics.refine.iterations_mean.formula: media de re-extracoes executadas por ITEM com nota inicial legivel",
        f"# $metrics.refine.score_reduction_mean: {reduction_mean:.3f}",
        "# $metrics.refine.score_reduction_mean.formula: media de (score_inicial - score_final) sobre ITEMs melhorados",
        "# --- Trace por ITEM (score de suspeicao por iteracao) ---",
    ]
    for r in results:
        trace_str = " -> ".join(f"{rec.score:.2f}" for rec in r.trace) or "n/a"
        if r.inconclusive:
            trace_str += " (inconclusive: critique failed)"
        lines.append(f"# $refine.@{r.bibref}.trace: {trace_str}")

    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Ponto de entrada público
# ---------------------------------------------------------------------------


def process_refine(
    syn_path: Path,
    project_path: Optional[Path] = None,
    output_path: Optional[Path] = None,
    concurrent: int = 3,
    critique_model: Optional[str] = None,
    refine_model: Optional[str] = None,
    max_iter: int = DEFAULT_REFINE_MAX_ITER,
    suspicion_threshold: float = DEFAULT_SUSPICION_THRESHOLD,
    thinking_budget: int = 0,
    format: str = "plain",
    overwrite: bool = False,
    backup: bool = False,
    debug: bool = False,
) -> str:
    """Re-extrai ITEMs suspeitos com feedback do crítico e emite o .syn final.

    Args:
        syn_path: Caminho do .syn a refinar.
        project_path: Caminho do .synp. Auto-detectado se None.
        output_path: Caminho do .syn final. Default: <stem>_refined.syn (nunca
            sobrescreve a entrada por acidente — ver guarda de I/O na CLI).
        concurrent: Máximo de ITEMs processados simultaneamente.
        critique_model: Modelo do crítico (override SYNESIS_CODER_CRITIQUE_MODEL).
        refine_model: Modelo do gerador (override SYNESIS_CODER_REFINE_MODEL).
        max_iter: Teto de iterações por ITEM.
        suspicion_threshold: Score abaixo do qual o ITEM é considerado convergido.
        thinking_budget: Tokens de extended thinking na re-extração (0 = desligado).
        format: "plain" ou "verbose".
        overwrite/backup: Repassados a safe_write_output.

    Returns:
        String com resumo da execução.

    Raises:
        FileNotFoundError: Se syn_path ou o projeto não existirem.
    """
    return asyncio.run(
        _process_refine_async(
            syn_path=syn_path,
            project_path=project_path,
            output_path=output_path,
            concurrent=concurrent,
            critique_model=critique_model,
            refine_model=refine_model,
            max_iter=max_iter,
            suspicion_threshold=suspicion_threshold,
            thinking_budget=thinking_budget,
            format=format,
            overwrite=overwrite,
            backup=backup,
            debug=debug,
        )
    )


async def _process_refine_async(
    syn_path: Path,
    project_path: Optional[Path],
    output_path: Optional[Path],
    concurrent: int,
    critique_model: Optional[str],
    refine_model: Optional[str],
    max_iter: int,
    suspicion_threshold: float,
    thinking_budget: int,
    format: str,
    overwrite: bool,
    backup: bool,
    debug: bool = False,
) -> str:
    """Implementação assíncrona do modo refine."""
    if debug:
        logging.getLogger().setLevel(logging.DEBUG)

    start_time = time.monotonic()

    syn_path = Path(syn_path).resolve()
    if not syn_path.exists():
        raise FileNotFoundError(f"File not found: {syn_path}")

    syn_content = syn_path.read_text(encoding="utf-8")

    resolved_project = _resolve_project(syn_path, project_path)
    if resolved_project is None:
        raise FileNotFoundError(
            f".synp project not found near {syn_path}. "
            "Use --project to set it."
        )
    ctx = load_project(resolved_project, load_annotations=True)
    _colisoes = reserved_field_collisions(ctx.get("item_fields") or {})
    if _colisoes:
        _log.warning(
            "Template field(s) named like a reserved review tag: %s. "
            "`# $<name>:` is read as a diagnostic, not as a correction of those fields.",
            ", ".join(_colisoes),
        )

    items_with_bibrefs = _extract_item_blocks_with_bibrefs(syn_content)
    total_items = len(items_with_bibrefs)
    _log.info(
        "Refine de %s: %d ITEM(s), max_iter=%d, limiar=%.2f",
        syn_path.name, total_items, max_iter, suspicion_threshold,
    )

    # Crítico != gerador — clients (e modelos) distintos (§3.3).
    # Crítico → conexão de crítica (2ª API opcional); gerador → conexão primária.
    # Isso concretiza a independência epistêmica: crítico pode rodar em
    # provedor/família distinta do gerador. Sem vars CRITIQUE_* de conexão,
    # ambos usam a conexão global (comportamento atual).
    critique_client = LLMClient(model=critique_model or get_critique_model(), **get_critique_connection())
    refine_client = LLMClient(model=refine_model)
    runtime_banner(refine_client, format=format, concurrent=concurrent)

    semaphore = asyncio.Semaphore(concurrent)
    tasks = [
        _refine_single_item(
            item_block=item_block,
            bibref=bibref,
            ctx=ctx,
            critique_client=critique_client,
            refine_client=refine_client,
            semaphore=semaphore,
            suspicion_threshold=suspicion_threshold,
            max_iter=max_iter,
            thinking_budget=thinking_budget,
        )
        for bibref, item_block in items_with_bibrefs
    ]
    # Wrapper de progresso: ver nota equivalente em critique_mode.
    progress = BatchProgress(len(tasks), unit="item", usage=refine_client.usage)
    progress.start()

    async def _tracked(task):
        result = await task
        progress.mark()
        return result

    # gather preserva ordem: results[i] casa com items_with_bibrefs[i].
    results: list[RefineResult] = await asyncio.gather(
        *(_tracked(t) for t in tasks)
    )

    items_improved = sum(1 for r in results if r.improved)
    items_inconclusive = sum(1 for r in results if r.inconclusive)

    # Relatório (A8): uma linha por ITEM.
    seen: dict = {}
    task_ids = []
    for r in results:
        seen[r.bibref] = seen.get(r.bibref, 0) + 1
        task_ids.append(f"{r.bibref}#{seen[r.bibref]}")
    report = RunReport.start(resolved_project, "refine", task_ids,
                             model=getattr(refine_client, "model", None))
    critic = {"interpretation": f"critic:{getattr(critique_client, 'model', '?')}"}
    _log.info(
        "Refine finished: %d/%d ITEMs improved; %d inconclusive",
        items_improved, total_items, items_inconclusive,
    )

    # Reconstruir o .syn com os blocos refinados + cabeçalho de métricas.
    refined_content = _reassemble_syn(syn_content, results)
    metrics_header = _build_metrics_header(
        results, syn_path, critique_client.model, refine_client.model,
        max_iter, suspicion_threshold,
    )
    final_content = metrics_header + "\n\n" + refined_content.strip() + "\n"

    if output_path is None:
        output_path = syn_path.with_name(syn_path.stem + "_refined.syn")
    output_path = Path(output_path).resolve()
    safe_write_output(output_path, final_content, overwrite=overwrite, backup=backup)
    for task, r in zip(task_ids, results):
        if r.inconclusive:
            report.record(task, interpretation="inconclusive", judged_by=critic, output=output_path,
                          note="critique failed; kept at the last judged version")
        else:
            report.record(task, interpretation="accepted" if r.final_score < suspicion_threshold
                          else "rejected", judged_by=critic, output=output_path,
                          note="improved" if r.improved else None)
    run_summary = report.finish()

    elapsed = time.monotonic() - start_time

    # Uso combinado dos dois clients (crítico + gerador).
    total_calls = critique_client.usage.api_calls + refine_client.usage.api_calls
    total_in = critique_client.usage.input_tokens + refine_client.usage.input_tokens
    total_out = critique_client.usage.output_tokens + refine_client.usage.output_tokens

    summary = (
        f"Refine finished in {elapsed:.1f}s\n"
        f"  Input:      {syn_path.name}\n"
        f"  Output:     {output_path}\n"
        f"  ITEMs:      {total_items} total | {items_improved} improved"
        f" | {items_inconclusive} inconclusive\n"
        f"  Critic:     {critique_client.model}\n"
        f"  Generator:  {refine_client.model}\n"
        f"  Iterations: max {max_iter} | threshold {suspicion_threshold}\n"
        f"  tokens: in {total_in} | out {total_out} | calls {total_calls}"
    )
    if report.enabled:
        summary += f"\n  {summary_line(run_summary)}\n  {report.run_dir}"

    if format == "verbose":
        header = (
            f"# synesis-coder refine\n"
            f"# input: {syn_path.name}\n"
            f"# output: {output_path.name}\n"
            f"# ITEMs: {total_items} | improved: {items_improved}"
            f" | inconclusive: {items_inconclusive}\n"
            f"# critic: {critique_client.model} | generator: {refine_client.model}\n"
        )
        return header + "\n" + summary

    return summary
