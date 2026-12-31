"""Modo dataset: processamento em lote de um corpus TOML (SOURCE + ITEMs por registro).

Espelha abstract_mode, mas a fonte é um dataset TOML estruturado (INCLUDE
DATASET no .synp) em vez de um .bib: cada registro (1 arquivo .toml) vira um
SOURCE + N ITEMs. Campos com origem-de-valor ON DATASET são resolvidos
deterministicamente pelo compilador (não pelo LLM); os campos interpretativos
(ITEM) são gerados pelo LLM a partir do contexto TOML relevante.

Fluxo:
    1. load_project() → ctx (ctx["dataset_index"] traz os registros indexados
       por chave, carregados a partir do INCLUDE DATASET do .synp).
    2. parse_dataset_records(ctx) → entradas {"bibref", "text"} — `text` é o
       contexto TOML serializado das seções relevantes.
    3. Para cada registro: gera SOURCE + ITEMs (caminho JSON do prompt_builder),
       valida via synesis.load (com dataset_index) e grava .syn.

AGNÓSTICO (D8): o loader e a chave são configurados pelo template; este modo
não presume schema de currículo Lattes. A parte determinística (parsing e
serialização de contexto) é testável sem qualquer chamada de LLM.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from synesis_coder import codebook
from synesis_coder.block_assembler import (
    absence_reason,
    count_item_blocks,
    dedupe_item_blocks,
    foreign_bibrefs,
    with_absence,
)
from synesis_coder.concept_index import has_open_term_fields
from synesis_coder.llm_client import LLMClient
from synesis_coder.modes.abstract_mode import _generate_abstract_syn, abstract_json_fix
from synesis_coder.progress import BatchProgress
from synesis_coder.project_loader import load_project
from synesis_coder.prompt_builder import build_abstract_prompt
from synesis_coder.run_state import RunReport, summary_line
from synesis_coder.runtime_info import campaign_summary, runtime_banner
from synesis_coder.safe_paths import file_in, owned_by_other, per_key_path
from synesis_coder.validator import validate_and_fix_async

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Parsing determinístico (SEM LLM) — testável offline
# ---------------------------------------------------------------------------


def parse_dataset_records(ctx: dict) -> List[Dict[str, str]]:
    """Extrai entradas (bibref, text) do dataset já carregado em ctx.

    O `text` é uma serialização legível das seções TOML do registro — insumo de
    contexto para o LLM gerar os campos interpretativos (ITEM). Os campos
    determinísticos ON DATASET NÃO dependem deste texto (o compilador os
    resolve).

    Args:
        ctx: Contexto de load_project(); usa ctx["dataset_index"].

    Returns:
        Lista de dicts {"bibref": chave, "text": contexto TOML serializado}.

    Raises:
        ValueError: Se não há dataset carregado (INCLUDE DATASET ausente ou
            template sem campo ON DATASET para descobrir a chave).
    """
    dataset_index: Optional[Dict[str, Any]] = ctx.get("dataset_index")
    if not dataset_index:
        raise ValueError(
            "No dataset loaded. Check that the .synp declares "
            'INCLUDE DATASET "<glob>.toml" and that the template has at least one '
            "REQUIRED/OPTIONAL ... ON DATASET field (the indexing key is "
            "found from the IDENTIFIES field with ON DATASET)."
        )

    entries: List[Dict[str, str]] = [
        {"bibref": key, "text": _serialize_record(ctx, record)}
        for key, record in dataset_index.items()
    ]
    logger.info("Loaded %d dataset record(s)", len(entries))
    return entries


def _serialize_record(ctx: dict, record: Dict[str, Any]) -> str:
    """Serializa as seções TOML relevantes de um registro como contexto textual.

    Prioriza as seções declaradas em CONTEXT FROM DATASET nos campos do template
    (aplicando os pré-filtros do caminho); na ausência de declaração, serializa
    o registro inteiro exceto chaves internas.
    """
    from synesis.parser.dataset_loader import SOURCE_FILE_KEY, resolve_path

    sections = _declared_context_sections(ctx)
    if sections:
        parts: List[str] = []
        for path in sections:
            value = resolve_path(record, path)
            if value is None:
                continue
            parts.append(f"[{path}]\n{_dump(value)}")
        if parts:
            return "\n\n".join(parts)

    clean = {
        k: v
        for k, v in record.items()
        if not str(k).startswith("_") and k != SOURCE_FILE_KEY
    }
    return _dump(clean)


def _declared_context_sections(ctx: dict) -> List[str]:
    """Coleta as seções únicas de todos os CONTEXT FROM DATASET do template."""
    seen: List[str] = []
    for spec in ctx.get("field_specs", {}).values():
        sections = getattr(spec, "context_from_dataset", None)
        if not sections:
            continue
        for section in sections:
            if section not in seen:
                seen.append(section)
    return seen


def _dump(value: Any) -> str:
    """Serialização estável e legível (JSON indentado) de um valor TOML."""
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


def _external_origin_fields(ctx: dict) -> set:
    """Nomes de campos com origem-de-valor externa (ON BIBLIOGRAPHY / ON DATASET).

    Esses campos NUNCA devem aparecer no .syn — o compilador os resolve da fonte
    externa. Materializá-los grava valor errado (§11.3) e falha a validação
    (nome de campo desconhecido quando o LLM alucina uma variante).
    """
    return {
        name
        for name, spec in ctx.get("field_specs", {}).items()
        if getattr(spec, "value_origin", "document") in ("bibliography", "dataset")
    }


def _strip_external_fields(text: str, external: set) -> str:
    """Remove linhas `campo: valor` de campos externos de qualquer bloco gerado.

    Rede de segurança independente do caminho (JSON ou texto-livre): o caminho
    JSON já exclui via schema; o fallback texto-livre pode alucinar a linha. Aqui
    ela é removida antes da validação/escrita, garantindo que o .syn nunca
    materialize um campo ON DATASET/ON BIBLIOGRAPHY.
    """
    if not external:
        return text
    import re

    kept: List[str] = []
    for line in text.splitlines():
        m = re.match(r"\s*([A-Za-z_][\w]*)\s*:", line)
        if m and m.group(1) in external:
            continue
        kept.append(line)
    return "\n".join(kept)


# ---------------------------------------------------------------------------
# Processamento (com LLM) — mesmo caminho de geração do abstract_mode
# ---------------------------------------------------------------------------


def process_dataset(
    project_path: Path,
    output_dir: Path,
    concurrent: int = 5,
    per_record: bool = True,
    model: str | None = None,
    format: str = "plain",
    debug: bool = False,
    dataset_glob: str | None = None,
    *,
    client: object | None = None,
) -> str:
    """Processa um corpus TOML em lote, gerando anotações Synesis (.syn).

    Args:
        project_path: Caminho do .synp (declara INCLUDE DATASET).
        output_dir: Diretório de saída dos .syn (um por registro).
        client: Cliente de modelo a usar no lugar de `LLMClient(...)`, com a mesma
            interface (teste, registro de chamadas, handoff). None = padrão.
        concurrent: Máximo de chamadas LLM simultâneas.
        per_record: Um .syn por registro (padrão).
        model: ID do modelo LLM.
        format: "plain" ou "verbose".
        debug: Relatório de auditoria (reservado; paridade de assinatura).
        dataset_glob: Se informado, substitui pontualmente o glob de
            `INCLUDE DATASET` do .synp (ex.: um único arquivo .toml para
            teste), sem editar o projeto no disco.

    Returns:
        Resumo da execução.
    """
    return asyncio.run(
        _process_dataset_async(
            project_path, output_dir, concurrent, per_record, model, format, debug,
            dataset_glob, client=client,
        )
    )


async def _process_dataset_async(
    project_path: Path,
    output_dir: Path,
    concurrent: int,
    per_record: bool,
    model: str | None,
    format: str,
    debug: bool,
    dataset_glob: str | None = None,
    client: object | None = None,
) -> str:
    """Implementação assíncrona: gera SOURCE + ITEMs por registro TOML."""
    ctx = load_project(
        project_path,
        load_annotations=False,
        tolerate_annotation_errors=True,
        dataset_glob_override=dataset_glob,
    )
    # Cobertura da lista de conceitos: sem as anotações, o code_index saía VAZIO
    # e cada registro inventava rótulos do zero. Só recarrega quando o template
    # tem CODE/CHAIN abertos no ITEM (extração determinística, como o Lattes,
    # não reusa vocabulário). Anotações inválidas seguem toleradas.
    if has_open_term_fields(ctx.get("item_fields", {})):
        ctx = load_project(
            project_path,
            load_annotations=True,
            tolerate_annotation_errors=True,
            dataset_glob_override=dataset_glob,
        )
        logger.info(
            "List of existing concepts: %d concept(s) from the project annotations.",
            len(ctx["code_index"].get("codes", [])),
        )
    entries = parse_dataset_records(ctx)
    if not entries:
        return "No record in the dataset — nothing to process."

    output_dir = Path(output_dir).resolve()
    if output_dir.exists() and not output_dir.is_dir():
        raise ValueError(
            f"'{output_dir}' exists as a file; --output-dir expects a folder."
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    if client is not None:
        llm_client = client
    else:
        llm_client = LLMClient(model=model) if model else LLMClient()
    report = RunReport.start(project_path, "dataset", [e["bibref"] for e in entries],
                             model=getattr(llm_client, "model", None))

    def _target(bibref: str) -> Path:
        return per_key_path(output_dir, bibref) if per_record else file_in(output_dir, "dataset.syn")

    def _refused(bibref: str) -> bool:
        """True if the record's file holds another record. Only this record fails, and the file stays as it is."""
        other = owned_by_other(_target(bibref), bibref) if per_record else None
        if other is None:
            return False
        name = _target(bibref).name
        logger.error("%s: %s already holds @%s; not overwritten", bibref, name, other)
        report.record(bibref, execution="failed", structure="rejected",
                      note=f"not written: {name} already holds @{other}")
        progress.mark(success=False, detail=f"{bibref} — NOT WRITTEN")
        return True

    # Codebook interno: os registros desta execução não servem de exemplo a si mesmos
    codebook.exclude(ctx, [e["bibref"] for e in entries])
    semaphore = asyncio.Semaphore(concurrent)
    external = _external_origin_fields(ctx)

    runtime_banner(llm_client, format=format, concurrent=concurrent)
    # A concorrência já aparece no banner de motor; BatchProgress.start()
    # anuncia o início. Uma terceira linha aqui seria redundante.
    start_time = time.monotonic()
    progress = BatchProgress(len(entries), unit="rec", usage=llm_client.usage)
    progress.start()

    async def _one(index: int, entry: Dict[str, str]) -> Tuple[str, bool]:
        async with semaphore:
            bibref, text = entry["bibref"], entry["text"]
            context = ("record", index, len(entries), bibref)
            if _refused(bibref):  # before paying for the call
                return bibref, False
            try:
                raw = await _generate_abstract_syn(ctx, bibref, text, llm_client, context)
            except Exception as exc:  # noqa: BLE001
                logger.error("LLM call failed for %s: %s", bibref, exc)
                if _refused(bibref):  # the file can change during the call
                    return bibref, False
                _write_syn(output_dir, bibref, f"# ERROR: LLM failed for @{bibref}\n# {exc}\n", per_record)
                logger.info("[%d/%d] %s — ERROR: %s", index + 1, len(entries), bibref, exc)
                report.record(bibref, execution="failed", output=_target(bibref),
                              note=f"model call failed: {exc}")
                return bibref, False
            # Rede de segurança §11.3: remove campos ON DATASET/BIBLIOGRAPHY que o
            # caminho texto-livre possa ter alucinado (o caminho JSON já exclui).
            raw = _strip_external_fields(raw, external)
            final, ok = await validate_and_fix_async(
                raw, ctx, llm_client, annotation_key=f"{bibref}.syn",
                json_fix=abstract_json_fix(ctx, bibref, text, llm_client, context),
                generation_messages=build_abstract_prompt(ctx, bibref, text),
            )
            # Re-strip: o loop de correção do validador pode reintroduzir um campo
            # externo alucinado. A rede de segurança roda por último, antes da
            # escrita, garantindo que o .syn nunca materialize ON DATASET/BIB.
            final = _strip_external_fields(final, external)

            # Loop degenerativo: modelos fracos re-emitem o mesmo ITEM até
            # esgotar tokens. É sintaticamente válido, logo invisível ao
            # compilador — a dedup é determinística, por texto do bloco.
            final, dupes = dedupe_item_blocks(final)
            if dupes:
                logger.warning(
                    "%s: %d duplicate ITEM block(s) removed — possible "
                    "degenerate model loop.", bibref, dupes,
                )

            # Identidade: o registro precisa manter a própria chave. Outra chave
            # válida do projeto compila e atribuiria o texto a outro registro.
            foreign = foreign_bibrefs(final, bibref)
            if foreign:
                ok = False
                logger.error(
                    "%s: the output uses other key(s) (%s) — record rejected.",
                    bibref, ", ".join(sorted(foreign)),
                )
                final = (
                    f"# ERROR: the output uses the key(s) {', '.join('@' + k for k in sorted(foreign))}"
                    f" instead of @{bibref}; the text would be attributed to another record.\n"
                    + final
                )

            # Cobertura: a validação garante SINTAXE, não que algo foi anotado.
            # Um .syn só com SOURCE é válido e seria reportado OK.
            n_items = count_item_blocks(final)
            declared = absence_reason(raw) if n_items == 0 else None
            if ok and n_items == 0 and declared:
                final = with_absence(final, declared)
                logger.info("%s: nothing to annotate (%s)", bibref, declared)
            elif ok and n_items == 0:
                ok = False
                logger.error(
                    "%s: no ITEM block generated and no reason given — the record "
                    "produced no annotation at all (the .syn has only SOURCE).", bibref,
                )

            if _refused(bibref):
                return bibref, False
            _write_syn(output_dir, bibref, final, per_record)
            if ok:
                report.record(bibref, structure="accepted", output=_target(bibref), items=n_items,
                              absence=absence_reason(final) if n_items == 0 else None)
            else:
                report.record(bibref, execution="failed", structure="rejected",
                              output=_target(bibref), items=n_items)
            # `index` é a posição na lista, não o quanto já terminou: com
            # concorrência as tarefas concluem fora de ordem. BatchProgress
            # conta conclusões, que é o que o pesquisador acompanha.
            status = (
                "OK" if ok
                else ("NO ITEMs" if n_items == 0 else "VALIDATION FAILED")
            )
            progress.mark(success=ok, detail=f"{bibref} — {status}")
            return bibref, ok

    results = await asyncio.gather(*(_one(i, e) for i, e in enumerate(entries)))
    ok = sum(1 for _, s in results if s)
    elapsed = time.monotonic() - start_time

    summary = campaign_summary(
        mode="dataset",
        project=project_path.stem,
        total=len(results),
        ok=ok,
        failed=len(results) - ok,
        elapsed=elapsed,
        output=str(output_dir),
        llm_client=llm_client,
        unit="records",
    )
    # Sumário é o valor de RETORNO do modo; a CLI o imprime. Logar duplicaria.
    run_summary = report.finish()
    if report.enabled:
        summary += "\n" + summary_line(run_summary) + f"\n  {report.run_dir}"
    return summary


def _write_syn(output_dir: Path, bibref: str, content: str, per_record: bool) -> None:
    """Grava o .syn de um registro (um arquivo por registro quando per_record)."""
    target = per_key_path(output_dir, bibref) if per_record else file_in(output_dir, "dataset.syn")
    mode = "w" if per_record else "a"
    with open(target, mode, encoding="utf-8") as fh:
        fh.write(content.rstrip() + "\n")
