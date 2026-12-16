"""O contrato dos prompts do caminho JSON diz `null` para o campo opcional sem conteúdo.

O esquema JSON exige toda chave (`strict: True`; o opcional fica `nullable`) e o montador descarta
`None`. Mandar OMITIR o campo contradizia o esquema, e o modelo, sem como cumprir, o preenchia
(investigação do `condicao`, 2026-12-16). Os prompts de TEXTO livre não têm esquema: neles omitir
continua sendo a instrução certa.
"""

from __future__ import annotations

import pytest

from synesis_coder import prompt_builder as pb
from synesis_coder.schema_builder import build_abstract_schema, build_item_schema
from tests.test_synonyms_overlap import (
    ctx as ctx,  # noqa: F401  (fixture: projeto com SOURCE? ITEM e ONTOLOGY)
)

OLD = "Omit OPTIONAL fields you have no content for"
NEW = "For an OPTIONAL field you have no content for, return null"
TEXT_PATH = "Omit OPTIONAL fields with no relevant content."


def _json_prompts(ctx):
    prompts = {
        "item": pb._build_values_system_prompt(ctx, scope="item"),
        "abstract": pb._build_abstract_values_system_prompt(ctx),
        "ontology": pb._build_ontology_values_system_prompt(ctx),
    }
    if ctx.get("source_fields"):
        prompts["source"] = pb._build_values_system_prompt(ctx, scope="source")
    return prompts


def test_every_json_path_prompt_says_null_not_omit(ctx):
    prompts = _json_prompts(ctx)
    assert {"item", "abstract", "ontology"} <= set(prompts)
    for name, text in prompts.items():
        assert OLD not in text, name
        assert NEW in text, name
        assert "include all REQUIRED fields" in text, name


def test_the_source_values_prompt_says_null_too():
    """O prompt de SOURCE (documento) só existe com campos de SOURCE no template."""
    ctx = {"source_fields": {}, "item_fields": {}, "required_item": [], "required_source": [],
           "bundle_pairs": [], "project_description": "", "has_chain_field": False}
    text = pb._build_values_system_prompt(ctx, scope="source")
    assert OLD not in text and NEW in text


def test_the_text_path_prompts_still_say_to_omit(ctx):
    """Sem esquema não há chave a exigir: omitir é a instrução certa."""
    for text in (pb._build_output_format_section(ctx),
                 pb._build_abstract_output_format_section(ctx),
                 pb._build_ontology_output_format_section(ctx)):
        assert TEXT_PATH in text
        assert NEW not in text


def test_the_instruction_matches_the_schema(ctx):
    """O que o prompt manda é o que o esquema permite: a chave é exigida e o opcional aceita null."""
    for schema, scope in ((build_item_schema(ctx), "items"),):
        item = schema["properties"][scope]["items"]
        optional = [n for n in item["properties"] if n not in ctx["required_item"]]
        assert optional, "o projeto de teste precisa de um campo opcional no ITEM"
        for name in optional:
            assert name in item["required"]
            assert "null" in item["properties"][name]["type"]
    abstract = build_abstract_schema(ctx)["properties"]["items"]["items"]
    assert set(abstract["properties"]) <= set(abstract["required"])


@pytest.mark.parametrize("scope", ["item", "source"])
def test_the_prompt_has_one_contract_line_not_both(ctx, scope):
    text = pb._build_values_system_prompt(ctx, scope=scope)
    assert text.count("OPTIONAL field") <= 3  # a linha nova; nunca as duas instruções juntas
    assert not ("Omit OPTIONAL" in text and "return null" in text)
