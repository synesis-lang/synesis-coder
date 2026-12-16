"""R4, R5 e R6 da revisão externa de 2026-12-16.

R4: a troca de sinônimos alterava um campo TEXT cujo valor começa na linha seguinte.
R5: uma linha de uma citação que parece campo (`categoria: B`) fazia o executor achar que a
    fase estava completa.
R6: `--overwrite` com resposta `null` conservava o valor opcional antigo.

Causa comum de R4 e R5: módulos diferentes reconstruíam a estrutura do ITEM com expressões
regulares próprias. `item_structure` é o reconhecimento único das ocorrências reais de campo.
"""

from __future__ import annotations

import asyncio

from synesis_coder import annotation_phase as ap
from synesis_coder import item_structure as st
from synesis_coder.anchor_check import _field_values
from synesis_coder.synonym_reuse import swap_in_text
from tests.test_annotation_phase import ANN, ctx_of, fake, phase_of  # noqa: F401
from tests.test_annotation_phase import project as project  # noqa: F401
from tests.test_synonyms_overlap import (
    ctx as ctx,  # noqa: F401  (projeto do K6: `conceitos` é CODE)
)

# ruff: noqa: F811


def body(text: str):
    return text.splitlines(keepends=True)


# --- o reconhecimento único ------------------------------------------------------------------------

def test_a_field_whose_value_starts_on_the_next_line_is_a_field():
    lines = body("    nota:\n        conceitos: accessibility\n    trecho: prova\n")
    names = [(o.name, o.indent) for o in st.field_occurrences(lines)]
    assert names == [("nota", 4), ("trecho", 4)]


def test_a_deeper_line_is_a_continuation_even_when_it_looks_like_a_field():
    occ = st.field_occurrences(body("    trecho:\n        categoria: B\n"))
    assert [o.name for o in occ] == ["trecho"] and occ[0].end == 2


def test_the_field_indent_is_the_one_of_the_first_line_not_of_the_first_line_with_a_value():
    assert st.field_indent(body("    nota:\n        conceitos: x\n")) == 4
    assert st.field_indent(body("\n  # comentario\n\tcampo: v\n")) == 1


def test_repeated_fields_and_comments_and_blank_lines():
    lines = body("    a: 1\n\n    # nota\n    a: 2\n    b:\n        3\n")
    assert [o.name for o in st.field_occurrences(lines)] == ["a", "a", "b"]
    assert st.values(lines, "a") == ["1", "2"] and st.values(lines, "b") == ["3"]


def test_a_value_joins_its_continuation_with_a_space_and_an_empty_field_has_no_value():
    assert st.values(body("    t: primeira\n        segunda\n"), "t") == ["primeira segunda"]
    assert st.values(body("    t:\n    u: x\n"), "t") == []


def test_field_name_matching_ignores_case_like_the_anchor_always_did():
    assert st.values(body("    Trecho: x\n"), "trecho") == ["x"]


def test_anchor_check_uses_the_same_recognition():
    assert _field_values(body("    trecho:\n        categoria: B\n"), "categoria") == []
    assert _field_values(body("    trecho:\n        categoria: B\n"), "trecho") == ["categoria: B"]


# --- R4 ---------------------------------------------------------------------------------------------------

def test_r4_a_text_field_that_starts_on_the_next_line_is_never_touched(ctx):
    """Caso da revisão: `nota:` sozinho; a linha de baixo parece o campo CODE `conceitos`."""
    text = (
        "ITEM @s1\n"
        "    nota:\n"
        "        conceitos: accessibility\n"
        "    trecho: prova\n"
        "    conceitos: accessibility\n"
        "END ITEM\n"
    )
    new, swaps = swap_in_text(text, ctx)
    assert "        conceitos: accessibility\n" in new           # o texto da nota ficou como estava
    assert "    conceitos: acessibilidade\n" in new              # o campo CODE de verdade foi trocado
    assert len(swaps) == 1


def test_r4_nothing_but_code_and_chain_values_can_change(ctx):
    text = (
        "ITEM @s1\n"
        "    trecho:\n"
        "        conceitos: accessibility\n"
        "    relacao: accessibility -> usability\n"
        "    conceitos: accessibility, usability\n"
        "END ITEM\n"
    )
    new, _ = swap_in_text(text, ctx)
    changed = [(a, b) for a, b in zip(text.splitlines(), new.splitlines()) if a != b]
    assert {a.split(":")[0].strip() for a, _ in changed} <= {"relacao", "conceitos"}
    assert "        conceitos: accessibility" in new.splitlines()


# --- R5 ---------------------------------------------------------------------------------------------------

def test_r5_a_line_of_a_quotation_is_not_a_filled_field(project):
    """Caso da revisão: `categoria: B` é texto da citação; o executor não pode dar a fase por feita."""
    (project.parent / "a.syn").write_text(
        "SOURCE @s1\nEND SOURCE\n\nITEM @s1\n    trecho:\n        categoria: B\nEND ITEM\n", encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(ap._annotation_files(project), ctx_of(project), phase.fields("FIELDS"))
    assert refs[0].present["categoria"] is False
    units, _ = ap.select_units(refs, phase, required=["categoria"])
    assert len(units) == 1


def test_r5_the_phase_does_not_report_nothing_to_do(project):
    (project.parent / "a.syn").write_text(
        "SOURCE @s1\nEND SOURCE\n\nITEM @s1\n    trecho:\n        categoria: B\nEND ITEM\n", encoding="utf-8")
    generate = fake([{"categoria": "A"}])
    report = asyncio.run(ap.run_annotation_phase(project, "classificacao", generate=generate))
    assert "nothing to do" not in report and "filled 1" in report
    text = (project.parent / "a.syn").read_text(encoding="utf-8")
    assert "        categoria: B\n" in text and "    categoria: A\n" in text  # a citação ficou, o campo entrou


def test_r5_the_quotation_fingerprint_comes_from_the_real_quotation_field(project):
    (project.parent / "a.syn").write_text(
        "SOURCE @s1\nEND SOURCE\n\nITEM @s1\n    trecho: a evidência\n    justificativa:\n        trecho: outra coisa\nEND ITEM\n",
        encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(ap._annotation_files(project), ctx_of(project), phase.fields("FIELDS"))
    assert refs[0].fingerprint == ap.fingerprint(["a evidência"])


# --- R6 ---------------------------------------------------------------------------------------------------

FILLED = ANN.replace("primeira evidência\n", "primeira evidência\n    categoria: B\n    justificativa: texto antigo\n")


def run_overwrite(project, answers):
    (project.parent / "a.syn").write_text(FILLED, encoding="utf-8")
    return asyncio.run(ap.run_enrichment(
        ctx_of(project), phase_of(project, "classificacao"), ap._annotation_files(project), fake(answers),
        overwrite=True))


def text_of(project):
    return (project.parent / "a.syn").read_text(encoding="utf-8")


def test_r6_overwrite_with_null_removes_the_previous_optional_value(project):
    """Caso da revisão: a categoria muda para A e a justificativa antiga, agora `null`, sai."""
    result = run_overwrite(project, [{"categoria": "A", "justificativa": None}, {"categoria": "B"}])
    assert result.filled == 2 and not result.rejected
    text = text_of(project)
    assert "texto antigo" not in text and text.count("justificativa:") == 0
    assert "categoria: A" in text and "categoria: B" in text


def test_r6_overwrite_with_a_new_value_replaces_it(project):
    run_overwrite(project, [{"categoria": "A", "justificativa": "texto novo"}, {"categoria": "B"}])
    text = text_of(project)
    assert "texto antigo" not in text and "justificativa: texto novo" in text


def test_r6_without_overwrite_a_filled_field_is_never_removed_or_replaced(project):
    (project.parent / "a.syn").write_text(
        ANN.replace("primeira evidência\n", "primeira evidência\n    categoria: B\n    justificativa: texto antigo\n"),
        encoding="utf-8")
    # a fase não tem nada pendente nesse ITEM (obrigatório preenchido): só o outro ITEM é candidato
    asyncio.run(ap.run_enrichment(
        ctx_of(project), phase_of(project, "classificacao"), ap._annotation_files(project),
        fake([{"categoria": "A", "justificativa": None}])))
    text = text_of(project)
    assert "categoria: B" in text and "justificativa: texto antigo" in text


def test_r6_an_empty_field_with_a_null_answer_stays_empty(project):
    result = run_overwrite(project, [{"categoria": "A", "justificativa": None}, {"categoria": "B", "justificativa": None}])
    assert result.filled == 2
    assert text_of(project).count("justificativa") == 0


def test_r6_an_invalid_answer_preserves_everything(project):
    run_overwrite(project, [{"categoria": "Z", "justificativa": None}, {"categoria": "Z"}])  # Z fora do domínio
    text = text_of(project)
    assert text == FILLED


def test_r6_a_stored_proposal_remembers_what_to_clear(project):
    """O manifesto guarda o que remover: a proposta reaproveitada depois de um conflito dá o mesmo resultado."""
    from synesis_coder.annotation_manifest import AnnotationManifest

    path = project.parent / "a.syn"
    path.write_text(FILLED, encoding="utf-8")
    manifest = AnnotationManifest(path=project.parent / "m.json", phase="classificacao")

    def run(generate):
        return asyncio.run(ap.run_enrichment(
            ctx_of(project), phase_of(project, "classificacao"), ap._annotation_files(project), generate,
            overwrite=True, manifest=manifest, config={"algorithm": "t"}))

    async def edited_meanwhile(messages, schema):
        path.write_text(FILLED + "\n# revisado à mão\n", encoding="utf-8")  # edição humana durante a chamada
        return {"items": [{"categoria": "A", "justificativa": None}]}

    first = run(edited_meanwhile)
    assert len(first.conflicts) == 1 and "texto antigo" in text_of(project)  # nada gravado
    guardadas = [r for r in manifest.units.values() if r["state"] == "proposed"]
    assert guardadas and all(r["clear"] == ["justificativa"] for r in guardadas)  # o manifesto lembra o que sai

    again = fake([])  # nenhuma chamada nova: as propostas guardadas bastam
    result = run(again)
    assert again.calls == [] and result.resumed == len(guardadas) and result.filled == len(guardadas)
    text = text_of(project)
    assert "texto antigo" not in text and "# revisado à mão" in text and "categoria: A" in text



# --- os outros leitores de campo com o mesmo defeito (concept_index e item_quotation) -----------------

def test_a_continuation_line_is_not_a_concept(ctx):
    from synesis.ast.nodes import FieldType

    from synesis_coder.concept_index import concepts_from_item_blocks

    class Codigo:
        type = FieldType.CODE
        relations = None
        role = None

    bloco = ("ITEM @s1\n    nota:\n        conceitos: conceito_falso\n"
             "    trecho: a evidência\n    conceitos: real\nEND ITEM")
    assert dict(concepts_from_item_blocks([bloco], {"conceitos": Codigo()})) == {"real": 1}


def test_a_note_line_that_looks_like_the_quotation_is_not_the_quotation():
    from synesis.ast.nodes import FieldType

    from synesis_coder.evidence import item_quotation

    class Citacao:
        type = FieldType.QUOTATION

    ctx = {"item_fields": {"trecho": Citacao()}}
    bloco = "ITEM @s1\n    nota:\n        trecho: texto da nota\n    trecho: a evidência verdadeira\nEND ITEM"
    assert item_quotation(bloco, ctx) == "a evidência verdadeira"
    # e uma continuação da citação que parece `palavra: x` não a encerra
    longa = "ITEM @s1\n    trecho: primeira parte\n        segunda: parte da mesma citação\n    nota: x\nEND ITEM"
    assert item_quotation(longa, ctx) == "primeira parte segunda: parte da mesma citação"
