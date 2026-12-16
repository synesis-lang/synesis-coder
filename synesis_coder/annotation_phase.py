"""PHASE ANNOTATIONS: classificação, fase de extração restrita e enriquecimento de ITEMs.

SEP-0003 (Draft), §5.2. O compilador não executa fases; o coder é o executor de
referência. O que está aqui é o significado do plano, para que qualquer executor se
comporte igual.

Unidade de uma fase, sem sintaxe nova (derivada do que o plano já diz):

- sem `INPUT` -> **extração**: a unidade é a fonte; cria ITEMs; produz os campos de
  `FIELDS` (SOURCE e ITEM). Roda pelos modos `abstract`/`document` com `--phase`;
- com `INPUT` e todos os `FIELDS` de ITEM -> **enriquecimento**: a unidade é o ITEM;
  não cria ITEM; grava só os campos da fase, dentro do ITEM, e nunca sobre campo
  preenchido (salvo `--overwrite`);
- qualquer outra forma é recusada pelo coder, com o motivo (o compilador não a
  rejeita, porque um plano assim compila hoje).

O ITEM é localizado por (fonte, impressão digital da citação): os valores dos campos
`QUOTATION` (pelo tipo, nunca pelo nome), normalizados como no `anchor`. Sem citação,
ou com a mesma impressão em mais de um ITEM, a unidade é recusada: o coder não escolhe
entre candidatos (SYN-REQ-013). A impressão é um LOCALIZADOR de uma cadeia de execuções,
não uma identidade persistente: não sobrevive a uma edição da evidência, de propósito.

Fora deste incremento: manifesto e retomada (moldura de `phase_run.py`, a parametrizar
por unidade em SEP-0002 P7). A idempotência vem da pendência: uma 2ª execução não acha
candidatos.
"""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Sequence, Tuple

from synesis.ast.nodes import PhaseNode, Scope

from synesis_coder import item_structure
from synesis_coder.anchor_check import _field_values
from synesis_coder.annotation_manifest import (
    APPLIED,
    COMPLETED,
    INTERRUPTED,
    PROPOSED,
    REJECTED,
    RUNNING,
    AnnotationManifest,
    fields_of,
    unit_hash,
    unit_key,
)
from synesis_coder.evidence import normalize_for_match, quotation_fields
from synesis_coder.synr_io import safe_write_output

logger = logging.getLogger(__name__)

EXTRACTION = "extraction"
ENRICHMENT = "enrichment"

# Versão do algoritmo de enriquecimento (entra na configuração do manifesto: mudar o prompt ou
# a seleção invalida as propostas guardadas).
ALGORITHM = "enrich-2"

_ITEM_START = re.compile(r"^ITEM\s+@(\S+)\s*$")
_ITEM_END = re.compile(r"^END ITEM\s*$")
_SOURCE_START = re.compile(r"^SOURCE\s+@(\S+)\s*$")
_SOURCE_END = re.compile(r"^END SOURCE\s*$")

Generate = Callable[[List[dict], dict], Awaitable[Optional[dict]]]


# ---------------------------------------------------------------------------
# Classificação e restrição ao plano
# ---------------------------------------------------------------------------


def classify_phase(phase: PhaseNode, ctx: dict) -> str:
    """`extraction` ou `enrichment`; ValueError, com o motivo, para qualquer outra forma."""
    if phase.scope != "ANNOTATIONS":
        raise ValueError(f"`{phase.label}` is not an annotation phase.")
    fields = phase.fields("FIELDS")
    if not phase.fields("INPUT"):
        return EXTRACTION
    specs = ctx.get("field_specs", {})
    wrong = [f for f in fields if getattr(specs.get(f), "scope", None) != Scope.ITEM]
    if wrong:
        raise ValueError(
            f"`{phase.label}` has INPUT (it enriches existing ITEMs) but its FIELDS include "
            f"{', '.join(wrong)}, which are not ITEM fields. An enrichment phase writes only ITEM "
            "fields; a phase that also fills SOURCE fields cannot declare INPUT."
        )
    return ENRICHMENT


def restrict_to_phase(ctx: dict, phase: PhaseNode) -> dict:
    """Contexto de geração só com os campos da fase, e a validação parcial até ela.

    O prompt, o esquema e o montador leem `ctx` pelos campos declarados; restritos aos
    da fase, produzem só eles. A validação (`until_phase`) deixa os REQUIRED das fases
    seguintes pendentes em vez de erro.
    """
    names = set(phase.fields("FIELDS"))
    restricted = dict(ctx)
    restricted["source_fields"] = {n: s for n, s in ctx.get("source_fields", {}).items() if n in names}
    restricted["item_fields"] = {n: s for n, s in ctx.get("item_fields", {}).items() if n in names}
    restricted["ontology_fields"] = {}
    restricted["has_ontology_scope"] = False
    restricted["required_item"] = [n for n in ctx.get("required_item", []) if n in names]
    restricted["required_source"] = [n for n in ctx.get("required_source", []) if n in names]
    for key in ("bundle_pairs", "required_bundles", "optional_bundles"):
        restricted[key] = [b for b in ctx.get(key, []) if all(f in names for f in b)]
    chain = next(
        (n for n, s in restricted["item_fields"].items() if getattr(getattr(s, "type", None), "name", "") == "CHAIN"),
        None,
    )
    restricted["has_chain_field"] = chain is not None
    restricted["chain_field_name"] = chain
    if chain is None:
        restricted["chain_relations"] = {}
    restricted["until_phase"] = phase.name
    return restricted


# ---------------------------------------------------------------------------
# Inventário dos ITEMs
# ---------------------------------------------------------------------------


@dataclass
class ItemRef:
    """Um bloco ITEM de um arquivo `.syn`, com o que a fase precisa saber dele."""

    key: str  # rótulo do arquivo no projeto
    path: Path
    bibref: str
    start: int  # índice da linha `ITEM @...`
    end: int  # índice da linha `END ITEM`
    lines: List[str]
    fingerprint: Optional[str]
    present: Dict[str, bool] = field(default_factory=dict)  # campo da fase -> tem valor?

    @property
    def line(self) -> int:
        return self.start + 1


def fingerprint(values: List[str]) -> Optional[str]:
    """Impressão digital da evidência do ITEM, ou None se ele não cita nada."""
    parts = [normalize_for_match(v) for v in values if v and v.strip()]
    if not parts:
        return None
    return hashlib.sha256("\x1f".join(parts).encode("utf-8")).hexdigest()[:16]


def _split(text: str) -> List[str]:
    return text.splitlines(keepends=True)


def inventory(files: Dict[str, Tuple[Path, str]], ctx: dict, phase_fields: List[str]) -> List[ItemRef]:
    """Os ITEMs dos arquivos, na ordem de arquivo e de linha.

    `files`: rótulo -> (caminho, texto). Os campos de citação vêm do TIPO no template.
    """
    quote_fields = quotation_fields(ctx)
    refs: List[ItemRef] = []
    for key, (path, text) in files.items():
        lines = _split(text)
        i = 0
        while i < len(lines):
            m = _ITEM_START.match(lines[i].rstrip("\r\n"))
            if not m:
                i += 1
                continue
            start, j = i, i + 1
            while j < len(lines) and not _ITEM_END.match(lines[j].rstrip("\r\n")):
                j += 1
            body = lines[start + 1:j]
            quoted: List[str] = []
            for name in quote_fields:
                quoted.extend(_field_values(body, name))
            refs.append(ItemRef(
                key=key, path=path, bibref=m.group(1), start=start, end=min(j, len(lines) - 1),
                lines=lines[start:j + 1], fingerprint=fingerprint(quoted),
                present={f: bool(_field_values(body, f)) for f in phase_fields},
            ))
            i = j + 1
    return refs


def source_block(files: Dict[str, Tuple[Path, str]], bibref: str) -> str:
    """O bloco SOURCE do bibref, como está escrito, ou "" se não houver."""
    for _key, (_path, text) in files.items():
        lines = _split(text)
        i = 0
        while i < len(lines):
            m = _SOURCE_START.match(lines[i].rstrip("\r\n"))
            if m and m.group(1) == bibref:
                j = i + 1
                while j < len(lines) and not _SOURCE_END.match(lines[j].rstrip("\r\n")):
                    j += 1
                return "".join(lines[i:j + 1]).strip()
            i += 1
    return ""


@dataclass
class Unit:
    ref: ItemRef
    missing: List[str]
    inputs: Dict[str, List[str]]


@dataclass
class Refusal:
    ref: ItemRef
    reason: str


def pending(fields: List[str], required: List[str], present: Dict[str, bool]) -> bool:
    """O ITEM ainda tem o que esta fase produz?

    Falta algum campo OBRIGATÓRIO da fase; se a fase não tem obrigatório, faltam TODOS
    os campos. Um campo opcional que o modelo deixou em branco não faz o ITEM voltar a
    ser candidato: senão a fase nunca chegaria a "nada a fazer".
    """
    needed = [f for f in fields if f in required]
    if needed:
        return any(not present.get(f) for f in needed)
    return all(not present.get(f) for f in fields)


def select_units(
    refs: List[ItemRef], phase: PhaseNode, *, required: Optional[List[str]] = None,
    overwrite: bool = False,
) -> Tuple[List[Unit], List[Refusal]]:
    """Quais ITEMs a fase processa e quais recusa, com o motivo.

    Candidato: ITEM em que a fase ainda tem o que produzir (`pending`); com `overwrite`,
    todos. Recusado: sem citação, com impressão repetida, ou sem um campo de INPUT.
    O modelo é consultado por todos os campos vazios da fase, obrigatórios ou não.
    """
    fields = phase.fields("FIELDS")
    inputs = phase.fields("INPUT")
    required = required or []
    seen: Dict[Tuple[str, Optional[str]], List[ItemRef]] = {}
    for ref in refs:
        seen.setdefault((ref.bibref, ref.fingerprint), []).append(ref)

    units: List[Unit] = []
    refused: List[Refusal] = []
    for ref in refs:
        missing = [f for f in fields if not ref.present.get(f)]
        if not overwrite and not pending(fields, required, ref.present):
            continue
        if ref.fingerprint is None:
            refused.append(Refusal(ref, "it quotes nothing (no QUOTATION value), so it cannot be located"))
            continue
        twins = seen[(ref.bibref, ref.fingerprint)]
        if len(twins) > 1:
            where = ", ".join(f"{t.path.name}:{t.line}" for t in twins)
            refused.append(Refusal(ref, f"its quotation matches more than one ITEM ({where}); not guessing"))
            continue
        values: Dict[str, List[str]] = {}
        for name in inputs:
            values[name] = _field_values(ref.lines[1:-1], name)
        absent = [n for n, v in values.items() if not v]
        if absent:
            refused.append(Refusal(ref, f"it has no value for INPUT field(s): {', '.join(absent)}"))
            continue
        units.append(Unit(ref, fields if overwrite else missing, values))
    return units, refused


# ---------------------------------------------------------------------------
# Prompt e mesclagem
# ---------------------------------------------------------------------------


# Regra genérica (não cita nenhum campo do template) para quem a fase tem campo opcional.
OPTIONAL_RULE = (
    "OPTIONAL fields: answer null UNLESS the ITEM text itself explicitly states what that field's "
    "definition asks for. Do not restate the ITEM, or the content of another field, as a value."
)


def optional_fields(restricted: dict) -> List[str]:
    """Campos da fase que o template declara OPCIONAIS (os do contexto restrito fora de REQUIRED)."""
    required = set(restricted.get("required_item", [])) | set(restricted.get("required_source", []))
    return [n for n in restricted.get("item_fields", {}) if n not in required]


def build_messages(unit: Unit, source: str, phase: PhaseNode, restricted: dict) -> List[dict]:
    """Prompt determinístico de um ITEM: os INPUT e o contexto da fonte, nada além."""
    from synesis_coder.prompt_builder import _build_values_system_prompt

    system = _build_values_system_prompt(restricted, scope="item")
    parts = [
        f"Enrich ONE existing ITEM of @{unit.ref.bibref} (phase `{phase.name}`).",
        "Produce values ONLY for the fields in the response schema. The ITEM below is already "
        "coded and read-only: use it as the evidence, do not repeat or alter it.",
    ]
    if source:
        parts += ["", "SOURCE (context):", source]
    parts += ["", "ITEM (read-only):"]
    for name, values in unit.inputs.items():
        for value in values:
            parts.append(f"  {name}: {value}")
    if optional_fields(restricted):
        parts += ["", OPTIONAL_RULE]
    parts += ["", 'Return {"items": [ ... ]} with exactly one object.']
    return [
        {"role": "system", "content": system, "cache": True},
        {"role": "user", "content": "\n".join(parts), "cache": False},
    ]


FieldChunk = Tuple[str, List[str]]


def _field_spans(lines: List[str]) -> List[Tuple[str, int, int]]:
    """Toda ocorrência de campo no corpo, em ordem: (nome, primeira linha, depois da última).

    Uma lista, não um dicionário: um campo pode aparecer mais de uma vez (BUNDLE) e cada
    ocorrência conta. O reconhecimento é o de `item_structure`, o mesmo da ancoragem.
    """
    return [(o.name, o.start, o.end) for o in item_structure.field_occurrences(lines)]


def generated_fields(assembled: str) -> List[FieldChunk]:
    """Toda ocorrência de campo do primeiro ITEM montado pelo `assemble_items`, em ordem."""
    lines = _split(assembled)
    start = next((i for i, ln in enumerate(lines) if _ITEM_START.match(ln.rstrip("\r\n"))), None)
    if start is None:
        return []
    end = next((i for i in range(start + 1, len(lines)) if _ITEM_END.match(lines[i].rstrip("\r\n"))), len(lines))
    body = lines[start + 1:end]
    return [(name, body[a:b]) for name, a, b in _field_spans(body)]


def merge_fields(
    ref: ItemRef, new_fields: "List[FieldChunk] | Dict[str, List[str]]", *, replace: bool = False,
    clear: Sequence[str] = (),
) -> List[str]:
    """As linhas do ITEM com os campos novos, sem tocar em mais nada.

    Os campos novos entram antes de `END ITEM`, na ordem dada (as ocorrências repetidas
    de um BUNDLE ficam juntas e em ordem), com a indentação e a quebra de linha do próprio
    ITEM. Um campo que já tem valor não é tocado, salvo com `replace`, que troca TODAS as
    ocorrências dele. Uma ocorrência escrita e vazia (`nome:` sem valor) é substituída.

    `clear` (só com `replace`): campos cujo valor anterior deve SAIR porque a resposta do modelo
    foi `null` para eles. Sem isso, `--overwrite` trocava a categoria e deixava a justificativa
    da categoria antiga (revisão de 2026-12-16, R6).
    """
    chunks = list(new_fields.items()) if isinstance(new_fields, dict) else list(new_fields)
    names = list(dict.fromkeys(name for name, _ in chunks))
    lines = list(ref.lines)
    newline = "\r\n" if any(ln.endswith("\r\n") for ln in lines) else "\n"
    body = lines[1:-1]
    width = item_structure.field_indent(body)
    indent = " " * (width if width is not None else 4)
    if width is not None and body:
        first = next((ln for ln in body if ln.strip() and not ln.strip().startswith("#")), "")
        indent = first[: len(first) - len(first.lstrip())]

    def fitted(chunk: List[str]) -> List[str]:
        chunk_width = item_structure.field_indent(chunk)
        out = []
        for c in chunk:
            text = c.rstrip("\r\n")
            if chunk_width is not None and len(text) - len(text.lstrip()) >= chunk_width:
                text = indent + text[chunk_width:]
            out.append(text + newline)
        return out

    skip = set() if replace else {n for n in names if _field_values(body, n)}  # já preenchido
    drop = set(names) - skip
    if replace:
        drop |= set(clear)
    remove = [(a, b) for name, a, b in _field_spans(body) if name in drop]
    for a, b in sorted(remove, reverse=True):  # de baixo para cima
        del body[a:b]
    added = [line for name, chunk in chunks if name not in skip for line in fitted(chunk)]
    if body and not body[-1].endswith(("\n", "\r\n")):
        body[-1] += newline
    return [lines[0], *body, *added, lines[-1]]


# ---------------------------------------------------------------------------
# Execução
# ---------------------------------------------------------------------------


@dataclass
class EnrichmentResult:
    phase: str
    candidates: int = 0
    filled: int = 0
    refused: List[Refusal] = field(default_factory=list)
    rejected: List[Tuple[ItemRef, str]] = field(default_factory=list)
    written: List[Path] = field(default_factory=list)
    # arquivo que mudou durante a execução -> onde ficou a proposta (nada foi gravado nele)
    conflicts: List[Tuple[Path, Optional[Path]]] = field(default_factory=list)
    calls: int = 0  # chamadas ao modelo nesta execução
    resumed: int = 0  # propostas reaproveitadas do manifesto, sem chamar o modelo
    skipped: int = 0  # rejeitadas antes com a mesma entrada, não repetidas
    stale: int = 0  # propostas guardadas que deixaram de valer (outra configuração)
    interrupted_before: bool = False  # a execução anterior não terminou
    diff: str = ""

    def report(self) -> str:
        lines = [f"PHASE ANNOTATIONS {self.phase} (enrichment)"]
        if not self.candidates and not self.refused:
            lines.append("  nothing to do: every ITEM already has the fields of this phase.")
            return "\n".join(lines) + "\n"
        if self.interrupted_before:
            lines.append("  resuming a run that did not finish.")
        if self.stale:
            lines.append(f"  {self.stale} stored proposal(s) dropped: the configuration changed.")
        lines.append(f"  candidates {self.candidates} | model calls {self.calls} | resumed {self.resumed} | "
                     f"filled {self.filled} | rejected {len(self.rejected)} | refused {len(self.refused)}"
                     + (f" | skipped {self.skipped}" if self.skipped else ""))
        for ref, why in self.rejected:
            lines.append(f"  rejected {ref.path.name}:{ref.line} @{ref.bibref}: {why}")
        for refusal in self.refused:
            lines.append(f"  refused  {refusal.ref.path.name}:{refusal.ref.line} @{refusal.ref.bibref}: {refusal.reason}")
        for path, proposal in self.conflicts:
            where = f"; the proposal is in {proposal.name}" if proposal else ""
            lines.append(f"  conflict {path.name} changed during the run: nothing was written to it{where}. "
                         "Run the phase again on the current file.")
        for path in self.written:
            lines.append(f"  wrote {path}")
        out = "\n".join(lines) + "\n"
        return out + ("\n" + self.diff if self.diff else "")


async def run_enrichment(
    ctx: dict,
    phase: PhaseNode,
    files: Dict[str, Tuple[Path, str]],
    generate: Generate,
    *,
    overwrite: bool = False,
    dry_run: bool = False,
    backup: bool = False,
    concurrent: int = 5,
    manifest: Optional[AnnotationManifest] = None,
    config: Optional[Dict[str, Any]] = None,
    retry_rejected: bool = False,
) -> EnrichmentResult:
    """Executa uma fase de enriquecimento sobre os arquivos `.syn` do projeto.

    `generate(messages, schema)` devolve o JSON da resposta (ou None se o modelo falhou).
    Cada ITEM é uma unidade: a que falha na barreira é rejeitada sozinha e as outras
    seguem. O arquivo só é regravado se tem ao menos uma unidade aceita.

    Com `manifest`, a execução é retomável: cada proposta validada é registrada à medida
    que chega, e a seguinte reaproveita, sem chamar o modelo, a que tem a mesma entrada e a
    mesma `config` (ver `annotation_manifest`). Sem ele, nada é guardado.
    """

    restricted = restrict_to_phase(ctx, phase)
    fields = phase.fields("FIELDS")
    refs = inventory(files, ctx, fields)
    units, refused = select_units(refs, phase, required=ctx.get("required_item", []), overwrite=overwrite)
    result = EnrichmentResult(phase=phase.name, candidates=len(units), refused=refused)
    if manifest is not None:
        result.interrupted_before = manifest.was_interrupted
    if not units:
        if manifest is not None and manifest.path is not None and manifest.status in (RUNNING, INTERRUPTED):
            manifest.finish(COMPLETED)  # nada a fazer: a execução anterior, afinal, já tinha terminado
        return result

    if manifest is not None:
        manifest.begin(config or {})
        result.stale = manifest.stale
    try:
        await _enrich(result, units, ctx, restricted, phase, files, generate, overwrite=overwrite,
                      dry_run=dry_run, backup=backup, concurrent=concurrent, manifest=manifest,
                      retry_rejected=retry_rejected)
    except BaseException:
        # Caiu ou foi interrompida: o que já chegou fica registrado para a próxima execução.
        if manifest is not None:
            manifest.finish(INTERRUPTED)
        raise
    if manifest is not None:
        manifest.finish(COMPLETED)
    return result


async def _enrich(
    result: EnrichmentResult, units: List[Unit], ctx: dict, restricted: dict, phase: PhaseNode,
    files: Dict[str, Tuple[Path, str]], generate: Generate, *, overwrite: bool, dry_run: bool,
    backup: bool, concurrent: int, manifest: Optional[AnnotationManifest], retry_rejected: bool,
) -> None:
    from synesis_coder.block_assembler import assemble_items
    from synesis_coder.schema_builder import build_item_schema
    from synesis_coder.validator import split_valid_items

    schema = build_item_schema(restricted)
    semaphore = asyncio.Semaphore(max(1, concurrent))
    new_blocks: Dict[int, Tuple[Unit, List[str]]] = {}
    keys: Dict[int, str] = {}

    async def one(index: int, unit: Unit) -> None:
        async with semaphore:
            source = source_block(files, unit.ref.bibref)
            key = unit_key(unit.ref.bibref, unit.ref.fingerprint or "")
            keys[index] = key
            digest = unit_hash(unit.inputs, unit.missing, source)
            stored = manifest.reusable(key, digest) if manifest is not None else None

            if stored is not None and stored["state"] == REJECTED and not retry_rejected:
                # Mesma entrada, mesma configuração: o resultado seria o mesmo.
                result.skipped += 1
                result.rejected.append((unit.ref, f"{stored.get('reason', 'rejected')} "
                                                  "(same input as the previous run; --retry-rejected to try again)"))
                return

            if stored is not None and stored["state"] == PROPOSED:
                wanted = fields_of(stored)
                clear = list(stored.get("clear", []))
                result.resumed += 1
            else:
                messages = build_messages(unit, source, phase, restricted)
                result.calls += 1
                try:
                    data = await generate(messages, schema)
                except Exception as exc:  # noqa: BLE001 — a falha de uma unidade não derruba a fase
                    result.rejected.append((unit.ref, f"model call failed: {exc}"))
                    return  # falha de infraestrutura: não é lembrada, a próxima execução tenta
                if data is None:
                    result.rejected.append((unit.ref, "the model returned no valid JSON"))
                    return
                made = generated_fields(assemble_items(restricted, unit.ref.bibref, data))
                wanted = [(n, v) for n, v in made if n in unit.missing]
                if not wanted:
                    _reject(result, manifest, unit, key, digest, "the model produced none of the phase's fields")
                    return
                # Com --overwrite, um campo do ITEM que a resposta devolveu como `null` perde o valor
                # antigo: o montador descarta o `null`, e sem isto a categoria nova ficaria com a
                # justificativa da categoria anterior (R6). Sem --overwrite nada é removido.
                answered = {n for n, _ in wanted}
                clear = [f for f in unit.missing if f not in answered] if overwrite else []
            merged = merge_fields(unit.ref, wanted, replace=overwrite, clear=clear)
            # barreira: o ITEM resultante, sozinho, com a validação parcial até esta fase. Roda
            # também sobre uma proposta reaproveitada: o reuso nunca contorna a validação.
            kept, _dropped = split_valid_items(
                ["".join(merged).rstrip("\r\n")], restricted, f"{unit.ref.key}_unit{index}.syn")
            if not kept:
                _reject(result, manifest, unit, key, digest, "the enriched ITEM does not validate")
                return
            if manifest is not None and not dry_run:
                manifest.record(key, PROPOSED, digest, fields=wanted, clear=clear)
            new_blocks[index] = (unit, merged)

    try:
        await asyncio.gather(*(one(i, u) for i, u in enumerate(units)))
    finally:
        if manifest is not None and not dry_run:
            manifest.save()  # o que chegou até aqui, mesmo que a execução esteja caindo
    if not new_blocks:
        return

    # regrava cada arquivo trocando só as linhas dos ITEMs aceitos (de baixo para cima)
    by_file: Dict[str, List[Tuple[int, Unit, List[str]]]] = {}
    for index, (unit, merged) in new_blocks.items():
        by_file.setdefault(unit.ref.key, []).append((index, unit, merged))
    diffs: List[str] = []
    for key, changes in by_file.items():
        path, original = files[key]
        lines = _split(original)
        for _index, unit, merged in sorted(changes, key=lambda c: -c[1].ref.start):
            lines[unit.ref.start:unit.ref.end + 1] = merged
        text = "".join(lines)
        units_here = [unit for _index, unit, _merged in changes]
        keys_here = [keys[index] for index, _unit, _merged in changes]

        # Barreira do arquivo inteiro: o texto reconstruído não pode trazer erro novo.
        introduced = _introduced_errors(original, text, key, restricted)
        if introduced:
            for unit, unit_k in zip(units_here, keys_here):
                result.rejected.append((unit.ref, f"the rebuilt file does not validate: {introduced[0]}"))
            continue

        diffs.append("".join(difflib.unified_diff(
            original.splitlines(keepends=True), text.splitlines(keepends=True),
            fromfile=path.name, tofile=f"{path.name} (proposed)",
        )))
        if dry_run:
            result.filled += len(units_here)
            continue
        # O arquivo pode ter sido editado durante as chamadas ao modelo (minutos ou horas com
        # um modelo local). Gravar sobre ele apagaria a edição: confere antes. As propostas
        # ficam no manifesto como `proposed`: a nova execução as reaproveita sobre o arquivo atual.
        if _read_exact(path) != original:
            proposal = path.with_name(f"{path.name}.{phase.name}.proposed")
            safe_write_output(proposal, text, overwrite=True, backup=False, newline="")
            result.conflicts.append((path, proposal))
            continue
        safe_write_output(path, text, overwrite=True, backup=backup, newline="")
        result.written.append(path)
        result.filled += len(units_here)
        if manifest is not None:
            manifest.mark(keys_here, APPLIED)
            manifest.save()
    result.diff = "".join(diffs)


def _reject(result: EnrichmentResult, manifest: Optional[AnnotationManifest], unit: Unit,
            key: str, digest: str, reason: str) -> None:
    result.rejected.append((unit.ref, reason))
    if manifest is not None:
        manifest.record(key, REJECTED, digest, reason=reason)


def _read_exact(path: Path) -> Optional[str]:
    """O texto do arquivo exatamente como está no disco, ou None se não existe mais."""
    try:
        with open(path, encoding="utf-8", newline="") as handle:
            return handle.read()
    except OSError:
        return None


def _structural_signatures(text: str, key: str, ctx: dict) -> List[str]:
    """Erros estruturais do arquivo, sem a posição (o texto reconstruído desloca linhas)."""
    import synesis

    from synesis_coder.project_loader import bibliography_kwargs
    from synesis_coder.validator import until_kwargs

    try:
        loaded = synesis.load(
            project_content=ctx["project_content"], template_content=ctx["template_content"],
            annotation_contents={key: text}, **bibliography_kwargs(ctx),
            dataset_index=ctx.get("dataset_index"), **until_kwargs(ctx),
        )
    except Exception as exc:  # noqa: BLE001 — erro de leitura é erro do arquivo
        return [f"parse error: {exc}"]
    try:
        from synesis.ast.results import OrphanItem
    except ImportError:  # pragma: no cover
        OrphanItem = ()  # type: ignore[assignment]
    return sorted(
        f"{getattr(e, 'CODE', '')}: {e.to_cli_line()}"
        for e in loaded.validation_result.errors
        if not isinstance(e, OrphanItem) and getattr(e, "CODE", "") != "SYNESIS_E101"
    )


def _introduced_errors(original: str, text: str, key: str, ctx: dict) -> List[str]:
    """Erros que o texto novo tem e o original não tinha (os já existentes não contam)."""
    from collections import Counter

    before = Counter(_structural_signatures(original, key, ctx))
    after = Counter(_structural_signatures(text, key, ctx))
    return sorted((after - before).elements())


def phase_client_kwargs(project_path: Path, phase_name: Optional[str], model: Optional[str]) -> Dict[str, Any]:
    """Argumentos do `LLMClient` para um modo com `--phase`: o modelo e a conexão DA FASE.

    `--model` > `SYNESIS_CODER_PHASE_<NOME>_*` > configuração global, como no comando
    `phase`. Sem fase, só o `--model` (o comportamento de sempre).
    """
    if not phase_name:
        return {"model": model}
    from synesis_coder.phases import load_phase_plan, phase_connection, validate_connection

    phase = load_phase_plan(Path(project_path)).find(phase_name)
    conn = phase_connection(phase, model)
    validate_connection(phase, conn)
    return {"model": conn["model"], "backend": conn["backend"],
            "api_url": conn["api_url"], "api_key": conn["api_key"]}


def extraction_context(project_path: Path, phase_name: str, ctx: dict) -> dict:
    """Contexto de um modo de extração (`document`/`abstract`) restrito a uma fase.

    Gera só os campos da fase e valida até ela: os REQUIRED das fases seguintes ficam
    pendentes. Uma fase com INPUT enriquece ITEMs e não roda por aqui.
    """
    from synesis_coder.phases import load_phase_plan

    plan = load_phase_plan(Path(project_path))
    phase = plan.find(phase_name)
    if plan.errors:
        detail = "\n".join(f"  {d.CODE}: {d.to_cli_line()}" for d in plan.errors)
        raise ValueError(f"The phase plan has errors; fix the .synp before running:\n{detail}")
    if classify_phase(phase, ctx) != EXTRACTION:
        raise ValueError(
            f"`{phase.label}` has INPUT: it enriches existing ITEMs and does not extract from "
            f"sources. Run it with `synesis-coder phase <project> {phase.name}`."
        )
    return restrict_to_phase(ctx, phase)


# ---------------------------------------------------------------------------
# Ponto de entrada do comando `synesis-coder phase`
# ---------------------------------------------------------------------------


def _annotation_files(project_path: Path) -> Dict[str, Tuple[Path, str]]:
    """Os `.syn` do projeto: rótulo -> (caminho, texto exatamente como está no disco)."""
    import synesis

    files = synesis.read_project(project_path)
    found: Dict[str, Tuple[Path, str]] = {}
    for included in files.includes:
        if included.include_type != "ANNOTATIONS":
            continue
        with open(included.path, encoding="utf-8", newline="") as handle:
            found[included.key] = (included.path, handle.read())
    return found


async def run_annotation_phase(
    project_path: Path,
    phase_name: str,
    *,
    dry_run: bool = False,
    overwrite: bool = False,
    concurrent: int = 5,
    model: Optional[str] = None,
    backup: bool = False,
    retry_rejected: bool = False,
    generate: Optional[Generate] = None,
) -> str:
    """Executa uma `PHASE ANNOTATIONS` de enriquecimento e devolve o relatório.

    A fase de extração não passa por aqui: roda pelos modos `abstract`/`document` com
    `--phase`. `generate` só é passado nos testes; o padrão chama o modelo da fase.

    A execução é retomável: o manifesto `<projeto>.<fase>.manifest.json` fica ao lado do
    `.synp`. Uma execução interrompida, ou com um arquivo em conflito, reaproveita na
    seguinte as propostas já validadas, sem chamar o modelo. `--dry-run` lê o manifesto e
    não grava nada.
    """
    from synesis_coder.phases import load_phase_plan, phase_connection, validate_connection
    from synesis_coder.project_loader import load_project

    project_path = Path(project_path)
    plan = load_phase_plan(project_path)
    phase = plan.find(phase_name)
    if plan.errors:
        detail = "\n".join(f"  {d.CODE}: {d.to_cli_line()}" for d in plan.errors)
        raise ValueError(f"The phase plan has errors; fix the .synp before running:\n{detail}")
    position = plan.phases.index(phase)
    previous = plan.phases[position - 1].name if position else None

    # O projeto está entre fases: os campos desta (e das seguintes) ainda faltam.
    ctx = load_project(project_path, load_annotations=True, load_ontology=False,
                       tolerate_annotation_errors=True, until_phase=previous)
    kind = classify_phase(phase, ctx)
    if kind == EXTRACTION:
        raise ValueError(
            f"`{phase.label}` extracts from sources (it has no INPUT): run it with "
            f"`synesis-coder document|abstract ... --phase {phase.name}`."
        )

    client = None
    if generate is None:
        conn = phase_connection(phase, model)
        validate_connection(phase, conn)
        from synesis_coder.llm_client import LLMClient

        client = LLMClient(model=conn["model"], backend=conn["backend"],
                           api_url=conn["api_url"], api_key=conn["api_key"])
        if not client.supports_json_schema():
            raise ValueError(
                f"`{phase.label}`: the model of this phase does not support JSON Schema output, "
                "which the enrichment phase needs. Choose another model for it."
            )

        async def generate(messages: List[dict], schema: dict) -> Optional[dict]:  # noqa: F811
            return await client.call_json_async(  # type: ignore[union-attr]
                messages, schema, temperature=0.0, context=("phase", phase.name))

    from synesis_coder import manifest as mf
    from synesis_coder.phases import effective_connection

    config = {
        "phase": phase.label,
        "fields": phase.fields("FIELDS"),
        "input": phase.fields("INPUT"),
        "overwrite": overwrite,
        "algorithm": ALGORITHM,
        "template": mf.sha_text(ctx.get("template_content", ""))[:16],
        **effective_connection(phase, phase_connection(phase, model)),
    }
    manifest = AnnotationManifest.load(None if dry_run else mf.manifest_path(project_path, phase.name), phase.name)
    if dry_run:  # lê o que houver, sem gravar nada
        stored = AnnotationManifest.load(mf.manifest_path(project_path, phase.name), phase.name)
        manifest.units, manifest.config, manifest.status = stored.units, stored.config, stored.status
    result = await run_enrichment(
        ctx, phase, _annotation_files(project_path), generate,
        overwrite=overwrite, dry_run=dry_run, backup=backup, concurrent=concurrent,
        manifest=manifest, config=config, retry_rejected=retry_rejected,
    )
    return result.report()
