"""SEP-0003 §5.2: manifesto e retomada das fases de anotação de enriquecimento.

Mesmo projeto mínimo de `test_annotation_phase.py` (duas fases; o enriquecimento é a
`classificacao`), modelo simulado.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from synesis_coder import annotation_phase as ap
from synesis_coder import manifest as mf
from synesis_coder.annotation_manifest import (
    APPLIED,
    COMPLETED,
    INTERRUPTED,
    PROPOSED,
    REJECTED,
    AnnotationManifest,
)
from tests.test_annotation_phase import ANN, ctx_of, fake, phase_of
from tests.test_annotation_phase import (
    project as project,  # noqa: F401  (fixture do mesmo projeto mínimo)
)

CONFIG = {"phase": "PHASE ANNOTATIONS classificacao", "algorithm": "enrich-2", "model": "fake"}


def run(project: Path, generate, *, manifest: AnnotationManifest | None, config=CONFIG, **kwargs):
    return asyncio.run(ap.run_enrichment(
        ctx_of(project), phase_of(project, "classificacao"), ap._annotation_files(project), generate,
        manifest=manifest, config=config, **kwargs))


def manifest_at(project: Path) -> AnnotationManifest:
    return AnnotationManifest.load(mf.manifest_path(project, "classificacao"), "classificacao")


def a_syn(project: Path) -> str:
    return (project.parent / "a.syn").read_text(encoding="utf-8")


# ruff: noqa: F811

# --- registro ----------------------------------------------------------------------------------

def test_a_completed_run_records_each_unit_as_applied_without_keeping_the_text(project):
    result = run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project))
    assert result.calls == 2 and result.resumed == 0
    saved = manifest_at(project)
    assert saved.status == COMPLETED and saved.counts() == {APPLIED: 2}
    assert all("fields" not in unit for unit in saved.units.values())  # já está no arquivo
    assert saved.path.name == "p.classificacao.manifest.json"


def test_the_manifest_never_stores_secrets(project):
    config = {**CONFIG, "api_key": "sk-segredo", "token": "t"}
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project), config=config)
    text = (project.parent / "p.classificacao.manifest.json").read_text(encoding="utf-8")
    assert "sk-segredo" not in text and '"token"' not in text


def test_the_manifest_has_the_unit_key_and_the_input_hash(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project))
    data = json.loads((project.parent / "p.classificacao.manifest.json").read_text(encoding="utf-8"))
    assert data["kind"] == "annotation-enrichment" and data["phase"] == "classificacao"
    assert all(key.startswith("s1#") and unit["input_hash"] for key, unit in data["units"].items())


# --- retomada ------------------------------------------------------------------------------------

def test_an_interrupted_run_loses_nothing_that_had_already_arrived(project):
    """O modelo cai na 2ª unidade; a 1ª já tinha passado pela barreira e fica guardada."""
    calls = {"n": 0}

    async def generate(messages, schema):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt  # Ctrl-C no meio da execução
        return {"items": [{"categoria": "A"}]}

    before = a_syn(project)
    with pytest.raises(KeyboardInterrupt):
        run(project, generate, manifest=manifest_at(project), concurrent=1)
    assert a_syn(project) == before  # nada foi gravado no arquivo
    saved = manifest_at(project)
    assert saved.status == INTERRUPTED and saved.counts() == {PROPOSED: 1}
    assert next(iter(saved.units.values()))["fields"]


def test_the_next_run_reuses_the_stored_proposal_without_calling_the_model(project):
    calls = {"n": 0}

    async def generate(messages, schema):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return {"items": [{"categoria": "A"}]}

    with pytest.raises(KeyboardInterrupt):
        run(project, generate, manifest=manifest_at(project), concurrent=1)

    again = fake([{"categoria": "B"}])  # só UMA resposta: a 1ª unidade não pode chamar o modelo
    result = run(project, again, manifest=manifest_at(project), concurrent=1)
    assert result.resumed == 1 and result.calls == 1 and len(again.calls) == 1
    assert result.interrupted_before and "resuming a run that did not finish" in result.report()
    text = a_syn(project)
    assert text.count("categoria: A") == 1 and text.count("categoria: B") == 1
    assert manifest_at(project).counts() == {APPLIED: 2}


def test_a_reused_proposal_still_passes_the_barrier(project):
    """O reuso não contorna a validação: uma proposta guardada que deixou de valer é rejeitada."""
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project), dry_run=True)
    # grava à mão uma proposta inválida (categoria fora do domínio) com a entrada certa
    manifest = manifest_at(project)
    probe = run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=None, dry_run=True)
    assert probe.candidates == 2
    refs = ap.inventory(ap._annotation_files(project), ctx_of(project), ["categoria", "justificativa"])
    units, _ = ap.select_units(refs, phase_of(project, "classificacao"), required=["categoria"])
    from synesis_coder.annotation_manifest import unit_hash, unit_key

    manifest.begin(CONFIG)
    for unit in units:
        digest = unit_hash(unit.inputs, unit.missing, ap.source_block(ap._annotation_files(project), unit.ref.bibref))
        manifest.record(unit_key(unit.ref.bibref, unit.ref.fingerprint), PROPOSED, digest,
                        fields=[("categoria", ["    categoria: Z\n"])])
    manifest.save()
    result = run(project, fake([]), manifest=manifest_at(project))
    assert result.calls == 0 and result.resumed == 2 and result.filled == 0
    assert "does not validate" in result.rejected[0][1] and "categoria: Z" not in a_syn(project)


def test_a_second_complete_run_has_nothing_to_do(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project))
    again = fake([])
    result = run(project, again, manifest=manifest_at(project))
    assert result.candidates == 0 and again.calls == [] and "nothing to do" in result.report()


def test_an_interrupted_run_that_finds_nothing_left_is_closed(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project))
    manifest = manifest_at(project)
    manifest.status = INTERRUPTED
    manifest.save()
    run(project, fake([]), manifest=manifest_at(project))
    assert manifest_at(project).status == COMPLETED


# --- configuração e entrada ----------------------------------------------------------------------

def test_stored_proposals_are_dropped_when_the_configuration_changes(project):
    async def boom(messages, schema):
        raise KeyboardInterrupt

    calls = {"n": 0}

    async def one_then_fail(messages, schema):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return {"items": [{"categoria": "A"}]}

    with pytest.raises(KeyboardInterrupt):
        run(project, one_then_fail, manifest=manifest_at(project), concurrent=1)
    other = {**CONFIG, "model": "outro-modelo"}
    generate = fake([{"categoria": "B"}, {"categoria": "B"}])
    result = run(project, generate, manifest=manifest_at(project), config=other, concurrent=1)
    assert result.stale == 1 and result.resumed == 0 and result.calls == 2
    assert "configuration changed" in result.report()


def test_an_edited_input_invalidates_the_stored_proposal(project):
    calls = {"n": 0}

    async def generate(messages, schema):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return {"items": [{"categoria": "A"}]}

    with pytest.raises(KeyboardInterrupt):
        run(project, generate, manifest=manifest_at(project), concurrent=1)
    # a evidência da 1ª unidade é um INPUT; mexer no SOURCE (contexto) muda a entrada de todas
    path = project.parent / "a.syn"
    path.write_text(path.read_text(encoding="utf-8").replace("SOURCE @s1\n", "SOURCE @s1\n    # nota\n", 1), encoding="utf-8")
    again = fake([{"categoria": "B"}, {"categoria": "B"}])
    result = run(project, again, manifest=manifest_at(project), concurrent=1)
    assert result.resumed == 0 and result.calls == 2


# --- rejeição lembrada -----------------------------------------------------------------------------

def test_a_rejected_unit_is_not_tried_again_with_the_same_input(project):
    first = run(project, fake([{"categoria": "Z"}, {"categoria": "B"}]), manifest=manifest_at(project))
    assert first.filled == 1 and len(first.rejected) == 1
    assert manifest_at(project).counts() == {APPLIED: 1, REJECTED: 1}

    again = fake([])  # nenhuma chamada deve acontecer
    second = run(project, again, manifest=manifest_at(project))
    assert again.calls == [] and second.skipped == 1 and second.calls == 0
    assert "--retry-rejected" in second.report()


def test_retry_rejected_calls_the_model_again(project):
    run(project, fake([{"categoria": "Z"}, {"categoria": "B"}]), manifest=manifest_at(project))
    retry = fake([{"categoria": "A"}])
    result = run(project, retry, manifest=manifest_at(project), retry_rejected=True)
    assert result.calls == 1 and result.filled == 1


def test_a_failed_model_call_is_not_remembered(project):
    """Falha de infraestrutura (timeout) não é rejeição de conteúdo: a próxima execução tenta."""
    run(project, fake([RuntimeError("timeout"), {"categoria": "B"}]), manifest=manifest_at(project), concurrent=1)
    assert manifest_at(project).counts() == {APPLIED: 1}
    again = fake([{"categoria": "A"}])
    result = run(project, again, manifest=manifest_at(project))
    assert result.calls == 1 and result.filled == 1


# --- conflito e dry-run ----------------------------------------------------------------------------

def _conflict(project: Path, human: str):
    path = project.parent / "a.syn"

    async def generate(messages, schema):
        path.write_text(human, encoding="utf-8")  # edição humana no meio da execução
        return {"items": [{"categoria": "A"}]}

    first = run(project, generate, manifest=manifest_at(project), concurrent=1)
    assert len(first.conflicts) == 1 and a_syn(project) == human
    assert manifest_at(project).counts() == {PROPOSED: 2}


def test_after_a_conflict_the_proposals_are_reused_on_the_current_file(project):
    """A edição humana não toca a evidência: as duas propostas guardadas valem, sem chamar o modelo."""
    human = ANN + "\n# revisado à mão\n"
    _conflict(project, human)

    again = fake([])  # as 2 propostas guardadas bastam: nenhuma chamada nova
    result = run(project, again, manifest=manifest_at(project))
    assert again.calls == [] and result.resumed == 2 and result.filled == 2
    assert "# revisado à mão" in a_syn(project) and a_syn(project).count("categoria: A") == 2


def test_after_a_conflict_an_edited_quotation_is_another_unit(project):
    """Citação editada é outra evidência (SEP §5.2): só essa unidade volta ao modelo."""
    _conflict(project, ANN.replace("segunda evidência", "segunda evidência revista à mão"))

    again = fake([{"categoria": "B"}])
    result = run(project, again, manifest=manifest_at(project))
    assert result.resumed == 1 and result.calls == 1 and result.filled == 2
    text = a_syn(project)
    assert "segunda evidência revista à mão" in text and text.count("categoria: A") == 1


def test_dry_run_reads_the_manifest_but_writes_nothing(project):
    run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=manifest_at(project))
    (project.parent / "a.syn").write_text(ANN, encoding="utf-8")  # volta ao estado anterior
    saved = (project.parent / "p.classificacao.manifest.json").read_bytes()
    preview = AnnotationManifest(path=None, phase="classificacao")
    result = run(project, fake([{"categoria": "A"}, {"categoria": "B"}]), manifest=preview, dry_run=True)
    assert result.written == [] and a_syn(project) == ANN
    assert (project.parent / "p.classificacao.manifest.json").read_bytes() == saved


# --- o comando -------------------------------------------------------------------------------------

def test_the_command_writes_the_manifest_beside_the_project_and_lists_the_last_run(project):
    asyncio.run(ap.run_annotation_phase(
        project, "classificacao", generate=fake([{"categoria": "A"}, {"categoria": "B"}])))
    assert (project.parent / "p.classificacao.manifest.json").is_file()
    from synesis_coder.modes.phase_mode import list_phases

    text = list_phases(project)
    assert "last    completed at" in text and "2 applied" in text


def test_the_command_dry_run_does_not_create_a_manifest(project):
    asyncio.run(ap.run_annotation_phase(
        project, "classificacao", dry_run=True, generate=fake([{"categoria": "A"}, {"categoria": "B"}])))
    assert not (project.parent / "p.classificacao.manifest.json").exists()


def test_the_command_resumes_after_an_interruption(project):
    calls = {"n": 0}

    async def generate(messages, schema):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return {"items": [{"categoria": "A"}]}

    with pytest.raises(KeyboardInterrupt):
        asyncio.run(ap.run_annotation_phase(project, "classificacao", concurrent=1, generate=generate))
    report = asyncio.run(ap.run_annotation_phase(
        project, "classificacao", concurrent=1, generate=fake([{"categoria": "B"}])))
    assert "resuming a run that did not finish" in report and "resumed 1" in report
