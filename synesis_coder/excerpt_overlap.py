"""Trechos sobrepostos na mesma fonte (K7, Estudo_Pacote §3).

A deduplicação do coder é exata: dois ITEMs só se fundem se o trecho é idêntico. O
mesmo passo do texto, extraído por dois pedaços que se sobrepõem (ou por dois ITEMs
do mesmo pedaço), costuma sair com pequenas diferenças e passa. Aqui esses casos são
DETECTADOS e avisados; nada é removido.

Sobrepor trechos pode ser legítimo na pesquisa qualitativa (a mesma passagem lida sob
duas dimensões, ou uma frase dentro de um argumento maior), e uma remoção por
proximidade já apagou dados no LSP. Remover é decisão do projeto, não do coder.

Três situações, em ordem de força:

- `exact`: o trecho é igual (comparado sem caixa e com espaços unificados);
- `contained`: um trecho está inteiro dentro do outro;
- `partial`: os dois dividem uma sequência de palavras, sem que um contenha o outro.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, List, Optional, Set, Tuple

from synesis_coder.anchor_check import _field_values, _iter_items

# Palavras seguidas em comum para dois trechos contarem como sobrepostos. Menos que
# isso é coincidência de frase feita; mais deixaria passar sobreposições curtas.
SHARED_WORDS = 8

_WORD = re.compile(r"\w+", re.UNICODE)


@dataclass(frozen=True)
class Overlap:
    """Dois trechos de ITEMs da mesma fonte que se sobrepõem."""

    bibref: str
    line_a: int
    line_b: int
    kind: str  # "exact" | "contained" | "partial"
    excerpt_a: str
    excerpt_b: str


def _normalize(text: str) -> str:
    return " ".join(text.split()).casefold()


def _shingles(words: List[str]) -> Set[Tuple[str, ...]]:
    if len(words) < SHARED_WORDS:
        return set()
    return {tuple(words[i:i + SHARED_WORDS]) for i in range(len(words) - SHARED_WORDS + 1)}


def _kind(a: str, b: str) -> str:
    if a == b:
        return "exact"
    if a in b or b in a:
        return "contained"
    return "partial"


def find_overlaps(content: str, fields: List[str]) -> List[Overlap]:
    """Trechos sobrepostos entre ITEMs da mesma fonte, nos campos de trecho dados.

    Um trecho curto demais para ter `SHARED_WORDS` palavras só entra como `exact` ou
    `contained` (comparação direta), nunca como `partial`.
    """
    by_source: Dict[str, List[Tuple[int, str, str]]] = defaultdict(list)
    for bibref, line_no, body in _iter_items(content or ""):
        for field in fields:
            for excerpt in _field_values(body, field):
                if excerpt.strip():
                    by_source[bibref].append((line_no, excerpt, _normalize(excerpt)))

    overlaps: List[Overlap] = []
    for bibref, entries in by_source.items():
        index: Dict[Tuple[str, ...], List[int]] = defaultdict(list)
        sets: List[Set[Tuple[str, ...]]] = []
        for position, (_line, _text, norm) in enumerate(entries):
            shingles = _shingles(_WORD.findall(norm))
            sets.append(shingles)
            for shingle in shingles:
                index[shingle].append(position)

        candidates: Set[Tuple[int, int]] = set()
        for positions in index.values():
            for i in range(len(positions)):
                for j in range(i + 1, len(positions)):
                    candidates.add((positions[i], positions[j]))
        # Trechos curtos (sem shingles) só se comparam por igualdade ou contenção.
        short = [p for p, s in enumerate(sets) if not s]
        for p in short:
            for q in range(len(entries)):
                if q != p:
                    candidates.add((min(p, q), max(p, q)))

        for i, j in sorted(candidates):
            (la, ta, na), (lb, tb, nb) = entries[i], entries[j]
            kind = _kind(na, nb)
            if kind == "partial" and (not sets[i] or not sets[j]):
                continue
            overlaps.append(Overlap(bibref, la, lb, kind, ta, tb))
    return overlaps


def summarize_overlaps(overlaps: List[Overlap]) -> Optional[str]:
    """Uma linha para o aviso, ou None se não há sobreposição."""
    if not overlaps:
        return None
    counts = {kind: sum(1 for o in overlaps if o.kind == kind) for kind in ("exact", "contained", "partial")}
    parts = [f"{n} {kind}" for kind, n in counts.items() if n]
    first = overlaps[0]
    shown = first.excerpt_a if len(first.excerpt_a) <= 60 else first.excerpt_a[:57] + "..."
    return (
        f"{len(overlaps)} pair(s) of overlapping excerpts in @{first.bibref} ({', '.join(parts)}); "
        f"none removed. First: lines {first.line_a} and {first.line_b}, {shown!r}"
    )
