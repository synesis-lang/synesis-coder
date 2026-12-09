"""Conformidade MCP do servidor, pelo cliente do próprio SDK (em memória).

Verifica o que a especificação exige, não só o funcionamento: versão do protocolo negociada,
`isError=true` em falhas de ferramenta, esquemas de entrada e saída anunciados, anotações e
notificações de progresso. No CI o extra `[mcp]` é instalado e estes testes não são pulados.
"""

from __future__ import annotations

import asyncio
import json
import os
import time

import pytest

if os.environ.get("CI"):
    import mcp  # noqa: F401  # no CI o extra [mcp] é obrigatório: falhar, nunca pular
else:
    pytest.importorskip("mcp")

from mcp.shared.memory import create_connected_server_and_client_session  # noqa: E402

from synesis_coder import api, mcp_server, run_state  # noqa: E402
from tests.test_queue_client import _project  # noqa: E402


def _session_run(coro_fn):
    async def main():
        server = mcp_server.build_server()
        async with create_connected_server_and_client_session(server) as session:
            return await coro_fn(session)
    return asyncio.run(main())


@pytest.fixture(autouse=True)
def _fresh_server_state():
    mcp_server._BASE_ENV = None
    mcp_server._RUN_LOCK = None


def test_negotiated_protocol_is_the_declared_one():
    async def go(session):
        return await session.initialize()
    result = _session_run(go)
    assert result.protocolVersion in mcp_server.MCP_PROTOCOL_VERSIONS


def test_tool_failure_is_flagged_with_is_error():
    async def go(session):
        return await session.call_tool("schema", {"name": "nope"})
    res = _session_run(go)
    assert res.isError is True
    text = res.content[0].text
    err = json.loads(text[text.index("{"):])              # prefixo do SDK + objeto de erro
    assert err["code"] == "C003" and "unknown schema" in err["message"] and err["hint"]


def test_success_is_not_an_error_and_carries_structured_content(tmp_path):
    synp = _project(tmp_path)

    async def go(session):
        return await session.call_tool("project_info", {"project": str(synp)})
    res = _session_run(go)
    assert res.isError is False
    assert res.structuredContent["fields"]["item"] == {"text": "QUOTATION", "chain": "CHAIN"}


def test_tools_announce_specific_schemas_and_annotations():
    async def go(session):
        return (await session.list_tools()).tools
    tools = {t.name: t for t in _session_run(go)}
    info = tools["project_info"]
    assert {"fields", "codebook", "concepts"} <= set(info.outputSchema["properties"])
    assert info.annotations.readOnlyHint is True and info.annotations.openWorldHint is False
    run = tools["run_abstract"]
    assert {"summary", "text", "error"} <= set(run.outputSchema["properties"])
    assert run.annotations.readOnlyHint is False and run.annotations.destructiveHint is True
    props = set(run.inputSchema["properties"])
    assert {"budget_tokens", "resume", "output_dir"} <= props
    assert "_progress" not in props and "ctx" not in props                 # internos não vazam
    assert "budget_tokens" in run.inputSchema["required"]


def test_run_sends_progress_notifications(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    synp = _project(tmp_path / "proj")
    monkeypatch.setattr(mcp_server, "_PROGRESS_EVERY", 0.05)
    monkeypatch.setenv(run_state.REPORT_ENV, "1")

    def slow(project_path, **kw):
        rep = run_state.RunReport.start(project_path, "abstract", ["a", "b"], report_dir=tmp_path / "rep")
        rep.record("a", structure="accepted")
        time.sleep(0.5)
        rep.record("b", structure="accepted")
        rep.finish()
        return "done"

    monkeypatch.setattr(api, "process_abstract", slow)
    seen = []

    async def on_progress(progress, total, message):
        seen.append((progress, total, message))

    async def go(session):
        return await session.call_tool("run_abstract", {
            "project": str(synp), "bib": str(tmp_path / "in.bib"), "output_dir": str(tmp_path / "out"),
            "budget_tokens": 100}, progress_callback=on_progress)
    res = _session_run(go)
    assert res.isError is False and res.structuredContent["error"] is None
    assert seen and seen[0][1] == 2.0 and seen[-1][0] == 2.0               # 2 de 2 ao fim


def test_budget_refusal_is_an_error_but_budget_reached_is_not(tmp_path, monkeypatch):
    (tmp_path / "proj").mkdir()
    synp = _project(tmp_path / "proj")

    def capped(project_path, **kw):
        run_state.LAST_SUMMARY = {"tasks_expected": 2, "tasks_recorded": 1,
                                  "budget": {"max_tokens": 10, "used_tokens": 12, "exceeded": True}}
        return "partial"

    monkeypatch.setattr(api, "process_abstract", capped)
    args = {"project": str(synp), "bib": str(tmp_path / "in.bib"), "output_dir": str(tmp_path / "out")}

    async def go(session):
        refused = await session.call_tool("run_abstract", {**args, "budget_tokens": 0})
        reached = await session.call_tool("run_abstract", {**args, "budget_tokens": 10})
        return refused, reached
    refused, reached = _session_run(go)
    text = refused.content[0].text
    assert refused.isError is True and json.loads(text[text.index("{"):])["code"] == "C003"
    assert reached.isError is False and reached.structuredContent["error"]["code"] == "C040"


def test_output_typeddicts_are_accepted_by_pydantic_before_python_3_12():
    # O Pydantic recusa TypedDict de `typing` em Python < 3.12 (o pacote declara >= 3.10).
    for cls in (mcp_server.ProjectInfo, mcp_server.PromptResult, mcp_server.RunResult, mcp_server.CodebookInfo):
        assert type(cls).__module__ != "typing", cls
