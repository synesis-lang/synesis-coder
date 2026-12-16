"""K4 e K5 (Estudo_Pacote_Correcoes_Fases_Observatorio §3, 2026-12-15).

K4: um ITEM inválido derrubava o pedaço inteiro; os ITEMs corretos iam junto para o
    `.rejected`. Agora cada ITEM é validado sozinho e só os inválidos ficam de fora.
K5: o trecho só era conferido com a fonte fora do laço de correção (`anchor`). Agora a
    conferência roda dentro de `validate_and_fix`: o trecho que não está na fonte, ou
    que termina num título dela, vira pedido de correção.

Projeto mínimo em pasta temporária e modelo simulado: nenhum teste chama um LLM.
"""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from synesis_coder.modes import document_mode as dm
from synesis_coder.project_loader import load_project
from synesis_coder.quotation_check import (
    QuotationCheck,
    build_quotation_check,
    glued_heading,
    quotation_diagnostics,
    quotation_problems,
)
from synesis_coder.validator import split_valid_items, validate_and_fix_async

TEMPLATE = """\
TEMPLATE t

ITEM FIELDS
    REQUIRED trecho, nota
END ITEM FIELDS

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD nota TYPE TEXT
    SCOPE ITEM
END FIELD
"""

PROJECT = """\
PROJECT p
    TEMPLATE "t.synt"
    INCLUDE BIBLIOGRAPHY "r.bib"
    INCLUDE ANNOTATIONS "a.syn"
END PROJECT
"""

BIB = "@article{s1,\n  title={T},\n  year={2024}\n}\n"

# Fonte com um título Markdown e um item de lista com subitem.
SOURCE = """\
# Como agir

Procure a delegacia mais próxima. Guarde as provas do golpe.

## Quando o dinheiro já saiu

Avise o banco imediatamente. Peça o bloqueio da conta.
"""


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    d = tmp_path_factory.mktemp("proj")
    (d / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (d / "r.bib").write_text(BIB, encoding="utf-8")
    (d / "a.syn").write_text("", encoding="utf-8")
    (d / "p.synp").write_text(PROJECT, encoding="utf-8")
    return load_project(d / "p.synp", load_annotations=False)


def item(trecho: str, nota: str | None = "ok", bibref: str = "s1") -> str:
    body = f"    trecho: {trecho}\n"
    if nota is not None:
        body += f"    nota: {nota}\n"
    return f"ITEM @{bibref}\n{body}END ITEM"


GOOD_1 = item("Procure a delegacia mais próxima.")
GOOD_2 = item("Avise o banco imediatamente.")
NOT_IN_SOURCE = item("Procure a delegacia e registre o boletim.")  # compila, mas não está na fonte
MISSING_FIELD = item("Peça o bloqueio da conta.", nota=None)        # falta campo obrigatório

CHECK = QuotationCheck(sources={"s1": SOURCE}, fields=["trecho"])


# --- K5: a conferência do trecho ---------------------------------------------

def test_trecho_na_fonte_nao_gera_problema():
    assert quotation_problems(GOOD_1 + "\n\n" + GOOD_2, CHECK) == []


def test_trecho_fora_da_fonte_e_um_problema():
    problems = quotation_problems(NOT_IN_SOURCE, CHECK)
    assert [p.kind for p in problems] == ["not_found"]
    assert "delegacia e registre" in problems[0].excerpt


def test_trecho_sem_fonte_nao_conta_como_defeito():
    assert quotation_problems(NOT_IN_SOURCE, QuotationCheck(sources={}, fields=["trecho"])) == []


def test_sem_conferencia_nada_e_checado():
    assert quotation_problems(NOT_IN_SOURCE, None) == []


def test_literal_exige_o_trecho_exato():
    tipografico = item("Procure  a delegacia   mais próxima.")  # espaços repetidos
    assert quotation_problems(tipografico, CHECK) == []
    assert [p.kind for p in quotation_problems(tipografico, QuotationCheck({"s1": SOURCE}, ["trecho"], literal=True))] == ["not_found"]


def test_titulo_colado_ao_fim_e_detectado_mesmo_sendo_substring_da_fonte():
    # "Quando o dinheiro já saiu" é um título da fonte; o trecho o traz colado ao fim.
    colado = item("Guarde as provas do golpe. Quando o dinheiro já saiu")
    assert glued_heading("Guarde as provas do golpe. Quando o dinheiro já saiu", SOURCE) == "Quando o dinheiro já saiu"
    problems = quotation_problems(colado, QuotationCheck({"s1": SOURCE + "\nGuarde as provas do golpe. Quando o dinheiro já saiu\n"}, ["trecho"]))
    assert [p.kind for p in problems] == ["heading"]


def test_trecho_que_e_so_o_titulo_nao_esta_colado_a_nada():
    assert glued_heading("Quando o dinheiro já saiu", SOURCE) is None


def test_titulo_no_meio_ou_texto_normal_nao_e_sinalizado():
    assert glued_heading("Avise o banco imediatamente. Peça o bloqueio da conta.", SOURCE) is None


def test_deteccao_de_titulo_pode_ser_desligada():
    colado = item("Guarde as provas do golpe. Quando o dinheiro já saiu")
    fonte = SOURCE + "\nGuarde as provas do golpe. Quando o dinheiro já saiu\n"
    assert quotation_problems(colado, QuotationCheck({"s1": fonte}, ["trecho"], headings=False)) == []


def test_diagnostico_para_o_modelo_nomeia_o_trecho_e_o_que_fazer():
    text = quotation_diagnostics(quotation_problems(NOT_IN_SOURCE, CHECK))
    assert text.startswith("=== ERRORS ===")
    assert "not in the source text" in text and "Copy the passage exactly" in text


def test_build_usa_so_campos_quotation_pelo_tipo(ctx):
    check = build_quotation_check(ctx, "s1", SOURCE)
    assert check is not None and check.fields == ["trecho"]


def test_build_pode_ser_desligado_por_variavel_de_ambiente(ctx, monkeypatch):
    monkeypatch.setenv("SYNESIS_CODER_QUOTE_CHECK", "0")
    assert build_quotation_check(ctx, "s1", SOURCE) is None


# --- K4: ITEM por ITEM ---------------------------------------------------------

def test_split_separa_o_item_invalido_e_mantem_os_validos(ctx):
    kept, dropped = split_valid_items([GOOD_1, MISSING_FIELD, GOOD_2], ctx, "doc_chunk0.syn")
    assert kept == [GOOD_1, GOOD_2]
    assert dropped == [MISSING_FIELD]


def test_split_confere_o_trecho_com_a_fonte(ctx):
    kept, dropped = split_valid_items([GOOD_1, NOT_IN_SOURCE], ctx, "doc_chunk0.syn", CHECK)
    assert kept == [GOOD_1] and dropped == [NOT_IN_SOURCE]


def test_split_sem_conferencia_aceita_o_trecho_que_compila(ctx):
    kept, dropped = split_valid_items([GOOD_1, NOT_IN_SOURCE], ctx, "doc_chunk0.syn")
    assert kept == [GOOD_1, NOT_IN_SOURCE] and dropped == []


def test_split_erro_que_atinge_todos_deixa_todos_de_fora(ctx):
    fora = [item("Procure a delegacia mais próxima.", nota=None),
            item("Avise o banco imediatamente.", nota=None)]
    kept, dropped = split_valid_items(fora, ctx, "doc_chunk0.syn")
    assert kept == [] and dropped == fora


def test_split_conjunto_que_nao_valida_junto_nao_aceita_nada(ctx):
    """Cada ITEM vale sozinho, mas o conjunto falha: o limite seguro e o bloco inteiro."""
    from synesis_coder import validator

    real = validator.synesis.load
    calls = {"n": 0}

    def load(**kwargs):
        calls["n"] += 1
        result = real(**kwargs)
        if "_kept" in next(iter(kwargs["annotation_contents"])):
            result.validation_result.errors.append(MagicMock(CODE="SYNESIS_E999"))
        return result

    with patch.object(validator.synesis, "load", load):
        kept, dropped = split_valid_items([GOOD_1, GOOD_2], ctx, "doc_chunk0.syn")
    assert kept == [] and dropped == [GOOD_1, GOOD_2]


# --- K5 dentro do laço de correção ------------------------------------------------

def _client(fixes):
    client = MagicMock()
    client.recorder = None
    client.fix_async = AsyncMock(side_effect=list(fixes))
    return client


def test_laco_pede_correcao_de_trecho_fora_da_fonte_e_aceita_a_corrigida(ctx):
    client = _client([GOOD_1])
    out, ok = asyncio.run(validate_and_fix_async(
        NOT_IN_SOURCE, ctx, client, annotation_key="d_chunk0.syn", scope="item",
        quotation_check=CHECK))
    assert ok is True and GOOD_1 in out
    assert client.fix_async.await_count == 1
    sent = client.fix_async.await_args.args[1]
    assert "not in the source text" in sent


def test_laco_sem_conferencia_aceita_o_trecho_que_compila(ctx):
    client = _client([])
    out, ok = asyncio.run(validate_and_fix_async(
        NOT_IN_SOURCE, ctx, client, annotation_key="d_chunk0.syn", scope="item"))
    assert ok is True and client.fix_async.await_count == 0


def test_laco_esgotadas_as_tentativas_falha_com_o_diagnostico_do_trecho(ctx):
    client = _client([NOT_IN_SOURCE] * 3)
    out, ok = asyncio.run(validate_and_fix_async(
        NOT_IN_SOURCE, ctx, client, annotation_key="d_chunk0.syn", scope="item",
        quotation_check=CHECK))
    assert ok is False and "not in the source text" in out


# --- K4 no document: aceitação parcial ------------------------------------------------

def _process(ctx, raw, fixes=()):
    client = _client(fixes)
    client.supports_json_schema = lambda: False
    client.usage = MagicMock()
    with patch.object(dm, "_generate_chunk_syn", AsyncMock(return_value=raw)):
        return asyncio.run(dm._process_chunk(
            "s1", SOURCE, 0, 1, ctx, client, asyncio.Semaphore(1)))


def test_pedaco_com_um_item_invalido_aceita_os_outros(ctx):
    raw = "\n\n".join([GOOD_1, MISSING_FIELD, GOOD_2])
    # o modelo "corrige" devolvendo o mesmo bloco inválido: as tentativas se esgotam
    idx, blocks, ok = _process(ctx, raw, fixes=[raw] * 3)
    assert ok is True
    assert list(blocks) == [GOOD_1, GOOD_2]
    assert blocks.dropped == [MISSING_FIELD]


def test_pedaco_todo_valido_nao_descarta_nada(ctx):
    idx, blocks, ok = _process(ctx, "\n\n".join([GOOD_1, GOOD_2]))
    assert ok is True and list(blocks) == [GOOD_1, GOOD_2] and blocks.dropped == []


def test_pedaco_sem_nenhum_item_valido_continua_rejeitado(ctx):
    raw = "\n\n".join([MISSING_FIELD, NOT_IN_SOURCE.replace("nota: ok\n", "")])
    idx, blocks, ok = _process(ctx, raw, fixes=[raw] * 3)
    assert ok is False and blocks.dropped == []


def test_itens_descartados_de_pedaco_parcial_vao_para_o_rejected():
    async def fake(bibref, chunk, idx, total, ctx, client, semaphore):
        return idx, dm.ChunkBlocks([GOOD_1], [MISSING_FIELD]), True

    rejected: dict = {}
    with patch.object(dm, "_process_chunk", fake):
        res, ok, fail = asyncio.run(dm._process_chunks_versioned(
            "s1", ["a"], {"item_fields": {}}, MagicMock(), 1, MagicMock(), rejected=rejected))
    assert list(res[0]) == [GOOD_1]
    assert (ok, fail) == (1, 0)
    assert rejected == {0: [MISSING_FIELD]}
