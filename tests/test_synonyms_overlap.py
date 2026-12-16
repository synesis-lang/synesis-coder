"""K6 e K7 (Estudo_Pacote_Correcoes_Fases_Observatorio §3, 2026-12-15).

K6: os sinônimos do vocabulário (`ROLE LABEL ALTERNATIVE`) não ajudavam o reuso de
    conceitos. Agora aparecem na lista de conceitos e um conceito NOVO que é sinônimo
    inequívoco volta ao preferido; ambiguidade só avisa.
K7: dois trechos sobrepostos na mesma fonte passavam pela deduplicação exata. Agora
    são avisados (nunca removidos).

Projeto mínimo em pasta temporária; nenhum teste chama um LLM.
"""

from __future__ import annotations

import logging

import pytest

from synesis_coder import prompt_builder
from synesis_coder.concept_index import with_concepts
from synesis_coder.excerpt_overlap import find_overlaps, summarize_overlaps
from synesis_coder.project_loader import load_project
from synesis_coder.synonym_reuse import alternatives_suffix, swap_in_text

TEMPLATE = """\
TEMPLATE t

ITEM FIELDS
    REQUIRED trecho
    OPTIONAL conceitos, relacao
END ITEM FIELDS

ONTOLOGY FIELDS
    REQUIRED definicao
    OPTIONAL sinonimos, ocultos
END ONTOLOGY FIELDS

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD conceitos TYPE CODE
    SCOPE ITEM
END FIELD

FIELD relacao TYPE CHAIN
    SCOPE ITEM
    ARITY >= 2
END FIELD

FIELD definicao TYPE TEXT
    SCOPE ONTOLOGY
    ROLE NOTE DEFINITION
END FIELD

FIELD sinonimos TYPE TEXT
    SCOPE ONTOLOGY
    ROLE LABEL ALTERNATIVE
END FIELD

FIELD ocultos TYPE TEXT
    SCOPE ONTOLOGY
    ROLE LABEL HIDDEN
END FIELD
"""

SYNO = """\
ONTOLOGY acessibilidade
    definicao: Facilidade de uso por qualquer pessoa.
    sinonimos: accessibility, acesso universal
    ocultos: acessibildade
END ONTOLOGY

ONTOLOGY usabilidade
    definicao: Facilidade de aprender e usar.
    sinonimos: usability, ease of use
END ONTOLOGY

ONTOLOGY transparencia
    definicao: Abertura das informações.
    sinonimos: abertura
END ONTOLOGY

ONTOLOGY clareza
    definicao: Informação fácil de entender.
    sinonimos: abertura
END ONTOLOGY
"""

PROJECT = """\
PROJECT p
    TEMPLATE "t.synt"
    INCLUDE BIBLIOGRAPHY "r.bib"
    INCLUDE ANNOTATIONS "a.syn"
    INCLUDE ONTOLOGY "o.syno"
END PROJECT
"""


@pytest.fixture(scope="module")
def ctx(tmp_path_factory):
    d = tmp_path_factory.mktemp("proj")
    (d / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (d / "r.bib").write_text("@article{s1,\n  title={T},\n  year={2024}\n}\n", encoding="utf-8")
    (d / "a.syn").write_text("", encoding="utf-8")
    (d / "o.syno").write_text(SYNO, encoding="utf-8")
    (d / "p.synp").write_text(PROJECT, encoding="utf-8")
    return load_project(d / "p.synp", load_annotations=False)


def item(**fields: str) -> str:
    body = "".join(f"    {name}: {value}\n" for name, value in fields.items())
    return f"ITEM @s1\n{body}END ITEM"


# --- K6: o mapa e a lista de conceitos ---------------------------------------------

def test_o_contexto_guarda_o_texto_do_syno_e_o_mapa(ctx):
    assert ctx["ontology_texts"] and ctx["synonym_map"] is not None
    assert ctx["code_index"]["alternatives"]


def test_resolve_so_sinonimo_inequivoco(ctx):
    resolve = ctx["synonym_map"].resolve
    assert resolve["accessibility"] == "acessibilidade"
    assert resolve["acesso universal"] == "acessibilidade"
    assert resolve["acessibildade"] == "acessibilidade"      # rótulo oculto também resolve
    assert "abertura" not in resolve                          # dois conceitos o reivindicam
    assert sorted(ctx["synonym_map"].ambiguous["abertura"]) == ["clareza", "transparencia"]


def test_rotulo_oculto_nao_aparece_na_lista_do_prompt(ctx):
    shown = ctx["code_index"]["alternatives"]
    assert "accessibility" in shown["acessibilidade"]
    assert "acessibildade" not in shown["acessibilidade"]


def test_lista_de_conceitos_mostra_os_sinonimos(ctx):
    code_index = {**ctx["code_index"], "codes": ["acessibilidade", "outro"], "empty": False}
    section = prompt_builder._build_code_index_section(code_index)
    assert "acessibilidade (also: accessibility, acesso universal)" in section
    assert "outro" in section and "outro (also" not in section


def test_sem_sinonimos_a_lista_e_a_de_sempre():
    code_index = {"codes": ["a", "b"], "stats": {"a": 1, "b": 1}, "empty": False}
    assert prompt_builder._build_code_index_section(code_index).endswith("  a, b")


def test_lista_atualizada_entre_lotes_preserva_os_sinonimos(ctx):
    from collections import Counter

    novo = with_concepts(ctx["code_index"], Counter({"novo": 1}))
    assert novo["alternatives"] == ctx["code_index"]["alternatives"] and "novo" in novo["codes"]


def test_sufixo_acha_o_conceito_por_identidade_e_nao_por_caixa(ctx):
    assert alternatives_suffix(ctx["code_index"], "Acessibilidade").startswith(" (also:")


# --- K6: a troca ---------------------------------------------------------------------

def test_troca_conceito_novo_que_e_sinonimo_pelo_preferido(ctx):
    text = item(trecho="x", conceitos="accessibility, usabilidade")
    new, swaps = swap_in_text(text, ctx)
    assert "conceitos: acessibilidade, usabilidade" in new
    assert [(s.written, s.preferred) for s in swaps] == [("accessibility", "acessibilidade")]


def test_troca_sem_duplicar_quando_o_preferido_ja_esta_na_lista(ctx):
    new, swaps = swap_in_text(item(trecho="x", conceitos="acessibilidade, accessibility"), ctx)
    assert "conceitos: acessibilidade\n" in new and len(swaps) == 1


def test_troca_ignora_caixa_e_espacos(ctx):
    new, _ = swap_in_text(item(trecho="x", conceitos="  Ease  Of Use "), ctx)
    assert "conceitos: usabilidade" in new


def test_conceito_que_ja_existe_nunca_e_trocado(ctx):
    """`usabilidade` tem bloco; mesmo que fosse sinônimo de outro, não muda."""
    new, swaps = swap_in_text(item(trecho="x", conceitos="usabilidade, transparencia"), ctx)
    assert swaps == [] and "conceitos: usabilidade, transparencia" in new


def test_conceito_ja_usado_no_projeto_nao_e_trocado(ctx):
    ctx2 = {**ctx, "code_index": {**ctx["code_index"], "codes": ["accessibility"], "empty": False}}
    _, swaps = swap_in_text(item(trecho="x", conceitos="accessibility"), ctx2)
    assert swaps == []


def test_ambiguo_nao_e_trocado_e_gera_aviso(ctx, caplog):
    text = item(trecho="x", conceitos="abertura")
    with caplog.at_level(logging.WARNING, logger="synesis_coder.synonym_reuse"):
        new, swaps = swap_in_text(text, ctx)
    assert swaps == [] and new == text
    assert "more than one concept" in caplog.text and "clareza" in caplog.text


def test_troca_em_cadeia_simples_e_so_nos_nos_de_conceito(ctx):
    new, swaps = swap_in_text(item(trecho="x", relacao="accessibility -> usability"), ctx)
    assert "relacao: acessibilidade -> usabilidade" in new and len(swaps) == 2


def test_troca_nao_mexe_em_campo_de_texto_nem_fora_do_item(ctx):
    text = "SOURCE @s1\n    trecho: accessibility\nEND SOURCE\n\n" + item(trecho="accessibility")
    new, swaps = swap_in_text(text, ctx)
    assert swaps == [] and new == text


def test_troca_preserva_o_fim_de_linha_do_texto(ctx):
    new, _ = swap_in_text("ITEM @s1\r\n    conceitos: accessibility\r\nEND ITEM\r\n", ctx)
    assert new == "ITEM @s1\r\n    conceitos: acessibilidade\r\nEND ITEM\r\n"


def test_sem_mapa_nada_muda():
    text = item(trecho="x", conceitos="accessibility")
    assert swap_in_text(text, {}) == (text, [])


# --- K7: trechos sobrepostos ---------------------------------------------------------

P1 = "Avise o banco imediatamente e peça o bloqueio da conta para evitar novas transferências."
P2 = "Registre um boletim de ocorrência na delegacia mais próxima e guarde todas as provas do golpe."


def _blocks(*excerpts: str) -> str:
    return "\n\n".join(item(trecho=e) for e in excerpts)


def test_trechos_distintos_nao_geram_aviso():
    assert find_overlaps(_blocks(P1, P2), ["trecho"]) == []


def test_trecho_repetido_e_exato():
    overlaps = find_overlaps(_blocks(P1, P1.upper()), ["trecho"])
    assert [o.kind for o in overlaps] == ["exact"]


def test_trecho_dentro_de_outro_e_contencao():
    maior = P1 + " " + P2
    assert [o.kind for o in find_overlaps(_blocks(P1, maior), ["trecho"])] == ["contained"]


def test_trechos_que_dividem_uma_sequencia_sao_sobreposicao_parcial():
    a = "Primeiro avise o banco imediatamente e peça o bloqueio da conta para evitar novas transferências."
    b = "Depois, avise o banco imediatamente e peça o bloqueio da conta, e então guarde os comprovantes."
    assert [o.kind for o in find_overlaps(_blocks(a, b), ["trecho"])] == ["partial"]


def test_trecho_curto_so_conta_se_igual_ou_contido():
    assert find_overlaps(_blocks("Avise o banco.", "Registre o boletim."), ["trecho"]) == []
    assert [o.kind for o in find_overlaps(_blocks("Avise o banco.", "Avise o banco."), ["trecho"])] == ["exact"]


def test_fontes_diferentes_nao_se_sobrepoem():
    texto = item(trecho=P1) + "\n\n" + item(trecho=P1).replace("@s1", "@s2")
    assert find_overlaps(texto, ["trecho"]) == []


def test_resumo_do_aviso_diz_que_nada_foi_removido():
    note = summarize_overlaps(find_overlaps(_blocks(P1, P1), ["trecho"]))
    assert "none removed" in note and "@s1" in note
    assert summarize_overlaps([]) is None


# --- R1 (revisão de 2026-12-15): a troca nunca altera uma citação --------------------

def test_a_continuation_line_that_looks_like_a_code_field_is_not_touched(ctx):
    """Caso exato da revisão: `conceitos: accessibility` como texto dentro do trecho."""
    text = "ITEM @s1\n    trecho:\n        conceitos: accessibility\nEND ITEM\n"
    new, swaps = swap_in_text(text, ctx)
    assert new == text and swaps == []


def test_a_multiline_quotation_stays_intact_while_the_real_code_field_is_swapped(ctx):
    text = (
        "ITEM @s1\n"
        "    trecho: a primeira linha cita\n"
        "        conceitos: accessibility, e segue\n"
        "    conceitos: accessibility\n"
        "END ITEM\n"
    )
    new, swaps = swap_in_text(text, ctx)
    assert "        conceitos: accessibility, e segue\n" in new  # citação intacta
    assert "    conceitos: acessibilidade\n" in new            # campo CODE trocado
    assert len(swaps) == 1


def test_the_guard_undoes_a_swap_that_would_change_a_protected_field(ctx, caplog):
    """Defesa em profundidade: se uma troca tocasse um campo que não é CODE nem CHAIN, nada muda."""
    from synesis_coder import synonym_reuse

    text = "ITEM @s1\n    trecho: accessibility\n    conceitos: accessibility\nEND ITEM\n"
    original = synonym_reuse._protected_values
    calls = {"n": 0}

    def changed(block, untouchable):  # simula um campo protegido alterado depois da troca
        calls["n"] += 1
        return [("trecho", "x")] if calls["n"] == 1 else original(block, untouchable)

    synonym_reuse._protected_values = changed
    try:
        with caplog.at_level(logging.WARNING, logger="synesis_coder.synonym_reuse"):
            new, swaps = swap_in_text(text, ctx)
    finally:
        synonym_reuse._protected_values = original
    assert new == text and swaps == []
    assert "would change a field that is not CODE or CHAIN" in caplog.text
