"""Texto-fonte num só lugar (A6, 0.16.0).

Crítica, refine e anchor obtêm o resumo e localizam o trecho pelas mesmas funções
públicas de `evidence.py`. Os nomes antigos, privados do `critique_mode`, continuam
importáveis e são os mesmos objetos: não há uma segunda implementação.
"""

from __future__ import annotations

from synesis_coder import anchor_check, evidence
from synesis_coder.modes import critique_mode

BIB = r"""@article{silva2024,
  title = {T},
  abstract = {A firma BM\&FBOVESPA cresceu “muito” — em 2020.}
}
@article{outro2023,
  abstract = {Outro resumo.}
}
"""


def test_old_names_are_the_same_objects():
    assert critique_mode._extract_abstract_from_bib is evidence.extract_abstract_from_bib
    assert critique_mode._locate_excerpt is evidence.locate_excerpt
    assert critique_mode._normalize_for_match is evidence.normalize_for_match
    assert critique_mode._extract_item_text is evidence.item_quotation
    assert critique_mode.quotation_fields is evidence.quotation_fields


def test_anchor_uses_the_public_functions():
    assert anchor_check._extract_abstract_from_bib is evidence.extract_abstract_from_bib
    assert anchor_check._locate_excerpt is evidence.locate_excerpt


def test_extract_abstract_from_bib():
    assert evidence.extract_abstract_from_bib("outro2023", BIB) == "Outro resumo."
    assert evidence.extract_abstract_from_bib("ausente", BIB) is None


def test_locate_excerpt_tolerates_latex_quotes_and_dashes():
    abstract = evidence.extract_abstract_from_bib("silva2024", BIB)
    span = evidence.locate_excerpt(abstract, 'BM&FBOVESPA cresceu "muito" - em 2020')
    assert span is not None
    assert abstract[span[0]:span[1]].startswith("BM")
    assert evidence.locate_excerpt(abstract, "não está no texto") is None


def test_item_quotation_by_field_type():
    class _T:
        name = "QUOTATION"

    class _Spec:
        type = _T()

    ctx = {"item_fields": {"trecho": _Spec()}}
    block = "ITEM @a\n    trecho: o trecho citado\n    nota: x\nEND ITEM"
    assert evidence.quotation_fields(ctx) == ["trecho"]
    assert evidence.item_quotation(block, ctx) == "o trecho citado"
