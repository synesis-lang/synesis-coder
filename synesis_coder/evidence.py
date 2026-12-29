"""Texto-fonte de uma anotação: um só lugar para geração, crítica, correção e anchor (A6).

Antes, estas funções eram privadas do `critique_mode`, e o `anchor` as importava de lá.
Agora são públicas aqui; o `critique_mode` mantém os nomes antigos como apelidos, para
quem já os importa (refine, testes, synesis-skill).

- `quotation_fields`: campos QUOTATION do ITEM, pelo tipo no template;
- `item_quotation`: o trecho citado de um bloco ITEM;
- `extract_abstract_from_bib`: o resumo de uma entrada do .bib;
- `normalize_for_match` / `locate_excerpt`: localizar o trecho na fonte, tolerando
  espaçamento, aspas tipográficas, travessões e escapes LaTeX.
"""

from __future__ import annotations

import re
from typing import Optional

from synesis_coder import item_structure

# O trecho do ITEM está nos campos QUOTATION do template — o nome varia por
# projeto (`text`, `citation`, `trecho`...). O padrão é montado por campo.
# Regex simples para extrair abstract de BibTeX
_BIB_ABSTRACT_RE = re.compile(
    r"abstract\s*=\s*\{((?:[^{}]|\{[^{}]*\})*)\}",
    re.IGNORECASE | re.DOTALL,
)


def quotation_fields(ctx: Optional[dict]) -> list[str]:
    """Campos QUOTATION do ITEM, pelo TIPO no template (ordem do template).

    Sem template conhecido, cai no nome tradicional `text`. Antes, o trecho era
    procurado só num campo chamado `text`: com `citation` ou `trecho` (25
    templates dos estudos de caso), o crítico perdia o escopo do ITEM e voltava
    a avaliar contra o abstract inteiro.
    """
    nomes = [
        name for name, spec in ((ctx or {}).get("item_fields") or {}).items()
        if getattr(getattr(spec, "type", None), "name", "") == "QUOTATION"
    ]
    return nomes or ["text"]


def item_quotation(item_block: str, ctx: Optional[dict] = None) -> str:
    """Extrai o trecho do ITEM: o primeiro campo QUOTATION preenchido (pelo tipo).

    Só conta uma ocorrência REAL do campo (`item_structure`): o texto de uma nota que contenha
    uma linha `trecho: ...` recuada não é a citação, e uma continuação da citação que pareça
    `palavra: x` não a encerra (revisão externa de 2026-12-16).

    Só a primeira linha do bloco o abre e só a última o fecha, mesmo recuadas; entre elas, uma linha
    como `item @s2 disse` é texto da citação. Linhas vazias e comentários não contam.
    """
    body = [line for line in item_block.splitlines() if line.strip() and not line.strip().startswith("#")]
    if body and item_structure.ITEM_START.match(body[0].strip()):
        del body[0]
    if body and item_structure.ITEM_END.match(body[-1].strip()):
        del body[-1]
    for name in quotation_fields(ctx):
        found = item_structure.values(body, name)
        if found:
            return found[0].strip()
    return ""


def extract_abstract_from_bib(bibref: str, bib_content: str) -> Optional[str]:
    """Extrai o abstract de uma entrada BibTeX dado o bibref.

    Procura a entrada `@type{bibref, ...}` no conteúdo .bib e extrai o campo
    `abstract = {...}`. Suporta chaves balanceadas de um nível.

    Args:
        bibref: Chave BibTeX (ex: "smith2024").
        bib_content: Conteúdo completo do arquivo .bib.

    Returns:
        Texto do abstract, ou None se não encontrado.
    """
    # Localizar a entrada com a chave bibref
    entry_pattern = re.compile(
        rf"@\w+\s*\{{\s*{re.escape(bibref)}\s*,",
        re.IGNORECASE,
    )
    m = entry_pattern.search(bib_content)
    if not m:
        return None

    # Extrair o bloco da entrada (até a próxima @ de nível raiz)
    start = m.start()
    next_entry = re.search(r"\n@\w+\s*\{", bib_content[m.end():])
    end = m.end() + next_entry.start() if next_entry else len(bib_content)
    entry_text = bib_content[start:end]

    # Extrair campo abstract
    abstract_m = _BIB_ABSTRACT_RE.search(entry_text)
    if abstract_m:
        return abstract_m.group(1).strip()
    return None


def normalize_for_match(s: str) -> str:
    """Normaliza texto para busca tolerante a espaçamento, aspas e escapes LaTeX.

    Deve espelhar exatamente a normalização feita em `locate_excerpt` sobre o
    abstract — se as duas divergirem, o casamento falha em silêncio.
    """
    s = s.replace("’", "'").replace("‘", "'")
    s = s.replace("“", '"').replace("”", '"')
    s = s.replace("—", "-").replace("–", "-")
    s = s.replace("\\", "")  # escape LaTeX do .bib: BM\&FBOVESPA → BM&FBOVESPA
    return re.sub(r"\s+", " ", s).strip().lower()


def locate_excerpt(abstract: str, excerpt: str) -> Optional[tuple[int, int]]:
    """Localiza o trecho no abstract, tolerando espaçamento e aspas tipográficas.

    Returns:
        (start, end) em índices do abstract ORIGINAL, ou None se não localizado.
    """
    if not abstract or not excerpt:
        return None

    # Mapa de índices: posição na string normalizada → posição na original.
    norm_chars: list[str] = []
    index_map: list[int] = []
    prev_space = False
    for i, ch in enumerate(abstract):
        c = ch
        if c in "’‘":
            c = "'"
        elif c in "“”":
            c = '"'
        elif c in "—–":
            c = "-"
        elif c == "\\":
            # Escape LaTeX no .bib (`BM\&FBOVESPA`, `100\%`). O caractere
            # seguinte é literal; a barra não existe no texto anotado.
            continue
        if c.isspace():
            if prev_space or not norm_chars:
                continue
            norm_chars.append(" ")
            index_map.append(i)
            prev_space = True
            continue
        prev_space = False
        norm_chars.append(c.lower())
        index_map.append(i)

    norm_abstract = "".join(norm_chars).strip()
    # index_map desalinha se houve strip à esquerda; recalcular offset.
    lead = len("".join(norm_chars)) - len("".join(norm_chars).lstrip())
    norm_excerpt = normalize_for_match(excerpt)
    if not norm_excerpt:
        return None

    pos = norm_abstract.find(norm_excerpt)
    if pos < 0:
        return None

    start_n = pos + lead
    end_n = start_n + len(norm_excerpt) - 1
    if start_n >= len(index_map) or end_n >= len(index_map):
        return None
    return index_map[start_n], index_map[end_n] + 1
