"""SEP-0003 §5.2: classificação, fase de extração restrita e enriquecimento de ITEMs.

Projeto mínimo de duas fases (`extracao`: trecho; `classificacao`: categoria,
justificativa, com INPUT trecho) em pasta temporária; o modelo é simulado.
"""

from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from synesis_coder import annotation_phase as ap
from synesis_coder.phases import load_phase_plan
from synesis_coder.project_loader import load_project

TEMPLATE = """\
TEMPLATE t

ITEM FIELDS
    REQUIRED trecho, categoria
    OPTIONAL justificativa
END ITEM FIELDS

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD categoria TYPE ENUMERATED
    SCOPE ITEM
    VALUES
        A: primeira
        B: segunda
    END VALUES
END FIELD

FIELD justificativa TYPE MEMO
    SCOPE ITEM
END FIELD
"""

PROJECT = """\
PROJECT p
    TEMPLATE "t.synt"
    INCLUDE BIBLIOGRAPHY "r.bib"
    INCLUDE ANNOTATIONS "a.syn"
    PHASE ANNOTATIONS extracao
        FIELDS trecho
    END PHASE
    PHASE ANNOTATIONS classificacao
        FIELDS categoria, justificativa
        INPUT trecho
    END PHASE
END PROJECT
"""

BIB = "@article{s1,\n  title={T},\n  year={2024}\n}\n"

ANN = (
    "SOURCE @s1\nEND SOURCE\n\n"
    "ITEM @s1\n    trecho: primeira evidência\nEND ITEM\n\n"
    "ITEM @s1\n    trecho: segunda evidência\nEND ITEM\n"
)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    (tmp_path / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "r.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "a.syn").write_text(ANN, encoding="utf-8")
    (tmp_path / "p.synp").write_text(PROJECT, encoding="utf-8")
    return tmp_path / "p.synp"


def phase_of(project: Path, name: str):
    return load_phase_plan(project).find(name)


def ctx_of(project: Path):
    return load_project(project, load_annotations=True, tolerate_annotation_errors=True, until_phase="extracao")


def files_of(project: Path):
    """Como o comando lê: o texto exatamente como está no disco, com as suas quebras de linha."""
    return ap._annotation_files(project)


def fake(answers):
    """Modelo simulado: devolve, por chamada, o próximo objeto de `answers`."""
    calls = []
    queue = list(answers)

    async def generate(messages, schema):
        calls.append((messages, schema))
        item = queue.pop(0)
        if isinstance(item, Exception):
            raise item
        return None if item is None else {"items": [item]}

    generate.calls = calls
    return generate


# --- classificação e restrição ------------------------------------------------------

def test_phase_without_input_is_extraction(project):
    assert ap.classify_phase(phase_of(project, "extracao"), ctx_of(project)) == ap.EXTRACTION


def test_phase_with_input_and_item_fields_is_enrichment(project):
    assert ap.classify_phase(phase_of(project, "classificacao"), ctx_of(project)) == ap.ENRICHMENT


def test_enrichment_with_a_source_field_is_refused_with_the_reason(project):
    text = TEMPLATE.replace("ITEM FIELDS", "SOURCE FIELDS\n    OPTIONAL origem\nEND SOURCE FIELDS\n\nITEM FIELDS", 1)
    text += "\nFIELD origem TYPE TEXT\n    SCOPE SOURCE\nEND FIELD\n"
    (project.parent / "t.synt").write_text(text, encoding="utf-8")
    (project.parent / "p.synp").write_text(
        PROJECT.replace("FIELDS categoria, justificativa", "FIELDS categoria, origem"), encoding="utf-8")
    ctx = load_project(project, load_annotations=False, until_phase="extracao")
    with pytest.raises(ValueError, match="origem.*not ITEM fields"):
        ap.classify_phase(phase_of(project, "classificacao"), ctx)


def test_restrict_keeps_only_the_phase_fields_and_sets_until_phase(project):
    restricted = ap.restrict_to_phase(ctx_of(project), phase_of(project, "classificacao"))
    assert sorted(restricted["item_fields"]) == ["categoria", "justificativa"]
    assert restricted["required_item"] == ["categoria"]
    assert restricted["until_phase"] == "classificacao"


# --- inventário e seleção ----------------------------------------------------------

def test_inventory_finds_the_items_and_what_the_phase_still_lacks(project):
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(files_of(project), ctx_of(project), phase.fields("FIELDS"))
    assert [r.line for r in refs] == [4, 8]
    assert all(r.fingerprint for r in refs)
    assert refs[0].present == {"categoria": False, "justificativa": False}


def test_the_fingerprint_ignores_case_and_spacing_but_not_the_words():
    assert ap.fingerprint(["A  Evidência"]) == ap.fingerprint(["a evidência"])
    assert ap.fingerprint(["a evidência"]) != ap.fingerprint(["outra evidência"])
    assert ap.fingerprint([]) is None


def test_only_items_missing_a_phase_field_are_candidates(project):
    (project.parent / "a.syn").write_text(
        ANN.replace("primeira evidência\n", "primeira evidência\n    categoria: A\n    justificativa: x\n"),
        encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(files_of(project), ctx_of(project), phase.fields("FIELDS"))
    units, refused = ap.select_units(refs, phase, required=["categoria"])
    assert [u.ref.line for u in units] == [10] and not refused


def test_an_optional_field_left_blank_does_not_make_the_item_a_candidate_again():
    present = {"categoria": True, "justificativa": False}
    assert not ap.pending(["categoria", "justificativa"], ["categoria"], present)
    assert ap.pending(["categoria", "justificativa"], ["categoria"], {"categoria": False, "justificativa": True})


def test_a_phase_without_required_fields_is_pending_only_while_it_produced_nothing():
    assert ap.pending(["a", "b"], [], {"a": False, "b": False})
    assert not ap.pending(["a", "b"], [], {"a": True, "b": False})


def test_an_item_without_a_quotation_is_refused(project):
    (project.parent / "a.syn").write_text(
        "SOURCE @s1\nEND SOURCE\n\nITEM @s1\n    justificativa: so isso\nEND ITEM\n", encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(files_of(project), ctx_of(project), phase.fields("FIELDS"))
    units, refused = ap.select_units(refs, phase, required=["categoria"])
    assert units == [] and "quotes nothing" in refused[0].reason


def test_two_items_with_the_same_quotation_are_both_refused_not_guessed(project):
    (project.parent / "a.syn").write_text(
        "SOURCE @s1\nEND SOURCE\n\n" + "ITEM @s1\n    trecho: mesma evidência\nEND ITEM\n\n" * 2, encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(files_of(project), ctx_of(project), phase.fields("FIELDS"))
    units, refused = ap.select_units(refs, phase, required=["categoria"])
    assert units == [] and len(refused) == 2
    assert "more than one ITEM" in refused[0].reason and "a.syn:4" in refused[0].reason


def test_overwrite_makes_every_item_a_candidate(project):
    (project.parent / "a.syn").write_text(
        ANN.replace("primeira evidência\n", "primeira evidência\n    categoria: A\n    justificativa: x\n"),
        encoding="utf-8")
    phase = phase_of(project, "classificacao")
    refs = ap.inventory(files_of(project), ctx_of(project), phase.fields("FIELDS"))
    assert len(ap.select_units(refs, phase, required=["categoria"])[0]) == 1
    assert len(ap.select_units(refs, phase, required=["categoria"], overwrite=True)[0]) == 2


# --- mesclagem -----------------------------------------------------------------------

def _ref(text: str) -> ap.ItemRef:
    lines = text.splitlines(keepends=True)
    return ap.ItemRef("k", Path("a.syn"), "s1", 0, len(lines) - 1, lines, "x")


def test_merge_adds_the_fields_before_end_item_and_touches_nothing_else():
    ref = _ref("ITEM @s1\n    trecho: evidência\nEND ITEM\n")
    merged = ap.merge_fields(ref, {"categoria": ["    categoria: A\n"]})
    assert "".join(merged) == "ITEM @s1\n    trecho: evidência\n    categoria: A\nEND ITEM\n"


def test_merge_follows_the_indentation_and_line_ending_of_the_item():
    ref = _ref("ITEM @s1\r\n\ttrecho: evidência\r\nEND ITEM\r\n")
    merged = ap.merge_fields(ref, {"categoria": ["    categoria: A\n"]})
    assert "".join(merged) == "ITEM @s1\r\n\ttrecho: evidência\r\n\tcategoria: A\r\nEND ITEM\r\n"


def test_merge_never_overwrites_a_filled_field_unless_replace():
    ref = _ref("ITEM @s1\n    trecho: e\n    categoria: A\nEND ITEM\n")
    assert "".join(ap.merge_fields(ref, {"categoria": ["    categoria: B\n"]})) == "".join(ref.lines)
    replaced = "".join(ap.merge_fields(ref, {"categoria": ["    categoria: B\n"]}, replace=True))
    assert replaced == "ITEM @s1\n    trecho: e\n    categoria: B\nEND ITEM\n"


def test_merge_replaces_a_multiline_field_whole():
    ref = _ref("ITEM @s1\n    trecho: e\n    justificativa: velha\n        continua\nEND ITEM\n")
    out = "".join(ap.merge_fields(ref, {"justificativa": ["    justificativa: nova\n"]}, replace=True))
    assert "velha" not in out and "continua" not in out and "justificativa: nova" in out


# --- execução ------------------------------------------------------------------------------

def run(project: Path, generate, **kwargs):
    return asyncio.run(ap.run_enrichment(
        ctx_of(project), phase_of(project, "classificacao"), files_of(project), generate, **kwargs))


def test_the_run_fills_only_the_phase_fields_inside_each_item(project):
    result = run(project, fake([{"categoria": "A", "justificativa": "porque sim"}, {"categoria": "B"}]))
    assert result.candidates == 2 and result.filled == 2 and not result.rejected
    text = (project.parent / "a.syn").read_text(encoding="utf-8")
    assert "trecho: primeira evidência\n    categoria: A\n" in text
    assert "categoria: B" in text and "porque sim" in text
    # o resto do arquivo não mudou: as linhas originais continuam, na ordem
    for line in ANN.splitlines():
        assert line in text.splitlines()


def test_a_second_run_finds_nothing_to_do_and_calls_no_model(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]))
    again = fake([])
    result = run(project, again)
    assert result.candidates == 0 and again.calls == []
    assert "nothing to do" in result.report()


def test_the_prompt_has_the_input_and_the_schema_only_the_phase_fields(project):
    generate = fake([{"categoria": "A"}, {"categoria": "B"}])
    run(project, generate)
    messages, schema = generate.calls[0]
    user = messages[-1]["content"]
    assert "trecho: primeira evidência" in user and "read-only" in user
    assert "categoria" in str(schema) and "trecho" not in str(schema)


def test_a_unit_that_fails_the_barrier_is_rejected_alone(project):
    result = run(project, fake([{"categoria": "Z"}, {"categoria": "B"}]))  # Z não existe no domínio
    assert result.filled == 1 and len(result.rejected) == 1
    text = (project.parent / "a.syn").read_text(encoding="utf-8")
    assert "categoria: B" in text and "categoria: Z" not in text


def test_a_model_failure_in_one_unit_does_not_stop_the_others(project):
    result = run(project, fake([RuntimeError("timeout"), {"categoria": "B"}]))
    assert result.filled == 1 and "model call failed" in result.rejected[0][1]


def test_no_json_from_the_model_rejects_the_unit(project):
    result = run(project, fake([None, {"categoria": "B"}]))
    assert result.filled == 1 and "no valid JSON" in result.rejected[0][1]


def test_dry_run_writes_nothing_and_shows_the_diff(project):
    before = (project.parent / "a.syn").read_bytes()
    result = run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), dry_run=True)
    assert (project.parent / "a.syn").read_bytes() == before
    assert "+    categoria: A" in result.diff and result.written == []


def test_overwrite_replaces_filled_fields(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "A"}]))
    result = run(project, fake([{"categoria": "B"}, {"categoria": "B"}]), overwrite=True)
    assert result.filled == 2
    text = (project.parent / "a.syn").read_text(encoding="utf-8")
    assert "categoria: A" not in text and text.count("categoria: B") == 2


def test_crlf_files_keep_their_line_endings(project):
    (project.parent / "a.syn").write_bytes(ANN.replace("\n", "\r\n").encode("utf-8"))
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]))
    raw = (project.parent / "a.syn").read_bytes()
    assert b"\r\n" in raw and b"\n" not in raw.replace(b"\r\n", b"")


def test_the_project_compiles_in_the_final_check_after_both_phases(project):
    import synesis

    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]))
    files = synesis.read_project(project)
    assert files.load().success
    # e antes da fase 2, só a validação parcial passava
    (project.parent / "a.syn").write_text(ANN, encoding="utf-8")
    assert not synesis.read_project(project).load().success
    assert synesis.read_project(project).load(until_phase="extracao").success


# --- comando ----------------------------------------------------------------------------------

def test_the_command_runs_an_enrichment_phase_end_to_end(project):
    report = asyncio.run(ap.run_annotation_phase(
        project, "classificacao", generate=fake([{"categoria": "A"}, {"categoria": "B"}])))
    assert "filled 2" in report
    assert "categoria: A" in (project.parent / "a.syn").read_text(encoding="utf-8")


def test_the_command_sends_an_extraction_phase_to_the_extraction_modes(project):
    with pytest.raises(ValueError, match="extracts from sources.*--phase extracao"):
        asyncio.run(ap.run_annotation_phase(project, "extracao", generate=fake([])))


def test_list_phases_says_how_to_run_each_annotation_phase(project):
    from synesis_coder.modes.phase_mode import list_phases

    text = list_phases(project)
    assert "extraction from sources" in text and "--phase extracao" in text
    assert "enrichment of existing ITEMs" in text


# --- extração em fase: `document --phase` ---------------------------------------------------

DOCUMENT = "Primeira frase do documento. A evidência importante aparece aqui, inteira. Última frase."


class FakeClient:
    """Cliente simulado do modo document: devolve sempre o mesmo ITEM, só com o trecho."""

    model = "fake"
    backend = "fake"
    recorder = None

    def __init__(self):
        from unittest.mock import MagicMock

        self.usage = MagicMock()
        self.schemas = []

    def supports_json_schema(self):
        return True

    async def call_json_async(self, messages, schema, temperature=0.0, context=None):
        self.schemas.append(schema)
        return {"items": [{"trecho": "A evidência importante aparece aqui, inteira."}]}

    async def call_async(self, messages, temperature=0.0, context=None):
        raise AssertionError("the JSON path should be used")

    async def fix_async(self, output, diagnostics, **kwargs):
        return output  # a correção não corrige: o ITEM continua como estava


def _document(project: Path, **kwargs):
    from synesis_coder.modes.document_mode import process_document

    source = project.parent / "doc.txt"
    source.write_text(DOCUMENT, encoding="utf-8")
    out = project.parent / "saida.syn"
    client = FakeClient()
    process_document(project, "s1", source, out, chunk_size=3000, overlap=0, concurrent=1,
                     overwrite=True, client=client, **kwargs)
    return out, client


def test_extraction_phase_generates_only_its_fields_and_validates_up_to_it(project):
    out, client = _document(project, phase="extracao")
    text = out.read_text(encoding="utf-8")
    assert "trecho: A evidência importante aparece aqui, inteira." in text
    assert "categoria" not in text
    # o esquema pedido ao modelo não tem os campos das fases seguintes
    assert "categoria" not in str(client.schemas[0])


def test_the_extracted_project_compiles_until_the_phase_but_not_in_the_final_check(project):
    import synesis

    out, _ = _document(project, phase="extracao")
    (project.parent / "a.syn").write_text(out.read_text(encoding="utf-8"), encoding="utf-8")
    out.unlink()  # um .syn fora do INCLUDE é erro do compilador, e não é o que se testa aqui
    assert synesis.read_project(project).load(until_phase="extracao").success
    assert not synesis.read_project(project).load().success


def test_without_a_phase_the_same_output_is_rejected_for_the_missing_required_field(project):
    out, _ = _document(project)
    rejected = out.with_suffix(out.suffix + ".rejected")
    assert rejected.exists() and "trecho: A evidência" in rejected.read_text(encoding="utf-8")
    assert "trecho:" not in out.read_text(encoding="utf-8")


def test_a_phase_with_input_does_not_run_as_extraction(project):
    with pytest.raises(ValueError, match="has INPUT.*enriches existing ITEMs"):
        _document(project, phase="classificacao")


# --- revisão de 2026-12-15: R2 (edição concorrente), R3 (ocorrências), arquivo inteiro, BUNDLE --

def test_r2_a_file_edited_during_the_run_is_not_overwritten(project):
    """A edição humana feita enquanto o modelo responde sobrevive; a proposta fica guardada."""
    path = project.parent / "a.syn"
    human = ANN.replace("segunda evidência", "segunda evidência revista à mão")

    async def generate(messages, schema):
        path.write_text(human, encoding="utf-8")  # o pesquisador salva o arquivo no meio da execução
        return {"items": [{"categoria": "A"}]}

    result = run(project, generate)
    assert path.read_text(encoding="utf-8") == human          # a edição humana ficou
    assert result.filled == 0 and result.written == []
    assert len(result.conflicts) == 1
    proposal = result.conflicts[0][1]
    assert proposal.name == "a.syn.classificacao.proposed" and "categoria: A" in proposal.read_text(encoding="utf-8")
    assert "changed during the run" in result.report() and "Run the phase again" in result.report()


def test_r2_the_proposal_is_not_a_syn_file_the_compiler_would_read(project):
    import synesis

    path = project.parent / "a.syn"

    async def generate(messages, schema):
        path.write_text(ANN.replace("segunda", "outra"), encoding="utf-8")
        return {"items": [{"categoria": "A"}]}

    run(project, generate)
    assert synesis.read_project(project).load(until_phase="extracao").success


def test_r3_repeated_occurrences_of_a_field_are_all_kept():
    assembled = "ITEM @s1\n    categoria: A\n    justificativa: um\n    justificativa: dois\nEND ITEM\n"
    fields = ap.generated_fields(assembled)
    assert [name for name, _ in fields] == ["categoria", "justificativa", "justificativa"]
    ref = _ref("ITEM @s1\n    trecho: e\nEND ITEM\n")
    merged = "".join(ap.merge_fields(ref, fields))
    assert merged.index("justificativa: um") < merged.index("justificativa: dois")


def test_r3_replace_removes_every_occurrence_of_the_field():
    ref = _ref("ITEM @s1\n    trecho: e\n    justificativa: a\n    justificativa: b\nEND ITEM\n")
    out = "".join(ap.merge_fields(ref, [("justificativa", ["    justificativa: c\n"])], replace=True))
    assert "justificativa: a" not in out and "justificativa: b" not in out and "justificativa: c" in out


def test_the_rebuilt_file_must_not_introduce_a_new_error(project, monkeypatch):
    """Barreira do arquivo inteiro: um erro que só aparece no arquivo reconstruído impede a gravação."""
    before = (project.parent / "a.syn").read_bytes()
    monkeypatch.setattr(ap, "_introduced_errors", lambda *a: ["SYNESIS_E999: only in the rebuilt file"])
    result = run(project, fake([{"categoria": "A"}, {"categoria": "B"}]))
    assert (project.parent / "a.syn").read_bytes() == before
    assert result.filled == 0 and len(result.rejected) == 2
    assert "rebuilt file does not validate" in result.rejected[0][1]


def test_errors_already_in_the_file_do_not_block_the_phase(project):
    """O arquivo já tinha um erro (fora da fase): ele não conta como erro introduzido."""
    ctx = ap.restrict_to_phase(ctx_of(project), phase_of(project, "classificacao"))
    broken = ANN + "\nITEM @s1\n    trecho: terceira\n    categoria: Z\nEND ITEM\n"
    assert ap._introduced_errors(broken, broken, "a.syn", ctx) == []
    assert ap._introduced_errors(ANN, broken, "a.syn", ctx)  # e o mesmo erro, novo, conta


BUNDLE_TEMPLATE = """\
TEMPLATE t

ITEM FIELDS
    REQUIRED trecho
    REQUIRED BUNDLE relacao, justificativa
END ITEM FIELDS

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD relacao TYPE CHAIN
    SCOPE ITEM
    ARITY = 2
END FIELD

FIELD justificativa TYPE MEMO
    SCOPE ITEM
END FIELD
"""

BUNDLE_PROJECT = PROJECT.replace("FIELDS categoria, justificativa", "FIELDS relacao, justificativa")


@pytest.fixture
def bundle_project(tmp_path: Path) -> Path:
    (tmp_path / "t.synt").write_text(BUNDLE_TEMPLATE, encoding="utf-8")
    (tmp_path / "r.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "a.syn").write_text(ANN, encoding="utf-8")
    (tmp_path / "p.synp").write_text(BUNDLE_PROJECT, encoding="utf-8")
    return tmp_path / "p.synp"


def _pair(a, b, why):
    return {"relacao": [{"source": a, "relation": "__untyped__", "target": b}], "justificativa": why}


def test_a_bundle_with_two_occurrences_is_written_whole_and_in_order(bundle_project):
    import synesis

    answers = [{"bundles": [_pair("a", "b", "um"), _pair("c", "d", "dois")]}, {"bundles": [_pair("e", "f", "tres")]}]
    result = run(bundle_project, fake(answers))
    assert result.filled == 2 and not result.rejected
    text = (bundle_project.parent / "a.syn").read_text(encoding="utf-8")
    first = text.split("END ITEM")[0]  # SOURCE e o primeiro ITEM, até o seu END ITEM
    assert first.index("relacao: a -> b") < first.index("justificativa: um") < first.index("relacao: c -> d")
    assert synesis.read_project(bundle_project).load().success  # compilação final, sem --until-phase


def test_a_bundle_that_does_not_line_up_rejects_only_its_unit(bundle_project):
    broken = {"bundles": [_pair("a", "b", "um")]}
    result = run(bundle_project, fake([broken, {"bundles": [_pair("c", "d", "dois")]}]))
    assert result.filled == 2  # controle: dois pares completos passam

    (bundle_project.parent / "a.syn").write_text(ANN, encoding="utf-8")

    async def half(messages, schema):  # um par sem justificativa não chega ao montador como BUNDLE válido
        return {"items": [{"bundles": [{"relacao": [{"source": "x", "relation": "__untyped__", "target": "y"}],
                                         "justificativa": ""}]}]}

    result = run(bundle_project, half)
    assert result.filled == 0 and result.rejected


# --- 6.3: com --phase, a extração usa o modelo e a conexão da fase ---------------------

def test_extraction_with_a_phase_uses_the_phase_connection(project, monkeypatch):
    monkeypatch.setenv("SYNESIS_CODER_PHASE_EXTRACAO_MODEL", "modelo-da-extracao")
    monkeypatch.setenv("SYNESIS_CODER_PHASE_EXTRACAO_BACKEND", "openai")
    monkeypatch.setenv("SYNESIS_CODER_PHASE_EXTRACAO_API_URL", "http://homelab:18080")
    kwargs = ap.phase_client_kwargs(project, "extracao", None)
    assert kwargs["model"] == "modelo-da-extracao" and kwargs["backend"] == "openai"
    assert kwargs["api_url"] == "http://homelab:18080"


def test_the_model_option_still_wins_over_the_phase_variable(project, monkeypatch):
    monkeypatch.setenv("SYNESIS_CODER_PHASE_EXTRACAO_MODEL", "modelo-da-extracao")
    monkeypatch.setenv("SYNESIS_CODER_PHASE_EXTRACAO_BACKEND", "openai")
    assert ap.phase_client_kwargs(project, "extracao", "outro")["model"] == "outro"


def test_without_a_phase_only_the_model_option_is_passed(project):
    assert ap.phase_client_kwargs(project, None, "m") == {"model": "m"}


# --- prompt do enriquecimento: campo opcional (investigação do `condicao`, 2026-12-16) -------------------

def _messages(project, phase_name="classificacao"):
    files = ap._annotation_files(project)
    phase = phase_of(project, phase_name)
    restricted = ap.restrict_to_phase(ctx_of(project), phase)
    refs = ap.inventory(files, ctx_of(project), phase.fields("FIELDS"))
    units, _ = ap.select_units(refs, phase, required=["categoria"], overwrite=True)
    return ap.build_messages(units[0], ap.source_block(files, units[0].ref.bibref), phase, restricted), restricted


def test_the_enrichment_prompt_gets_the_null_contract_from_the_shared_builder(project):
    messages, _ = _messages(project)
    system = messages[0]["content"]
    assert "Omit OPTIONAL fields you have no content for" not in system
    assert "For an OPTIONAL field you have no content for, return null" in system


def test_the_optional_rule_is_generic_and_only_present_when_the_phase_has_optional_fields(project):
    messages, restricted = _messages(project)
    user = messages[1]["content"]
    assert ap.optional_fields(restricted) == ["justificativa"]
    assert ap.OPTIONAL_RULE in user
    # a regra não cita nenhum campo nem texto do template
    assert "justificativa" not in ap.OPTIONAL_RULE and "categoria" not in ap.OPTIONAL_RULE


def test_a_phase_with_only_required_fields_gets_no_optional_rule(project):
    text = (project.parent / "t.synt").read_text(encoding="utf-8").replace("OPTIONAL justificativa", "REQUIRED justificativa")
    (project.parent / "t.synt").write_text(text, encoding="utf-8")
    messages, restricted = _messages(project)
    assert ap.optional_fields(restricted) == []
    assert ap.OPTIONAL_RULE not in messages[1]["content"]


def test_the_prompt_change_bumps_the_algorithm_so_old_proposals_are_not_reused():
    assert ap.ALGORITHM == "enrich-2"
