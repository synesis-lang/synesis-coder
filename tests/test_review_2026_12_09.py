"""Regressão dos 8 achados da revisão de 2026-12-09 (uso autônomo por agentes)."""

from __future__ import annotations

import asyncio
import json
import os
import threading
from unittest.mock import patch

import pytest

from synesis_coder import api, budget, run_state
from synesis_coder.errors import BudgetExceeded, CoderError
from synesis_coder.queue_client import PendingRequest, QueueClient
from synesis_coder.safe_paths import file_in, per_key_path, safe_stem
from synesis_coder.token_usage import TokenUsage

# --- achado 1: a chave bibliográfica nunca vira caminho -------------------------------------


def test_safe_stem_keeps_ordinary_keys_and_neutralizes_paths():
    assert safe_stem("smith2024") == "smith2024"
    assert safe_stem("@joão2020a") == "joão2020a"          # acentos: retomada por nome continua
    assert safe_stem("../proj/victim").startswith("_proj_victim~")
    assert safe_stem("..\\..\\x").startswith("_.._x~")
    assert safe_stem("a:b").startswith("a_b~") and safe_stem("CON").startswith("_CON~")
    assert safe_stem("...").startswith("_~")


def test_file_in_refuses_an_escaping_name(tmp_path):
    with pytest.raises(CoderError) as ei:
        file_in(tmp_path / "out", "../victim.syn")
    assert ei.value.code == "C003"
    assert per_key_path(tmp_path / "out", "../proj/victim").parent == tmp_path / "out"


def test_abstract_batch_cannot_write_outside_the_output_folder(tmp_path):
    from synesis_coder.modes import abstract_mode

    proj = tmp_path / "proj"
    proj.mkdir()
    victim = proj / "victim.syn"
    victim.write_text("ORIGINAL", encoding="utf-8")
    out = tmp_path / "out"
    out.mkdir()

    async def fake(bibref, abstract, ctx, *a, **k):
        return bibref, f"SOURCE @{bibref}\nEND SOURCE\n# FAILED", False   # até o bloco de falha

    with patch.object(abstract_mode, "_process_one_abstract", fake):
        asyncio.run(abstract_mode._process_batch(
            [{"bibref": "../proj/victim", "abstract": "x"}], {"item_fields": {}}, object(), 1, out, True))
    assert victim.read_text(encoding="utf-8") == "ORIGINAL"
    assert per_key_path(out, "../proj/victim").exists()


# --- achado 2: cancelar não tira o teto nem libera a vez ------------------------------------


def _mini_project(tmp, name="proj", env=None):
    from tests.test_queue_client import _project

    d = tmp / name
    d.mkdir()
    synp = _project(d)
    if env:
        (d / ".env").write_text("".join(f"{k}={v}\n" for k, v in env.items()), encoding="utf-8")
    return synp


def test_cancelled_run_keeps_cap_and_lock_until_the_thread_ends(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from synesis_coder import mcp_server

    synp = _mini_project(tmp_path)
    started, release = threading.Event(), threading.Event()

    def slow(project_path, **kw):
        started.set()
        release.wait(10)
        return "done"

    monkeypatch.setattr(api, "process_abstract", slow)
    monkeypatch.delenv(budget.ENV_TOKENS, raising=False)
    mcp_server._BASE_ENV = None
    mcp_server._RUN_LOCK = None

    async def scenario():
        task = asyncio.create_task(mcp_server.tool_run_abstract(
            str(synp), str(tmp_path / "in.bib"), str(tmp_path / "out"), budget_tokens=123))
        while not started.is_set():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # a thread continua: o teto continua valendo e a vez não foi liberada
        assert os.environ.get(budget.ENV_TOKENS) == "123"
        assert mcp_server._lock().locked()
        release.set()
        for _ in range(500):
            if not mcp_server._lock().locked():
                break
            await asyncio.sleep(0.01)
        assert not mcp_server._lock().locked()
        assert os.environ.get(budget.ENV_TOKENS) is None

    asyncio.run(scenario())


# --- achado 3: o .env de um projeto não contamina o seguinte --------------------------------


def test_project_env_does_not_leak_between_projects(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from synesis_coder import mcp_server, project_loader

    monkeypatch.delenv("SYNESIS_CODER_MODEL", raising=False)
    a = _mini_project(tmp_path, "a", {"SYNESIS_CODER_MODEL": "model-a"})
    b = _mini_project(tmp_path, "b", {"SYNESIS_CODER_MODEL": "model-b"})
    mcp_server._BASE_ENV = None
    mcp_server._RUN_LOCK = None
    seen = []
    real = project_loader.load_project

    def spy(*args, **kw):
        seen.append(os.environ.get("SYNESIS_CODER_MODEL"))
        return real(*args, **kw)

    monkeypatch.setattr(project_loader, "load_project", spy)
    asyncio.run(mcp_server.tool_project_info(str(a)))
    asyncio.run(mcp_server.tool_project_info(str(b)))
    assert seen == ["model-a", "model-b"]
    assert os.environ.get("SYNESIS_CODER_MODEL") is None     # de volta ao ambiente do servidor


def test_api_project_env_restores_the_environment(tmp_path, monkeypatch):
    monkeypatch.delenv("SYNESIS_CODER_MODEL", raising=False)
    a = _mini_project(tmp_path, "a", {"SYNESIS_CODER_MODEL": "model-a"})
    with api.project_env(a):
        assert os.environ.get("SYNESIS_CODER_MODEL") == "model-a"
    assert os.environ.get("SYNESIS_CODER_MODEL") is None


# --- achado 4: cada tentativa confere o teto --------------------------------------------------


def test_retry_rechecks_the_budget(monkeypatch):
    import httpx
    import openai

    from synesis_coder import llm_client as lc

    for k in (budget.ENV_TOKENS, budget.ENV_COST):
        monkeypatch.delenv(k, raising=False)
    client = lc.LLMClient(model="m", backend="openai", api_url="http://localhost:1", api_key="x")
    monkeypatch.setattr(lc, "_wait_honoring_retry_after", lambda state: 0)
    budget.start_run()
    monkeypatch.setenv(budget.ENV_TOKENS, "10")
    calls = []

    def create(**kw):
        calls.append(1)
        client.usage.record(6, 4)            # esta tentativa consome o saldo inteiro e falha
        raise openai.APIConnectionError(request=httpx.Request("POST", "http://localhost:1"))

    monkeypatch.setattr(client._client.chat.completions, "create", create)
    with pytest.raises(BudgetExceeded):
        client.call([{"role": "user", "content": "x"}])
    assert len(calls) == 1                   # a nova tentativa não chegou ao provedor


# --- achado 5: o MCP permite retomar ---------------------------------------------------------


def test_run_abstract_forwards_resume(tmp_path, monkeypatch):
    pytest.importorskip("mcp")
    from synesis_coder import mcp_server

    synp = _mini_project(tmp_path)
    seen = {}

    def fake(project_path, **kw):
        seen.update(kw)
        return "ok"

    monkeypatch.setattr(api, "process_abstract", fake)
    mcp_server._BASE_ENV = None
    mcp_server._RUN_LOCK = None
    asyncio.run(mcp_server.tool_run_abstract(str(synp), str(tmp_path / "in.bib"), str(tmp_path / "out"),
                                             budget_tokens=10, resume=True))
    assert seen["resume"] is True


# --- achado 6: status mantém usage, budget e finished -----------------------------------------


def test_status_keeps_fields_only_in_summary_json(tmp_path, monkeypatch):
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setenv(budget.ENV_TOKENS, "1000")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"], report_dir=tmp_path / "rep")
    rep.record("a", structure="accepted")
    rep.finish(extra={"usage": {"generator": {"input_tokens": 5}}})
    s = run_state.status(run_dir=rep.run_dir)
    assert s["usage"]["generator"]["input_tokens"] == 5
    assert s["budget"]["max_tokens"] == 1000 and "finished" in s and s["in_progress"] is False


# --- achado 7: progresso por tarefa, assim que termina -----------------------------------------


def test_abstract_records_each_task_as_it_finishes(tmp_path, monkeypatch):
    from synesis_coder.modes import abstract_mode

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["fast", "slow"],
                                    report_dir=tmp_path / "rep")
    gate = asyncio.Event()

    async def fake(bibref, abstract, ctx, *a, **k):
        if bibref == "slow":
            await gate.wait()
        return bibref, f"SOURCE @{bibref}\nEND SOURCE\n\nITEM @{bibref}\n    text: t\nEND ITEM", True

    async def scenario():
        with patch.object(abstract_mode, "_process_one_abstract", fake):
            batch = asyncio.create_task(abstract_mode._process_batch(
                [{"bibref": "fast", "abstract": "x"}, {"bibref": "slow", "abstract": "y"}],
                {"item_fields": {}}, object(), 2, tmp_path / "out", True, report=rep))
            for _ in range(100):
                await asyncio.sleep(0.01)
                if run_state.status(run_dir=rep.run_dir)["tasks_recorded"] == 1:
                    break
            mid = run_state.status(run_dir=rep.run_dir)
            assert mid["tasks_recorded"] == 1 and mid["not_recorded"] == ["slow"]
            gate.set()
            await batch

    (tmp_path / "out").mkdir()
    asyncio.run(scenario())
    lines = [json.loads(x) for x in (rep.run_dir / run_state.UNITS).read_text(encoding="utf-8").splitlines()]
    final = [x for x in lines if x.get("task") == "fast"][-1]
    assert final["output"] and final["output"].endswith("fast.syn")   # a linha final registra o arquivo


# --- achado 8: pedido respondido sai das pendências -------------------------------------------


def test_answered_request_leaves_pending(tmp_path):
    q = QueueClient(tmp_path / "q")
    msgs = [{"role": "user", "content": "U"}]
    with pytest.raises(PendingRequest) as ei:
        q.call(msgs)
    rid = ei.value.args[0]
    assert q.pending == {rid}
    (tmp_path / "q" / "responses" / f"{rid}.txt").write_text("answer", encoding="utf-8")
    assert q.call(msgs) == "answer"
    assert q.pending == set() and q.pending_requests() == []


def test_unused_tokenusage_reference():
    assert TokenUsage().total_tokens == 0


def test_first_reset_keeps_the_current_environment():
    pytest.importorskip("mcp")
    from synesis_coder import mcp_server

    mcp_server._BASE_ENV = None
    before = dict(os.environ)
    mcp_server._reset_env()          # 1ª chamada: a base é o ambiente atual, não um ambiente vazio
    assert dict(os.environ) == before and "PATH" in {k.upper() for k in os.environ}


def test_resume_finds_a_sanitized_key_only_through_its_safe_name(tmp_path):
    from synesis_coder.modes import abstract_mode as am

    done = "SOURCE @{k}\n    description: d\nEND SOURCE\n\nITEM @{k}\n    text: t\nEND ITEM\n"
    name = safe_stem("../proj/victim")
    (tmp_path / f"{name}.syn").write_text(done.format(k="../proj/victim"), encoding="utf-8")
    (tmp_path / "ok1.syn").write_text(done.format(k="other"), encoding="utf-8")
    assert am.completed_bibrefs(tmp_path, per_reference=True) == {name, "../proj/victim", "ok1"}


# --- 2ª revisão de 2026-12-09 -------------------------------------------------------------


def test_sanitized_names_never_collide():
    # a:b e a_b davam o mesmo a_b.syn; a falha de um apagava a anotação do outro
    assert safe_stem("a_b") == "a_b"
    assert safe_stem("a:b") != "a_b" and safe_stem("a:b") != safe_stem("a/b")


def test_a_failure_never_overwrites_another_keys_annotation(tmp_path):
    from synesis_coder.modes import abstract_mode

    out = tmp_path / "out"
    out.mkdir()
    good = "SOURCE @a_b\nEND SOURCE\n\nITEM @a_b\n    text: t\nEND ITEM"

    async def fake(bibref, abstract, ctx, *a, **k):
        if bibref == "a_b":
            return bibref, good, True
        return bibref, f"SOURCE @{bibref}\nEND SOURCE\n# FAILED", False

    with patch.object(abstract_mode, "_process_one_abstract", fake):
        asyncio.run(abstract_mode._process_batch(
            [{"bibref": "a_b", "abstract": "x"}, {"bibref": "a:b", "abstract": "y"}],
            {"item_fields": {}}, object(), 1, out, True))
    assert (out / "a_b.syn").read_text(encoding="utf-8").strip() == good


def test_owner_guard_refuses_a_file_of_another_key(tmp_path, monkeypatch):
    from synesis_coder.modes import abstract_mode

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["x"], report_dir=tmp_path / "rep")
    out = tmp_path / "out"
    out.mkdir()
    (out / "x.syn").write_text("SOURCE @someone_else\nEND SOURCE\n", encoding="utf-8")

    async def fake(bibref, abstract, ctx, *a, **k):
        return bibref, "SOURCE @x\nEND SOURCE\n\nITEM @x\n    text: t\nEND ITEM", True

    with patch.object(abstract_mode, "_process_one_abstract", fake):
        ok, fail = asyncio.run(abstract_mode._process_batch([{"bibref": "x", "abstract": "a"}],
                                                            {"item_fields": {}}, object(), 1, out, True,
                                                            report=rep))
    assert (ok, fail) == (0, 1)                 # o resumo textual concorda com o relatório
    assert "someone_else" in (out / "x.syn").read_text(encoding="utf-8")
    last = rep._records[-1]
    assert last["execution"] == "failed" and "another reference" in last["note"]


def test_declared_absence_counts_as_done_on_resume(tmp_path):
    from synesis_coder.modes import abstract_mode as am

    (tmp_path / "r1.syn").write_text("SOURCE @r1\n    description: d\nEND SOURCE\n\n"
                                     "# $absence: nothing about the topic\n", encoding="utf-8")
    (tmp_path / "r2.syn").write_text("SOURCE @r2\n    description: d\nEND SOURCE\n", encoding="utf-8")
    assert am.completed_bibrefs(tmp_path, per_reference=True) == {"r1"}   # sem ITEM e sem motivo: refazer


def test_text_fallback_after_an_invalid_json_answer_gets_its_own_request(tmp_path):
    q = QueueClient(tmp_path / "q")
    msgs = [{"role": "user", "content": "U"}]

    async def task():
        with pytest.raises(PendingRequest):
            await q.call_json_async(msgs, {"type": "object"})
        rid_json = next(iter(q.pending))
        (tmp_path / "q" / "responses" / f"{rid_json}.txt").write_text("not json", encoding="utf-8")
        assert await q.call_json_async(msgs, {"type": "object"}) is None     # resposta inválida
        with pytest.raises(PendingRequest) as ei:
            await q.call_async(msgs)                                        # texto livre legítimo
        rid_text = ei.value.args[0]
        assert rid_text in q.pending and (tmp_path / "q" / "requests" / f"{rid_text}.md").exists()

    asyncio.run(task())


def test_text_fallback_while_json_is_unanswered_points_to_the_json_request(tmp_path):
    q = QueueClient(tmp_path / "q")
    msgs = [{"role": "user", "content": "U"}]

    async def task():
        with pytest.raises(PendingRequest):
            await q.call_json_async(msgs, {"type": "object"})
        rid_json = next(iter(q.pending))
        with pytest.raises(PendingRequest) as ei:
            await q.call_async(msgs)
        assert ei.value.args[0] == rid_json                                 # aponta para pedido existente
        assert (tmp_path / "q" / "requests" / f"{rid_json}.md").exists() and q.pending == {rid_json}

    asyncio.run(task())
