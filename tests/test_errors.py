"""Erros estruturados (ponto 3 do Estudo_Coder_Nativo_para_Agentes)."""

from __future__ import annotations

import json

import click
import pytest
from click.testing import CliRunner

from synesis_coder import errors
from synesis_coder.cli import EXIT_CONFLICT, _batch_exit, _fail, _fail_code
from synesis_coder.manifest import ManifestConflict
from synesis_coder.ontology_publish import InputsChanged


@pytest.mark.parametrize("exc, code, exit_code", [
    (FileNotFoundError("x.bib"), "C002", 1),
    (EnvironmentError("ANTHROPIC_API_KEY not found"), "C005", 1),
    (ValueError("bad"), "C003", 1),
    (RuntimeError("boom"), "C004", 1),
    (KeyError("k"), "C001", 1),
    (InputsChanged("changed"), "C010", EXIT_CONFLICT),
    (ManifestConflict("dest"), "C011", EXIT_CONFLICT),
    (errors.ProjectPathError("Path `../a.syn` points outside the project folder (E075)"), "C075", 1),
    (errors.BudgetExceeded("budget"), "C040", 3),
])
def test_classify(exc, code, exit_code):
    err = errors.classify(exc)
    assert (err["code"], err["exit_code"]) == (code, exit_code)
    assert err["message"] == str(exc).strip("'") or err["message"] == str(exc)
    assert err["hint"]


def test_existing_exceptions_keep_their_base_classes():
    assert issubclass(InputsChanged, RuntimeError) and issubclass(InputsChanged, errors.CoderError)
    assert issubclass(ManifestConflict, RuntimeError)
    assert issubclass(errors.ProjectPathError, ValueError)


def test_unexpected_is_c001_whatever_the_type():
    assert errors.classify(ValueError("x"), unexpected=True)["code"] == "C001"


def _cmd(raise_exc=None, code=None):
    @click.command()
    @_batch_exit
    def cmd():
        if raise_exc is not None:
            try:
                raise raise_exc
            except Exception as exc:  # o padrão dos comandos da CLI
                _fail(exc)
        if code is not None:
            _fail_code(code, "no source text")
        click.echo("done")
    return cmd


def test_failure_writes_the_structured_error_to_json(tmp_path):
    out = tmp_path / "s.json"
    r = CliRunner().invoke(_cmd(raise_exc=InputsChanged("the .bib changed")), ["--json", str(out)])
    assert r.exit_code == EXIT_CONFLICT
    assert "Conflict: the .bib changed" in r.stderr  # mesma mensagem de antes no stderr
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["error"]["code"] == "C010" and data["error"]["exit_code"] == EXIT_CONFLICT


def test_failure_without_exception_has_its_own_code(tmp_path):
    out = tmp_path / "s.json"
    r = CliRunner().invoke(_cmd(code="C030"), ["--json", str(out)])
    assert r.exit_code == 1 and "Error: no source text" in r.stderr
    assert json.loads(out.read_text(encoding="utf-8"))["error"]["code"] == "C030"


def test_success_has_no_error(tmp_path):
    out = tmp_path / "s.json"
    r = CliRunner().invoke(_cmd(), ["--json", str(out)])
    assert r.exit_code == 0 and "error" not in json.loads(out.read_text(encoding="utf-8"))


def test_json_with_error_validates_against_the_schema(tmp_path):
    jsonschema = pytest.importorskip("jsonschema")
    from referencing import Registry, Resource

    from synesis_coder.json_schemas import all_schemas

    out = tmp_path / "s.json"
    CliRunner().invoke(_cmd(raise_exc=FileNotFoundError("missing.bib")), ["--json", str(out)])
    schemas = all_schemas()
    reg = Registry().with_resources((s["$id"], Resource.from_contents(s)) for s in schemas.values())
    jsonschema.Draft202012Validator(schemas["json-output"], registry=reg).validate(
        json.loads(out.read_text(encoding="utf-8")))


def test_project_outside_path_raises_the_typed_error(tmp_path):
    from synesis_coder.project_loader import load_project

    (tmp_path / "p").mkdir()
    synp = tmp_path / "p" / "p.synp"
    (tmp_path / "t.synt").write_text("ITEM FIELDS\n    REQUIRED a\nEND ITEM FIELDS\n", encoding="utf-8")
    synp.write_text('PROJECT p\nTEMPLATE "../t.synt"\nEND PROJECT\n', encoding="utf-8")
    with pytest.raises(errors.ProjectPathError) as ei:
        load_project(synp)
    assert "E075" in str(ei.value) and errors.classify(ei.value)["code"] == "C075"
