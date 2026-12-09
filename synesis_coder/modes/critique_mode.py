"""Modo critique: geração de revisão crítica de anotações .syn (Fase 2 do pipeline ACT).

Lê um arquivo .syn, invoca um modelo LLM *diferente* do extrator para revisar
cada bloco ITEM, e produz um arquivo .synr com blocos # REVISION para os ITEMs
que tenham score de suspeição acima do limiar configurado.

Fluxo:
    1. parse_synr(syn_path) → doc (funciona para .syn e .synr)
    2. load_project(project_path) → ctx (carrega GUIDELINES do template)
    3. Para cada bloco ITEM (concorrente, rate-limited):
        a. _get_source_text(item_block, bibref, ctx) → source_text
        b. build_critique_prompt(ctx, item_block, source_text) → messages
        c. LLMClient.call_async(messages) → raw critique
        d. _parse_critique_response(raw) → tags dict
        e. Se suspicion_score >= threshold → incluir no revisions list
    4. create_synr(syn_content, header, revisions) → SynrDocument
    5. write_synr(output_path, doc)
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from pathlib import Path
from typing import Optional, Union

from synesis_coder.critique_taxonomy import VALID_REASONS, validate_reason

# Texto-fonte (A6): as funções moraram aqui, privadas; agora são públicas em
# evidence.py. Os nomes antigos continuam importáveis deste módulo (cli, refine,
# testes, synesis-skill): reexport intencional.
from synesis_coder.evidence import (  # noqa: F401
    extract_abstract_from_bib as _extract_abstract_from_bib,
)
from synesis_coder.evidence import (  # noqa: F401
    item_quotation as _extract_item_text,
)
from synesis_coder.evidence import (  # noqa: F401
    locate_excerpt as _locate_excerpt,
)
from synesis_coder.evidence import (  # noqa: F401
    normalize_for_match as _normalize_for_match,
)
from synesis_coder.evidence import quotation_fields  # noqa: F401
from synesis_coder.llm_client import LLMClient, get_critique_connection, get_critique_model
from synesis_coder.progress import BatchProgress
from synesis_coder.project_loader import load_project
from synesis_coder.prompt_builder import build_critique_prompt
from synesis_coder.revision_vocab import (
    SCALAR_TAGS,
    SYNR_FORMAT_VERSION,
    canonical_tag,
    reserved_field_collisions,
    resolve_sensitivity,
)
from synesis_coder.run_state import RunReport, summary_line
from synesis_coder.runtime_info import runtime_banner
from synesis_coder.synr_io import (
    _END_ITEM,
    _ITEM_START,
    _TAG_RE,
    create_synr,
    parse_synr,
    write_synr,
)

_log = logging.getLogger(__name__)

# Limiar padrão: items com suspicion_score >= THRESHOLD recebem bloco # REVISION
DEFAULT_SUSPICION_THRESHOLD = 0.20

# Regex para parse de resposta sem prefixo # $ (fallback)
_PLAIN_TAG_RE = re.compile(r"^([\w.]+)\s*:\s*(.+)$")

# ---------------------------------------------------------------------------
# Extração de texto-fonte
# ---------------------------------------------------------------------------


def _get_source_text(item_block: str, bibref: str, ctx: dict) -> str:
    """Obtém o texto-fonte completo: abstract do .bib ou campo text do ITEM.

    Usado pelo modo `refine` para RE-EXTRAÇÃO, onde o modelo precisa do texto
    integral para reescrever a anotação. O modo `critique` usa
    `_build_critique_source` — que delimita o trecho sob avaliação.

    Prioridade:
    1. Abstract completo do arquivo .bib (melhor contexto para re-extração)
    2. Campo text do ITEM (fallback sempre disponível)
    """
    bib_content = ctx.get("bib_content") or ""
    if bib_content:
        abstract = _extract_abstract_from_bib(bibref, bib_content)
        if abstract:
            return abstract

    text_field = _extract_item_text(item_block, ctx)
    if text_field:
        return text_field

    return "(source text not available)"


# Chars de abstract mantidos de cada lado do trecho, como contexto de orientação.
CONTEXT_WINDOW_CHARS = 300


def _build_critique_source(
    item_block: str, bibref: str, ctx: dict
) -> tuple[str, bool]:
    """Monta o bloco <source_context> para o critique, delimitando o trecho.

    O campo `text` do ITEM é o ALVO da avaliação; o abstract entra apenas como
    janela de contexto ao redor dele, para desambiguar referências. Antes desta
    fase o crítico recebia o abstract inteiro e julgava cada ITEM contra o
    artigo completo — causa medida de parte dos falsos positivos
    (Estudo_Critique_Escopo_e_Taxonomia §4).

    Returns:
        (source_block, anchored) — `anchored` é False quando o trecho não pôde
        ser localizado no abstract; nesse caso o comportamento anterior é
        preservado (abstract inteiro) e o chamador é sinalizado.
    """
    excerpt = _extract_item_text(item_block, ctx)
    bib_content = ctx.get("bib_content") or ""
    abstract = (
        _extract_abstract_from_bib(bibref, bib_content) if bib_content else None
    )

    if not excerpt:
        # Sem trecho no ITEM não há alvo a delimitar.
        return (abstract or "(source text not available)"), False

    if not abstract:
        # Sem abstract, o próprio trecho é a fonte — já é o escopo exato.
        return f"<target>{excerpt}</target>", True

    span = _locate_excerpt(abstract, excerpt)
    if span is None:
        # Ancoragem falhou: preserva o comportamento anterior, mas sinaliza.
        return abstract, False

    start, end = span
    before = abstract[max(0, start - CONTEXT_WINDOW_CHARS) : start]
    after = abstract[end : end + CONTEXT_WINDOW_CHARS]
    target = abstract[start:end]

    parts = []
    if before:
        prefix = "..." if start - CONTEXT_WINDOW_CHARS > 0 else ""
        parts.append(f"{prefix}{before}")
    parts.append(f"<target>{target}</target>")
    if after:
        suffix = "..." if end + CONTEXT_WINDOW_CHARS < len(abstract) else ""
        parts.append(f"{after}{suffix}")

    return "".join(parts), True


# ---------------------------------------------------------------------------
# Parse da resposta do LLM
# ---------------------------------------------------------------------------


# Fragmentos que indicam linhas de template copiadas pelo modelo no raciocínio
_TEMPLATE_ARTIFACT_MARKERS = (
    "[complete corrected value]",
    "← ONLY when",
    "← when",
    "[0.00-1.00]",
    "[none|anchor_missing",
    "[optional free-text",
)

# Campos cujas duplicatas são rascunhos internos — só a última versão importa
_SCALAR_FIELDS = SCALAR_TAGS


def _parse_critique_response(raw: str) -> dict[str, str]:
    """Faz parse da resposta do LLM de critique em um dict de tags.

    Aceita dois formatos:
    - `# $key: value` (formato preferido — com prefixo)
    - `key: value` (fallback para modelos que não seguem o formato exato)

    Para campos escalares (divergence, reason, comment), múltiplas
    ocorrências são tratadas como rascunhos de raciocínio interno: apenas a
    ÚLTIMA versão é mantida (modelos de raciocínio como kimi-k2.6 revisam o
    score durante o thinking antes de finalizar). Para campos de conteúdo
    (chain, note), ocorrências adicionais recebem sufixo numérico (.1, .2…).

    Linhas que contêm marcadores de template do prompt (ex: "[complete corrected
    value]") são silenciosamente ignoradas — são artefatos do raciocínio interno
    de modelos thinking que repetem os exemplos do system prompt.

    Args:
        raw: Texto bruto retornado pelo LLM.

    Returns:
        Dict {key: value} com todos os tags encontrados. Sempre inclui 'reason'
        (default "none"). 'divergence' só aparece se a resposta trouxer a nota:
        a falta de nota não é nota 0,0 (seria uma aprovação que ninguém deu).
    """
    tags: dict[str, str] = {}
    key_counts: dict[str, int] = {}

    def _add_tag(key: str, value: str) -> None:
        if key in _SCALAR_FIELDS:
            # Scalar: última versão vence (rascunhos são sobrescritos)
            tags[key] = value
        else:
            count = key_counts.get(key, 0)
            if count == 0:
                tags[key] = value
            else:
                tags[f"{key}.{count}"] = value
            key_counts[key] = count + 1

    for line in raw.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("OUTPUT") or stripped.startswith("SCORING"):
            continue

        # Ignorar linhas com artefatos de template do raciocínio interno
        if any(marker in stripped for marker in _TEMPLATE_ARTIFACT_MARKERS):
            continue

        # Formato primário: # $key: value
        m = _TAG_RE.match(stripped)
        if m:
            key = m.group(1)
            # Ignorar chaves que começam com maiúscula — comentários do raciocínio
            # (ex: "# $Score: 0.65? Or higher?", "# $So: suspicion_score: 0.75")
            if key and key[0].isupper():
                continue
            _add_tag(key, m.group(2).strip())
            continue

        # Fallback: key: value (sem prefixo # $)
        m2 = _PLAIN_TAG_RE.match(stripped)
        if m2:
            key = m2.group(1).strip()
            # Evitar capturar linhas como "ITEM @ref" ou "END ITEM"
            if key.upper() not in ("ITEM", "END", "SOURCE", "ONTOLOGY"):
                _add_tag(key, m2.group(2).strip())

    # Traduzir nomes do formato 1 para o vocabulário atual (idempotente).
    tags = {canonical_tag(k): v for k, v in tags.items()}

    # Validar `reason` contra o enum. Antes, qualquer string passava — e a
    # descalibração ficava silenciosa (Estudo §7.2.5).
    if "reason" in tags:
        normalized, was_valid = validate_reason(tags["reason"])
        if not was_valid:
            _log.warning(
                "invalid reason discarded: %r — valid categories: %s",
                tags["reason"],
                ", ".join(sorted(VALID_REASONS)),
            )
        tags["reason"] = normalized

    # Garantir campos mínimos com defaults. 'divergence' fica de fora de propósito:
    # sem nota, o ITEM é inconclusivo (_score_or_none), não aprovado.
    if "reason" not in tags:
        tags["reason"] = "none"

    return tags


# ---------------------------------------------------------------------------
# Revisão assíncrona de um único ITEM
# ---------------------------------------------------------------------------


# Resultado de _critique_single_item quando o ITEM não pôde ser julgado: a chamada
# ao crítico falhou ou a resposta não trouxe uma nota legível. É distinto de None
# ("julgado e abaixo do limiar") e nunca conta como concordância.
class _Inconclusive:
    """Tipo do marcador CRITIQUE_INCONCLUSIVE (um só valor)."""

    def __repr__(self) -> str:
        return "CRITIQUE_INCONCLUSIVE"


CRITIQUE_INCONCLUSIVE = _Inconclusive()


def _score_or_none(tags: Optional[dict[str, str]]) -> Optional[float]:
    """Nota de divergência, ou None quando não há julgamento legível.

    None se a chamada falhou (tags None) ou se a resposta não trouxe uma nota
    numérica. Ao contrário de _score_of, nunca transforma a falta de nota em 0,0.
    """
    if tags is None:
        return None
    try:
        return float(tags["divergence"])
    except (KeyError, TypeError, ValueError):
        return None


def _score_of(tags: dict[str, str]) -> float:
    """Extrai a divergence (float) de um dict de tags de critique.

    Retorna 0.0 quando ausente ou não-numérico — mesma tolerância aplicada
    historicamente em _critique_single_item.
    """
    try:
        return float(tags.get("divergence", "0.0"))
    except ValueError:
        return 0.0


async def _critique_tags(
    item_block: str,
    bibref: str,
    ctx: dict,
    llm_client: LLMClient,
    source_text: Optional[str] = None,
    item_position: Optional[tuple[int, int]] = None,
) -> Optional[dict[str, str]]:
    """Avalia um bloco ITEM e retorna as tags de critique (sem filtro de threshold).

    Faz UMA chamada ao LLM de critique e devolve o dict de tags parseado — sempre,
    independentemente do score. É o núcleo reutilizável do critique: o modo
    critique aplica o filtro de threshold por cima (via _critique_single_item);
    o modo refine consome as tags e o score diretamente no loop.

    Args:
        item_block: Texto do bloco ITEM a avaliar.
        bibref: Referência bibliográfica do ITEM (para logging).
        ctx: Contexto do projeto.
        llm_client: Cliente LLM de critique.
        source_text: Texto-fonte já resolvido. Se None, o critique monta a
            janela delimitada via _build_critique_source. O modo `refine` passa
            aqui o texto integral de _get_source_text, reaproveitando-o entre
            as iterações do mesmo ITEM.
        item_position: (n, total) do ITEM dentro do bibref, para informar ao
            crítico que ele avalia um recorte entre vários — remove a cobrança
            de cobertura global do abstract.

    Returns:
        Dict de tags de critique, ou None se a chamada LLM falhar.
    """
    anchored = True
    if source_text is None:
        source_text, anchored = _build_critique_source(item_block, bibref, ctx)
        if not anchored:
            _log.info(
                "ITEM @%s: excerpt not found in the abstract — critique receives the "
                "whole abstract (anchoring failed)",
                bibref,
            )
    messages = build_critique_prompt(
        ctx, item_block, source_text, item_position=item_position
    )

    try:
        raw = await llm_client.call_async(messages, temperature=0.0, thinking=False)
    except Exception as exc:
        _log.error("LLM call failed for ITEM @%s: %s", bibref, exc)
        return None

    _log.debug("ITEM @%s raw response:\n%s", bibref, raw)

    tags = _parse_critique_response(raw)

    _log.info(
        "ITEM @%s → score=%.2f reason=%s%s",
        bibref, _score_of(tags), tags.get("reason", "?"),
        f" comment={tags['comment']!r}" if tags.get("comment") else "",
    )

    return tags


async def _critique_single_item(
    item_block: str,
    bibref: str,
    ctx: dict,
    llm_client: LLMClient,
    semaphore: asyncio.Semaphore,
    suspicion_threshold: float,
    item_position: Optional[tuple[int, int]] = None,
) -> Union[dict[str, str], None, _Inconclusive]:
    """Revisa um bloco ITEM e retorna tags de revisão ou None.

    Args:
        item_block: Texto do bloco ITEM.
        bibref: Referência bibliográfica do ITEM.
        ctx: Contexto do projeto.
        llm_client: Cliente LLM compartilhado.
        semaphore: Semáforo de concorrência.
        suspicion_threshold: Score mínimo para incluir bloco # REVISION.
        item_position: (n, total) do ITEM dentro do seu bibref.

    Returns:
        Dict de tags se a nota >= threshold; None se julgado abaixo do limiar;
        CRITIQUE_INCONCLUSIVE se a chamada falhou ou a nota não é legível.
    """
    async with semaphore:
        tags = await _critique_tags(
            item_block, bibref, ctx, llm_client, item_position=item_position
        )
        score = _score_or_none(tags)
        if score is None:
            if tags is not None:
                _log.warning(
                    "ITEM @%s: the critique has no readable divergence score — inconclusive",
                    bibref,
                )
            return CRITIQUE_INCONCLUSIVE

        if score >= suspicion_threshold:
            return tags
        return None


# ---------------------------------------------------------------------------
# Extração de blocos ITEM do conteúdo
# ---------------------------------------------------------------------------


def _extract_item_blocks_with_bibrefs(
    content: str,
) -> list[tuple[str, str]]:
    """Extrai todos os blocos ITEM do conteúdo como lista de (bibref, item_block).

    Preserva o texto exato de cada bloco (incluindo indentação e newlines).
    """
    lines = content.splitlines(keepends=True)
    items: list[tuple[str, str]] = []
    i = 0

    while i < len(lines):
        line = lines[i]
        m = _ITEM_START.match(line.rstrip("\r\n"))
        if m:
            bibref = m.group(1)
            item_lines = [line]
            i += 1
            while i < len(lines) and not _END_ITEM.match(lines[i].rstrip("\r\n")):
                item_lines.append(lines[i])
                i += 1
            if i < len(lines):
                item_lines.append(lines[i])  # END ITEM
            items.append((bibref, "".join(item_lines)))
        i += 1

    return items


# ---------------------------------------------------------------------------
# Ponto de entrada público
# ---------------------------------------------------------------------------


def process_critique(
    syn_path: Path,
    project_path: Optional[Path] = None,
    output_path: Optional[Path] = None,
    concurrent: int = 3,
    model: Optional[str] = None,
    suspicion_threshold: float = DEFAULT_SUSPICION_THRESHOLD,
    format: str = "plain",
    debug: bool = False,
) -> str:
    """Revisa anotações .syn e emite .synr com blocos # REVISION.

    Para cada bloco ITEM, invoca o modelo LLM configurado para critique
    (SYNESIS_CODER_CRITIQUE_MODEL ou fallback SYNESIS_CODER_MODEL) para
    avaliar se os campos representam fielmente o texto-fonte. Items com
    suspicion_score >= suspicion_threshold recebem um bloco # REVISION.

    Args:
        syn_path: Caminho para o arquivo .syn (ou .synr) a revisar.
        project_path: Caminho para o .synp do projeto. Se None, auto-detecta
            buscando .synp no diretório do .syn e diretórios pai.
        output_path: Caminho de saída do .synr. Se None, usa o mesmo nome
            do .syn com extensão .synr.
        concurrent: Número máximo de chamadas LLM simultâneas.
        model: ID do modelo LLM (sobrescreve SYNESIS_CODER_CRITIQUE_MODEL).
        suspicion_threshold: Score mínimo para gerar bloco # REVISION [0.0-1.0].
        format: "plain" (resumo compacto) ou "verbose" (com header).

    Returns:
        String com resumo da execução.

    Raises:
        FileNotFoundError: Se syn_path ou project_path não existir.
        ValueError: Se o projeto não puder ser carregado.
    """
    return asyncio.run(
        _process_critique_async(
            syn_path=syn_path,
            project_path=project_path,
            output_path=output_path,
            concurrent=concurrent,
            model=model,
            suspicion_threshold=suspicion_threshold,
            format=format,
            debug=debug,
        )
    )


async def _process_critique_async(
    syn_path: Path,
    project_path: Optional[Path],
    output_path: Optional[Path],
    concurrent: int,
    model: Optional[str],
    suspicion_threshold: float,
    format: str,
    debug: bool = False,
) -> str:
    """Implementação assíncrona do modo critique."""
    # Logging é configurado centralmente pela CLI (_configure_logging); não
    # reconfigurar aqui para preservar -v/-q e o silenciamento de terceiros.
    # --debug ainda eleva o nível para DEBUG (sem reinstalar handlers).
    if debug:
        logging.getLogger().setLevel(logging.DEBUG)

    start_time = time.monotonic()

    syn_path = Path(syn_path).resolve()
    if not syn_path.exists():
        raise FileNotFoundError(f"File not found: {syn_path}")

    # 1. Ler o arquivo .syn (ou .synr)
    doc = parse_synr(syn_path)
    syn_content = doc.content

    # 2. Carregar contexto do projeto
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

    # 3. Extrair blocos ITEM em ordem
    items_with_bibrefs = _extract_item_blocks_with_bibrefs(syn_content)
    total_items = len(items_with_bibrefs)
    _log.info(
        "Critique of %s: %d ITEM(s) found, threshold=%.2f",
        syn_path.name, total_items, suspicion_threshold,
    )

    # 4. Inicializar LLM client com modelo e conexão de critique.
    #    A conexão de crítica (2ª API opcional) permite avaliar num provedor
    #    distinto do gerador; sem vars CRITIQUE_* de conexão, herda a global.
    llm_client = LLMClient(model=model or get_critique_model(), **get_critique_connection())
    runtime_banner(llm_client, format=format, concurrent=concurrent)

    # 5. Processar ITEMs de forma concorrente
    semaphore = asyncio.Semaphore(concurrent)

    # Posição de cada ITEM dentro do seu bibref (n de N): informa ao crítico que
    # ele avalia um recorte entre vários do mesmo abstract.
    per_bibref_total: dict[str, int] = {}
    for bibref, _ in items_with_bibrefs:
        per_bibref_total[bibref] = per_bibref_total.get(bibref, 0) + 1
    seen_count: dict[str, int] = {}
    positions: list[tuple[int, int]] = []
    for bibref, _ in items_with_bibrefs:
        seen_count[bibref] = seen_count.get(bibref, 0) + 1
        positions.append((seen_count[bibref], per_bibref_total[bibref]))

    tasks = [
        _critique_single_item(
            item_block=item_block,
            bibref=bibref,
            ctx=ctx,
            llm_client=llm_client,
            semaphore=semaphore,
            suspicion_threshold=suspicion_threshold,
            item_position=position,
        )
        for (bibref, item_block), position in zip(items_with_bibrefs, positions)
    ]

    # Wrapper de progresso: `gather` só retorna quando TUDO termina, então a
    # notificação tem de partir de dentro de cada tarefa. Envolver preserva a
    # assinatura de _critique_single_item e a ordem do gather.
    progress = BatchProgress(len(tasks), unit="item", usage=llm_client.usage)
    progress.start()

    async def _tracked(task):
        result = await task
        progress.mark()
        return result

    # gather preserva ordem: raw_results[i] corresponde a items_with_bibrefs[i]
    raw_results = await asyncio.gather(*(_tracked(t) for t in tasks))

    # 6. Contabilizar. Um ITEM inconclusivo (crítico falhou ou sem nota legível)
    #    não recebe marca no .synr, mas também não conta como concordância: fica
    #    fora do denominador e é contado à parte.
    inconclusive = [
        items_with_bibrefs[i][0] for i, r in enumerate(raw_results) if r is CRITIQUE_INCONCLUSIVE
    ]
    revision_results: list[Optional[dict]] = [
        None if r is CRITIQUE_INCONCLUSIVE else r for r in raw_results
    ]
    items_flagged = sum(1 for r in revision_results if r is not None)
    items_judged = total_items - len(inconclusive)

    # Relatório (A8): uma linha por ITEM, com a posição dentro da referência.
    task_ids = [f"{b}#{n}" for (b, _), (n, _t) in zip(items_with_bibrefs, positions)]
    report = RunReport.start(resolved_project, "critique", task_ids,
                             model=getattr(llm_client, "model", None))
    critic = {"interpretation": f"critic:{getattr(llm_client, 'model', '?')}"}
    for task, raw in zip(task_ids, raw_results):
        if raw is CRITIQUE_INCONCLUSIVE:
            report.record(task, interpretation="inconclusive", judged_by=critic,
                          note="critique call failed or no readable score")
        elif raw is None:
            report.record(task, interpretation="accepted", judged_by=critic)
        else:
            report.record(task, interpretation="rejected", judged_by=critic,
                          note="divergence at or above the threshold: suggestions in the .synr")
    _log.info(
        "Critique finished: %d/%d ITEMs with score >= %.2f; %d inconclusive",
        items_flagged, total_items, suspicion_threshold, len(inconclusive),
    )
    if inconclusive:
        _log.warning(
            "%d ITEM(s) were not judged (critique call failed or no readable score): %s",
            len(inconclusive), ", ".join("@" + b for b in inconclusive),
        )

    # 7. Construir .synr via create_synr
    import datetime
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    suspicion_rate = items_flagged / items_judged if items_judged > 0 else 0.0
    agreement: Optional[float] = (1.0 - suspicion_rate) if items_judged > 0 else None
    _, sensitivity_label = resolve_sensitivity(suspicion_threshold)
    header = {
        "phase": "review",
        "format": str(SYNR_FORMAT_VERSION),
        "model": llm_client.model,
        "timestamp": timestamp,
        "sensitivity": sensitivity_label,
        "metrics.items_total": str(total_items),
        "metrics.items_to_review": str(items_flagged),
        "metrics.items_inconclusive": str(len(inconclusive)),
        # Concordância (não "taxa de suspeição"): mede na direção em que o
        # pesquisador pensa — quer maximizar — e usa a mesma escala já adotada
        # para comparação com padrão ouro nos demais estudos do ecossistema.
        # Dispensa a nota explicativa que `suspicion_rate` exigia.
        # Sobre os ITEMs julgados: os inconclusivos não entram no denominador.
        "metrics.agreement": f"{agreement:.3f}" if agreement is not None else "n/a",
    }

    synr_doc = create_synr(
        syn_content=syn_content,
        header=header,
        item_revisions=revision_results,
    )

    # 8. Determinar caminho de saída e escrever
    if output_path is None:
        stem = syn_path.stem
        output_path = syn_path.with_name(stem + ".synr")

    output_path = Path(output_path).resolve()
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_synr(output_path, synr_doc)

    elapsed = time.monotonic() - start_time

    agreement_text = f"{agreement:.3f}" if agreement is not None else "n/a"
    run_summary = report.finish()
    summary = (
        f"Critique finished in {elapsed:.1f}s\n"
        f"  Input:     {syn_path.name}\n"
        f"  Output:    {output_path}\n"
        f"  ITEMs:     {total_items} total | {items_flagged} with review"
        f" | {len(inconclusive)} inconclusive\n"
        f"  Agreement: {agreement_text} (over {items_judged} judged ITEMs)\n"
        f"  Model:     {llm_client.model}\n"
        f"  Threshold: {suspicion_threshold}\n"
        + (f"  {summary_line(run_summary)}\n  {report.run_dir}\n" if report.enabled else "")
        + f""
        f"  {llm_client.usage.summary_line()}"
    )

    warning = _calibration_warning(agreement, items_judged) if agreement is not None else None
    if warning:
        summary += "\n\n" + warning
        _log.warning(warning.replace("\n", " "))

    if format == "verbose":
        header_str = (
            f"# synesis-coder critique\n"
            f"# input: {syn_path.name}\n"
            f"# output: {output_path.name}\n"
            f"# ITEMs: {total_items} | reviewed: {items_flagged}\n"
            f"# model: {llm_client.model} | threshold: {suspicion_threshold}\n"
            f"# {llm_client.usage.summary_line()}\n"
        )
        return header_str + "\n" + summary

    return summary


# Concordância abaixo deste valor sugere crítico descalibrado, não corpus ruim.
# Espelha o patamar já documentado no cabeçalho do .synr (suspicion_rate < 0.30
# indica anotações de boa qualidade → concordância > 0.70).
AGREEMENT_WARNING_THRESHOLD = 0.70

# Abaixo deste nº de ITEMs a taxa é instável demais para sustentar o aviso.
_MIN_ITEMS_FOR_WARNING = 10


def _calibration_warning(agreement: float, total_items: int) -> Optional[str]:
    """Devolve aviso de descalibração quando a concordância é baixa demais.

    Uma taxa alta de sinalização quase nunca significa 'o corpus tem tantos
    defeitos': significa que o crítico está aplicando critério mais rígido que o
    template declara, ou que o limiar está baixo. Converter isso em aviso torna
    a descalibração observável em vez de silenciosa (Estudo §7.4).
    """
    if total_items < _MIN_ITEMS_FOR_WARNING:
        return None
    if agreement >= AGREEMENT_WARNING_THRESHOLD:
        return None

    return (
        f"WARNING: agreement of {agreement:.3f} is below "
        f"{AGREEMENT_WARNING_THRESHOLD:.2f}.\n"
        "  This suggests a miscalibrated reviewer or a threshold set too low — not "
        "necessarily\n"
        "  bad annotations. Before incorporating, check by sampling whether the "
        "reviews\n"
        "  point to real violations of the template's rubric or only to alternative "
        "readings."
    )


def _resolve_project(syn_path: Path, project_path: Optional[Path]) -> Optional[Path]:
    """Resolve o caminho do projeto .synp a partir do .syn ou do argumento."""
    if project_path is not None:
        return project_path

    search_dir = syn_path.parent
    for _ in range(5):
        synp_files = list(search_dir.glob("*.synp"))
        if synp_files:
            return synp_files[0]
        parent = search_dir.parent
        if parent == search_dir:
            break
        search_dir = parent

    return None
