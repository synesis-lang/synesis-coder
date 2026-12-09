"""Teto de tokens e de custo (ponto 4 do Estudo_Coder_Nativo_para_Agentes)."""

from __future__ import annotations

import json
import os

import click
import pytest
from click.testing import CliRunner

from synesis_coder import budget, run_state
from synesis_coder.cli import EXIT_PENDING, _batch_exit
from synesis_coder.errors import BudgetExceeded, CoderError
from synesis_coder.token_usage import TokenUsage


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for k in (budget.ENV_TOKENS, budget.ENV_COST, budget.ENV_PRICE_IN, budget.ENV_PRICE_OUT):
        monkeypatch.delenv(k, raising=False)


def _usage(tin, tout):
    u = TokenUsage()
    u.record(tin, tout)
    return u


def test_no_limit_is_a_no_op():
    budget.check()
    assert budget.state() is None


def test_token_limit_counts_from_the_start_of_the_run(monkeypatch):
    before = _usage(5_000, 1_000)
    budget.register(before)
    budget.start_run()                      # o gasto anterior não conta
    monkeypatch.setenv(budget.ENV_TOKENS, "1000")
    budget.check()
    u = TokenUsage()
    budget.register(u)
    u.record(800, 300)
    with pytest.raises(BudgetExceeded) as ei:
        budget.check()
    assert ei.value.code == "C040" and ei.value.exit_code == EXIT_PENDING
    st = budget.state()
    assert st["exceeded"] is True and st["used_tokens"] == 1100


def test_cost_limit_needs_prices(monkeypatch):
    budget.start_run()
    u = TokenUsage()
    budget.register(u)
    u.record(1_000_000, 0)
    monkeypatch.setenv(budget.ENV_COST, "0.05")
    with pytest.raises(CoderError) as ei:
        budget.check()
    assert ei.value.code == "C003"
    monkeypatch.setenv(budget.ENV_PRICE_IN, "0.06")
    monkeypatch.setenv(budget.ENV_PRICE_OUT, "0.36")
    with pytest.raises(BudgetExceeded):     # 1 M de entrada × US$ 0,06 = US$ 0,06 ≥ 0,05
        budget.check()
    assert budget.state()["used_cost"] == pytest.approx(0.06)


def test_client_does_not_call_the_provider_once_the_cap_is_reached(monkeypatch):
    from synesis_coder.llm_client import LLMClient

    client = LLMClient(model="m", backend="openai", api_url="http://localhost:1", api_key="x")
    budget.start_run()
    monkeypatch.setenv(budget.ENV_TOKENS, "10")
    client.usage.record(50, 50)

    def boom(*a, **k):
        raise AssertionError("provider must not be called")

    monkeypatch.setattr(client._client.chat.completions, "create", boom)
    with pytest.raises(BudgetExceeded):
        client.call([{"role": "user", "content": "x"}])
    with pytest.raises(BudgetExceeded):     # o caminho JSON não vira "queda para texto livre"
        client.call_json([{"role": "user", "content": "x"}], {"type": "object"})
    assert client.usage.schema_fallbacks == 0


def test_summary_records_the_budget(tmp_path, monkeypatch):
    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    monkeypatch.setenv(budget.ENV_TOKENS, "100")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"])
    rep.record("a", structure="accepted")
    s = rep.finish()
    assert s["budget"]["max_tokens"] == 100 and s["budget"]["exceeded"] is False


def _cmd(exceeded):
    @click.command()
    @_batch_exit
    def cmd():
        run_state.LAST_SUMMARY = {"incomplete": [], "not_recorded": [], "pending": [],
                                  "budget": {"max_tokens": 10, "used_tokens": 12, "exceeded": exceeded}}
        click.echo(f"cap={os.environ.get(budget.ENV_TOKENS)}")
    return cmd


def test_cli_option_sets_the_cap_for_the_run_and_reports_it(tmp_path):
    out = tmp_path / "s.json"
    r = CliRunner().invoke(_cmd(True), ["--budget-tokens", "10", "--json", str(out)])
    assert "cap=10" in r.stdout and r.exit_code == EXIT_PENDING
    assert json.loads(out.read_text(encoding="utf-8"))["error"]["code"] == "C040"
    assert os.environ.get(budget.ENV_TOKENS) is None   # restaurado depois da execução
    r2 = CliRunner().invoke(_cmd(False), ["--json", str(out)])
    assert r2.exit_code == 0 and "error" not in json.loads(out.read_text(encoding="utf-8"))


def test_output_limit_per_call_is_not_the_run_budget(monkeypatch):
    # SYNESIS_CODER_MAX_TOKENS / --max-tokens já significam o limite de SAÍDA de cada chamada;
    # um nome igual para o teto da execução interromperia toda execução de quem os usa.
    assert budget.ENV_TOKENS != "SYNESIS_CODER_MAX_TOKENS"
    monkeypatch.setenv("SYNESIS_CODER_MAX_TOKENS", "10")
    budget.start_run()
    u = TokenUsage()
    budget.register(u)
    u.record(5_000, 5_000)
    budget.check()                       # nada a interromper
    assert budget.state() is None
