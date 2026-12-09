"""Ausência com motivo (A2, 0.16.0).

Antes: o esquema JSON exigia pelo menos um ITEM (`minItems: 1`), forçando o modelo a
inventar uma anotação quando a fonte não tinha nada a anotar, e a saída vazia do modo
item era devolvida como válida. Agora, em item, abstract/dataset e document, o modelo
declara a ausência com motivo; vazio sem motivo é inconclusivo. O refine não muda.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from synesis_coder import prompt_builder
from synesis_coder.block_assembler import (
    ABSENCE_TAG,
    absence_line,
    absence_reason,
    assemble_items,
    with_absence,
)
from synesis_coder.schema_builder import ABSENCE_KEY, build_abstract_schema, build_item_schema

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")
BIBREF = "abdin2024"


@pytest.fixture(scope="module")
def ctx():
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.project_loader import load_project

    return load_project(PROJECT_SOCIAL, load_annotations=False)


# --- esquema ---------------------------------------------------------------

def test_default_schema_unchanged(ctx):
    for schema in (build_item_schema(ctx), build_abstract_schema(ctx)):
        assert schema["properties"]["items"]["minItems"] == 1
        assert ABSENCE_KEY not in schema["properties"]
        assert ABSENCE_KEY not in schema["required"]


def test_absence_schema_allows_empty_list_with_required_reason(ctx):
    for schema in (build_item_schema(ctx, allow_absence=True),
                   build_abstract_schema(ctx, allow_absence=True)):
        assert schema["properties"]["items"]["minItems"] == 0
        assert schema["properties"][ABSENCE_KEY] == {"type": "string"}
        # modo strict (OpenAI): toda propriedade em required
        assert set(schema["required"]) == set(schema["properties"])
        assert schema["additionalProperties"] is False


# --- linha de ausência ---------------------------------------------------------

def test_absence_line_only_when_items_empty_and_reason_given():
    assert absence_line({"items": [], ABSENCE_KEY: "only a call for papers"}) == \
        f"{ABSENCE_TAG} only a call for papers"
    assert absence_line({"items": [], ABSENCE_KEY: "  "}) == ""
    assert absence_line({"items": [{"text": "x"}], ABSENCE_KEY: "ignored"}) == ""
    assert absence_line(None) == ""


def test_absence_reason_parses_the_comment():
    assert absence_reason("SOURCE @a\nEND SOURCE\n\n# $absence: no empirical claim") == \
        "no empirical claim"
    assert absence_reason("#   $absence:   spaced  ") == "spaced"
    assert absence_reason("ITEM @a\nEND ITEM") is None
    assert absence_reason("# $absence:") is None


def test_with_absence_appends_once():
    out = with_absence("SOURCE @a\nEND SOURCE", "nothing")
    assert out.endswith(f"{ABSENCE_TAG} nothing")
    assert with_absence(out, "nothing") == out


def test_assemble_items_of_empty_list_is_empty(ctx):
    assert assemble_items(ctx, BIBREF, {"items": [], ABSENCE_KEY: "x"}) == ""


# --- prompts --------------------------------------------------------------------

def _user(messages):
    return messages[-1]["content"]


def test_generation_prompts_ask_for_absence(ctx):
    assert ABSENCE_KEY in _user(prompt_builder.build_item_values_prompt(ctx, BIBREF, "t"))
    assert ABSENCE_KEY in _user(prompt_builder.build_document_values_prompt(ctx, BIBREF, "t"))
    assert ABSENCE_KEY in _user(prompt_builder.build_abstract_values_prompt(ctx, BIBREF, "t"))
    assert ABSENCE_TAG in _user(prompt_builder.build_item_prompt(ctx, BIBREF, "t"))
    assert ABSENCE_TAG in _user(prompt_builder.build_document_prompt(ctx, BIBREF, "t"))
    assert ABSENCE_TAG in prompt_builder.build_abstract_prompt(ctx, BIBREF, "t")[0]["content"]


def test_system_prompts_shared_with_refine_unchanged(ctx):
    # A instrução vai só nas mensagens de usuário: o prompt de sistema do caminho
    # JSON é o mesmo do refine e o prefixo de cache não muda.
    item_system = prompt_builder.build_item_values_prompt(ctx, BIBREF, "t")[0]["content"]
    assert ABSENCE_KEY not in item_system and ABSENCE_TAG not in item_system


# --- modo item ------------------------------------------------------------------

class _JsonClient:
    def __init__(self, data=None, text=None):
        self._data, self._text = data, text
        self.model, self.backend, self.recorder = "fake", "anthropic", None
        self.usage = MagicMock()
        self.usage.summary_line.return_value = "tokens: -"

    def supports_json_schema(self):
        return self._data is not None

    def call_json(self, messages, schema, **kw):
        return self._data

    def call(self, messages, **kw):
        return self._text

    def fix(self, *a, **kw):
        raise AssertionError("no correction expected")


def _process_item(client):
    from synesis_coder.modes.item_mode import process_item

    with patch("synesis_coder.modes.item_mode.runtime_banner"):
        return process_item(PROJECT_SOCIAL, BIBREF, "Call for papers.", client=client)


def test_item_json_absence_raises_with_reason(ctx):
    from synesis_coder.modes.item_mode import NoAnnotation

    with pytest.raises(NoAnnotation) as exc:
        _process_item(_JsonClient(data={"items": [], ABSENCE_KEY: "only a call for papers"}))
    assert exc.value.reason == "only a call for papers"


def test_item_json_empty_without_reason_is_inconclusive(ctx):
    from synesis_coder.modes.item_mode import NoAnnotation

    with pytest.raises(NoAnnotation) as exc:
        _process_item(_JsonClient(data={"items": [], ABSENCE_KEY: ""}))
    assert exc.value.reason is None


def test_item_free_text_absence(ctx):
    from synesis_coder.modes.item_mode import NoAnnotation

    with pytest.raises(NoAnnotation) as exc:
        _process_item(_JsonClient(text="# $absence: the text is a table of contents"))
    assert exc.value.reason == "the text is a table of contents"


def test_cli_item_absence_keeps_stdout_empty_and_exits_0(ctx):
    from synesis_coder.cli import main
    from synesis_coder.modes.item_mode import NoAnnotation

    with patch("synesis_coder.modes.item_mode.process_item", side_effect=NoAnnotation("nothing here")):
        r = CliRunner().invoke(main, ["item", "--project", str(PROJECT_SOCIAL), "--bibref", BIBREF,
                                      "--text", "x"])
    assert r.exit_code == 0
    assert r.stdout == ""
    assert "No annotation: nothing here" in r.stderr


def test_cli_item_empty_without_reason_exits_1(ctx):
    from synesis_coder.cli import main
    from synesis_coder.modes.item_mode import NoAnnotation

    with patch("synesis_coder.modes.item_mode.process_item", side_effect=NoAnnotation(None)):
        r = CliRunner().invoke(main, ["item", "--project", str(PROJECT_SOCIAL), "--bibref", BIBREF,
                                      "--text", "x"])
    assert r.exit_code == 1
    assert r.stdout == ""
    assert "inconclusive" in r.stderr


# --- modo abstract -----------------------------------------------------------------

class _AsyncJsonClient:
    def __init__(self, data):
        self._data = data
        self.model, self.backend, self.recorder = "fake", "anthropic", None
        self.usage = MagicMock()

    def supports_json_schema(self):
        return True

    async def call_json_async(self, messages, schema, **kw):
        assert schema["properties"]["items"]["minItems"] == 0
        return self._data


async def _passthrough(raw, ctx, client, **kw):
    return raw, True


def _abstract(ctx, data):
    from synesis_coder.modes import abstract_mode

    with patch.object(abstract_mode, "validate_and_fix_async", _passthrough):
        return asyncio.run(abstract_mode._process_one_abstract(
            BIBREF, "A call for papers.", ctx, _AsyncJsonClient(data), asyncio.Semaphore(1), 0, 1))


def _source_values(ctx):
    return {name: "x" for name in ctx.get("required_source", [])}


def test_abstract_absence_with_reason_succeeds_and_keeps_reason(ctx):
    _bibref, out, ok = _abstract(ctx, {"source": _source_values(ctx), "items": [],
                                       ABSENCE_KEY: "only a call for papers"})
    assert ok is True
    assert absence_reason(out) == "only a call for papers"
    assert "ITEM @" not in out


def test_abstract_empty_without_reason_fails(ctx):
    _bibref, out, ok = _abstract(ctx, {"source": _source_values(ctx), "items": [], ABSENCE_KEY: ""})
    assert ok is False


# --- modo document -----------------------------------------------------------------

def _chunk(ctx, data):
    from synesis_coder.modes import document_mode

    with patch.object(document_mode, "validate_and_fix_async", _passthrough):
        return asyncio.run(document_mode._process_chunk(
            BIBREF, "Table of contents.", 0, 1, ctx, _AsyncJsonClient(data), asyncio.Semaphore(1)))


def test_document_chunk_absence_is_a_success(ctx):
    _i, blocks, ok = _chunk(ctx, {"items": [], ABSENCE_KEY: "table of contents"})
    assert blocks == [] and ok is True


def test_document_chunk_empty_without_reason_is_a_failure(ctx):
    _i, blocks, ok = _chunk(ctx, {"items": [], ABSENCE_KEY: ""})
    assert blocks == [] and ok is False
