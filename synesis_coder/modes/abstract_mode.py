"""Modo abstract: processamento em lote de abstracts de um .bib em anotações Synesis.

Fluxo:
    1. load_project() → ctx
    2. parse_bib_entries() → lista de (bibref, abstract)
    3. Para cada entry (concorrente, rate-limited):
        a. build_abstract_prompt(ctx, bibref, abstract) → messages
        b. LLMClient.call_async(messages) → raw_syn
        c. validate_and_fix_async(raw_syn, ctx, llm_client) → (syn, ok)
        d. Gravar resultado em arquivo .syn
    4. Recarregar projeto periodicamente para atualizar code_index

O system prompt é construído uma vez e reutilizado (prompt caching).
Após cada batch, o projeto é recarregado para que o code_index reflita
os conceitos criados nas anotações recém-escritas.
"""

from __future__ import annotations

import asyncio
import logging
import os
import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from synesis.parser.bib_loader import parse_bibtex
from synesis.parser.lexer import SynesisSyntaxError, parse_string

from synesis_coder import codebook
from synesis_coder.block_assembler import (
    absence_line,
    absence_reason,
    assemble_items,
    assemble_source,
    count_item_blocks,
    dedupe_item_blocks,
    foreign_bibrefs,
    with_absence,
)
from synesis_coder.debug_log import DebugRecorder, now_human
from synesis_coder.excerpt_overlap import find_overlaps, summarize_overlaps
from synesis_coder.llm_client import LLMClient, get_critique_connection, get_critique_model
from synesis_coder.progress import BatchProgress
from synesis_coder.project_loader import assert_input_keys_in_project, load_project
from synesis_coder.prompt_builder import build_abstract_prompt, build_abstract_values_prompt
from synesis_coder.run_state import RunReport, summary_line
from synesis_coder.runtime_info import (
    campaign_summary,
    runtime_banner,
    warn_schema_fallbacks,
)
from synesis_coder.safe_paths import owned_by_other, per_key_path, safe_stem
from synesis_coder.schema_builder import build_abstract_schema
from synesis_coder.synonym_reuse import swap_in_text
from synesis_coder.synr_io import safe_write_output
from synesis_coder.token_usage import TokenUsage
from synesis_coder.validator import (
    JsonFixAsync,
    make_json_fix_async,
    validate_and_fix_async,
)
from synesis_coder.verify import DEFAULT_ROUNDS as VERIFY_ROUNDS
from synesis_coder.verify import DEFAULT_THRESHOLD as VERIFY_THRESHOLD
from synesis_coder.verify import Verifier

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# BibTeX parsing
# ---------------------------------------------------------------------------


def _bib_entries(content: str) -> List[Dict[str, str]]:
    """Entradas do .bib, com o mesmo parse que o compilador usa na validação.

    `parse_bibtex` dá o mesmo resultado com o bibtexparser 1.x e 2.x (a 2.0
    trocou a API e, sem ajuste, entregava abstracts com a indentação das linhas
    de continuação).
    """
    return parse_bibtex(content).entries


def parse_bib_entries(bib_path: Path) -> List[Dict[str, str]]:
    """Lê um .bib e retorna entradas com abstract.

    Args:
        bib_path: Caminho para o arquivo .bib.

    Returns:
        Lista de dicts com chaves "bibref" e "abstract".

    Raises:
        FileNotFoundError: Se o arquivo .bib não existir.
        ValueError: Se nenhuma entrada com abstract for encontrada.
    """
    bib_path = Path(bib_path).resolve()
    if not bib_path.exists():
        raise FileNotFoundError(f".bib file not found: {bib_path}")

    content = bib_path.read_text(encoding="utf-8")

    entries: List[Dict[str, str]] = []
    skipped = 0

    for entry in _bib_entries(content):
        bibref = entry.get("ID", "").strip()
        abstract = entry.get("abstract", "").strip()

        if not bibref:
            skipped += 1
            continue

        if not abstract:
            logger.info("Entry '%s' without abstract — skipping", bibref)
            skipped += 1
            continue

        entries.append({"bibref": bibref, "abstract": abstract})

    if not entries:
        raise ValueError(
            f"No entry with an abstract found in '{bib_path.name}' "
            f"({skipped} entry(ies) ignored)."
        )

    logger.info(
        "Loaded %d entries with abstract from '%s' (%d ignored)",
        len(entries), bib_path.name, skipped,
    )
    return entries


# ---------------------------------------------------------------------------
# Processamento assíncrono de um abstract
# ---------------------------------------------------------------------------


async def _generate_abstract_syn(
    ctx: dict,
    bibref: str,
    abstract: str,
    llm_client: LLMClient,
    context: tuple,
) -> str:
    """Gera o texto Synesis de um abstract, preferindo o caminho JSON (Opção 3).

    Caminho JSON: envelope {"source": {...}, "items": [...]} → assembler monta
    SOURCE + N blocos ITEM. Cai para texto livre quando o backend não suporta
    json_schema ou a resposta não é JSON válido.
    """
    if llm_client.supports_json_schema():
        schema = build_abstract_schema(ctx, allow_absence=True)
        messages = build_abstract_values_prompt(ctx, bibref, abstract)
        data = await llm_client.call_json_async(
            messages, schema, temperature=0.0, context=context
        )
        if data is not None:
            if "source" in data and "items" in data:
                source_block = assemble_source(ctx, bibref, data["source"])
                items_block = assemble_items(ctx, bibref, data) or absence_line(data)
                return source_block + "\n\n" + items_block
            # JSON válido, mas sem o envelope que este modo exige. Sem este
            # registro a queda para texto livre seria invisível: `call_json`
            # devolveu um dict (não contabilizou fallback) e o bloco resultante
            # sai válido, marcado OK, porém sem as garantias do schema.
            logger.warning(
                "%s: JSON response without the 'source'/'items' keys (received: "
                "%s) — generating as FREE TEXT, without the schema guarantees.",
                bibref, sorted(data.keys())[:5],
            )
            llm_client.usage.record_schema_fallback()

    messages = build_abstract_prompt(ctx, bibref, abstract)
    return await llm_client.call_async(messages, temperature=0.0, context=context)


def abstract_json_fix(
    ctx: dict,
    bibref: str,
    text: str,
    llm_client: LLMClient,
    context: Optional[tuple] = None,
) -> Optional[JsonFixAsync]:
    """Gancho de correção pelo caminho JSON para SOURCE + ITEMs (P12).

    Usa o mesmo prompt de valores, o mesmo schema e o mesmo assembler da
    geração: o bloco corrigido mantém as garantias do schema (bundle completo,
    enum, campos conhecidos), em vez de voltar ao texto livre. Também serve ao
    modo dataset, que gera por `_generate_abstract_syn`.

    Returns:
        O gancho, ou None quando o backend não aceita JSON Schema.
    """
    if not llm_client.supports_json_schema():
        return None

    def _assemble(data: dict) -> str:
        if not isinstance(data, dict) or "source" not in data or "items" not in data:
            raise ValueError("Correction JSON without the 'source'/'items' keys")
        return (
            assemble_source(ctx, bibref, data["source"]) + "\n\n"
            + assemble_items(ctx, bibref, data)
        )

    return make_json_fix_async(
        llm_client,
        build_abstract_values_prompt(ctx, bibref, text),
        build_abstract_schema(ctx, allow_absence=True),
        _assemble,
        context,
    )


# Marca de registro que falhou. Precede um SOURCE sintaticamente válido para
# que o arquivo continue parseável — ver _build_failure_block.
FAILURE_MARKER = "# $status: failed"


def _placeholder_value(spec) -> str:
    """Valor sentinela válido para o TIPO do campo.

    Um texto livre em campo ENUMERATED produziria `InvalidEnumeratedValue` e
    quebraria a validação do projeto — por isso o valor deriva do tipo, não é
    uma string fixa.
    """
    type_name = getattr(spec.type, "name", str(spec.type))
    if type_name in ("ENUMERATED", "ORDERED") and getattr(spec, "values", None):
        return spec.values[0].label
    if type_name == "SCALE":
        return "0"
    if type_name == "DATE":
        return "1900-01-01"
    return "(processing failure)"


def _build_failure_block(ctx: dict, bibref: str, reason: str) -> str:
    """Monta um .syn de falha que o compilador consegue parsear.

    Um arquivo contendo APENAS comentários não é parseável (`Token inesperado
    <EOF>`). Como o batch seguinte recarrega o projeto com glob de
    `annotations/*.syn`, um único registro falho derrubava `load_project()` e
    abortava a campanha inteira. Ver Estudo_Saida_Particionada_e_Incremental §8.1.

    O bloco emitido carrega a marca FAILURE_MARKER (para `--resume` distinguir
    falha de sucesso) e um SOURCE com os campos REQUIRED preenchidos por
    sentinelas compatíveis com cada tipo.
    """
    reason = " ".join(reason.split())  # an error with line breaks would leave the comment
    source_fields = ctx.get("source_fields", {})
    required = ctx.get("required_source", [])

    header = f"{FAILURE_MARKER}\n# ERROR: {reason}\n"

    if not source_fields or not required:
        # Template sem campos SOURCE obrigatórios: um SOURCE vazio já é válido.
        return header + f"SOURCE @{bibref}\nEND SOURCE\n"

    data = {
        name: _placeholder_value(source_fields[name])
        for name in required
        if name in source_fields
    }
    return header + assemble_source(ctx, bibref, data) + "\n"


def is_failed_output(content: str) -> bool:
    """True se o conteúdo de um .syn foi gravado como falha."""
    return FAILURE_MARKER in content


# --- Particionamento da saída (--split-every) -------------------------------

SPLIT_FILE_TEMPLATE = "annotations_{index:04d}.syn"
_SPLIT_FILE_RE = re.compile(r"^annotations_\d{4}\.syn$")


def split_filename(position: int, split_every: int) -> str:
    """Nome do arquivo de partição para o registro na `position` (0-based).

    O índice deriva da POSIÇÃO GLOBAL do registro no corpus, não de um contador
    de escrita. Isso mantém o mapeamento registro→arquivo estável entre
    execuções e sob `--resume`: retomar no meio não desloca nada do que já foi
    gravado.
    """
    return SPLIT_FILE_TEMPLATE.format(index=position // split_every + 1)


def is_split_file(name: str) -> bool:
    """True para nomes gerados por `split_filename`."""
    return bool(_SPLIT_FILE_RE.match(name))


def resolve_output_mode(per_reference: bool, split_every: Optional[int]) -> str:
    """Valida a combinação de modos de saída e devolve o escolhido.

    Returns:
        "per_reference" | "split" | "single".

    Raises:
        ValueError: se as opções forem mutuamente exclusivas ou inválidas.
    """
    if per_reference and split_every:
        raise ValueError(
            "--per-reference and --split-every are mutually exclusive: the "
            "first one already writes one file per reference."
        )
    if split_every is not None:
        if split_every < 1:
            raise ValueError("--split-every must be >= 1.")
        return "split"
    return "per_reference" if per_reference else "single"


# --- Retomada (--resume) ----------------------------------------------------
# O estado é derivado do DISCO, não de um manifesto de progresso: um arquivo de
# controle seria uma segunda fonte de verdade capaz de divergir do que foi
# realmente gravado. O .syn escrito É o registro.

_SOURCE_LINE = re.compile(r"^SOURCE\s+@(\S+)\s*$", re.MULTILINE)
# Aceita tudo o que aceitava antes do rótulo (`AS`, SEP-0004), inclusive recuado: `--per-reference` grava por
# cima do arquivo cujo ITEM esta linha não reconhece.
_ITEM_LINE = re.compile(r"^\s*ITEM\s*@\S+(?:\s+AS\b.*)?\s*(?:#.*)?$", re.MULTILINE | re.IGNORECASE)


def is_complete_output(content: str) -> bool:
    """True se o conteúdo representa um registro processado COM SUCESSO.

    Exige as três condições simultaneamente:

    - não carrega a marca de falha (Etapa 0);
    - tem ao menos um bloco SOURCE;
    - tem ao menos um bloco ITEM, ou uma ausência declarada com motivo (`# $absence:`), que é
      uma conclusão (A2) e não deve ser recodificada na retomada.

    A terceira é o que impede o defeito descrito no Estudo §8.2: um registro que
    falhou por *zero ITEMs* grava um SOURCE completo e seria confundido com
    trabalho pronto se a verificação olhasse apenas o SOURCE. Vale também para
    `.syn` legados, gravados antes da marca existir.
    """
    if not content or is_failed_output(content):
        return False
    return bool(_SOURCE_LINE.search(content)) and (
        bool(_ITEM_LINE.search(content)) or bool(absence_reason(content)))


def _annotated(content: str) -> set[str]:
    """Bibrefs, in lower case, with a SOURCE and an ITEM in `content`, in any spelling the compiler accepts.

    The compiler's own parser reads the text. Failed records do not count. If it cannot be parsed, the set is empty.
    """
    content = content.replace("\t", "    ")  # as the parser does, so that the positions match
    try:
        tree = parse_string(content, "")
    except SynesisSyntaxError:
        return set()
    found: Dict[str, set[str]] = {"source_block": set(), "item_block": set()}
    end, failed = 0, False
    for block in [child.children[0] for child in tree.children if hasattr(child, "data")]:
        marked = is_failed_output(content[end:block.meta.start_pos])
        if marked or block.data == "source_block":
            failed = marked
        if block.data in found and not failed:
            found[block.data].add(block.children[1].lstrip("@").lower())
        end = block.meta.end_pos
    return found["source_block"] & found["item_block"]


def _failed_call(ctx: dict, bibref: str) -> re.Pattern[str]:
    """Matches the block written when the call for `bibref` failed, if nobody changed it. The error can be any text."""
    block = _build_failure_block(ctx, bibref, f"LLM call failed for @{bibref}:").rstrip("\n")
    mark, error, *source = map(re.escape, block.split("\n"))
    return re.compile("^" + r"\r?\n".join([mark, error + r"[^\r\n]*", *source]) + r"(?=\r?\n|\Z)", re.MULTILINE)


def _add_records(path: Path, records: List[Tuple[str, str]], keep: bool, ctx: dict) -> None:
    """Adds the (bibref, text) records to `path`, read from the disk now. The text already there stays byte for byte.

    A record takes the place of the failed call of its bibref, if nobody changed it. The others go at the end.
    With `keep=False`, the file starts from empty.
    """
    text = ""
    if keep and path.exists():
        with path.open(encoding="utf-8", newline="") as file:
            text = file.read()
    line_break = re.search(r"\r?\n", text)
    newline = line_break.group() if line_break else os.linesep
    new = []
    for bibref, output in records:
        before, *after = _failed_call(ctx, bibref).split(text)
        if after:
            text = before + output.rstrip("\n").replace("\n", newline) + "".join(after)
        else:
            new.append(output)
    if new:
        separator = "" if not text else "\n" if text.endswith("\n") else "\n\n"
        text += (separator + "\n\n".join(new) + "\n").replace("\n", newline)
    safe_write_output(path, text, overwrite=True, newline="")


def completed_bibrefs(
    output_dir: Path,
    per_reference: bool,
    split_every: Optional[int] = None,
) -> set[str]:
    """Bibrefs já processados com sucesso, lidos do diretório de saída.

    Args:
        output_dir: Diretório onde os .syn foram gravados.
        per_reference: True quando cada bibref tem seu próprio arquivo.
        split_every: Definido no modo particionado — varre `annotations_NNNN.syn`.

    Returns:
        Conjunto de bibrefs a pular. Vazio se não houver saída anterior.
    """
    output_dir = Path(output_dir)
    if not output_dir.is_dir():
        return set()

    done: set[str] = set()

    if per_reference:
        for path in sorted(output_dir.glob("*.syn")):
            try:
                content = path.read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("Skipping %s on resume: %s", path.name, exc)
                continue
            if content.startswith(FAILURE_MARKER):
                continue  # the failed record is replaced
            if is_complete_output(content) or path.stem.lower() in _annotated(content):
                # O nome do arquivo é a fonte do bibref; o SOURCE interno pode
                # divergir se o arquivo foi editado à mão. Exceção: chave com caracteres
                # trocados por `safe_stem` (achado 1) só volta pelo SOURCE, e só quando o
                # nome do arquivo é exatamente a forma segura dela.
                done.add(path.stem)
                done.update(b for b, chunk in _iter_records(content)
                            if is_complete_output(chunk) and b != path.stem and safe_stem(b) == path.stem)
        return done

    if split_every:
        for path in sorted(output_dir.glob("*.syn")):
            if not is_split_file(path.name):
                continue
            try:
                content = path.read_text(encoding="utf-8")
            except OSError as exc:
                logger.warning("Skipping %s on resume: %s", path.name, exc)
                continue
            done |= _annotated(content)
            for bibref, chunk in _iter_records(content):
                if is_complete_output(chunk):
                    done.add(bibref)
        return done

    combined = output_dir / "annotations.syn"
    if not combined.exists():
        return set()
    try:
        content = combined.read_text(encoding="utf-8")
    except OSError as exc:
        logger.warning("Could not read %s when resuming: %s", combined.name, exc)
        return set()

    # No arquivo único os registros são concatenados. Fatiar por linha em branco
    # partiria blocos ao meio (SOURCE e ITEMs de um mesmo registro são separados
    # por linha vazia); o corte correto é no início de cada SOURCE.
    done |= _annotated(content)
    for bibref, chunk in _iter_records(content):
        if is_complete_output(chunk):
            done.add(bibref)
    return done


def _iter_records(content: str):
    """Fatia o arquivo único em (bibref, trecho), um por bloco SOURCE.

    O corte recua sobre os comentários que precedem o `SOURCE`: a marca de
    falha é emitida ANTES dele, e cortar exatamente no `SOURCE` a deixaria no
    trecho do registro anterior — contaminando um registro válido e liberando o
    inválido.
    """
    lines = content.splitlines(keepends=True)
    starts: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        m = _SOURCE_LINE.match(line.rstrip("\r\n") + "\n")
        if not m:
            continue
        # Recua sobre comentários/linhas em branco imediatamente anteriores.
        begin = i
        while begin > 0:
            prev = lines[begin - 1].strip()
            if prev.startswith("#") or not prev:
                begin -= 1
            else:
                break
        starts.append((begin, m.group(1)))

    for idx, (begin, bibref) in enumerate(starts):
        end = starts[idx + 1][0] if idx + 1 < len(starts) else len(lines)
        yield bibref, "".join(lines[begin:end])


# --- Cooldown entre batches -------------------------------------------------
# Pausa para aliviar rate limit da API entre rajadas de chamadas.

COOLDOWN_FRACTION = 0.1   # fração da duração do batch
COOLDOWN_MIN = 5.0        # piso, em segundos
COOLDOWN_MAX = 30.0       # teto, em segundos


def compute_cooldown(
    batch_elapsed: float,
    fraction: float = COOLDOWN_FRACTION,
    minimum: float = COOLDOWN_MIN,
    maximum: float = COOLDOWN_MAX,
) -> float:
    """Pausa proporcional à duração do BATCH que acabou de rodar.

    A versão anterior usava o tempo acumulado desde o início da execução, o que
    fazia a pausa saturar no teto por volta do 5º batch e permanecer lá. Numa
    campanha de 2.800 registros (112 batches) isso custava ~55 min de `sleep`,
    contra ~12 min desta fórmula — sem relação alguma com pressão de rate
    limit, que depende da taxa recente de requisições, não de há quanto tempo o
    processo está rodando. Ver Estudo_Saida_Particionada_e_Incremental §5.4.

    Args:
        batch_elapsed: Duração, em segundos, do batch recém-concluído.
        fraction: Proporção da duração usada como pausa.
        minimum: Piso da pausa.
        maximum: Teto da pausa.

    Returns:
        Segundos de pausa. Sempre em [minimum, maximum].
    """
    return min(maximum, max(minimum, batch_elapsed * fraction))


def resolve_cooldown_setting(value: str | float | None) -> Optional[float]:
    """Interpreta `--cooldown`: `auto`, um número de segundos, ou `0`.

    Returns:
        None para modo automático (proporcional ao batch); caso contrário, o
        número fixo de segundos (0 desliga a pausa).
    """
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip().lower()
        if text in ("auto", ""):
            return None
        try:
            seconds = float(text)
        except ValueError as exc:
            raise ValueError(
                f"Invalid value for --cooldown: {value!r}. "
                "Use 'auto' or a number of seconds (0 disables it)."
            ) from exc
    else:
        seconds = float(value)

    if seconds < 0:
        raise ValueError("--cooldown cannot be negative.")
    return seconds


async def _process_one_abstract(
    bibref: str,
    abstract: str,
    ctx: dict,
    llm_client: LLMClient,
    semaphore: asyncio.Semaphore,
    entry_index: int = 0,
    total_entries: int = 0,
    verifier: Optional[Verifier] = None,
) -> Tuple[str, str, bool]:
    """Processa um abstract individual: prompt → LLM → validação.

    Args:
        bibref: Chave BibTeX.
        abstract: Texto do abstract.
        ctx: Contexto do projeto.
        llm_client: Cliente LLM (compartilhado).
        semaphore: Semáforo de concorrência.
        entry_index: Índice global da entrada (0-based) — usado pelo recorder.
        total_entries: Total de entradas do corpus — usado pelo recorder.

    Returns:
        (bibref, syn_output, success)
    """
    async with semaphore:
        logger.debug("Processando abstract: %s", bibref)
        context = ("entry", entry_index, total_entries, bibref)

        try:
            raw_syn = await _generate_abstract_syn(
                ctx, bibref, abstract, llm_client, context
            )
        except Exception as exc:
            logger.error("LLM call failed for %s: %s", bibref, exc)
            # Bloco PARSEÁVEL: um .syn só de comentários derrubaria o
            # load_project() do batch seguinte e abortaria a campanha.
            error_output = _build_failure_block(
                ctx, bibref, f"LLM call failed for @{bibref}: {exc}"
            )
            return bibref, error_output, False

        annotation_key = f"{bibref}.syn"
        final_syn, success = await validate_and_fix_async(
            raw_syn, ctx, llm_client, annotation_key=annotation_key,
            recorder=llm_client.recorder, context=context,
            json_fix=abstract_json_fix(ctx, bibref, abstract, llm_client, context),
            generation_messages=build_abstract_prompt(ctx, bibref, abstract),
        )

        # Loop degenerativo: modelos fracos re-emitem o mesmo ITEM até esgotar
        # tokens. Sintaticamente válido, logo invisível ao compilador.
        final_syn, dupes = dedupe_item_blocks(final_syn)
        if dupes:
            logger.warning(
                "%s: %d duplicate ITEM block(s) removed — possible "
                "degenerate model loop.", bibref, dupes,
            )

        # Identidade: todo SOURCE/ITEM precisa carregar a chave pedida. Validar não
        # basta — uma chave trocada por OUTRA chave válida do projeto compila, e
        # o texto fica atribuído ao artigo errado (rodada da Kely: 47 de 65).
        foreign = foreign_bibrefs(final_syn, bibref)
        if foreign:
            success = False
            logger.error(
                "%s: the output uses other key(s) (%s) — record rejected.",
                bibref, ", ".join(sorted(foreign)),
            )
            final_syn = (
                f"# ERROR: the output uses the key(s) {', '.join('@' + k for k in sorted(foreign))}"
                f" instead of @{bibref}; the text would be attributed to another source.\n"
                + final_syn
            )

        # Cobertura: a validação garante SINTAXE, não que algo foi anotado. Sem ITEM,
        # só a ausência declarada (com motivo) conclui o registro; o motivo fica no
        # arquivo, como comentário, para o pesquisador conferir.
        if success and count_item_blocks(final_syn) == 0:
            declared = absence_reason(raw_syn)
            if declared:
                final_syn = with_absence(final_syn, declared)
                logger.info("%s: nothing to annotate (%s)", bibref, declared)
            else:
                success = False
                logger.error(
                    "%s: no ITEM block generated and no reason given — the record "
                    "produced no annotation at all (the .syn has only SOURCE).", bibref,
                )

        if llm_client.recorder is not None:
            corrections = sum(
                1
                for c in llm_client.recorder._llm_calls
                if c.phase == "fix" and c.context and c.context[1] == entry_index
            )
            item_count = final_syn.count("ITEM @") if success else 0
            llm_client.recorder.record_chunk_summary(
                context=context,
                items_generated=item_count,
                corrections=corrections,
                success=success,
            )

        # --verify (frente C): triagem, crítico só nos suspeitos e reparo.
        if verifier is not None and success and count_item_blocks(final_syn) > 0:
            final_syn, vsum = await verifier.verify(final_syn, bibref, ctx, abstract)
            verifier.per_ref[bibref] = vsum
            logger.info(
                "%s: verify — %d ITEM(s), %d suspect(s), %d repaired, %d inconclusive",
                bibref, vsum["items"], vsum["suspects"], vsum["repaired"], vsum["inconclusive"],
            )

        if success:
            logger.debug("OK: %s", bibref)
        else:
            logger.warning("Validation failed for %s", bibref)
            # Marca o bloco para que `--resume` não o confunda com registro
            # pronto. O conteúdo gerado é preservado: serve de diagnóstico e
            # pode ser aproveitado numa correção manual.
            if not is_failed_output(final_syn):
                final_syn = f"{FAILURE_MARKER}\n{final_syn}"

        return bibref, final_syn, success


# ---------------------------------------------------------------------------
# Processamento de batch
# ---------------------------------------------------------------------------


async def _process_batch(
    entries: List[Dict[str, str]],
    ctx: dict,
    llm_client: LLMClient,
    concurrent: int,
    output_dir: Path,
    per_reference: bool,
    progress_callback: Optional[callable] = None,
    index_base: int = 0,
    total_entries: int = 0,
    accumulated: Optional[List[str]] = None,
    split_every: Optional[int] = None,
    accumulated_by_file: Optional[Dict[str, List[str]]] = None,
    positions: Optional[List[int]] = None,
    report: Optional[RunReport] = None,
    verifier: Optional[Verifier] = None,
    resume: bool = False,
) -> Tuple[int, int]:
    """Processa um batch de abstracts concorrentemente.

    Args:
        entries: Lista de dicts com "bibref" e "abstract".
        ctx: Contexto do projeto.
        llm_client: Cliente LLM compartilhado.
        concurrent: Número máximo de chamadas simultâneas.
        output_dir: Diretório de saída.
        per_reference: Se True, gera um .syn por referência.
        progress_callback: Callback para atualização de progresso.
        index_base: Índice global da primeira entrada deste batch (recorder).
        total_entries: Total de entradas do corpus (recorder).
        accumulated: Lista viva com os blocos que esta execução já gravou (modo
            arquivo único). Mutada in-place — é o que impede que cada batch
            trunque o trabalho dos anteriores.
        split_every: Registros por arquivo no modo particionado.
        accumulated_by_file: Blocos já gravados, por nome de arquivo (modo
            particionado). Mutado in-place, mesma razão de `accumulated`.
        positions: Posição GLOBAL de cada entrada deste batch no corpus. Sob
            `--resume` a lista de entradas é filtrada, então o índice local
            deixa de corresponder à posição original — e sem isto o registro
            cairia numa partição diferente da da execução anterior.
        resume: Se True, o texto que já está nos arquivos fica, desde o primeiro batch.

    Returns:
        (total_ok, total_fail)
    """
    if accumulated is None:
        accumulated = []
    if accumulated_by_file is None:
        accumulated_by_file = {}
    # Codebook interno: as referências deste lote não servem de exemplo a si mesmas
    codebook.exclude(ctx, [e["bibref"] for e in entries])
    semaphore = asyncio.Semaphore(concurrent)

    total_ok = 0
    total_fail = 0
    # Indexado pela posição no batch para restaurar a ordem do .bib: as tarefas
    # completam fora de ordem, e sem isto a ordem dos blocos no arquivo varia
    # entre execuções, tornando diffs inúteis e a retomada confusa.
    results: List[Optional[Tuple[str, str]]] = [None] * len(entries)
    oks: List[bool] = [False] * len(entries)

    async def _run(position: int, entry: Dict[str, str]) -> None:
        nonlocal total_ok, total_fail
        bibref, output, success = await _process_one_abstract(
            entry["bibref"], entry["abstract"], ctx, llm_client, semaphore,
            entry_index=index_base + position, total_entries=total_entries,
            **({"verifier": verifier} if verifier is not None else {}),
        )
        if success and ctx.get("synonym_map") is not None:
            # Conceito novo que é sinônimo de um do vocabulário volta ao preferido (K6).
            output, _swaps = swap_in_text(output, ctx)
        if success:
            # K7: trechos sobrepostos no mesmo registro são avisados, nunca removidos.
            overlap_note = summarize_overlaps(find_overlaps(
                output,
                [name for name, spec in ctx.get("item_fields", {}).items()
                 if spec.type.name == "QUOTATION"],
            ))
            if overlap_note:
                logger.warning("%s", overlap_note)
        results[position] = (bibref, output)
        oks[position] = success
        if success:
            total_ok += 1
        else:
            total_fail += 1
        if report is not None:
            # Progresso (ponto 5): a tarefa entra no relatório assim que termina; o arquivo
            # só é gravado no fim do lote (ordem do .bib), e a linha final o registra.
            n_now = count_item_blocks(output)
            report.record(bibref, execution="completed" if success else "failed",
                          structure="accepted" if success else "rejected", items=n_now,
                          absence=absence_reason(output) if success and n_now == 0 else None,
                          note="done; output written when the batch ends")
        if progress_callback:
            progress_callback(bibref, success)

    # gather preserva a concorrência do semáforo; o progresso é reportado por
    # tarefa, à medida que cada uma termina.
    await asyncio.gather(*(_run(i, e) for i, e in enumerate(entries)))

    all_outputs: List[Tuple[str, str]] = [r for r in results if r is not None]
    collisions: set = set()

    # Gravar resultados. `safe_write_output` dá escrita atômica (tmp +
    # os.replace): uma interrupção nunca deixa arquivo truncado.
    if per_reference:
        for position, item in enumerate(results):
            if item is None:
                continue
            bibref, output = item
            # A chave vem do .bib: nunca vira caminho (achado 1 da revisão de 2026-12-09)
            out_path = per_key_path(output_dir, bibref)
            other = owned_by_other(out_path, bibref)
            if other is not None:
                # Nome já usado por outra chave: nunca apagar a anotação dela. O registro não
                # foi gravado, então conta como falha no resumo, como no relatório.
                logger.error("%s: %s already holds @%s; not overwritten", bibref, out_path.name, other)
                collisions.add(bibref)
                if oks[position]:
                    oks[position] = False
                    total_ok -= 1
                    total_fail += 1
                continue
            # O arquivo é do próprio registro e a proteção contra retrabalho é
            # `--resume`, não confirmação por arquivo.
            # With `--resume`, a file that starts with a failed record is replaced whole, except a failed call that
            # nobody changed: only its block is replaced.
            old = out_path.read_text(encoding="utf-8") if resume and out_path.exists() else None
            keep = old is not None and (
                not old.startswith(FAILURE_MARKER) or bool(_failed_call(ctx, bibref).match(old)))
            _add_records(out_path, [item], keep, ctx)
            logger.debug("Escrito: %s", out_path)

    elif split_every:
        # Partições: o arquivo de cada registro deriva da sua POSIÇÃO GLOBAL,
        # e o corte é sempre em fronteira de registro — nunca no meio de um
        # bloco, o que produziria .syn inválido.
        new_by_file: Dict[str, List[Tuple[str, str]]] = {}
        for position, item in enumerate(results):
            if item is None:
                continue
            global_position = (
                positions[position] if positions else index_base + position
            )
            filename = split_filename(global_position, split_every)
            new_by_file.setdefault(filename, []).append(item)

        for filename, records in new_by_file.items():
            written = accumulated_by_file.setdefault(filename, [])
            _add_records(output_dir / filename, records, resume or bool(written), ctx)
            written.extend(output for _, output in records)
        logger.debug("Wrote %d partition(s) to %s", len(new_by_file), output_dir)

    else:
        # Arquivo único: acumula ENTRE batches. Antes, cada batch truncava o
        # arquivo e só o último sobrevivia — numa campanha de 2.800 restariam
        # 25 anotações. Ver Estudo_Saida_Particionada_e_Incremental §2.
        combined_path = output_dir / "annotations.syn"
        _add_records(combined_path, all_outputs, resume or bool(accumulated), ctx)
        accumulated.extend(output for _, output in all_outputs)
        logger.debug("Written: %s (%d records)", combined_path, len(accumulated))

    # Relatório (A8): uma linha por registro, depois da gravação do lote.
    if report is not None:
        for position, item in enumerate(results):
            if item is None:
                continue
            bibref, output = item
            if per_reference:
                where = per_key_path(output_dir, bibref)
            elif split_every:
                gp = positions[position] if positions else index_base + position
                where = output_dir / split_filename(gp, split_every)
            else:
                where = output_dir / "annotations.syn"
            n_items = count_item_blocks(output)
            vsum = verifier.per_ref.get(bibref) if verifier is not None else None
            interp, judged, vnote = None, None, None
            if vsum is not None and verifier is not None:
                judged = {"interpretation": f"critic:{getattr(verifier.critic, 'model', '?')}"}
                vnote = (f"verify: {vsum['suspects']} suspect(s) of {vsum['items']}, "
                         f"{vsum['repaired']} repaired, {vsum.get('unresolved', 0)} unresolved, "
                         f"{vsum['inconclusive']} inconclusive")
                if vsum.get("notes"):
                    vnote += " | " + "; ".join(vsum["notes"])
                if vsum["inconclusive"]:
                    interp = "inconclusive"
                elif vsum.get("unresolved"):
                    # o crítico diverge acima do limiar e o reparo não melhorou: pendência
                    # de leitura (fila `pending`), sem mudar o código de saída
                    interp = "rejected"
                elif vsum["suspects"]:
                    interp = "accepted"
            if bibref in collisions:
                report.record(bibref, execution="failed", structure="rejected", items=n_items,
                              note=f"not written: {where.name} belongs to another reference")
                continue
            if oks[position]:
                report.record(bibref, structure="accepted", output=where, items=n_items,
                              absence=absence_reason(output) if n_items == 0 else None,
                              interpretation=interp, judged_by=judged, note=vnote)
            else:
                report.record(bibref, execution="failed", structure="rejected", output=where,
                              items=n_items, note="failed record (marked for --resume)")

    return total_ok, total_fail


# ---------------------------------------------------------------------------
# Ponto de entrada público
# ---------------------------------------------------------------------------


def _load_ctx(project_path: Path, phase: Optional[str], **kwargs: Any) -> dict:
    """`load_project` do modo abstract; com `phase`, o contexto fica restrito a ela (SEP-0003)."""
    ctx = load_project(project_path, load_annotations=True, until_phase=phase, **kwargs)
    if phase:
        from synesis_coder.annotation_phase import extraction_context

        ctx = extraction_context(project_path, phase, ctx)
    return ctx


def process_abstract(
    project_path: Path,
    bib_path: Path,
    output_dir: Path,
    concurrent: int = 5,
    batch_size: int = 25,
    per_reference: bool = False,
    model: str | None = None,
    format: str = "plain",
    debug: bool = False,
    prompt_only: bool = False,
    overwrite: bool = False,
    backup: bool = False,
    cooldown: str | float | None = None,
    resume: bool = False,
    split_every: Optional[int] = None,
    *,
    client: Optional[object] = None,
    verify: bool = False,
    verify_threshold: float = VERIFY_THRESHOLD,
    verify_rounds: int = VERIFY_ROUNDS,
    critic: Optional[object] = None,
    phase: Optional[str] = None,
) -> str:
    """Processa corpus .bib em lote, gerando anotações Synesis (.syn).

    `phase`: nome de uma PHASE ANNOTATIONS de extração (sem INPUT); gera só os campos
    dessa fase e valida até ela (SEP-0003). None = todos os campos.

    Args:
        project_path: Caminho para o arquivo .synp.
        bib_path: Caminho para o arquivo .bib com abstracts.
        output_dir: Diretório de saída para os arquivos .syn.
        concurrent: Número máximo de chamadas LLM simultâneas.
        batch_size: Tamanho do batch (re-carrega projeto entre batches).
        per_reference: Se True, gera um .syn por referência bibliográfica.
            Se False (padrão), gera um único annotations.syn.
        model: ID do modelo LLM (sobrescreve env SYNESIS_CODER_MODEL).
        format: "plain" ou "verbose".
        debug: Se True, gera um relatório Markdown de auditoria do pipeline LLM
            no diretório de saída (<projeto>_abstract_debug.md).
        client: Cliente de modelo a usar no lugar de `LLMClient(...)`, com a mesma
            interface (teste, registro de chamadas, handoff). None = padrão.
        prompt_only: Se True, retorna o prompt montado em Markdown e não chama
            o LLM (nenhum arquivo é escrito).

    Returns:
        String com resumo da execução, ou o prompt em Markdown quando
        prompt_only=True.
    """
    # Valida a combinação de modos ANTES de qualquer trabalho: descobrir a
    # incompatibilidade depois de horas de processamento seria inaceitável.
    resolve_output_mode(per_reference, split_every)

    if prompt_only:
        from synesis_coder.prompt_dump import dump_prompt

        entries = parse_bib_entries(bib_path)
        first = entries[0]
        # Anotações desatualizadas em relação ao template não devem impedir a
        # inspeção do prompt: revisar as GUIDELINES é justamente o que se faz
        # ENQUANTO o template muda e o corpus antigo ainda não foi migrado.
        ctx = _load_ctx(project_path, phase, tolerate_annotation_errors=True)
        return dump_prompt(
            ctx, mode="abstract",
            bibref=first["bibref"], text=first["abstract"],
        )

    return asyncio.run(
        _process_abstract_async(
            project_path, bib_path, output_dir,
            concurrent, batch_size, per_reference, model, format, debug,
            overwrite=overwrite, backup=backup,
            cooldown_seconds=resolve_cooldown_setting(cooldown),
            resume=resume,
            split_every=split_every,
            client=client,
            verify=verify, verify_threshold=verify_threshold, verify_rounds=verify_rounds,
            critic=critic,
            phase=phase,
        )
    )


async def _process_abstract_async(
    project_path: Path,
    bib_path: Path,
    output_dir: Path,
    concurrent: int,
    batch_size: int,
    per_reference: bool,
    model: str | None,
    format: str,
    debug: bool = False,
    overwrite: bool = False,
    backup: bool = False,
    cooldown_seconds: Optional[float] = None,
    resume: bool = False,
    split_every: Optional[int] = None,
    client: Optional[object] = None,
    verify: bool = False,
    verify_threshold: float = VERIFY_THRESHOLD,
    verify_rounds: int = VERIFY_ROUNDS,
    critic: Optional[object] = None,
    phase: Optional[str] = None,
) -> str:
    """Implementação assíncrona do processamento de abstracts.

    cooldown_seconds: None = pausa automática, proporcional à duração de cada
    batch; um número = pausa fixa (0 desliga).
    """

    # 1. Parsear .bib
    entries = parse_bib_entries(bib_path)
    total_in_corpus = len(entries)
    skipped_resume = 0

    # 1b. Carga inicial do projeto + checagem prévia das chaves, ANTES de criar
    # a saída ou o cliente LLM. Se o projeto não compila, é erro de configuração
    # e aborta (o try dentro do loop protege só contra .syn malformados surgidos
    # DURANTE a campanha). Se as chaves do --input não estão na bibliografia do
    # projeto, todo registro nasceria com E001 — aborta sem gastar chamada.
    ctx = _load_ctx(project_path, phase)
    assert_input_keys_in_project(ctx, [e["bibref"] for e in entries], bib_path.name)

    # 2. Criar diretório de saída
    output_dir = Path(output_dir).resolve()
    if output_dir.exists() and not output_dir.is_dir():
        raise ValueError(
            f"'{output_dir}' already exists as a file, but this command expects an "
            f"output folder (the .syn files are written inside it). "
            f"Point --output-dir to a folder, e.g. --output-dir annotations"
        )
    output_dir.mkdir(parents=True, exist_ok=True)

    # Posição de cada entrada no corpus ORIGINAL. Sob --resume a lista é
    # filtrada, mas a posição global precisa sobreviver: é ela que decide em
    # qual partição o registro cai (modo --split-every).
    positions_all = list(range(total_in_corpus))

    # 2b. Retomada: filtrar o que já foi processado com sucesso.
    if resume:
        # The compiler ignores the case of a bibref.
        done = {bibref.lower() for bibref in completed_bibrefs(output_dir, per_reference, split_every)}
        if done:
            kept = [
                (pos, e)
                for pos, e in zip(positions_all, entries)
                if e["bibref"].lower() not in done
            ]
            positions_all = [pos for pos, _ in kept]
            entries = [e for _, e in kept]
            skipped_resume = total_in_corpus - len(entries)
            logger.info(
                "Resume: %d of %d records already processed — %d left.",
                skipped_resume, total_in_corpus, len(entries),
            )
            if not entries:
                return (
                    f"Nothing to do: the {total_in_corpus} records of "
                    f"'{bib_path.name}' were already processed in {output_dir}."
                )
        else:
            logger.info("Resume requested, but there is no usable previous output.")

    total = len(entries)

    # 3. Inicializar LLM client (com recorder de debug se solicitado)
    recorder = DebugRecorder(
        unit_type="entry",
        unit_label="Reference",
        coding_step_title="Step 1 — Coding the abstracts",
    ) if debug else None
    if client is not None:
        llm_client = client
    else:
        # Com --phase, o modelo e a conexão são os da fase (SYNESIS_CODER_PHASE_<NOME>_*).
        from synesis_coder.annotation_phase import phase_client_kwargs

        llm_client = LLMClient(**phase_client_kwargs(project_path, phase, model), recorder=recorder)
    runtime_banner(llm_client, format=format, concurrent=concurrent)
    report = RunReport.start(project_path, "abstract", [e["bibref"] for e in entries],
                             model=getattr(llm_client, "model", None))
    verifier: Optional[Verifier] = None
    if verify:
        # Crítico: modelo e conexão de crítica (podem ser outro provedor); gerador: o mesmo
        # cliente da extração, que refaz o ITEM no reparo.
        critic_client = critic if critic is not None else LLMClient(
            model=get_critique_model(), **get_critique_connection())
        verifier = Verifier(critic=critic_client, generator=llm_client,
                            threshold=verify_threshold, rounds=verify_rounds)
        logger.info("--verify: critic %s, threshold %.2f, up to %d repair round(s)",
                    getattr(critic_client, "model", "?"), verify_threshold, verify_rounds)

    if recorder is not None:
        recorder.record_session_header(
            project=project_path.stem,
            input_name=bib_path.name,
            bibref=None,
            model=llm_client.model,
            backend=llm_client.backend,
            start=now_human(),
            total_chunks=total,
            temperature=0.0,
        )

    # 4. Processar em batches (recarregar projeto entre batches para
    #    atualizar code_index com conceitos recém-criados)
    total_ok = 0
    total_fail = 0
    start_time = time.monotonic()

    batch_progress = BatchProgress(total, unit="ref", usage=llm_client.usage)
    batch_progress.start()

    def _progress(bibref: str, success: bool) -> None:
        batch_progress.mark(success=success, detail=bibref)

    # Blocos gravados por esta execução, acumulados entre batches (modo arquivo único).
    accumulated: List[str] = []
    # Idem para o modo particionado, indexado por nome de arquivo.
    accumulated_by_file: Dict[str, List[str]] = {}

    if split_every:
        existing = [p for p in output_dir.glob("*.syn") if is_split_file(p.name)]
        if existing and not overwrite and not resume:
            raise FileExistsError(
                f"{len(existing)} partition file(s) already exist in "
                f"{output_dir}. Use --overwrite to replace them, or "
                "--resume to continue where it stopped."
            )

    elif not per_reference:
        combined_path = output_dir / "annotations.syn"

        if combined_path.exists() and not overwrite and not resume:
            # Proteção de sobrescrita: verificada UMA vez, antes de gastar
            # qualquer chamada de API. Dentro do loop cada batch grava com
            # overwrite=True, pois o arquivo é da própria execução corrente.
            raise FileExistsError(
                f"'{combined_path.name}' already exists in {output_dir}. "
                "Use --overwrite to replace it, or --resume to continue "
                "where it stopped."
            )

        if backup and combined_path.exists():
            backup_path = combined_path.with_suffix(".syn.bak")
            backup_path.write_bytes(combined_path.read_bytes())
            logger.info("Backup criado: %s", backup_path)

    for batch_start in range(0, total, batch_size):
        batch_num = batch_start // batch_size + 1
        batch_entries = entries[batch_start : batch_start + batch_size]

        logger.debug(
            "Batch %d: %d entries (%d/%d)",
            batch_num, len(batch_entries), batch_start + len(batch_entries), total,
        )

        # Recarregar projeto para incorporar .syn escritos no batch anterior.
        # Defesa em profundidade: um .syn malformado no diretório de saída (de
        # outra ferramenta, edição manual ou versão anterior do coder) não pode
        # abortar uma campanha de horas — seguimos com o ctx do batch anterior.
        try:
            ctx = _load_ctx(project_path, phase)
        except Exception as exc:
            logger.warning(
                "Batch %d: reloading the project failed (%s) — continuing with the "
                "context of the previous batch; new concepts may not be "
                "reused in this batch.",
                batch_num, exc,
            )

        batch_started = time.monotonic()
        ok, fail = await _process_batch(
            batch_entries, ctx, llm_client, concurrent,
            output_dir, per_reference, _progress,
            index_base=batch_start, total_entries=total,
            accumulated=accumulated,
            split_every=split_every,
            accumulated_by_file=accumulated_by_file,
            positions=positions_all[batch_start : batch_start + batch_size],
            report=report,
            verifier=verifier,
            resume=resume,
        )
        batch_elapsed = time.monotonic() - batch_started
        total_ok += ok
        total_fail += fail

        # Cooldown entre batches: proporcional à duração DESTE batch, não ao
        # tempo total decorrido (que saturava o teto e custava ~55 min numa
        # campanha de 2.800 — ver compute_cooldown).
        if batch_start + batch_size < total:
            cooldown = (
                compute_cooldown(batch_elapsed)
                if cooldown_seconds is None
                else cooldown_seconds
            )
            if cooldown > 0:
                logger.debug(
                    "Batch %d took %.1fs — cooldown of %.1fs before the next one",
                    batch_num, batch_elapsed, cooldown,
                )
                await asyncio.sleep(cooldown)

    elapsed = time.monotonic() - start_time

    # Degradação silenciosa: registros que caíram para texto livre contam como
    # OK, mas rodaram sem as restrições do schema. Avisar antes do resumo.
    warn_schema_fallbacks(llm_client)

    summary = campaign_summary(
        mode="abstract",
        project=project_path.stem,
        total=total,
        ok=total_ok,
        failed=total_fail,
        elapsed=elapsed,
        output=str(output_dir),
        llm_client=llm_client,
        unit="references",
        skipped=skipped_resume,
    )
    # Não emitir por logger: o sumário é o valor de RETORNO do modo, e a CLI o
    # imprime com click.echo. Logar aqui o mostraria duas vezes.
    # Tokens do crítico do --verify: o resumo acima conta só o cliente da extração (que
    # também faz os reparos). Sem esta linha o custo do --verify ficava invisível.
    critic_usage = verifier.critic_usage() if verifier is not None else None
    critic_line = ""
    if verifier is not None:
        if critic_usage is not None:
            critic_line = "critic " + critic_usage.summary_line()
        elif verifier.critic_shares_generator:
            critic_line = "critic tokens counted with the generator (same client)"
        else:
            critic_line = "critic tokens not available"
        vs = verifier.stats
        summary += (f"\nVerify: {vs['items']} ITEM(s), {vs['suspects']} suspect(s), "
                    f"{vs['repaired']} repaired, {vs['kept']} kept ({vs['unresolved']} above threshold), "
                    f"{vs['inconclusive']} inconclusive"
                    f" (critic {getattr(verifier.critic, 'model', '?')})"
                    f"\n  {critic_line}")
    usage_extra: Dict[str, Any] = {}
    gen_usage = getattr(llm_client, "usage", None)
    if isinstance(gen_usage, TokenUsage):
        usage_extra["generator"] = gen_usage.as_dict()
    if isinstance(critic_usage, TokenUsage):
        usage_extra["critic"] = critic_usage.as_dict()
    run_summary = report.finish(extra={"usage": usage_extra} if usage_extra else None)
    if report.enabled:
        summary += "\n" + summary_line(run_summary) + f"\n  {report.run_dir}"

    # Gravar relatório de debug (--debug)
    if recorder is not None:
        recorder.record_session_footer(
            total_chunks=total,
            total_ok=total_ok,
            total_fail=total_fail,
            tokens_line=llm_client.usage.summary_line()
            + (f" || {critic_line}" if critic_line else ""),
            elapsed=elapsed,
            validation="✅ OK" if total_fail == 0 else "⚠️ WITH FAILURES",
            output_file=(
                "<one .syn per reference>" if per_reference else "annotations.syn"
            ),
        )
        debug_path = output_dir / f"{project_path.stem}_abstract_debug.md"
        recorder.write(debug_path)
        logger.debug("Debug report written: %s", debug_path)

    if format == "verbose":
        header = (
            f"# synesis-coder abstract\n"
            f"# project: {project_path.stem}\n"
            f"# input: {bib_path.name}\n"
            f"# total: {total} | OK: {total_ok} | failures: {total_fail}\n"
            f"# {llm_client.usage.summary_line()}\n"
            + (f"# {critic_line}\n" if critic_line else "")
            + f"# time: {elapsed:.1f}s\n"
        )
        return header + "\n" + summary

    return summary
