"""Sinônimos no reuso de conceitos (K6, Estudo_Pacote §3).

A lista "EXISTING PROJECT CONCEPTS" levava só os nomes dos conceitos já usados. Um
vocabulário com sinônimos (`ROLE LABEL ALTERNATIVE` no template) não ajudava o reuso:
o modelo não via os sinônimos e criava, por exemplo, `accessibility` ao lado de
`acessibilidade` já declarado como sinônimo.

Aqui:

- os rótulos alternativos aparecem na lista, ao lado do conceito preferido;
- um conceito NOVO cujo nome normalizado coincide com um sinônimo é trocado pelo
  preferido, se a correspondência for inequívoca; cada troca é registrada;
- um sinônimo que dois conceitos reivindicam NÃO é trocado: vira aviso.

"Novo" é um nome que não tem bloco no `.syno` nem já aparece na lista de conceitos do
projeto. Um nome que já existe nunca é trocado, mesmo que seja também sinônimo de outro.

Os sinônimos são lidos do TEXTO dos `.syno`, como as fases de vocabulário os leem
(`vocabulary.build_table`); a ontologia não é compilada de novo. A troca só atua em
valor de uma linha (CODE, ou CHAIN); um valor em linhas de continuação fica como está.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Dict, FrozenSet, List, Optional, Tuple

from synesis_coder import item_structure
from synesis_coder.identity import concept_key

_log = logging.getLogger(__name__)

_ITEM_START = re.compile(r"^\s*ITEM\s+@")
_ITEM_END = re.compile(r"^\s*END\s+ITEM\b")

DISPLAY_ROLE = "LABEL ALTERNATIVE"
MATCH_ROLES = ("LABEL ALTERNATIVE", "LABEL HIDDEN")


@dataclass(frozen=True)
class SynonymMap:
    """Sinônimos do vocabulário do projeto.

    alternatives: identidade do conceito -> rótulos alternativos (o que o prompt mostra);
    resolve: identidade do rótulo -> conceito preferido (só inequívocos);
    ambiguous: identidade do rótulo -> conceitos que o reivindicam;
    known: identidade de todo conceito com bloco no vocabulário.
    """

    alternatives: Dict[str, List[str]]
    resolve: Dict[str, str]
    ambiguous: Dict[str, List[str]]
    known: FrozenSet[str]


@dataclass(frozen=True)
class Swap:
    """Uma troca feita: `written` virou `preferred` no campo `field`."""

    field: str
    written: str
    preferred: str


def build_synonym_map(ctx: dict) -> Optional[SynonymMap]:
    """Mapa de sinônimos do projeto, ou None se não há `.syno` ou campo LABEL declarado."""
    from synesis_coder.vocabulary import build_table, roles_by_field

    texts = ctx.get("ontology_texts") or {}
    if not texts:
        return None
    roles = roles_by_field(ctx)
    label_fields = {name: role for name, role in roles.items() if role in MATCH_ROLES}
    if not label_fields:
        return None

    table = build_table(ctx, texts)
    alternatives: Dict[str, List[str]] = {}
    claims: Dict[str, List[str]] = {}
    for concept in table.values():
        shown: List[str] = []
        for field_name, values in concept.labels.items():
            role = label_fields.get(field_name)
            if role is None:
                continue
            for value in values:
                key = concept_key(value)
                if key == concept.key:
                    continue  # o próprio nome não é sinônimo de si
                if concept.name not in claims.setdefault(key, []):
                    claims[key].append(concept.name)
                if role == DISPLAY_ROLE and value not in shown:
                    shown.append(value)
        if shown:
            alternatives[concept.key] = shown

    known = frozenset(table)
    resolve = {
        key: names[0] for key, names in claims.items()
        if len(names) == 1 and key not in known
    }
    ambiguous = {key: names for key, names in claims.items() if len(names) > 1 and key not in known}
    if not alternatives and not resolve and not ambiguous:
        return None
    return SynonymMap(alternatives, resolve, ambiguous, known)


def _used_keys(ctx: dict) -> FrozenSet[str]:
    codes = (ctx.get("code_index") or {}).get("codes") or []
    return frozenset(concept_key(c) for c in codes)


def _is_new(key: str, smap: SynonymMap, used: FrozenSet[str]) -> bool:
    return key not in smap.known and key not in used


def _swap_concept(
    written: str, smap: SynonymMap, used: FrozenSet[str], field_name: str, swaps: List[Swap]
) -> str:
    key = concept_key(written)
    if not _is_new(key, smap, used):
        return written
    preferred = smap.resolve.get(key)
    if preferred is not None:
        swaps.append(Swap(field_name, written, preferred))
        return preferred
    if key in smap.ambiguous:
        _log.warning(
            "Concept `%s` is a synonym of more than one concept (%s): kept as written.",
            written, ", ".join(smap.ambiguous[key]),
        )
    return written


def _dedupe(values: List[str]) -> List[str]:
    seen: set = set()
    out: List[str] = []
    for value in values:
        key = concept_key(value)
        if key not in seen:
            seen.add(key)
            out.append(value)
    return out


def _protected_values(block: List[str], untouchable: set) -> List[Tuple[str, str]]:
    """(nome, valor) de toda ocorrência de campo que a troca NUNCA pode alterar: tudo o que não é
    CODE nem CHAIN (QUOTATION, TEXT, MEMO, enumerados...)."""
    body = block[1:-1]
    return [
        (o.name, item_structure.value_of(body, o))
        for o in item_structure.field_occurrences(body)
        if o.name not in untouchable
    ]


def _swap_block(
    block: List[str], ctx: dict, smap: SynonymMap, used: FrozenSet[str], swaps: List[Swap]
) -> List[str]:
    """As linhas de UM ITEM, com as trocas feitas só em valores de CODE e CHAIN.

    Os campos são reconhecidos por `item_structure`, a rotina única do coder: uma linha mais
    recuada é continuação do valor anterior, mesmo que pareça `conceitos: x` (texto de uma
    citação ou de uma nota), e um campo cujo valor começa na linha seguinte (`nota:` sozinho) é
    um campo. Só se troca um valor de CODE ou CHAIN que cabe numa linha.
    """
    specs = ctx.get("item_fields") or {}
    code_fields = {n for n, s in specs.items() if getattr(getattr(s, "type", None), "name", "") == "CODE"}
    chain_fields = {
        n: bool(getattr(s, "relations", None)) for n, s in specs.items()
        if getattr(getattr(s, "type", None), "name", "") == "CHAIN"
    }
    swappable = code_fields | set(chain_fields)
    body = block[1:-1]
    out = list(block)
    before = len(swaps)
    for occurrence in item_structure.field_occurrences(body):
        name = occurrence.name
        # só valor de uma linha: com continuação, o valor fica como está
        if name not in swappable or not occurrence.first_value or occurrence.end != occurrence.start + 1:
            continue
        index = 1 + occurrence.start
        raw = block[index]
        bare = raw.rstrip("\r\n")
        eol = raw[len(bare):]
        lead = bare[: len(bare) - len(bare.lstrip())]
        value = occurrence.first_value
        mark = len(swaps)
        if name in code_fields:
            parts = [_swap_concept(p.strip(), smap, used, name, swaps)
                     for p in value.split(",") if p.strip()]
            new_value = ", ".join(_dedupe(parts))
        else:
            qualified = chain_fields[name]
            parts = [p.strip() for p in value.split("->")]
            parts = [
                _swap_concept(p, smap, used, name, swaps)
                if (not qualified or i % 2 == 0) and p else p
                for i, p in enumerate(parts)
            ]
            new_value = " -> ".join(parts)
        if len(swaps) > mark:
            out[index] = f"{lead}{name}: {new_value}{eol}"

    # Trava: nenhum valor de campo que não seja CODE/CHAIN pode mudar. Se mudou, a troca do ITEM
    # é desfeita (defesa em profundidade: com o reconhecimento correto isso não deveria ocorrer).
    if len(swaps) > before and _protected_values(out, swappable) != _protected_values(block, swappable):
        _log.warning("A concept replacement would change a field that is not CODE or CHAIN; "
                     "this ITEM was left as written.")
        del swaps[before:]
        return block
    return out


def swap_in_text(text: str, ctx: dict) -> Tuple[str, List[Swap]]:
    """Troca, nos ITEMs de `text`, o conceito novo que é sinônimo pelo preferido.

    Atua só nos valores dos campos CODE (lista por vírgula) e CHAIN (nós separados por
    `->`; numa cadeia qualificada, só os nós em posição de conceito). QUOTATION, TEXT e
    MEMO nunca são tocados. Devolve o texto e as trocas.
    """
    smap: Optional[SynonymMap] = ctx.get("synonym_map")
    if smap is None or not smap.resolve or not text:
        return text, []

    used = _used_keys(ctx)
    swaps: List[Swap] = []
    out: List[str] = []
    block: Optional[List[str]] = None
    for line in text.splitlines(keepends=True):
        bare = line.rstrip("\r\n")
        if block is None:
            if _ITEM_START.match(bare):
                block = [line]
            else:
                out.append(line)
            continue
        block.append(line)
        if _ITEM_END.match(bare):
            out.extend(_swap_block(block, ctx, smap, used, swaps))
            block = None
    if block is not None:
        out.extend(block)  # ITEM sem END ITEM: fica como está

    for swap in swaps:
        _log.info("Concept `%s` replaced by its preferred form `%s` (field %s).",
                  swap.written, swap.preferred, swap.field)
    return "".join(out), swaps


def alternatives_suffix(code_index: dict, concept: str) -> str:
    """` (also: a, b)` para o conceito, ou "" se não tem rótulos alternativos."""
    shown = (code_index.get("alternatives") or {}).get(concept_key(concept))
    return f" (also: {', '.join(shown)})" if shown else ""
