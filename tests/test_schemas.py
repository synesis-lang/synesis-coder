"""Esquemas publicados (ponto 2 do Estudo_Coder_Nativo_para_Agentes): saídas reais validam."""

from __future__ import annotations

import json

import pytest

jsonschema = pytest.importorskip("jsonschema")
referencing = pytest.importorskip("referencing")

from click.testing import CliRunner  # noqa: E402
from referencing import Registry, Resource  # noqa: E402

from synesis_coder import api, run_state  # noqa: E402
from synesis_coder.json_schemas import SCHEMA_NAMES, all_schemas  # noqa: E402


def _validator(name):
    schemas = all_schemas()
    registry = Registry().with_resources(
        (s["$id"], Resource.from_contents(s)) for s in schemas.values()
    )
    return jsonschema.Draft202012Validator(schemas[name], registry=registry)


def test_every_schema_is_a_valid_draft_2020_12_schema():
    for name, s in all_schemas().items():
        jsonschema.Draft202012Validator.check_schema(s)
        assert s["$id"].endswith(f"{name}.schema.json")
    assert set(api.SCHEMA_NAMES) == set(SCHEMA_NAMES)
    assert api.get_schema("summary")["title"].startswith("synesis-coder run summary")


def _run(tmp_path, monkeypatch):
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a", "b", "c"], model="m")
    rep.record("a", structure="accepted", output=tmp_path / "a.syn", items=2)
    rep.record("b", execution="failed", note="LLM call failed")
    rep.record("c", structure="accepted", absence="nothing to annotate", items=0,
               interpretation="rejected", judged_by={"interpretation": "critic:x"})
    summary = rep.finish(extra={"usage": {"generator": {"input_tokens": 10, "output_tokens": 2}}})
    return rep, summary


def test_report_lines_and_summary_validate(tmp_path, monkeypatch):
    rep, summary = _run(tmp_path, monkeypatch)
    unit = _validator("unit")
    lines = (rep.run_dir / run_state.UNITS).read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4
    for line in lines:
        unit.validate(json.loads(line))
    _validator("summary").validate(summary)
    _validator("summary").validate(json.loads((rep.run_dir / run_state.SUMMARY).read_text(encoding="utf-8")))
    _validator("json-output").validate(summary)


def test_status_output_validates(tmp_path, monkeypatch):
    _run(tmp_path, monkeypatch)
    _validator("summary").validate(run_state.status(tmp_path / "p.synp"))


def test_invalid_lines_are_rejected():
    unit = _validator("unit")
    with pytest.raises(jsonschema.ValidationError):
        unit.validate({"type": "task", "task": "a", "execution": "completed", "queue": "maybe",
                       "evaluation": {"structure": "accepted", "anchoring": "not_evaluated",
                                      "interpretation": "not_evaluated", "coverage": "not_evaluated"},
                       "at": "x"})
    with pytest.raises(jsonschema.ValidationError):
        _validator("error").validate({"code": "E075", "message": "x"})  # erros do coder usam o prefixo C


def test_json_output_accepts_an_error_object():
    _validator("json-output").validate({"error": {"code": "C001", "message": "boom", "hint": None, "exit_code": 1}})


def test_cli_prints_the_schema():
    from synesis_coder.cli import main

    res = CliRunner().invoke(main, ["schema", "unit"])
    assert res.exit_code == 0
    assert json.loads(res.stdout)["title"].startswith("synesis-coder run report line")
