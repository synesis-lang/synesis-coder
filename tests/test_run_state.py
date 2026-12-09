"""Relatório por tarefa e comando status (A8, 0.16.0)."""

from __future__ import annotations

import json
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from synesis_coder import run_state
from synesis_coder.run_state import RunReport, read_run, status, summary_line

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")


@pytest.fixture
def enabled(monkeypatch, tmp_path):
    """Liga o relatório e o desvia para tmp (nunca escreve nos projetos reais)."""
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    base = tmp_path / "runs"
    monkeypatch.setattr(run_state, "runs_dir", lambda project_path: base)
    return base


def _synp(tmp_path) -> Path:
    p = tmp_path / "p.synp"
    p.write_text("PROJECT p\nEND PROJECT\n", encoding="utf-8")
    return p


# --- gravação -----------------------------------------------------------------------

def test_disabled_writes_nothing_but_keeps_summary(monkeypatch, tmp_path):
    monkeypatch.setenv(run_state.REPORT_ENV, "0")
    rep = RunReport.start(_synp(tmp_path), "abstract", ["a", "b"])
    rep.record("a", structure="accepted")
    summary = rep.finish()
    assert rep.enabled is False and not list(tmp_path.glob("*.runs"))
    assert run_state.LAST_SUMMARY is summary and summary["tasks_recorded"] == 1


def test_records_and_summary(enabled, tmp_path):
    rep = RunReport.start(_synp(tmp_path), "abstract", ["a", "b", "c", "d"], model="m")
    rep.record("a", structure="accepted", items=2, output=tmp_path / "a.syn")
    rep.record("b", structure="accepted", items=0, absence="only a call for papers")
    rep.record("c", execution="failed", structure="rejected")
    summary = rep.finish()

    lines = (rep.run_dir / run_state.UNITS).read_text(encoding="utf-8").splitlines()
    header = json.loads(lines[0])
    assert header["type"] == "run" and header["expected"] == ["a", "b", "c", "d"]
    assert header["schema_version"] == run_state.SCHEMA_VERSION
    assert len(lines) == 4
    assert summary["not_recorded"] == ["d"]           # esperada sem linha: não avaliada
    assert summary["pending"] == ["c"]                # ausência não é pendência
    assert summary["absences"] == 1
    assert summary["evaluation"]["structure"] == {"accepted": 2, "rejected": 1}
    assert summary["evaluation"]["anchoring"] == {"not_evaluated": 3}
    assert json.loads((rep.run_dir / run_state.SUMMARY).read_text(encoding="utf-8"))["pending"] == ["c"]
    assert "accepted 2 | absences 1 | pending 1 | failed 1" in summary_line(summary)


def test_inconclusive_is_pending(enabled, tmp_path):
    rep = RunReport.start(_synp(tmp_path), "critique", ["x#1"])
    rec = rep.record("x#1", interpretation="inconclusive")
    assert rec["queue"] == "pending"


def test_only_json_files_are_written(enabled, tmp_path):
    rep = RunReport.start(_synp(tmp_path), "abstract", ["a"])
    rep.record("a", structure="accepted")
    rep.finish()
    assert {p.suffix for p in rep.run_dir.iterdir()} == {".jsonl", ".json"}


# --- leitura -------------------------------------------------------------------------

def test_read_run_tolerates_truncated_tail(enabled, tmp_path):
    rep = RunReport.start(_synp(tmp_path), "abstract", ["a", "b"])
    rep.record("a", structure="accepted")
    with open(rep.run_dir / run_state.UNITS, "a", encoding="utf-8") as fh:
        fh.write('{"type": "task", "task": "b", "exec')  # interrompida no meio
    data = read_run(rep.run_dir)
    assert data["summary"]["truncated_tail"] is True
    assert data["summary"]["not_recorded"] == ["b"]


def test_status_picks_last_run_and_shows_divergences(enabled, tmp_path):
    synp = _synp(tmp_path)
    first = RunReport.start(synp, "abstract", ["a"])
    first.record("a", structure="accepted")
    first.finish()
    second = RunReport.start(synp, "abstract", ["a"])
    second.record("a", structure="accepted", output=tmp_path / "gone.syn")
    second.finish()
    s = status(synp)
    assert s["run_id"] == second.header["run_id"]
    assert s["divergences"] == [str(tmp_path / "gone.syn")]
    assert status(synp, first.header["run_id"])["run_id"] == first.header["run_id"]


def test_status_without_runs_raises(enabled, tmp_path):
    with pytest.raises(FileNotFoundError):
        status(_synp(tmp_path))


# --- comando status -------------------------------------------------------------------

def test_cli_status_text_and_json(enabled, tmp_path):
    from synesis_coder.cli import main

    synp = _synp(tmp_path)
    rep = RunReport.start(synp, "abstract", ["a", "b"])
    rep.record("a", execution="failed", structure="rejected")
    rep.finish()

    r = CliRunner().invoke(main, ["status", str(synp)])
    assert r.exit_code == 0, r.output
    assert "Pending: a" in r.stdout and "Not recorded" in r.stdout

    r = CliRunner().invoke(main, ["status", str(synp), "--json"])
    assert r.exit_code == 0
    data = json.loads(r.stdout)
    assert data["pending"] == ["a"] and data["not_recorded"] == ["b"]


def test_cli_status_without_runs_exits_1(enabled, tmp_path):
    from synesis_coder.cli import main

    r = CliRunner().invoke(main, ["status", str(_synp(tmp_path))])
    assert r.exit_code == 1 and "No run report" in r.stderr


# --- integração com os modos --------------------------------------------------------------

def test_critique_records_one_line_per_item(enabled, tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.modes import critique_mode

    syn = tmp_path / "c.syn"
    syn.write_text(textwrap.dedent("""\
        ITEM @abdin2024
            text: a
        END ITEM

        ITEM @abdin2024
            text: b
        END ITEM

        ITEM @abdin2024
            text: c
        END ITEM
        """), encoding="utf-8")

    answers = [RuntimeError("down"), "# $divergence: 0.05", "# $divergence: 0.80"]

    class _Critic:
        model, backend = "critic-m", "anthropic"

        def __init__(self):
            self.usage = MagicMock()
            self.usage.summary_line.return_value = "tokens: -"

        async def call_async(self, messages, **kw):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

    with patch.object(critique_mode, "LLMClient", return_value=_Critic()), \
         patch.object(critique_mode, "runtime_banner"):
        critique_mode.process_critique(syn_path=syn, project_path=PROJECT_SOCIAL, concurrent=1)

    data = read_run(run_state.list_runs(PROJECT_SOCIAL)[-1])
    states = {r["task"]: r["evaluation"]["interpretation"] for r in data["records"]}
    assert states == {"abdin2024#1": "inconclusive", "abdin2024#2": "accepted",
                      "abdin2024#3": "rejected"}
    assert data["records"][0]["judged_by"] == {"interpretation": "critic:critic-m"}


def test_document_records_one_line_per_chunk(enabled, tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.modes import document_mode as dm

    good = "ITEM @abdin2024\n    text: ok\nEND ITEM"

    async def fake(bibref, chunk, idx, total, ctx, client, semaphore):
        return idx, ([good] if idx == 0 else []), idx == 0

    async def source(*a, **k):
        return "SOURCE @abdin2024\nEND SOURCE"

    doc = tmp_path / "d.txt"
    doc.write_text("\n\n".join("P. " + "w " * 150 for _ in range(4)), encoding="utf-8")
    client = MagicMock()
    client.recorder = None
    client.usage.summary_line.return_value = "tokens: -"
    with patch.object(dm, "_process_chunk", fake), patch.object(dm, "_generate_source_block", source), \
         patch.object(dm, "runtime_banner"):
        dm.process_document(PROJECT_SOCIAL, "abdin2024", doc, tmp_path / "d.syn", chunk_size=400,
                            overlap=0, concurrent=1, client=client)

    data = read_run(run_state.list_runs(PROJECT_SOCIAL)[-1])
    recs = {r["task"]: r for r in data["records"]}
    assert recs["abdin2024#chunk1"]["evaluation"]["structure"] == "accepted"
    assert all(r["execution"] == "failed" for t, r in recs.items() if t != "abdin2024#chunk1")
    assert data["summary"]["not_recorded"] == []


def test_folder_include_ignores_the_report(enabled, tmp_path):
    # O compilador lê pastas de INCLUDE recursivamente: o relatório só tem .jsonl e
    # .json, então um INCLUDE que cubra a pasta dele compila igual.
    from synesis_coder.project_loader import load_project
    from tests.test_input_snapshot import _project

    synp = _project(tmp_path)
    before = load_project(synp, load_annotations=True)
    rep = RunReport.start(synp, "abstract", ["a1"], report_dir=tmp_path / "anotacoes" / "p.runs")
    rep.record("a1", structure="accepted", output=tmp_path / "anotacoes" / "um.syn")
    rep.finish()
    after = load_project(synp, load_annotations=True)
    assert after["code_index"] == before["code_index"]
    assert len(after["annotation_contents"]) == len(before["annotation_contents"])


# --- progresso para agentes (ponto 5) ------------------------------------------------------

def test_progress_is_readable_while_the_run_is_open(tmp_path, monkeypatch):
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a", "b"])
    assert run_state.CURRENT_RUN_DIR == rep.run_dir
    rep.record("a", structure="accepted")
    mid = run_state.status(run_dir=rep.run_dir)
    assert mid["in_progress"] is True and mid["tasks_recorded"] == 1 and mid["not_recorded"] == ["b"]
    rep.record("b", structure="accepted")
    rep.finish()
    assert run_state.CURRENT_RUN_DIR is None
    end = run_state.status(tmp_path / "p.synp")
    assert end["in_progress"] is False and end["tasks_recorded"] == 2


def test_status_reads_a_report_folder_given_directly(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from synesis_coder.cli import main

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"], report_dir=tmp_path / "elsewhere")
    rep.record("a", structure="accepted")
    (tmp_path / "p.synp").write_text("PROJECT p\nEND PROJECT\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["status", str(tmp_path / "p.synp"), "--run-dir", str(rep.run_dir)])
    assert r.exit_code == 0 and "in progress" in r.stdout
