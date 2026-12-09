"""A correção em texto livre recebe as mensagens da geração, com o texto-fonte (A5, 0.16.0).

Antes, a correção pelo caminho JSON reenviava o pedido original (com a fonte), mas a
correção em texto livre recebia só o system, o bloco rejeitado e os erros: o modelo
corrigia sem ver o texto que estava anotando. Agora os modos passam as mensagens da
geração em texto livre, e a correção as reenvia, com o pedido ao fim.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from synesis_coder.llm_client import LLMClient
from synesis_coder.validator import validate_and_fix, validate_and_fix_async

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")
BIBREF = "abdin2024"
SOURCE_TEXT = "SOURCE TEXT: the residents were consulted before the licence."
GEN = [{"role": "system", "content": "SYS", "cache": True},
       {"role": "user", "content": SOURCE_TEXT, "cache": False}]
INVALID = f"ITEM @{BIBREF}\n    not_a_template_field: x\nEND ITEM"


# --- montagem das mensagens ----------------------------------------------------

def test_without_generation_messages_unchanged():
    msgs = LLMClient._build_fix_messages("OUT", "ERR", "SYS")
    assert msgs[0] == {"role": "system", "content": "SYS", "cache": True}
    assert len(msgs) == 2 and "OUT" in msgs[1]["content"] and "ERR" in msgs[1]["content"]
    assert SOURCE_TEXT not in msgs[1]["content"]


def test_with_generation_messages_keeps_source_and_appends_request():
    msgs = LLMClient._build_fix_messages("OUT", "ERR", "IGNORED", generation_messages=GEN)
    assert msgs[0] == GEN[0]  # system da geração, byte a byte (cache)
    assert msgs[-1]["content"].startswith(SOURCE_TEXT)
    assert "OUT" in msgs[-1]["content"] and "ERR" in msgs[-1]["content"]
    assert msgs[-1]["cache"] is False
    assert GEN[1]["content"] == SOURCE_TEXT  # a lista original não muda


# --- validador ---------------------------------------------------------------------

class _FixRecorder:
    """Cliente fake: registra os argumentos de fix e devolve o mesmo bloco inválido."""

    def __init__(self, accepts_generation=True):
        self.calls = []
        self.accepts_generation = accepts_generation
        self.recorder = None
        self.usage = MagicMock()

    def supports_json_schema(self):
        return False

    def fix(self, previous_output, errors, temperature=0.2, max_tokens=0, system=None, schema=None,
            **kw):
        if kw and not self.accepts_generation:
            raise TypeError("unexpected keyword")
        self.calls.append(kw)
        return previous_output

    async def fix_async(self, previous_output, errors, temperature=0.2, max_tokens=0, context=None,
                        system=None, schema=None, **kw):
        return self.fix(previous_output, errors, system=system, **kw)


@pytest.fixture(scope="module")
def ctx():
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.project_loader import load_project

    return load_project(PROJECT_SOCIAL, load_annotations=False)


def test_validator_passes_generation_messages_to_free_text_fix(ctx):
    client = _FixRecorder()
    _out, ok = validate_and_fix(INVALID, ctx, client, generation_messages=GEN)
    assert ok is False
    assert client.calls and all(c.get("generation_messages") == GEN for c in client.calls)


def test_validator_async_passes_generation_messages(ctx):
    client = _FixRecorder()
    asyncio.run(validate_and_fix_async(INVALID, ctx, client, scope="item", generation_messages=GEN))
    assert client.calls and all(c.get("generation_messages") == GEN for c in client.calls)


def test_validator_without_generation_messages_sends_no_new_keyword(ctx):
    # Clientes injetados antigos (sem o parâmetro) continuam funcionando.
    client = _FixRecorder(accepts_generation=False)
    _out, ok = validate_and_fix(INVALID, ctx, client)
    assert ok is False and client.calls == [{}, {}, {}]


# --- modo item ---------------------------------------------------------------------

def test_item_mode_correction_sees_the_text(ctx):
    from unittest.mock import patch

    from synesis_coder.modes.item_mode import process_item

    class _Item(_FixRecorder):
        model, backend = "fake", "anthropic"

        def call(self, messages, **kw):
            return INVALID

    client = _Item()
    client.usage.summary_line.return_value = "tokens: -"
    with patch("synesis_coder.modes.item_mode.runtime_banner"):
        process_item(PROJECT_SOCIAL, BIBREF, "Residents were consulted early.", client=client)
    gen = client.calls[0]["generation_messages"]
    assert "Residents were consulted early." in gen[-1]["content"]
