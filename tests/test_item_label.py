"""Rótulo do ITEM (`ITEM @ref AS rótulo`, SEP-0004): reconhecido e mantido, nunca criado pelo coder.

O mesmo texto, com ITEMs com e sem rótulo, passa por TODO leitor de linhas ITEM do coder. Os testes
não dependem de o compilador aceitar `AS`, exceto os do fim (`needs_as`), que compilam o rótulo.
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from click.testing import CliRunner
from synesis.ast.nodes import ItemNode

from synesis_coder import anchor_check, codebook, concept_index, evidence, item_structure, verify
from synesis_coder import annotation_phase as ap
from synesis_coder.anchor_check import NOT_FOUND, check_quotations, items_without_excerpt
from synesis_coder.block_assembler import count_item_blocks, dedupe_item_blocks, foreign_bibrefs
from synesis_coder.cli import main
from synesis_coder.excerpt_overlap import find_overlaps
from synesis_coder.modes import abstract_mode, critique_mode, normalize_mode
from synesis_coder.modes.incorporate_mode import process_incorporate
from synesis_coder.modes.refine_mode import _reassemble_syn, _refine_single_item, process_refine
from synesis_coder.phases import load_phase_plan
from synesis_coder.project_loader import load_project
from synesis_coder.quotation_check import QuotationCheck, quotation_problems
from synesis_coder.synonym_reuse import SynonymMap, swap_in_text
from synesis_coder.synr_io import SynrDocument, create_synr, parse_synr
from synesis_coder.token_usage import TokenUsage
from synesis_coder.validator import (
    _count_blocks,
    _extract_annotation_blocks,
    _extract_item_blocks,
    validate_and_fix,
)

needs_as = pytest.mark.skipif(
    "label" not in ItemNode.__dataclass_fields__, reason="this synesis does not accept `ITEM @ref AS label`")

PROJECT = """\
PROJECT p
    TEMPLATE "t.synt"
    INCLUDE BIBLIOGRAPHY "r.bib"
    INCLUDE ANNOTATIONS "a.syn"
END PROJECT
"""

TEMPLATE = """\
TEMPLATE t

SOURCE FIELDS
    OPTIONAL resumo
END SOURCE FIELDS

ITEM FIELDS
    REQUIRED trecho, codigo
END ITEM FIELDS

FIELD resumo TYPE TEXT
    SCOPE SOURCE
END FIELD

FIELD trecho TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD codigo TYPE CODE
    SCOPE ITEM
END FIELD
"""

BIB = """\
@article{s1,
  title = {T}, year = {2024},
  abstract = {Residents trust the operator. Costs rose after the second year.}
}
@article{s2,
  title = {U}, year = {2023},
  abstract = {Farmers asked for more meetings.}
}
"""

# Duas fontes com o mesmo rótulo (é permitido: ele é único por fonte), em caixas diferentes, `as`
# minúsculo e um comentário na linha. A citação do último ITEM não existe na fonte.
MIXED = """\
SOURCE @s1
    resumo: a
END SOURCE

ITEM @s1
    trecho: Residents trust the operator.
    codigo: confianca
END ITEM

ITEM @s1 AS q7k2
    trecho: Costs rose after the second year.
    codigo: custo
END ITEM

SOURCE @s2
    resumo: b
END SOURCE

ITEM @s2 as Q7K2  # conferido
    trecho: Farmers asked for more meetings.
    codigo: reuniao
END ITEM

ITEM @s2 AS outro-1_b
    trecho: Farmers loved every turbine.
    codigo: apoio
END ITEM
"""

HEADERS = ["ITEM @s1", "ITEM @s1 AS q7k2", "ITEM @s2 as Q7K2  # conferido", "ITEM @s2 AS outro-1_b"]
REFS = ["s1", "s1", "s2", "s2"]
CODES = ["confianca", "custo", "reuniao", "apoio"]
SOURCES = {"s1": "Residents trust the operator. Costs rose after the second year.",
           "s2": "Farmers asked for more meetings."}


def headers(text: str) -> list[str]:
    return [line for line in text.splitlines() if line.startswith("ITEM")]


def unlabelled(text: str) -> str:
    return re.sub(r"(?m)^(ITEM @\w+) .*$", r"\1", text)


def write_project(folder: Path, annotations: str = MIXED) -> Path:
    (folder / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (folder / "r.bib").write_text(BIB, encoding="utf-8")
    (folder / "a.syn").write_text(annotations, encoding="utf-8")
    (folder / "p.synp").write_text(PROJECT, encoding="utf-8")
    return folder / "p.synp"


@pytest.fixture
def project(tmp_path: Path) -> Path:
    return write_project(tmp_path)


@pytest.fixture
def ctx(project: Path) -> dict:
    """O contexto do template, sem as anotações: carrega com qualquer compilador."""
    return load_project(project, load_annotations=False)


# --- a linha ITEM -----------------------------------------------------------------------

LABELS = [
    ("ITEM @s1", None),
    ("ITEM @s1 AS q7k2", "q7k2"),
    ("ITEM @s1 as Q7K2", "Q7K2"),
    ("ITEM @s1  As\t9-a_b  ", "9-a_b"),
    ("ITEM @s1 AS as", "as"),
    ("ITEM @s1 AS q7k2 # nota", "q7k2"),
    ("ITEM @s1 AS q7k2#nota", "q7k2"),
    ("ITEM @s1 # AS q7k2", None),
    ("ITEM @s1#c", None),
    ("ITEM @s1#c AS q7k2", None),
]


# As três últimas o compilador recusa: aqui basta não tomar outro texto por rótulo.
@pytest.mark.parametrize("line, label", [
    *LABELS, ("ITEM @s1 AS", None), ("ITEM @s1 AS q.7", None), ("ITEM @s1\nAs moradoras disseram", None)])
def test_label_is_read_as_written(line, label):
    assert item_structure.item_label(line + "\n    trecho: x\nEND ITEM") == label


def test_the_original_label_replaces_whatever_the_model_wrote():
    two = "ITEM @s1 AS m1\n    trecho: AS q1\nEND ITEM\n\nITEM @s1 AS m2\n    trecho: y\nEND ITEM"
    assert headers(item_structure.with_item_label(two, None)) == ["ITEM @s1", "ITEM @s1"]
    kept = item_structure.with_item_label(two, "Q7K2")
    assert headers(kept) == ["ITEM @s1 AS Q7K2", "ITEM @s1"]  # em dois ITEMs seria E180
    assert "trecho: AS q1" in kept


@pytest.mark.parametrize("written, left", [
    (" AS a AS b", ""),
    (" AS a as b\tAs c", ""),
    (" AS a, AS b", ""),
    (" AS q.7 AS b", ""),
    (" AS a AS", ""),
    (" AS a AS b # AS c", " # AS c"),
    (" AS a#c", "#c"),
    (" AS a resto", " resto"),  # não é rótulo: fica, e o compilador recusa a linha
])
def test_no_label_is_left_when_the_model_writes_more_than_one(written, left):
    text = "ITEM @s1{}\n    trecho: x\nEND ITEM"
    assert item_structure.with_item_label(text.format(written), None) == text.format(left)
    assert headers(item_structure.with_item_label(text.format(written), "q7k2")) == [f"ITEM @s1 AS q7k2{left}"]


@pytest.mark.parametrize("closing, opening", [
    ("END ITEM ", "ITEM @s1"), ("end item\t", "item@s1"), ("ENDITEM", "ITEM @s1"),
    ("END ONTOLOGY ", "ITEM @s1"), ("end source  ", "item @s1")])
def test_an_item_opened_on_the_closing_line_goes_to_its_own_line(closing, opening):
    text = "ITEM @s1\n    trecho: a\n        END ITEM ITEM @s2 disse\n{}{}{}\n    trecho: b\nEND ITEM"
    assert item_structure.one_opening_per_line(text.format(closing, "", opening)) == text.format(
        closing.strip(), "\n\n", opening)  # a linha da citação fica como está


# --- todo leitor vê os ITEMs com e sem rótulo ---------------------------------------------

def _inventory(text, ctx):
    return ap.inventory({"a.syn": (Path("a.syn"), text)}, ctx, ["codigo"])


def _blocks(text):
    return [b for _, b in critique_mode._extract_item_blocks_with_bibrefs(text)]


READERS = {
    "anchor: contagem": lambda t, ctx: anchor_check.count_items(t),
    "anchor: citações": lambda t, ctx: [
        (r.bibref, r.status) for r in check_quotations(t, "", ["trecho"], SOURCES)],
    "fases: inventário": lambda t, ctx: [r.bibref for r in _inventory(t, ctx)],
    "synr": lambda t, ctx: [b for b, _ in create_synr(t, {}, []).item_revisions],
    "critique e refine": lambda t, ctx: [b for b, _ in critique_mode._extract_item_blocks_with_bibrefs(t)],
    "normalize": lambda t, ctx: [c[2] for c in normalize_mode._extract_codes_from_doc(
        SynrDocument(content=t), Path("a.syn"), {"codigo": "CODE"})],
    "codebook": lambda t, ctx: [i[0] for i in codebook._items({**ctx, "annotation_contents": {"a": t}})],
    "verify": lambda t, ctx: len(verify._ITEM_RE.findall(t)),
    "validator: ITEMs": lambda t, ctx: len(headers(_extract_item_blocks(t))),
    "validator: SOURCE e ITEMs": lambda t, ctx: len(headers(_extract_annotation_blocks(t))),
    "validator: perda de blocos": lambda t, ctx: _count_blocks(t)[0],
    "contagem de blocos": lambda t, ctx: count_item_blocks(t),
    "deduplicação": lambda t, ctx: count_item_blocks(dedupe_item_blocks(t + "\n" + t)[0]),
    "chaves trocadas": lambda t, ctx: sorted(foreign_bibrefs(t, "x")),
    "conceitos": lambda t, ctx: sorted(
        concept_index.concepts_from_item_blocks(_blocks(t), ctx["item_fields"])),
    "trecho do ITEM": lambda t, ctx: [evidence.item_quotation(b, ctx) for b in _blocks(t)],
    "trechos sobrepostos": lambda t, ctx: len(find_overlaps(t + "\n" + t, ["trecho"])),
}


@pytest.mark.parametrize("reader", READERS)
def test_every_reader_sees_the_same_items_with_and_without_labels(reader, ctx):
    read = READERS[reader]
    with_labels = read(MIXED, ctx)
    assert with_labels
    assert with_labels == read(unlabelled(MIXED), ctx)


def test_readers_report_the_source_not_the_label(ctx):
    assert [r.bibref for r in _inventory(MIXED, ctx)] == REFS
    assert [b for b, _ in create_synr(MIXED, {}, []).item_revisions] == REFS


# --- as outras grafias que o compilador aceita ----------------------------------------------

FORMS = {
    "item minúsculo": (r"^ITEM @", "item @"),
    "ITEM sem espaço": (r"^ITEM @", "ITEM@"),
    "fim minúsculo": (r"^END ITEM", "end item"),
    "fim sem espaço": (r"^END ITEM", "ENDITEM"),
    "fim com comentário": (r"^END ITEM", "END ITEM  # conferido"),
    "ITEM com comentário": (r"^ITEM @(\w+)$", r"ITEM @\1  # conferido"),
    "ITEM com comentário colado": (r"^ITEM @(\w+)$", r"ITEM @\1#c"),
}

# Os leitores que conferem ou reescrevem o arquivo de uma pessoa; os outros ficam com a grafia canônica.
CHECK_OR_REWRITE = ["anchor: contagem", "anchor: citações", "fases: inventário", "synr", "critique e refine",
                    "normalize", "trecho do ITEM"]


def written_as(form: str, text: str) -> str:
    pattern, replacement = FORMS[form]
    other = re.sub(pattern, replacement, text, flags=re.MULTILINE)
    assert other != text
    return other


@pytest.mark.parametrize("form", FORMS)
def test_the_compiler_accepts_the_form(tmp_path, form):
    path = write_project(tmp_path, written_as(form, unlabelled(MIXED)))
    linked = load_project(path)["result"].linked_project
    assert [len(linked.sources[ref].items) for ref in ("s1", "s2")] == [2, 2]


@pytest.mark.parametrize("form", FORMS)
def test_modes_that_check_or_rewrite_read_the_form(ctx, form):
    text = written_as(form, MIXED)
    for name in CHECK_OR_REWRITE:
        assert READERS[name](text, ctx) == READERS[name](MIXED, ctx), name


@pytest.mark.parametrize("form", FORMS)
def test_refine_touches_only_the_item_it_rewrites(ctx, form):
    text = written_as(form, MIXED)
    blocks = _blocks(text)
    results = [refine(block, ctx, FakeModel(VALUES, as_json=True)) for block in blocks]
    assert [r.improved for r in results] == [False, True, False, False]
    assert _reassemble_syn(text, results) == text.replace(blocks[1], results[1].final_block + "\n")
    assert item_structure.item_label(results[1].final_block) == "q7k2"


@pytest.mark.parametrize("items", [MIXED, unlabelled(MIXED)], ids=["com e sem rótulo", "sem rótulo"])
@pytest.mark.parametrize("form", FORMS)
def test_resume_keeps_the_records_written_in_the_form(tmp_path, form, items):
    text = written_as(form, items)
    (tmp_path / "annotations.syn").write_text(text, encoding="utf-8")
    assert abstract_mode.completed_bibrefs(tmp_path, per_reference=False) == {"s1", "s2"}
    assert "".join(chunk for _, chunk in abstract_mode._iter_records(text)) == text  # nada fica de fora
    (tmp_path / "s1.syn").write_text(written_as(form, items.split("SOURCE @s2")[0]), encoding="utf-8")
    assert "s1" in abstract_mode.completed_bibrefs(tmp_path, per_reference=True)


@pytest.mark.parametrize("form", FORMS)
def test_phase_fills_each_item_and_sends_only_its_source(ctx, form):
    text = written_as(form, MIXED)
    for ref, block in zip(_inventory(text, ctx), _blocks(text), strict=True):
        first, *_, last = block.splitlines(keepends=True)
        merged = ap.merge_fields(ref, {"nota": ["    nota: nova\n"]})
        assert (merged[0], merged[-2:]) == (first, ["    nota: nova\n", last])
    source = ap.source_block({"a.syn": (Path("a.syn"), text)}, "s1")
    assert source and source == text[:text.index("\n\n")]


def test_a_comment_glued_to_the_label_is_not_part_of_it(ctx):
    text = MIXED.replace("AS q7k2", "AS q7k2#nota")
    for name, read in READERS.items():
        assert read(text, ctx) == read(MIXED, ctx), name
    result = refine(_blocks(text)[1], ctx, FakeModel(VALUES, as_json=True))
    assert result.improved and headers(result.final_block) == ["ITEM @s1 AS q7k2"]


def test_an_item_line_inside_a_value_is_text(ctx):
    # Recuada, a linha é continuação do campo: não abre nem fecha um ITEM.
    text = MIXED.split("SOURCE @s2")[0].replace(
        "    trecho: Residents trust the operator.\n",
        "    trecho: Residents trust\n        item @s2 AS x\n        end item\n        the operator.\n")
    assert [r.bibref for r in _inventory(text, ctx)] == ["s1", "s1"]
    assert [b.count("codigo:") for b in _blocks(text)] == [1, 1]


# --- conferência de citações ------------------------------------------------------------

def test_invented_quotation_in_a_labelled_item_is_not_found():
    results = check_quotations(MIXED, BIB, ["trecho"])
    assert len(results) == 4
    assert [(r.bibref, r.excerpt) for r in results if r.status == NOT_FOUND] == [
        ("s2", "Farmers loved every turbine.")]


def test_comment_on_the_item_line_does_not_hide_the_item():
    text = "ITEM @s2  # conferido\n    trecho: Farmers loved every turbine.\nEND ITEM\n"
    assert [r.status for r in check_quotations(text, BIB, ["trecho"])] == [NOT_FOUND]


def test_labelled_item_without_quotation_is_counted():
    text = MIXED.replace("    trecho: Farmers loved every turbine.\n", "")
    assert items_without_excerpt(text, ["trecho"]) == 1


def test_anchor_command_fails_on_the_invented_quotation(project):
    # O comando não lê as anotações pelo compilador: vale para qualquer versão dele.
    report = project.parent / "anchor.json"
    result = CliRunner().invoke(main, ["anchor", str(project.parent / "a.syn"), "--project", str(project),
                                       "--strict", "--json", str(report)])
    data = json.loads(report.read_text(encoding="utf-8"))
    assert (data["items"], data["summary"][NOT_FOUND]) == (4, 1), result.output
    assert result.exit_code == 3
    assert "NOT verified." in result.output


def test_correction_loop_sees_the_quotation_of_a_labelled_item():
    problems = quotation_problems(MIXED, QuotationCheck(sources=SOURCES, fields=["trecho"]))
    assert [p.excerpt for p in problems] == ["Farmers loved every turbine."]


@pytest.mark.parametrize("close", ["END ITEM  # fim", ""])
def test_anchor_command_counts_items_not_closed_as_expected(project, close):
    annotations = project.parent / "a.syn"
    annotations.write_text(MIXED.replace("END ITEM", close, 1), encoding="utf-8")
    report = project.parent / "anchor.json"
    CliRunner().invoke(main, ["anchor", str(annotations), "--project", str(project), "--json", str(report)])
    assert json.loads(report.read_text(encoding="utf-8"))["items"] == 4


# --- fases ------------------------------------------------------------------------------

def test_enrichment_writes_inside_the_item_and_keeps_its_first_line(ctx):
    for ref, header in zip(_inventory(MIXED, ctx), HEADERS, strict=True):
        merged = ap.merge_fields(ref, {"nota": ["    nota: nova\n"]})
        assert merged[0] == header + "\n"
        assert merged[-2:] == ["    nota: nova\n", "END ITEM\n"]


# --- abstract --resume --------------------------------------------------------------------

LABELLED_RECORD = "SOURCE @s1\nEND SOURCE\n\nITEM @s1 AS q7k2\n    trecho: x\nEND ITEM\n"


def test_resume_keeps_a_record_whose_items_all_have_labels(tmp_path):
    (tmp_path / "s1.syn").write_text(LABELLED_RECORD, encoding="utf-8")
    assert abstract_mode.completed_bibrefs(tmp_path, per_reference=True) == {"s1"}


@pytest.mark.parametrize("summary", ["a", "a\n        item @s2 disse", "a\n        # ITEM @s1 AS q7k2"])
def test_resume_still_redoes_a_record_without_items(tmp_path, summary):
    (tmp_path / "s1.syn").write_text(f"SOURCE @s1\n    resumo: {summary}\nEND SOURCE\n", encoding="utf-8")
    assert abstract_mode.completed_bibrefs(tmp_path, per_reference=True) == set()


@pytest.mark.parametrize("header", [
    "ITEM @s1", "ITEM @s1 AS q7k2", "  ITEM @s1", "  ITEM @s1 AS q7k2", "ITEM\n@s1", "ITEM @s1 AS", "ITEM @s1 AS q.7"])
def test_resume_does_not_code_again_over_an_item_the_compiler_refuses(tmp_path, header):
    # O arquivo pode ser de uma pessoa: um erro nele, como o END ITEM esquecido, não autoriza gravar por cima.
    (tmp_path / "s1.syn").write_text(f"SOURCE @s1\nEND SOURCE\n\n{header}\n    trecho: x\n", encoding="utf-8")
    assert abstract_mode.completed_bibrefs(tmp_path, per_reference=True) == {"s1"}


# --- o que não muda com o rótulo -----------------------------------------------------------
# A leitura da SOURCE, e a da linha ITEM recuada na citação. Passam também na versão sem rótulos.

def resume(folder, monkeypatch, name, text, **mode):
    """`abstract --resume` só com a fonte s1 no --input, sobre um arquivo já escrito. Devolve a pasta e as fontes codificadas."""
    coded = []

    async def code(bibref, *args, **kwargs):
        coded.append(bibref)
        return bibref, f"SOURCE @{bibref}\nEND SOURCE\n\nITEM @{bibref}\n    trecho: x\n    codigo: y\nEND ITEM", True

    monkeypatch.setenv("SYNESIS_CODER_REPORT", "0")
    monkeypatch.setattr(abstract_mode, "_process_one_abstract", code)
    project = write_project(folder, unlabelled(MIXED))
    (folder / "in.bib").write_text(BIB.split("@article{s2")[0], encoding="utf-8")
    out = folder / "out"
    out.mkdir()
    (out / name).write_text(text, encoding="utf-8")
    abstract_mode.process_abstract(project, folder / "in.bib", out, cooldown=0, resume=True, client=FakeModel(), **mode)
    return out, coded


ITEM_S2 = "ITEM @s2\n    trecho: Farmers asked for more meetings.\n    codigo: reuniao\nEND ITEM\n"


def test_resume_leaves_alone_a_partition_with_another_spelling_of_source(tmp_path, monkeypatch):
    # Lida pela metade, a partição seria regravada sem o ITEM que vem antes da SOURCE.
    text = f"{ITEM_S2}\nsource @s2\n    resumo: b\nEND SOURCE\n"
    out, coded = resume(tmp_path, monkeypatch, "annotations_0002.syn", text, split_every=1)
    assert coded == ["s1"] and (out / "annotations_0001.syn").exists()
    assert (out / "annotations_0002.syn").read_text(encoding="utf-8") == text


def test_resume_does_not_code_again_a_source_before_another_spelling_of_source(tmp_path, monkeypatch):
    text = f"SOURCE @s1\n    resumo: a\nEND SOURCE\n\nsource @s2\n    resumo: b\nEND SOURCE\n\n{ITEM_S2}"
    out, coded = resume(tmp_path, monkeypatch, "annotations.syn", text)
    assert coded == [] and (out / "annotations.syn").read_text(encoding="utf-8") == text


@pytest.mark.parametrize("closing", ["  END ITEM", "        END ITEM"])
@pytest.mark.parametrize("label", ["", " AS q7k2"])
def test_quotation_is_read_from_an_indented_item(ctx, label, closing):
    item = f"  ITEM @s2{label}\n    codigo: reuniao\n    trecho: Farmers asked for more meetings.\n{closing}\n"
    block = f"\n# conferir\n{item}\n# fim\n"  # antes da abertura e depois do fechamento, não contam
    assert evidence.item_quotation(block, ctx) == "Farmers asked for more meetings."


@pytest.mark.parametrize("line", ["item @s2 disse", "ITEM @s2 disse", "end item"])
@pytest.mark.parametrize("opening, closing", [
    ("ITEM @s1", "END ITEM"), ("item @s1", "end item"), ("ITEM@s1 AS q7k2", "ENDITEM  # fim")])
def test_critic_receives_the_whole_quotation_marked(ctx, opening, closing, line):
    # Só a primeira linha abre o ITEM e só a última o fecha: a do meio é texto da citação.
    block = f"{opening}\n    trecho: Costs\n        {line}\n        rose.\n    codigo: custo\n{closing}\n"
    ctx = {**ctx, "bib_content": f"@article{{s1,\n  abstract = {{Before. Costs {line} rose. After.}}\n}}\n"}
    assert critique_mode._build_critique_source(block, "s1", ctx) == (
        f"Before. <target>Costs {line} rose.</target> After.", True)


def test_phase_refuses_two_items_with_the_same_quotation_even_with_different_labels(ctx):
    text = "".join(f"ITEM @s1 AS {label}\n    trecho: Costs rose.\nEND ITEM\n\n" for label in ("um", "dois"))
    phase = SimpleNamespace(fields={"FIELDS": ["codigo"], "INPUT": ["trecho"]}.get)
    units, refused = ap.select_units(_inventory(text, ctx), phase)
    assert units == [] and [r.ref.line for r in refused] == [1, 5]
    assert all("its quotation matches more than one ITEM" in r.reason for r in refused)


# --- modos que reescrevem um ITEM existente -------------------------------------------------

class FakeModel:
    """Crítico (nota alta para o código `custo`, baixa para o resto) e gerador (`rewrite`)."""

    model, backend, recorder = "fake", "openai", None

    def __init__(self, rewrite=None, as_json=False):
        self.rewrite, self.as_json, self.usage = rewrite, as_json, TokenUsage()

    def supports_json_schema(self):
        return self.as_json

    async def call_json_async(self, messages, schema, **kwargs):
        return self.rewrite

    async def call_async(self, messages, **kwargs):
        user = messages[-1]["content"]
        if "ITEM TO REVIEW" not in user:
            return self.rewrite
        bad = "codigo: custo" in user
        return f"# $divergence: {0.9 if bad else 0.05}\n# $reason: none"


class Scripted(FakeModel):
    """Dá as respostas na ordem: as notas do crítico ou as versões do gerador."""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    async def call_async(self, messages, **kwargs):
        return self.answers.pop(0)


def refine(block: str, ctx: dict, generator: FakeModel, critic: FakeModel | None = None):
    return asyncio.run(_refine_single_item(
        block, "s1", ctx, critic or FakeModel(), generator, asyncio.Semaphore(1),
        suspicion_threshold=0.2, max_iter=2, thinking_budget=0))


VALUES = {"items": [{"trecho": "Costs rose after the second year.", "codigo": ["preco"]}]}
NEW = "ITEM @s1{}\n    trecho: Costs rose after the second year.\n    codigo: preco\nEND ITEM"


@pytest.mark.parametrize("original", [" AS q7k2", " as Q7K2", ""])
@pytest.mark.parametrize("answer", [
    FakeModel(VALUES, as_json=True),
    FakeModel(NEW.format("")),
    FakeModel(NEW.format(" AS inventado")),
    FakeModel(NEW.format(" AS inventado AS outro")),
], ids=["json", "texto livre", "texto livre com rótulo do modelo", "texto livre com dois rótulos do modelo"])
def test_refine_keeps_the_label_of_the_item_and_never_creates_one(ctx, original, answer):
    block = f"ITEM @s1{original}\n    trecho: Costs rose after the second year.\n    codigo: custo\nEND ITEM\n"
    result = refine(block, ctx, answer)
    assert result.improved and "codigo: preco" in result.final_block
    assert headers(result.final_block) == ["ITEM @s1" + original.replace(" as ", " AS ")]


@pytest.mark.parametrize("keyword", ["item ", "ITEM"])
def test_refine_keeps_the_label_when_the_model_spells_the_line_differently(ctx, keyword):
    block = "ITEM @s1 AS q7k2\n    trecho: Costs rose after the second year.\n    codigo: custo\nEND ITEM"
    result = refine(block, ctx, FakeModel(NEW.format(" AS inventado").replace("ITEM ", keyword, 1)))
    assert result.improved and result.final_block.splitlines()[0] == f"{keyword}@s1 AS q7k2"


def test_refine_does_not_take_a_lost_label_for_progress(ctx):
    block = "ITEM @s1 AS q7k2\n    trecho: Costs rose after the second year.\n    codigo: custo\nEND ITEM"
    result = refine(block, ctx, FakeModel(block.replace(" AS q7k2", "")))
    assert not result.improved and result.final_block == block
    assert len(result.trace) == 1  # parou sem pedir ao crítico outra nota para o mesmo ITEM


LABELLED = "ITEM @s1 AS q7k2\n    trecho: Costs rose after the second year.\n    codigo: custo\nEND ITEM"
ONE = NEW.format("")
TWO = ONE + "\n\n" + ONE.replace("preco", "prazo")
# `END ITEM ITEM @s1`. O primeiro é `ITEM@s1` porque, depois de um `ITEM @s1`, o validator descarta o segundo:
# a versão que o refine mantém nem o tem.
SAME_LINE = ONE.replace("ITEM ", "ITEM", 1) + " " + ONE.replace("preco", "prazo")
AFTER_ONTOLOGY = SAME_LINE.replace("END ITEM ITEM", "END ITEM\nONTOLOGY x\nEND ONTOLOGY ITEM")


@pytest.mark.parametrize("block, versions, scores, warned", [
    (LABELLED, [TWO], ["0.9", "0.05"], True),
    (LABELLED, [TWO, ONE], ["0.9", "0.5", "?"], True),
    (LABELLED, [TWO, ONE], ["0.9", "0.5", "0.05"], False),
    (LABELLED, [TWO], ["0.9", "0.9"], False),
    (LABELLED, [TWO], ["0.9", "?"], False),
    (LABELLED, [ONE], ["0.9", "0.05"], False),
    (LABELLED.replace(" AS q7k2", ""), [TWO], ["0.9", "0.05"], False),
    (LABELLED.replace("END ITEM", ONE), [], ["0.05"], False),
    (LABELLED, [SAME_LINE], ["0.9", "0.05"], True),
    (LABELLED, [AFTER_ONTOLOGY], ["0.9", "0.05"], True),
    pytest.param(LABELLED, [SAME_LINE.replace("ITEM @s1", "ITEM @s1 AS inventado")], ["0.9", "0.05"], True,
                 marks=needs_as),
], ids=["dividida e mantida", "mantida, e a crítica da seguinte falha", "trocada por uma melhor",
        "descartada pela nota", "descartada sem nota", "não dividida", "sem rótulo", "original sem END ITEM",
        "dividida na mesma linha", "dividida na linha que fecha uma ONTOLOGY",
        "dividida na mesma linha, com rótulo do modelo"])
def test_refine_warns_when_the_version_it_keeps_splits_a_labelled_item(ctx, caplog, block, versions, scores, warned):
    critic = Scripted(*(f"# $divergence: {score}\n# $reason: none" for score in scores))
    generator = Scripted(*versions)
    with caplog.at_level("WARNING", logger="synesis_coder.modes.refine_mode"):
        result = refine(block, ctx, generator, critic)
    assert not generator.answers and not critic.answers  # o laço foi até onde o caso descreve
    assert [r.getMessage() for r in caplog.records if "in its place" in r.getMessage()] == [
        "ITEM @s1 AS q7k2: the new version has 2 ITEMs in its place — only the first keeps the label"] * warned
    if warned:
        assert headers(result.final_block.replace("ITEM@", "ITEM @")) == ["ITEM @s1 AS q7k2", "ITEM @s1"]


def test_incorporate_keeps_the_labels(tmp_path):
    synr = tmp_path / "a.synr"
    revisions = [None, {"divergence": "0.9", "codigo": "preco"}, None, {"divergence": "0.9", "codigo": "critica"}]
    synr.write_text(create_synr(MIXED, {"phase": "review"}, revisions).content, encoding="utf-8")
    process_incorporate(synr, output_path=tmp_path / "final.syn")
    final = (tmp_path / "final.syn").read_text(encoding="utf-8")
    assert headers(final) == HEADERS
    assert re.findall(r"codigo: (\w+)", final) == ["confianca", "preco", "reuniao", "critica"]


def test_normalize_keeps_the_labels(project, ctx, monkeypatch):
    monkeypatch.setattr(normalize_mode, "load_project", lambda path: ctx)
    monkeypatch.setattr(normalize_mode, "LLMClient", lambda model=None: FakeModel())
    normalize_mode.process_normalize([project.parent / "a.syn"], project_path=project,
                                     output_dir=project.parent / "out")
    assert headers(parse_synr(project.parent / "out" / "a.syn").content) == HEADERS


def test_synonym_replacement_keeps_the_labels(ctx):
    smap = SynonymMap(alternatives={}, resolve={"custo": "preco"}, ambiguous={}, known=frozenset({"preco"}))
    text, swaps = swap_in_text(MIXED, {**ctx, "synonym_map": smap})
    assert [s.preferred for s in swaps] == ["preco"]
    assert headers(text) == HEADERS


# --- o modelo não cria rótulo ---------------------------------------------------------------

@pytest.mark.parametrize("written", [" AS inventado", " AS inventado AS outro"])
def test_a_label_written_by_the_model_is_removed(ctx, written):
    # Com um compilador sem `AS` a linha seria erro de sintaxe; com `AS`, viraria um id da pessoa.
    text, ok = validate_and_fix(f"```synesis\n{NEW.format(written)}\n```", ctx, FakeModel())
    assert ok and text == NEW.format("")


# --- com um compilador que aceita `AS` ------------------------------------------------------

@needs_as
def test_the_compiler_reads_the_same_labels(tmp_path):
    for line, label in LABELS:
        path = write_project(tmp_path, f"SOURCE @s1\nEND SOURCE\n\n{line}\n    trecho: x\n    codigo: y\nEND ITEM\n")
        item, = load_project(path)["result"].linked_project.sources["s1"].items
        assert item.label == label, line


@needs_as
def test_refined_project_keeps_every_label_when_compiled(project, monkeypatch):
    from synesis_coder.modes import refine_mode

    clients = [FakeModel(), FakeModel(VALUES, as_json=True)]
    monkeypatch.setattr(refine_mode, "LLMClient", lambda **kwargs: clients.pop(0))
    process_refine(project.parent / "a.syn", output_path=project.parent / "a.syn", overwrite=True)
    linked = load_project(project)["result"].linked_project
    assert [i.label for ref in ("s1", "s2") for i in linked.sources[ref].items] == [
        None, "q7k2", "Q7K2", "outro-1_b"]
    assert "preco" in linked.code_usage and "custo" not in linked.code_usage


@needs_as
def test_incorporate_with_the_project_validates_labelled_items(project):
    synr = project.parent / "a.synr"
    revisions = [None, {"divergence": "0.9", "codigo": "preco"}, None, {"divergence": "0.9", "codigo": "a -> b"}]
    synr.write_text(create_synr(MIXED, {"phase": "review"}, revisions).content, encoding="utf-8")
    out = project.parent / "final.txt"
    summary = process_incorporate(synr, project_path=project, output_path=out)
    assert "Validation: with project" in summary
    assert headers(out.read_text(encoding="utf-8")) == HEADERS
    assert "codigo: preco" in out.read_text(encoding="utf-8")


@needs_as
def test_enrichment_phase_fills_labelled_and_unlabelled_items(project):
    (project.parent / "t.synt").write_text(
        TEMPLATE.replace("trecho, codigo", "trecho, categoria")
        .replace("FIELD codigo TYPE CODE\n    SCOPE ITEM", "FIELD categoria TYPE ENUMERATED\n    SCOPE ITEM\n"
                 "    VALUES\n        A: primeira\n        B: segunda\n    END VALUES"), encoding="utf-8")
    project.write_text(PROJECT.replace("END PROJECT", (
        "    PHASE ANNOTATIONS extracao\n        FIELDS resumo, trecho\n    END PHASE\n"
        "    PHASE ANNOTATIONS classificacao\n        FIELDS categoria\n        INPUT trecho\n    END PHASE\n"
        "END PROJECT")), encoding="utf-8")
    syn = project.parent / "a.syn"
    syn.write_text(re.sub(r"    codigo: .*\n", "", MIXED), encoding="utf-8")

    async def generate(messages, schema):
        return {"items": [{"categoria": "A"}]}

    def run():
        ctx = load_project(project, load_annotations=True, tolerate_annotation_errors=True, until_phase="extracao")
        return asyncio.run(ap.run_enrichment(
            ctx, load_phase_plan(project).find("classificacao"), ap._annotation_files(project), generate))

    first = run()
    assert (first.candidates, first.filled) == (4, 4), first.report()
    text = syn.read_text(encoding="utf-8")
    assert headers(text) == HEADERS and text.count("categoria: A") == 4
    assert run().candidates == 0
