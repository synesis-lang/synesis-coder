"""O coder lê o projeto como o compilador (revisão de 2026-12-09, `synesis.read_project`).

"Validado pelo coder" tem de equivaler a "aceito pelo Synesis": o que o compilador em disco
recusa, `load_project` também recusa, e nenhum arquivo incluído se perde.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import synesis

from synesis_coder.errors import ProjectLoadError, classify
from synesis_coder.project_loader import load_project, project_include_files

pytestmark = pytest.mark.skipif(not hasattr(synesis, "read_project"),
                                reason="synesis sem read_project (< 0.17)")

TEMPLATE = (
    "SOURCE FIELDS\n    OPTIONAL description\nEND SOURCE FIELDS\n"
    "FIELD description TYPE TEXT\n    SCOPE SOURCE\nEND FIELD\n"
    "ITEM FIELDS\n    REQUIRED code\nEND ITEM FIELDS\n"
    "FIELD code TYPE CODE\n    SCOPE ITEM\nEND FIELD\n"
    "ONTOLOGY FIELDS\n    REQUIRED definition\nEND ONTOLOGY FIELDS\n"
    "FIELD definition TYPE TEXT\n    SCOPE ONTOLOGY\nEND FIELD\n"
)
GOOD = "SOURCE @a1\nEND SOURCE\n\nITEM @a1\n    code: water\nEND ITEM\n"
BASE = ('PROJECT p\nTEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\n'
        'INCLUDE ANNOTATIONS "a.syn"\nINCLUDE ONTOLOGY "o.syno"\nEND PROJECT\n')


def _project(d: Path, body: str = BASE, template: str = TEMPLATE) -> Path:
    d.mkdir(parents=True, exist_ok=True)
    (d / "t.synt").write_text(template, encoding="utf-8")
    (d / "r.bib").write_text("@misc{a1,\n  title = {T}\n}\n", encoding="utf-8")
    (d / "a.syn").write_text(GOOD, encoding="utf-8")
    (d / "o.syno").write_text("ONTOLOGY water\n    definition: Access to water.\nEND ONTOLOGY\n", encoding="utf-8")
    synp = d / "p.synp"
    synp.write_text(body, encoding="utf-8")
    return synp


def test_template_rejected_on_disk_is_rejected_by_the_coder(tmp_path):
    bad = TEMPLATE + "FIELD code TYPE CODE\n    SCOPE ITEM\nEND FIELD\n"       # E069
    synp = _project(tmp_path, template=bad)
    assert not synesis.SynesisCompiler(synp).compile().success
    with pytest.raises(ValueError):
        load_project(synp)


def test_missing_include_is_refused(tmp_path):
    synp = _project(tmp_path, BASE.replace('"a.syn"', '"missing.syn"'))
    assert not synesis.SynesisCompiler(synp).compile().success
    with pytest.raises(ProjectLoadError) as ei:
        load_project(synp)
    assert classify(ei.value)["code"] == "C020"


def test_shared_ontologies_with_the_same_name_are_both_kept(tmp_path):
    for sub, concept in (("one", "water"), ("two", "energy")):
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "vocab.syno").write_text(
            f"ONTOLOGY {concept}\n    definition: {concept}.\nEND ONTOLOGY\n", encoding="utf-8")
    body = ('PROJECT p\nTEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\nINCLUDE ANNOTATIONS "a.syn"\n'
            'INCLUDE SHARED ONTOLOGY "../one/vocab.syno"\nINCLUDE SHARED ONTOLOGY "../two/vocab.syno"\nEND PROJECT\n')
    synp = _project(tmp_path / "proj", body)
    (synp.parent / "o.syno").unlink()                                      # só as compartilhadas
    assert synesis.SynesisCompiler(synp).compile().success
    onto = [i for i in project_include_files(synp) if i["type"] == "ONTOLOGY"]
    assert len({i["key"] for i in onto}) == 2                               # chaves únicas
    ctx = load_project(synp, load_ontology=True)
    assert {"water", "energy"} <= set(ctx.get("ontology_index") or {})


def test_commented_template_line_is_ignored(tmp_path):
    synp = _project(tmp_path, '# TEMPLATE "wrong.synt"\n' + BASE)
    ctx = load_project(synp)
    assert "code" in ctx["item_fields"]


def test_annotation_keys_are_the_compilers(tmp_path):
    synp = _project(tmp_path)
    ctx = load_project(synp)
    files = synesis.read_project(synp)
    assert set(ctx["annotation_contents"]) == set(files.annotation_contents)


# --- 2ª revisão: bibliografia ilegível e INCLUDE DATASET ------------------------------------


def test_unreadable_bibliography_is_refused(tmp_path):
    synp = _project(tmp_path)
    (tmp_path / "r.bib").write_bytes(b"@misc{a1,\n  title = {\xff\xfe}\n}\n")   # UTF-8 inválido
    assert not synesis.SynesisCompiler(synp).compile().success
    with pytest.raises(ProjectLoadError) as ei:
        load_project(synp)
    assert classify(ei.value)["code"] == "C020"


DS_TEMPLATE = (
    "SOURCE FIELDS\n    REQUIRED researcher_id ON DATASET \"meta.id\"\nEND SOURCE FIELDS\n"
    "FIELD researcher_id TYPE TEXT\n    SCOPE SOURCE\n    IDENTIFIES researcher\nEND FIELD\n"
    + TEMPLATE.split("END FIELD\n", 1)[1]
)


def _ds_project(d: Path, dataset_line: str, annotations: str) -> Path:
    synp = _project(d, template=DS_TEMPLATE)
    (d / "r.bib").unlink()
    (d / "a.syn").write_text(annotations, encoding="utf-8")
    (d / "records").mkdir()
    (d / "records" / "r1.toml").write_text('[meta]\nid = "rec-1"\n', encoding="utf-8")
    synp.write_text('PROJECT p\nTEMPLATE "t.synt"\n' + dataset_line
                    + 'INCLUDE ANNOTATIONS "a.syn"\nINCLUDE ONTOLOGY "o.syno"\nEND PROJECT\n',
                    encoding="utf-8")
    return synp


def test_dataset_accepted_on_disk_is_loaded_by_the_coder(tmp_path):
    synp = _ds_project(tmp_path, 'INCLUDE DATASET "records/r1.toml"\n',
                       "SOURCE @rec-1\nEND SOURCE\n\nITEM @rec-1\n    code: water\nEND ITEM\n")
    assert synesis.SynesisCompiler(synp).compile().success
    ctx = load_project(synp)
    assert ctx["dataset_index"] and "rec-1" in ctx["dataset_index"]


def test_missing_dataset_file_is_refused(tmp_path):
    synp = _ds_project(tmp_path, 'INCLUDE DATASET "records/absent.toml"\n', "")
    assert not synesis.SynesisCompiler(synp).compile().success
    with pytest.raises(ProjectLoadError) as ei:
        load_project(synp)
    assert classify(ei.value)["code"] == "C020"


def test_commented_dataset_include_is_ignored(tmp_path):
    synp = _ds_project(tmp_path, '# INCLUDE DATASET "old"\nINCLUDE DATASET "records/r1.toml"\n',
                       "SOURCE @rec-1\nEND SOURCE\n\nITEM @rec-1\n    code: water\nEND ITEM\n")
    (tmp_path / "old").mkdir()
    (tmp_path / "old" / "r0.toml").write_text('[meta]\nid = "rec-1"\n', encoding="utf-8")  # chave repetida
    assert synesis.SynesisCompiler(synp).compile().success
    ctx = load_project(synp)                       # antes: o coder lia a linha comentada e abortava
    assert "rec-1" in ctx["dataset_index"]
