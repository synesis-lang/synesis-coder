"""O document não grava no .syn os ITEMs de pedaços que falharam (A4, 0.16.0).

Antes, `_process_chunks_versioned` guardava os blocos de todos os pedaços e a
consolidação juntava tudo: ITEMs de um pedaço que falhou na validação (inclusive
os extraídos da resposta bruta) entravam no arquivo final. Agora vão para
`<saída>.syn.rejected`, que o compilador não lê.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from synesis_coder.modes import document_mode as dm

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")
BIBREF = "abdin2024"

GOOD = "ITEM @abdin2024\n    text: valid chunk\nEND ITEM"
BAD = "ITEM @abdin2024\n    text: chunk that failed validation\nEND ITEM"


def _fake_chunk(results):
    """_process_chunk fake: índice -> (blocos, sucesso)."""

    async def fake(bibref, chunk, idx, total, ctx, client, semaphore):
        blocks, ok = results(idx)
        return idx, blocks, ok

    return fake


def test_only_valid_chunks_are_returned_and_failed_go_to_rejected():
    rejected: dict = {}
    with patch.object(dm, "_process_chunk", _fake_chunk(lambda i: ([GOOD], True) if i == 0 else ([BAD], False))):
        res, ok, fail = asyncio.run(dm._process_chunks_versioned(
            BIBREF, ["a", "b", "c"], {"item_fields": {}}, MagicMock(), 2, MagicMock(), rejected=rejected))
    assert res == {0: [GOOD]}
    assert (ok, fail) == (1, 2)
    assert rejected == {1: [BAD], 2: [BAD]}


def test_without_rejected_dict_failed_blocks_are_dropped():
    with patch.object(dm, "_process_chunk", _fake_chunk(lambda i: ([BAD], False))):
        res, ok, fail = asyncio.run(dm._process_chunks_versioned(
            BIBREF, ["a"], {"item_fields": {}}, MagicMock(), 1, MagicMock()))
    assert res == {} and (ok, fail) == (0, 1)


def test_failed_chunk_without_blocks_is_not_listed():
    rejected: dict = {}
    with patch.object(dm, "_process_chunk", _fake_chunk(lambda i: ([], False))):
        asyncio.run(dm._process_chunks_versioned(
            BIBREF, ["a"], {"item_fields": {}}, MagicMock(), 1, MagicMock(), rejected=rejected))
    assert rejected == {}


def test_rejected_text_names_chunks_and_warns():
    text = dm._rejected_text(BIBREF, 3, {2: [BAD], 1: [BAD]})
    assert "NOT in the project" in text
    assert text.index("chunk 2 of 3") < text.index("chunk 3 of 3")
    assert text.count("ITEM @abdin2024") == 2


def test_process_document_writes_valid_items_only(tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    doc = tmp_path / "doc.txt"
    doc.write_text("\n\n".join(f"Paragraph {i}. " + "word " * 120 for i in range(6)), encoding="utf-8")
    out = tmp_path / "doc.syn"

    client = MagicMock()
    client.recorder = None
    client.supports_json_schema.return_value = False
    client.usage.summary_line.return_value = "tokens: -"

    async def source(*args, **kwargs):
        return "SOURCE @abdin2024\nEND SOURCE"

    with patch.object(dm, "_process_chunk", _fake_chunk(lambda i: ([GOOD], True) if i == 0 else ([BAD], False))), \
         patch.object(dm, "_generate_source_block", source), \
         patch.object(dm, "runtime_banner"):
        dm.process_document(PROJECT_SOCIAL, BIBREF, doc, out, chunk_size=400, overlap=0,
                            concurrent=1, client=client)

    written = out.read_text(encoding="utf-8")
    assert "valid chunk" in written
    assert "failed validation" not in written
    rejected = out.with_suffix(".syn.rejected")
    assert rejected.exists()
    assert "failed validation" in rejected.read_text(encoding="utf-8")
