"""`abstract --resume` only adds to the output files: the text that is already there stays byte for byte.

Each test runs the whole command (`process_abstract`) with a model that gives a fixed answer.
"""

from __future__ import annotations

import pytest
import synesis

from synesis_coder.modes import abstract_mode
from synesis_coder.token_usage import TokenUsage

TEMPLATE = """\
TEMPLATE t

SOURCE FIELDS
    REQUIRED summary
END SOURCE FIELDS

ITEM FIELDS
    REQUIRED quote, topic
END ITEM FIELDS

FIELD summary TYPE TEXT
    SCOPE SOURCE
END FIELD

FIELD quote TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD topic TYPE CODE
    SCOPE ITEM
END FIELD
"""
KEYS = ["s1", "s2", "S3"]
BIB = "".join(f"@article{{{k},\n  title = {{T}}, year = {{2024}},\n  abstract = {{Costs rose.}}\n}}\n" for k in KEYS)

SOURCE = "SOURCE @s1\n    summary: from a person\nEND SOURCE\n"
ITEM = "ITEM @s1\n    quote: Costs rose.\n    topic: trust\nEND ITEM\n"
ANNOTATED = SOURCE + "\n" + ITEM
FAILED = "# $status: failed\n# ERROR: no answer\n"

SHARED_FILE = pytest.mark.parametrize("name, options", [
    pytest.param("annotations.syn", {}, id="single"),
    pytest.param("annotations_0001.syn", {"split_every": 2}, id="split")])


class FakeModel:
    """`failing`: the keys it gives no answer for. `during`: what to do while it answers for a key."""

    model, backend, recorder = "fake", "openai", None

    def __init__(self, failing=(), during=None):
        self.usage, self.failing, self.during, self.asked = TokenUsage(), failing, during or {}, []

    def supports_json_schema(self):
        return True

    async def call_json_async(self, messages, schema, **kwargs):
        key = kwargs["context"][-1]
        self.asked.append(key)
        self.during.get(key, lambda: None)()
        if key in self.failing:
            raise RuntimeError("no answer")
        return {"source": {"summary": f"from the model {key}"}, "absence_reason": None,
                "items": [{"quote": "Costs rose.", "topic": ["new"]}]}


@pytest.fixture
def run(tmp_path, monkeypatch):
    """Runs the command on an output folder with the given files. Returns the keys it asked for and the files after it."""
    monkeypatch.setenv("SYNESIS_CODER_REPORT", "0")
    (tmp_path / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "r.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "p.synp").write_text(
        'PROJECT p\n    TEMPLATE "t.synt"\n    INCLUDE BIBLIOGRAPHY "r.bib"\nEND PROJECT\n', encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()

    def _run(files=None, model=None, **options):
        for name, text in (files or {}).items():
            (out / name).write_bytes(text.encode("utf-8"))
        model = model or FakeModel()
        abstract_mode.process_abstract(tmp_path / "p.synp", tmp_path / "r.bib", out, client=model, cooldown=0, **options)
        return model.asked, {path.name: path.read_bytes().decode("utf-8") for path in out.glob("*.syn")}

    _run.out = out
    return _run


def compiles(files):
    return not synesis.load(
        project_content='PROJECT p\n    TEMPLATE "t.synt"\nEND PROJECT\n', template_content=TEMPLATE,
        annotation_contents=files, bibliography_contents={"r": BIB}).has_errors()


@SHARED_FILE
@pytest.mark.parametrize("text, asked", [
    pytest.param(ANNOTATED, KEYS[1:], id="annotated"),
    pytest.param(ANNOTATED.replace("SOURCE @", "source @"), KEYS[1:], id="lower case"),
    pytest.param(ANNOTATED.replace("@s1", "@S1"), KEYS[1:], id="key in another case"),
    pytest.param(ANNOTATED.replace("SOURCE @", "source @").replace("@s1", "@S3"), KEYS[:2], id="capital in the .bib"),
    pytest.param(ITEM + "\n\n\n" + SOURCE, KEYS[1:], id="ITEM before its SOURCE"),
    pytest.param(ITEM.rstrip() + " " + SOURCE, KEYS[1:], id="on the line that closes another block"),
    pytest.param(ANNOTATED.replace("SOURCE @", "source @").replace("\n", "\r\n"), KEYS[1:], id="CRLF"),
    pytest.param("ONTOLOGY trust\nEND ONTOLOGY\n\n" + ANNOTATED, KEYS[1:], id="ONTOLOGY before the SOURCE"),
    pytest.param("ONTOLOGY trust\nEND ONTOLOGY\n", KEYS, id="only an ONTOLOGY"),
    pytest.param("# to discuss with the team", KEYS, id="only a comment, no line break"),
])
def test_the_text_in_the_file_stays_byte_for_byte(run, name, options, text, asked):
    coded, files = run({name: text}, resume=True, batch_size=1, **options)
    assert coded == asked
    assert files[name].startswith(text) and "SOURCE @s2" in files[name]
    assert "\r\n" not in text or "\n" not in files[name].replace("\r\n", "")  # the new records follow the file
    assert compiles(files)
    assert run(resume=True, **options) == ([], files)


@SHARED_FILE
@pytest.mark.parametrize("resume", [True, False])
def test_what_somebody_saves_during_the_run_stays(run, name, options, resume):
    def edit():
        path = run.out / name
        path.write_text("# checked\n" + path.read_text(encoding="utf-8"), encoding="utf-8")

    files = {name: ANNOTATED} if resume else {}
    _, files = run(files, FakeModel(during={"s2": edit}), resume=resume, batch_size=1, **options)
    assert files[name].startswith("# checked\nSOURCE @s1") and "SOURCE @s2" in files[name]


def test_per_reference_keeps_a_source_without_items(run):
    asked, files = run({"s1.syn": SOURCE}, FakeModel(failing=["s1"]), resume=True, per_reference=True)
    assert asked == KEYS and files["s1.syn"].startswith(SOURCE + "\n" + FAILED[:18])
    asked, files = run(resume=True, per_reference=True)  # the failure is in the file of the person now
    assert asked == ["s1"] and files["s1.syn"].startswith(SOURCE)
    assert run(resume=True, per_reference=True) == ([], files)


@pytest.mark.parametrize("name, asked", [
    pytest.param("S3.syn", KEYS[:2], id="the source of the file"), pytest.param("s1.syn", KEYS, id="another source")])
def test_per_reference_does_not_code_again_an_annotated_source_in_another_spelling(run, name, asked):
    text = ANNOTATED.replace("SOURCE @", "source @").replace("@s1", "@S3")
    coded, files = run({name: text}, resume=True, per_reference=True)
    assert coded == asked and files[name].startswith(text)


def test_per_reference_still_replaces_a_failed_record(run):
    _, files = run(model=FakeModel(failing=["s1"]), per_reference=True)
    assert files["s1.syn"].startswith(FAILED[:18])
    asked, files = run(resume=True, per_reference=True)
    assert asked == ["s1"] and "$status" not in files["s1.syn"] and compiles(files)


def test_per_reference_replaces_a_rejected_answer_with_two_sources(run):
    asked, files = run({"s1.syn": FAILED + ANNOTATED + "\n" + ANNOTATED}, resume=True, per_reference=True)
    assert asked == KEYS and "$status" not in files["s1.syn"] and compiles(files)


def test_per_reference_without_resume_still_writes_each_file_again(run):
    run(per_reference=True)
    asked, files = run(per_reference=True)
    assert asked == KEYS and compiles(files)


@pytest.mark.parametrize("text, asked", [
    pytest.param(FAILED + ANNOTATED + "\n" + ANNOTATED.replace("SOURCE @s1", "source @s2").replace("@s1", "@s2"),
                 ["s1", "S3"], id="another source after it"),
    pytest.param(SOURCE + "\n" + FAILED + ANNOTATED, KEYS, id="after a SOURCE without ITEM"),
    pytest.param(ANNOTATED.replace("    ", "\t\t\t\t") + "\n" + FAILED + ANNOTATED.replace("@s1", "@s2"), KEYS[1:],
                 id="after text with tabs"),
    pytest.param(FAILED + ITEM + "\n" + SOURCE, KEYS, id="ITEM before its SOURCE")])
def test_a_rejected_answer_does_not_count_as_annotated(run, text, asked):
    coded, files = run({"annotations.syn": text}, resume=True)
    assert coded == asked and files["annotations.syn"].startswith(text)


@SHARED_FILE
def test_overwrite_still_starts_from_an_empty_file(run, name, options):
    asked, files = run({name: ANNOTATED}, overwrite=True, batch_size=1, **options)
    assert asked == KEYS and "from a person" not in files[name] and compiles(files)
