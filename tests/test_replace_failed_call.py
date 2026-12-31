"""`abstract --resume` puts the new answer in the place of a failed call, and changes nothing else in the file.

Each test runs the whole command (`process_abstract`) with a model that gives a fixed answer.
"""

from __future__ import annotations

import pytest

from tests.test_resume_only_adds import KEYS, SHARED_FILE, FakeModel, compiles
from tests.test_resume_only_adds import run as run

# The text of both blocks, as 0.18.0 already writes it.
FAILED_CALL = """\
# $status: failed
# ERROR: LLM call failed for @s1: no answer
SOURCE @s1
    summary: (processing failure)
END SOURCE"""
ANSWER = """\
SOURCE @s1
    summary: from the model s1
END SOURCE

ITEM @s1
    quote: Costs rose.
    topic: new
END ITEM"""
ALL_MODES = pytest.mark.parametrize("name, options", [
    pytest.param("annotations.syn", {}, id="single"),
    pytest.param("annotations_0001.syn", {"split_every": 2}, id="split"),
    pytest.param("s1.syn", {"per_reference": True}, id="per-reference")])


class FailingModel(FakeModel):
    """Every call fails, with the text `error`."""

    def __init__(self, error):
        def fail():
            raise RuntimeError(error)

        super().__init__(during=dict.fromkeys(KEYS, fail))


@ALL_MODES
@pytest.mark.parametrize("failing", [["s1"], ["s2"], ["S3"], KEYS], ids=["first", "middle", "last", "all"])
def test_fail_resume_and_compile(run, name, options, failing):
    _, before = run(model=FakeModel(failing=failing), **options)
    asked, after = run(resume=True, **options)
    assert asked == failing and compiles(after)
    for file, text in before.items():
        text = text.replace("\r\n", "\n")
        for key in failing:
            text = text.replace(FAILED_CALL.replace("s1", key), ANSWER.replace("s1", key))
        assert after[file].replace("\r\n", "\n") == text
    assert run(resume=True, **options) == ([], after)


@ALL_MODES
@pytest.mark.parametrize("error", [
    pytest.param("", id="empty"), pytest.param("<html>\r\n<body>502 Bad Gateway</body>\n\n</html>\n", id="many lines")])
def test_any_error(run, name, options, error):
    _, before = run(model=FailingModel(error), **options)
    assert "$status" in before[name] and compiles(before)
    assert run(model=FailingModel(error), resume=True, **options) == (KEYS, before)  # it fails again
    asked, after = run(resume=True, **options)
    assert asked == KEYS and "$status" not in after[name] and compiles(after)


@ALL_MODES
@pytest.mark.parametrize("line_break", ["\n", "\r\n"], ids=["LF", "CRLF"])
@pytest.mark.parametrize("above, below", [
    pytest.param("# mine\n\n\n\n", "\n# to check\n\n\n\nONTOLOGY trust\nEND ONTOLOGY\n\n\n", id="text around it"),
    pytest.param("", "\nITEM @s1\n    quote: Costs rose.\n    topic: trust\nEND ITEM", id="an ITEM below it"),
    pytest.param("\n\n", "", id="no line break at the end")])
def test_the_rest_of_the_file_stays_byte_for_byte(run, name, options, line_break, above, below):
    before, expected = ((above + block + below).replace("\n", line_break) for block in (FAILED_CALL, ANSWER))
    asked, files = run({name: before}, resume=True, batch_size=1, **options)
    assert asked == KEYS and files[name].startswith(expected) and compiles(files)
    assert "$status" not in files[name]


@ALL_MODES
@pytest.mark.parametrize("old, new", [
    pytest.param("# $status", "# from a person # $status", id="a comment before the mark"),
    pytest.param("(processing failure)", "from a person", id="another summary"),
    pytest.param("END SOURCE", "    # from a person\nEND SOURCE", id="a comment inside"),
    pytest.param("END SOURCE", "END SOURCE  # from a person", id="a comment on the last line"),
    pytest.param("SOURCE @s1\n", "# from a person\nSOURCE @s1\n", id="a comment below the error")])
def test_a_failed_call_that_somebody_changed_stays(run, name, options, old, new):
    text = "# mine\n" + FAILED_CALL.replace(old, new, 1) + "\n"
    asked, files = run({name: text}, resume=True, **options)
    assert asked == KEYS and files[name].startswith(text) and ANSWER in files[name]


@SHARED_FILE
def test_every_failed_call_of_the_source_is_replaced(run, name, options):
    # 0.18.0 left one more after each --resume that failed.
    text = FAILED_CALL + "\n\n\n# mine\n" + FAILED_CALL + "\n\n" + FAILED_CALL + "\n"
    asked, files = run({name: text}, resume=True, **options)
    assert asked == KEYS and files[name].startswith(ANSWER + "\n\n\n# mine\n\n\n\n") and compiles(files)
