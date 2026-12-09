"""Achados do teste real com o face85 (2026-12-08), corrigidos na 0.16.0.

1. `load_project` descartava em silêncio TEMPLATE e INCLUDE fora da pasta do projeto,
   que o compilador recusa (E075): a carga seguia sem bibliografia nem anotações.
2. `synesis_coder.api` não carregava o `.env` do projeto (só a CLI o fazia).
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from synesis_coder import api
from synesis_coder.project_loader import load_project
from tests.test_input_snapshot import ITEM, TEMPLATE


def _proj(root: Path, synp_body: str) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    p = root / "p.synp"
    p.write_text(f"PROJECT p\n{synp_body}END PROJECT\n", encoding="utf-8")
    return p


def _files(root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    (root / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (root / "r.bib").write_text("@article{a1, title={T}}\n", encoding="utf-8")
    (root / "a.syn").write_text(ITEM, encoding="utf-8")


# --- 1. caminhos fora do projeto -------------------------------------------------------

def test_template_outside_the_project_is_an_error(tmp_path):
    _files(tmp_path)
    synp = _proj(tmp_path / "proj", 'TEMPLATE "../t.synt"\n')
    with pytest.raises(ValueError, match="E075"):
        load_project(synp)


def test_bibliography_and_annotations_outside_are_errors(tmp_path):
    _files(tmp_path)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    synp = _proj(proj, 'TEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "../r.bib"\n'
                       'INCLUDE ANNOTATIONS "../a.syn"\n')
    with pytest.raises(ValueError) as exc:
        load_project(synp)
    msg = str(exc.value)
    assert "`../r.bib`" in msg and "`../a.syn`" in msg and "E075" in msg


def test_shared_ontology_outside_is_allowed(tmp_path):
    _files(tmp_path / "proj")
    (tmp_path / "comum.syno").write_text("ONTOLOGY x\n    definicao: d\nEND ONTOLOGY\n", encoding="utf-8")
    synp = _proj(tmp_path / "proj", 'TEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\n'
                                     'INCLUDE ANNOTATIONS "a.syn"\nINCLUDE SHARED ONTOLOGY "../comum.syno"\n')
    ctx = load_project(synp)
    assert ctx["bib_content"]


def test_empty_annotation_folder_is_not_an_error(tmp_path):
    # Projeto novo: a pasta de anotações ainda está vazia.
    root = tmp_path / "proj"
    _files(root)
    (root / "a.syn").unlink()
    (root / "anotacoes").mkdir()
    synp = _proj(root, 'TEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\n'
                       'INCLUDE ANNOTATIONS "anotacoes"\n')
    load_project(synp, load_annotations=True)


# --- 2. .env do projeto pela API -----------------------------------------------------

@pytest.fixture
def clean_env(monkeypatch):
    for k in ("SYNESIS_CODER_X_TEST", "SYNESIS_CODER_Y_TEST", "SYNESIS_CODER_ENV_FILE"):
        monkeypatch.delenv(k, raising=False)
    yield
    for k in ("SYNESIS_CODER_X_TEST", "SYNESIS_CODER_Y_TEST"):
        os.environ.pop(k, None)


def test_load_project_env_from_project_folder(tmp_path, clean_env):
    synp = _proj(tmp_path, "")
    (tmp_path / ".env").write_text("SYNESIS_CODER_X_TEST=from-project\n", encoding="utf-8")
    assert api.load_project_env(synp) == tmp_path / ".env"
    assert os.environ["SYNESIS_CODER_X_TEST"] == "from-project"


def test_environment_wins_over_project_env(tmp_path, clean_env, monkeypatch):
    synp = _proj(tmp_path, "")
    (tmp_path / ".env").write_text("SYNESIS_CODER_X_TEST=from-project\n", encoding="utf-8")
    monkeypatch.setenv("SYNESIS_CODER_X_TEST", "from-env")
    api.load_project_env(synp)
    assert os.environ["SYNESIS_CODER_X_TEST"] == "from-env"


def test_env_found_in_a_parent_folder_and_defaults_file(tmp_path, clean_env, monkeypatch):
    (tmp_path / ".env").write_text("SYNESIS_CODER_X_TEST=from-parent\n", encoding="utf-8")
    defaults = tmp_path / "defaults.env"
    defaults.write_text("SYNESIS_CODER_Y_TEST=from-defaults\nSYNESIS_CODER_X_TEST=ignored\n", encoding="utf-8")
    monkeypatch.setenv("SYNESIS_CODER_ENV_FILE", str(defaults))
    synp = _proj(tmp_path / "a" / "b", "")
    assert api.load_project_env(synp) == tmp_path / ".env"
    assert os.environ["SYNESIS_CODER_X_TEST"] == "from-parent"   # o do projeto vem antes
    assert os.environ["SYNESIS_CODER_Y_TEST"] == "from-defaults"


def test_no_env_returns_none(tmp_path, clean_env):
    synp = _proj(tmp_path / "x", "")
    found = api.load_project_env(synp)
    assert found is None or found.parent in tmp_path.parents  # pode existir um .env acima de tmp
