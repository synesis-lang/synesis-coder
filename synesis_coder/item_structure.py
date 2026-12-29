"""item_structure.py - Reconhecimento único das ocorrências de campo de um ITEM.

Revisão externa de 2026-12-16 (R4, R5). A ancoragem, o inventário e o enriquecimento de fase e a
troca de sinônimos reconstruíam a estrutura do ITEM cada um com a sua expressão regular, e as
três erravam do mesmo modo: tomavam por campo uma linha de CONTINUAÇÃO de um valor.

- R4: `nota:` sozinho (o valor começa na linha seguinte) era ignorado; a linha de baixo, que
  parecia `conceitos: x`, definia a indentação dos campos, e a troca de sinônimos alterava o
  texto da nota.
- R5: `trecho:` seguido de `categoria: B` (texto da citação) fazia o executor achar que o campo
  `categoria` já estava preenchido, e a fase terminava com "nothing to do".

A regra, a mesma da gramática: **os campos de um ITEM têm todos a mesma indentação, a da primeira
linha do corpo; uma linha mais recuada continua o valor do campo anterior**, mesmo que pareça
`nome: valor`. O valor pode começar na linha seguinte.

Este módulo é a única implementação dela. Quem lê campos do ITEM usa `field_occurrences`,
`values` ou `field_indent`; ninguém mais decide por conta própria o que é um campo.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import List, Optional

# As linhas que abrem e fecham um ITEM: palavra-chave em qualquer caixa, com ou sem espaço antes do `@` ou
# depois de `END`, comentário no fim e o rótulo (`ITEM @ref AS rótulo`, SEP-0004). O compilador aceita essas
# grafias, e uma expressão mais estreita não avisa: o `anchor` pulava o ITEM e o `refine` apagava o seguinte.
# Só na coluna 0: recuada, a mesma linha é texto de um campo (menos na primeira linha do arquivo, onde o
# compilador a aceita e estas não a leem). O que vier depois do bibref não impede o reconhecimento: um
# rótulo malformado quem acusa é o compilador.
ITEM_START = re.compile(
    r"^(?i:ITEM)[^\S\n]*@(?P<bibref>[^\s#]+)"
    r"(?:[ \t]+(?i:AS)[ \t]+(?P<label>[A-Za-z0-9][A-Za-z0-9_-]*)(?=[\s#]|$))?",
    re.MULTILINE,
)
ITEM_END = re.compile(r"^(?i:END[^\S\n]*ITEM)[^\S\n]*(?:#.*)?$", re.MULTILINE)

# Todo `AS` escrito logo depois do bibref, cada um com a palavra que o segue, malformada ou não.
_WRITTEN_LABELS = re.compile(
    r"^(?P<opening>(?i:ITEM)[^\S\n]*@[^\s#]+)(?:[ \t]+(?i:AS)(?:[ \t]+[^\s#]+)?(?=[\s#]|$))+", re.MULTILINE)


def item_label(block: str) -> Optional[str]:
    """O rótulo do primeiro ITEM do texto, como escrito, ou None se ele não tem."""
    m = ITEM_START.search(block)
    return m.group("label") if m else None


def with_item_label(text: str, label: Optional[str]) -> str:
    """O texto que o modelo escreveu, com o rótulo do ITEM original (`label`) e nenhum outro.

    O rótulo é da pessoa: o modelo não cria um (`label=None` tira os que ele escreveu, mesmo mais de
    um na linha) nem apaga o que existe. Se o modelo devolveu mais de um ITEM no lugar de um, só o
    primeiro leva o rótulo, porque o mesmo rótulo em dois ITEMs da fonte é erro (E180).
    """
    text = _WRITTEN_LABELS.sub(r"\g<opening>", text)
    if label is None:
        return text
    return ITEM_START.sub(lambda m: f"{m.group(0)} AS {label}", text, count=1)


_ITEM_AFTER_END = re.compile(
    r"^((?i:END[^\S\n]*(?:ITEM|SOURCE|ONTOLOGY)))[^\S\n]*(?=(?i:ITEM)[^\S\n]*@)", re.MULTILINE)


def one_opening_per_line(text: str) -> str:
    """O mesmo texto, sem ITEM aberto na linha que fecha outro bloco (`END ITEM ITEM @ref`).

    O compilador aceita essa linha, mas `ITEM_START` não vê o ITEM que ela abre.
    """
    return _ITEM_AFTER_END.sub(r"\1\n\n", text)


# `nome:` com ou sem valor depois. O nome não começa por `#` (comentário) nem por `:`.
_FIELD = re.compile(r"^(?P<indent>[ \t]*)(?P<name>[^\s:#][^:]*?)[ \t]*:(?P<rest>.*)$")


@dataclass(frozen=True)
class FieldOccurrence:
    """Uma ocorrência de campo no corpo de um ITEM: `[start, end)` são índices de linha."""

    name: str
    start: int
    end: int
    indent: int
    first_value: str  # o que vem depois dos dois-pontos, na primeira linha (pode ser "")


def _width(indent: str) -> int:
    """Largura da indentação: o tab conta como um caractere, como o resto do coder."""
    return len(indent)


def _is_blank_or_comment(line: str) -> bool:
    stripped = line.strip()
    return not stripped or stripped.startswith("#")


def field_indent(body: List[str]) -> Optional[int]:
    """Indentação dos campos: a da primeira linha do corpo que não é vazia nem comentário."""
    for raw in body:
        line = raw.rstrip("\r\n")
        if _is_blank_or_comment(line):
            continue
        return _width(line[: len(line) - len(line.lstrip())])
    return None


def field_occurrences(body: List[str]) -> List[FieldOccurrence]:
    """Todas as ocorrências de campo do corpo, em ordem, com as linhas que cada uma ocupa.

    Um campo começa numa linha `nome:` com a indentação dos campos e vai até a próxima
    ocorrência; as linhas mais recuadas (e as vazias entre elas) são do seu valor. Linhas vazias
    e comentários no fim de um campo não lhe pertencem.
    """
    indent = field_indent(body)
    if indent is None:
        return []
    starts: List[tuple] = []
    for i, raw in enumerate(body):
        line = raw.rstrip("\r\n")
        if _is_blank_or_comment(line):
            continue
        m = _FIELD.match(line)
        if m and _width(m.group("indent")) <= indent:
            starts.append((i, m.group("name").strip(), _width(m.group("indent")), m.group("rest").strip()))

    occurrences: List[FieldOccurrence] = []
    for position, (i, name, width, first) in enumerate(starts):
        limit = starts[position + 1][0] if position + 1 < len(starts) else len(body)
        end = i + 1
        for j in range(i + 1, limit):  # só as linhas mais recuadas fazem parte do valor
            line = body[j].rstrip("\r\n")
            if line.strip() and not line.strip().startswith("#") and _width(line[: len(line) - len(line.lstrip())]) > indent:
                end = j + 1
        occurrences.append(FieldOccurrence(name=name, start=i, end=end, indent=width, first_value=first))
    return occurrences


def value_of(body: List[str], occurrence: FieldOccurrence) -> str:
    """O valor da ocorrência: a primeira linha e as de continuação, unidas por espaço."""
    parts = [occurrence.first_value] if occurrence.first_value else []
    for line in body[occurrence.start + 1:occurrence.end]:
        text = line.strip()
        if text and not text.startswith("#"):
            parts.append(text)
    return " ".join(parts).strip()


def values(body: List[str], name: str) -> List[str]:
    """Os valores não vazios das ocorrências de `name` (sem distinguir maiúsculas)."""
    wanted = name.casefold()
    out: List[str] = []
    for occurrence in field_occurrences(body):
        if occurrence.name.casefold() == wanted:
            value = value_of(body, occurrence)
            if value:
                out.append(value)
    return out


def names(body: List[str]) -> List[str]:
    """Os nomes dos campos do corpo, na ordem em que aparecem (com repetição)."""
    return [occurrence.name for occurrence in field_occurrences(body)]
