"""`abstract --per-reference` and `dataset` never write over a file that holds another source.

Each test runs the whole command (`process_abstract`, `process_dataset`) with a model that gives a fixed answer.
"""

from __future__ import annotations

import pytest

from synesis_coder import run_state
from synesis_coder.modes.abstract_mode import process_abstract
from synesis_coder.modes.dataset_mode import process_dataset
from synesis_coder.safe_paths import owned_by_other
from synesis_coder.token_usage import TokenUsage

TEMPLATE = """\
TEMPLATE t

SOURCE FIELDS
    REQUIRED summary
    OPTIONAL rid{origin}
END SOURCE FIELDS

ITEM FIELDS
    REQUIRED quote, topic
END ITEM FIELDS

FIELD summary TYPE TEXT
    SCOPE SOURCE
END FIELD

FIELD rid TYPE TEXT
    SCOPE SOURCE
    IDENTIFIES document
END FIELD

FIELD quote TYPE QUOTATION
    SCOPE ITEM
END FIELD

FIELD topic TYPE CODE
    SCOPE ITEM
END FIELD
"""
PROJECT = 'PROJECT p\n    TEMPLATE "t.synt"\n    INCLUDE {include}\nEND PROJECT\n'
KEYS = ["s1", "s2", "s3"]
BIB = "".join(f"@article{{{k},\n  title = {{T}}, year = {{2024}},\n  abstract = {{Costs rose.}}\n}}\n" for k in KEYS)

SOURCE = "SOURCE @s1\n    summary: from a person\nEND SOURCE\n"
ITEM = "ITEM @s1\n    quote: Costs rose.\n    topic: trust\nEND ITEM\n"
OWN = SOURCE + "\n" + ITEM
OTHER = OWN.replace("@s1", "@s2")
FAILED = "# $status: failed\n# ERROR: LLM call failed for @s1: no answer\n" + SOURCE


class FakeModel:
    """`answers`: by key, the text it answers, or None to give no answer. `during`: what to do while it answers for a key."""

    model, backend, recorder = "fake", "openai", None

    def __init__(self, answers=None, during=None):
        self.usage, self.answers, self.during, self.asked = TokenUsage(), answers or {}, during or {}, []

    def supports_json_schema(self):
        return True

    async def call_json_async(self, messages, schema, **kwargs):
        self.key = kwargs["context"][-1]
        self.asked.append(self.key)
        self.during.get(self.key, lambda: None)()
        if self.key not in self.answers:
            return {"source": {"summary": "from the model"}, "absence_reason": None,
                    "items": [{"quote": "Costs rose.", "topic": ["new"]}]}
        if self.answers[self.key] is None:
            raise RuntimeError("no answer")
        return None  # no JSON: the coder asks for text

    async def call_async(self, messages, **kwargs):
        return self.answers[self.key]


@pytest.fixture(params=["per-reference", "dataset"])
def run(request, tmp_path, monkeypatch):
    """Runs the command with `text` in s1.syn. Returns the keys it asked for and what is in s1.syn after it."""
    monkeypatch.setenv("SYNESIS_CODER_REPORT", "0")
    dataset = request.param == "dataset"
    origin, include = (' ON DATASET "id"', 'DATASET "reg/*.toml"') if dataset else ("", 'BIBLIOGRAPHY "r.bib"')
    (tmp_path / "t.synt").write_text(TEMPLATE.format(origin=origin), encoding="utf-8")
    (tmp_path / "p.synp").write_text(PROJECT.format(include=include), encoding="utf-8")
    (tmp_path / "r.bib").write_text(BIB, encoding="utf-8")
    (tmp_path / "reg").mkdir()
    for key in KEYS:
        (tmp_path / "reg" / f"{key}.toml").write_text(f'id = "{key}"\n', encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()

    def _run(text=None, model=None):
        if text is not None:
            (out / "s1.syn").write_bytes(text)
        model = model or FakeModel()
        if dataset:
            process_dataset(tmp_path / "p.synp", out, concurrent=1, client=model)
        else:
            process_abstract(tmp_path / "p.synp", tmp_path / "r.bib", out, concurrent=1, client=model, cooldown=0,
                             per_reference=True)
        assert all("from the model" in (out / f"{key}.syn").read_text(encoding="utf-8") for key in KEYS[1:])
        return model.asked, (out / "s1.syn").read_bytes()

    _run.path, _run.dataset = out / "s1.syn", dataset
    return _run


def failed():
    """The records that the summary of the last run gives as failed."""
    return run_state.LAST_SUMMARY["incomplete"]


@pytest.mark.parametrize("text", [
    pytest.param(OTHER, id="usual spelling"),
    pytest.param(OTHER.replace("SOURCE @", "source @"), id="lower case"),
    pytest.param(OTHER.replace("SOURCE @", "SOURCE@"), id="no space"),
    pytest.param("  " + OTHER, id="indented first line"),
    pytest.param("\ufeff" + OTHER, id="byte order mark"),
    pytest.param(OTHER.split("\n\n")[1], id="only an ITEM"),
    pytest.param(OWN + "\n" + OTHER, id="after the source of the file"),
    pytest.param(OWN.rstrip() + " " + OTHER, id="on the line that closes another block"),
    pytest.param(OWN + "\nSOURCE @s2\n    summary: not finished\n", id="not finished, the compiler refuses it"),
    pytest.param(FAILED + "\n" + OTHER, id="after a failed record"),
    pytest.param(OTHER.replace("person", "p\u00e9rson").encode("latin-1"), id="not UTF-8"),
])
def test_a_file_with_another_source_is_never_written_over(run, caplog, text):
    text = text if isinstance(text, bytes) else text.encode("utf-8")
    asked, after = run(text)
    assert after == text and failed() == ["s1"]
    assert "s1: s1.syn already holds @" in caplog.text and "not overwritten" in caplog.text
    assert asked == (KEYS[1:] if run.dataset else KEYS)  # `dataset` does not pay for the call


@pytest.mark.parametrize("answers", [{}, {"s1": None}], ids=["answer", "no answer"])
def test_a_file_that_gets_another_source_during_the_call_is_kept(run, answers):
    text = OTHER.encode("utf-8")
    asked, after = run(model=FakeModel(answers, during={"s1": lambda: run.path.write_bytes(text)}))
    assert asked == KEYS and after == text and failed() == ["s1"]


@pytest.mark.parametrize("text", [
    pytest.param(OWN, id="usual spelling"),
    pytest.param(OWN.replace("SOURCE @s1", "source @S1").replace("ITEM @s1", "ITEM @S1"), id="key in another case"),
    pytest.param(OWN.replace("rose.", "rose.\n        item @s2 said so"), id="another key inside a text"),
    pytest.param("# SOURCE @s2\n" + OWN, id="another key in a comment"),
    pytest.param(FAILED, id="failed record"),
])
def test_the_file_of_the_source_itself_is_still_written_again(run, text):
    asked, after = run(text.encode("utf-8"))
    assert asked == KEYS and b"from the model" in after and b"from a person" not in after and failed() == []


def test_a_rejected_answer_with_the_wrong_key_does_not_lock_the_file(run):
    _, after = run(model=FakeModel({"s1": SOURCE + "\n" + ITEM.replace("@s1", "@s2")}))
    assert b"instead of @s1" in after and b"ITEM @s2" in after and failed() == ["s1"]
    asked, after = run()
    assert asked == KEYS and b"@s2" not in after and failed() == []


def test_a_path_that_cannot_be_read_counts_as_another_source(tmp_path):
    assert owned_by_other(tmp_path, "s1").startswith("? (the file cannot be read: ")  # a folder
    assert owned_by_other(tmp_path / "s1.syn", "s1") is None  # no file yet
