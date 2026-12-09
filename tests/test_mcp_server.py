"""Servidor MCP (ponto 1): ferramentas, regras de segurança e registro no protocolo."""

from __future__ import annotations

import asyncio
import json
import os

import pytest

if os.environ.get("CI"):
    import mcp  # noqa: F401  # no CI o extra [mcp] é obrigatório: falhar, nunca pular
else:
    pytest.importorskip("mcp")

from synesis_coder import api, budget, mcp_server, run_state  # noqa: E402
from tests.test_queue_client import BIB, _project  # noqa: E402


def test_server_registers_all_tools():
    server = mcp_server.build_server()
    names = {t.name for t in asyncio.run(server.list_tools())}
    assert names == {"project_info", "prompt", "status", "schema", "run_abstract", "run_document", "run_dataset"}


def test_tool_call_through_the_mcp_layer():
    server = mcp_server.build_server()
    res = asyncio.run(server.call_tool("schema", {"name": "error"}))
    content = res[0] if isinstance(res, tuple) else res
    assert "synesis-coder structured error" in content[0].text


def test_project_info_and_prompt(tmp_path):
    synp = _project(tmp_path)
    info = asyncio.run(mcp_server.tool_project_info(str(synp)))
    assert info["fields"]["item"] == {"text": "QUOTATION", "chain": "CHAIN"} and info["sources"] == 1
    msgs = asyncio.run(mcp_server.tool_prompt(str(synp), "alpha2020"))["messages"]
    assert "ITEM FIELDS" in msgs[0]["content"] and "Community trust" in msgs[-1]["content"]


def test_errors_come_back_structured(tmp_path):
    assert asyncio.run(mcp_server.tool_project_info(str(tmp_path / "nope.synp")))["error"]["code"] == "C002"
    assert mcp_server.tool_schema("nope")["error"]["code"] == "C003"


def test_run_refuses_without_a_cap_or_inside_the_project(tmp_path):
    (tmp_path / "proj").mkdir()
    synp = _project(tmp_path / "proj")
    bib = tmp_path / "in.bib"
    bib.write_text(BIB, encoding="utf-8")
    outside = tmp_path / "out"
    r = asyncio.run(mcp_server.tool_run_abstract(str(synp), str(bib), str(outside), budget_tokens=0))
    assert r["error"]["code"] == "C003" and "budget_tokens" in r["error"]["message"]
    r = asyncio.run(mcp_server.tool_run_abstract(str(synp), str(bib), str(synp.parent / "sub"), budget_tokens=1000))
    assert r["error"]["code"] == "C003" and "inside the project" in r["error"]["message"]


def test_run_applies_the_cap_and_returns_the_summary(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    synp = _project(tmp_path / "proj")
    bib = tmp_path / "in.bib"
    bib.write_text(BIB, encoding="utf-8")
    seen = {}

    def fake(project_path, **kw):
        seen["cap"] = os.environ.get(budget.ENV_TOKENS)
        seen["kw"] = kw
        run_state.LAST_SUMMARY = {"tasks_expected": 1, "tasks_recorded": 1, "incomplete": [],
                                  "budget": {"max_tokens": 500, "used_tokens": 600, "exceeded": True}}
        return "done"

    monkeypatch.setattr(api, "process_abstract", fake)
    monkeypatch.delenv(budget.ENV_TOKENS, raising=False)
    r = asyncio.run(mcp_server.tool_run_abstract(str(synp), str(bib), str(tmp_path / "out"), budget_tokens=500))
    assert seen["cap"] == "500" and seen["kw"]["per_reference"] is True
    assert os.environ.get(budget.ENV_TOKENS) is None            # restaurado
    assert r["summary"]["tasks_recorded"] == 1 and r["error"]["code"] == "C040"


def test_status_tool_reads_a_run_folder(tmp_path, monkeypatch):
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"], report_dir=tmp_path / "rep")
    rep.record("a", structure="accepted")
    s = mcp_server.tool_status(run_dir=str(rep.run_dir))
    assert s["in_progress"] is True and s["tasks_recorded"] == 1
    json.dumps(s)  # serializável para o cliente MCP
