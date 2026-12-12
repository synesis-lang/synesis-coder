"""The ontology mode shows the model the topics already in the project's .syno files.

It loads the project without compiling the ontology (load_ontology=False), so
`topic_index` used to arrive empty: the "EXISTING TOPICS" section and the topic
reuse never happened, and every new concept invented its own theme. The topics
are now read from the .syno text, offered as suggestions (no `enum`), so a
concept that fits none can still get a new one.
"""

from pathlib import Path

import pytest

lexer = pytest.importorskip("synesis.parser.lexer")
if not hasattr(lexer, "is_blank_source"):
    pytest.skip("synesis without correction C-2", allow_module_level=True)

from synesis_coder.modes import ontology_mode  # noqa: E402
from synesis_coder.syno_merge import existing_blocks  # noqa: E402
from synesis_coder.token_usage import TokenUsage  # noqa: E402

SEEN = []


class _RecordingClient:
    backend = "openai"
    model = "stub"
    recorder = None
    _api_url = ""

    def __init__(self, *args, **kwargs):
        self.usage = TokenUsage()

    def supports_json_schema(self):
        return True

    async def call_json_async(self, messages, schema, **kwargs):
        SEEN.append((messages, schema))
        return {"definition": "A stub definition long enough to be a valid text value.",
                "topic": "new_theme"}

    async def call_async(self, *args, **kwargs):
        return ""

    async def fix_async(self, *args, **kwargs):
        return ""


TEMPLATE = (
    "ITEM FIELDS\n    REQUIRED code\nEND ITEM FIELDS\n"
    "FIELD code TYPE CODE\n    SCOPE ITEM\n    GUIDELINES\n        One code.\n    END GUIDELINES\nEND FIELD\n"
    "ONTOLOGY FIELDS\n    REQUIRED definition\n    OPTIONAL topic\nEND ONTOLOGY FIELDS\n"
    "FIELD definition TYPE TEXT\n    SCOPE ONTOLOGY\n    GUIDELINES\n        Define it.\n"
    "    END GUIDELINES\nEND FIELD\n"
    "FIELD topic TYPE TOPIC\n    SCOPE ONTOLOGY\n    GUIDELINES\n        Reuse a theme.\n"
    "    END GUIDELINES\nEND FIELD\n"
)
EXISTING = (
    "ONTOLOGY water_access\n"
    "    definition: Availability of water at the garden, as a condition to keep it going.\n"
    "    topic: infrastructure\n"
    "END ONTOLOGY\n"
)


def _project(tmp_path: Path) -> Path:
    (tmp_path / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "r.bib").write_text("@misc{a1,\n  title = {T}\n}\n", encoding="utf-8")
    (tmp_path / "anotacoes").mkdir()
    (tmp_path / "anotacoes" / "a1.syn").write_text(
        "ITEM @a1\n    code: water_access, land_tenure\nEND ITEM\n", encoding="utf-8")
    (tmp_path / "ontologia").mkdir()
    (tmp_path / "ontologia" / "ontologia.syno").write_text(EXISTING, encoding="utf-8")
    synp = tmp_path / "p.synp"
    synp.write_text(
        'PROJECT p\nTEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "r.bib"\n'
        'INCLUDE ANNOTATIONS "anotacoes"\nINCLUDE ONTOLOGY "ontologia"\nEND PROJECT\n',
        encoding="utf-8")
    return synp


def test_topics_are_read_from_the_syno_text():
    from synesis.ast.nodes import FieldType

    class _Spec:
        type = FieldType.TOPIC

    ctx = {"ontology_fields": {"topic": _Spec()}}
    index = ontology_mode._topics_in_blocks(list(existing_blocks(EXISTING).values()), ctx)
    assert index == {"topics": ["infrastructure"],
                     "topic_members": {"infrastructure": ["water_access"]}, "empty": False}


def test_update_offers_existing_topics_without_locking_them(tmp_path: Path, monkeypatch):
    SEEN.clear()
    synp = _project(tmp_path)
    monkeypatch.setattr(ontology_mode, "LLMClient", _RecordingClient)
    target = tmp_path / "ontologia" / "ontologia.syno"
    ontology_mode.process_ontology(synp, target, update=True, overwrite=True)

    assert len(SEEN) == 1                       # only the missing concept is asked
    messages, schema = SEEN[0]
    system = next(m["content"] for m in messages if m["role"] == "system")
    assert "EXISTING TOPICS" in system and "infrastructure" in system
    assert "enum" not in schema["properties"]["topic"]   # a suggestion, not a closed list

    text = target.read_text(encoding="utf-8")
    assert "ONTOLOGY land_tenure" in text
    assert "topic: new_theme" in text           # a concept that fits no theme may open one
    assert "topic: infrastructure" in text      # the existing block is untouched
