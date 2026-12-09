"""Instantâneo das entradas (A7, REQ-FAS-24 da especificação SCHEMA).

(a) Os hashes são os dos bytes que a carga leu: tomados por `before_load` antes de
    `load_project`, não numa releitura depois dela.
(b) O conjunto de arquivos selecionados por cada INCLUDE é registrado: um arquivo
    novo (ou removido) entre a carga e a publicação conta como mudança. Antes, só os
    caminhos já conhecidos eram reconferidos, e um .syn novo passava sem ser visto.
"""

from __future__ import annotations

from pathlib import Path

from synesis_coder.ontology_publish import InputSnapshot, resolve_destination

TEMPLATE = """\
ITEM FIELDS
    REQUIRED trecho
END ITEM FIELDS

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

ONTOLOGY FIELDS
    REQUIRED definicao
END ONTOLOGY FIELDS

FIELD definicao TYPE TEXT
    SCOPE ONTOLOGY
END FIELD
"""
ITEM = "SOURCE @a1\nEND SOURCE\n\nITEM @a1\n    trecho: x\nEND ITEM\n"


def _project(root: Path) -> Path:
    (root / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (root / "r.bib").write_text("@article{a1, title={T}}\n", encoding="utf-8")
    (root / "anotacoes").mkdir()
    (root / "anotacoes" / "um.syn").write_text(ITEM, encoding="utf-8")
    (root / "o.syno").write_text("ONTOLOGY x\n    definicao: d\nEND ONTOLOGY\n", encoding="utf-8")
    synp = root / "p.synp"
    synp.write_text(
        'PROJECT p\nTEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\n'
        'INCLUDE ANNOTATIONS "anotacoes"\nINCLUDE ONTOLOGY "o.syno"\nEND PROJECT\n',
        encoding="utf-8",
    )
    return synp


def _snap(synp: Path, before=None) -> InputSnapshot:
    return InputSnapshot.take(synp, resolve_destination(synp, synp.parent / "o.syno"), before=before)


def test_nothing_changed(tmp_path):
    synp = _project(tmp_path)
    assert _snap(synp).changed() == (False, [])


def test_new_file_selected_by_folder_include_is_a_change(tmp_path):
    synp = _project(tmp_path)
    snap = _snap(synp)
    novo = tmp_path / "anotacoes" / "dois.syn"
    novo.write_text(ITEM, encoding="utf-8")
    dest_changed, others = snap.changed()
    assert dest_changed is False
    assert novo.resolve() in others


def test_removed_file_is_a_change(tmp_path):
    synp = _project(tmp_path)
    snap = _snap(synp)
    um = tmp_path / "anotacoes" / "um.syn"
    um.unlink()
    assert um.resolve() in snap.changed()[1]


def test_change_between_before_load_and_take_is_detected(tmp_path):
    synp = _project(tmp_path)
    before = InputSnapshot.before_load(synp)
    um = tmp_path / "anotacoes" / "um.syn"
    um.write_text(ITEM + "\n# editado depois da carga\n", encoding="utf-8")  # carga já leu a versão antiga
    snap = _snap(synp, before=before)
    assert um.resolve() in snap.changed()[1]


def test_without_before_the_same_change_would_be_missed(tmp_path):
    # O defeito corrigido: o hash tirado depois da carga é o do arquivo novo.
    synp = _project(tmp_path)
    um = tmp_path / "anotacoes" / "um.syn"
    um.write_text(ITEM + "\n# editado depois da carga\n", encoding="utf-8")
    assert _snap(synp).changed() == (False, [])


def test_destination_hash_is_taken_at_take_time(tmp_path):
    # A recuperação do manifesto pode gravar no destino entre before_load e take.
    synp = _project(tmp_path)
    before = InputSnapshot.before_load(synp)
    (tmp_path / "o.syno").write_text("ONTOLOGY x\n    definicao: recuperada\nEND ONTOLOGY\n",
                                     encoding="utf-8")
    assert _snap(synp, before=before).changed() == (False, [])
