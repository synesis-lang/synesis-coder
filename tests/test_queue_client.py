"""Cliente de fila (ponto 6): outro agente responde no lugar do modelo, sem chave de API."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from synesis_coder import api
from synesis_coder.queue_client import PendingRequest, QueueClient, request_id

TEMPLATE = """SOURCE FIELDS
    REQUIRED description
END SOURCE FIELDS

FIELD description TYPE TEXT
    SCOPE SOURCE
    DESCRIPTION What the source is about
    GUIDELINES
        One sentence.
    END GUIDELINES
END FIELD

ITEM FIELDS
    REQUIRED text, chain
END ITEM FIELDS

FIELD text TYPE QUOTATION
    SCOPE ITEM
    DESCRIPTION Verbatim excerpt
    GUIDELINES
        Copy one sentence.
    END GUIDELINES
END FIELD

FIELD chain TYPE CHAIN
    SCOPE ITEM
    ARITY >= 2
    DESCRIPTION Relation between concepts
    RELATIONS
        INFLUENCES: A affects B
    END RELATIONS
    GUIDELINES
        Concepts named in the excerpt.
    END GUIDELINES
END FIELD
"""

BIB = """@article{alpha2020,
  title = {Alpha},
  abstract = {Community trust raises the acceptance of wind farms.}
}
"""


def _project(tmp_path: Path) -> Path:
    (tmp_path / "t.synt").write_text(TEMPLATE, encoding="utf-8")
    (tmp_path / "refs.bib").write_text(BIB, encoding="utf-8")
    synp = tmp_path / "p.synp"
    synp.write_text('PROJECT p\nTEMPLATE "t.synt"\nINCLUDE BIBLIOGRAPHY "refs.bib"\nEND PROJECT\n', encoding="utf-8")
    return synp


def test_request_id_is_stable_and_sensitive():
    m = [{"role": "user", "content": "x"}]
    assert request_id("json", m, {"type": "object"}, False) == request_id("json", m, {"type": "object"}, False)
    assert request_id("json", m, None, False) != request_id("text", m, None, False)
    assert request_id("fix", m, None, True) != request_id("fix", m, None, False)


def test_unanswered_call_writes_the_request_and_raises(tmp_path):
    q = QueueClient(tmp_path / "q")
    with pytest.raises(PendingRequest) as ei:
        q.call_json([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}], {"type": "object"})
    rid = ei.value.args[0]
    md = (tmp_path / "q" / "requests" / f"{rid}.md").read_text(encoding="utf-8")
    assert "## SYSTEM" in md and "## JSON SCHEMA" in md and f"responses/{rid}.txt" in md
    req = json.loads((tmp_path / "q" / "requests" / f"{rid}.json").read_text(encoding="utf-8"))
    assert req["protocol"] == "queue/1" and req["kind"] == "json"
    (tmp_path / "q" / "responses" / f"{rid}.txt").write_text('{"ok": true}', encoding="utf-8")
    assert q.call_json([{"role": "system", "content": "S"}, {"role": "user", "content": "U"}],
                       {"type": "object"}) == {"ok": True}


def test_an_outside_agent_completes_an_abstract_run(tmp_path, monkeypatch):
    monkeypatch.setenv("SYNESIS_CODER_REPORT", "0")
    synp = _project(tmp_path)
    bib = tmp_path / "in.bib"
    bib.write_text(BIB, encoding="utf-8")
    out = tmp_path / "out"
    queue = tmp_path / "queue"

    q1 = QueueClient(queue)
    api.process_abstract(synp, bib, out, concurrent=1, per_reference=True, overwrite=True, cooldown=0, client=q1)
    assert len(q1.pending) == 1                    # 1ª passada: só o pedido JSON, sem pedido de texto duplicado
    rid = next(iter(q1.pending))
    req = json.loads((queue / "requests" / f"{rid}.json").read_text(encoding="utf-8"))
    assert req["schema"]["properties"]["items"]

    # o "agente" de fora responde
    answer = {"source": {"description": "Trust and the acceptance of wind farms."},
              "items": [{"text": "Community trust raises the acceptance of wind farms.",
                         "chain": [{"source": "trust", "relation": "INFLUENCES", "target": "acceptance"}]}],
              "absence_reason": ""}
    (queue / "responses" / f"{rid}.txt").write_text(json.dumps(answer), encoding="utf-8")

    q2 = QueueClient(queue)
    api.process_abstract(synp, bib, out, concurrent=1, per_reference=True, overwrite=True, cooldown=0, client=q2)
    assert not q2.pending and q2.unused_responses() == []
    syn = (out / "alpha2020.syn").read_text(encoding="utf-8")
    assert "ITEM @alpha2020" in syn and "trust -> INFLUENCES -> acceptance" in syn
