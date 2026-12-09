"""Contrato para agentes (A10, 0.16.0).

`synesis_coder.api` é o que ferramentas externas (a `synesis-skill`, orquestradores)
devem importar. Estes testes travam o contrato: os nomes, a aceitação de um cliente
injetado em todos os modos, e um cliente como o da Skill rodando um modo de ponta a
ponta só pela API. Se a `synesis-skill` estiver na máquina, o cliente de handoff dela é
exercitado de verdade.
"""

from __future__ import annotations

import inspect
import json
import sys
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from click.testing import CliRunner

from synesis_coder import api, run_state

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")
SKILL_SCRIPTS = Path("d:/GitHub/synesis-skill/plugin/skills/synesis/scripts")
BIBREF = "abdin2024"


def test_version_and_names():
    assert api.API_VERSION == "1"
    for name in api.__all__:
        assert hasattr(api, name), name


def test_names_are_the_internal_objects():
    from synesis_coder.llm_client import LLMClient, _parse_json_response
    from synesis_coder.modes.abstract_mode import process_abstract

    assert api.process_abstract is process_abstract
    assert api.parse_json_response is _parse_json_response
    assert api.build_fix_messages is LLMClient._build_fix_messages


@pytest.mark.parametrize("mode", sorted(api.MODES))
def test_every_mode_accepts_an_injected_client(mode):
    assert "client" in inspect.signature(api.MODES[mode]).parameters


def test_build_fix_messages_accepts_generation_messages():
    params = inspect.signature(api.build_fix_messages).parameters
    assert "generation_messages" in params


class _AgentClient:
    """Cliente mínimo, como o de um agente: JSON programado, correção com **kwargs."""

    model, backend, recorder = "agent", "anthropic", None

    def __init__(self, data):
        self._data = data
        self.fix_kwargs = []
        self.usage = MagicMock()
        self.usage.summary_line.return_value = "tokens: -"

    def supports_json_schema(self):
        return True

    def thinking_label(self, want_thinking=False):
        return ""

    def call_json(self, messages, schema, temperature=None, max_tokens=0, correction=False):
        return self._data

    def call(self, messages, **kw):
        return ""

    def fix(self, previous_output, errors, temperature=0.2, max_tokens=0, system=None, schema=None, **kw):
        self.fix_kwargs.append(kw)
        return previous_output


@pytest.fixture(scope="module")
def item_values():
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.project_loader import load_project

    ctx = load_project(PROJECT_SOCIAL, load_annotations=False)
    return {name: "x" for name in ctx["item_fields"]}


def test_agent_client_runs_item_through_the_api(item_values):
    client = _AgentClient({"items": [item_values], "absence_reason": ""})
    with patch("synesis_coder.modes.item_mode.runtime_banner"):
        out = api.process_item(PROJECT_SOCIAL, BIBREF, "Residents were consulted.", client=client)
    assert f"ITEM @{BIBREF}" in out


def test_agent_client_absence_through_the_api(item_values):
    client = _AgentClient({"items": [], "absence_reason": "no claim"})
    with patch("synesis_coder.modes.item_mode.runtime_banner"), pytest.raises(api.NoAnnotation) as exc:
        api.process_item(PROJECT_SOCIAL, BIBREF, "Table of contents.", client=client)
    assert exc.value.reason == "no claim"


def test_skill_handoff_client_runs_item(tmp_path, item_values):
    """O cliente de handoff REAL da synesis-skill: pedido pendente, resposta, resultado."""
    if not SKILL_SCRIPTS.exists():
        pytest.skip("synesis-skill não está nesta máquina")
    sys.path.insert(0, str(SKILL_SCRIPTS))
    try:
        from sklib.handoff import PendingRequest, make_handoff_client
    finally:
        sys.path.remove(str(SKILL_SCRIPTS))

    cls, queue = make_handoff_client(tmp_path, "session")
    payload = json.dumps({"items": [item_values], "absence_reason": ""})
    block = f"ITEM @{BIBREF}\n" + "".join(f"    {k}: x\n" for k in item_values) + "END ITEM"
    requests = []
    out = None
    with patch("synesis_coder.modes.item_mode.runtime_banner"):
        # Cada passada roda até o primeiro pedido sem resposta; a "sessão" responde
        # pelo tipo (JSON ou texto), como a sessão do pesquisador faria.
        for _ in range(10):
            try:
                out = api.process_item(PROJECT_SOCIAL, BIBREF, "Residents were consulted.",
                                       client=cls())
                break
            except PendingRequest:
                for rid in list(queue.pending):
                    resp = tmp_path / "responses" / f"{rid}.txt"
                    if resp.exists():
                        continue
                    req = json.loads((tmp_path / "requests" / f"{rid}.json").read_text(encoding="utf-8"))
                    requests.append(req)
                    resp.write_text(payload if req["kind"] == "json" else block, encoding="utf-8")
    assert out is not None and f"ITEM @{BIBREF}" in out
    # A correção em texto livre chegou à sessão com o texto da fonte (A5).
    fixes = [r for r in requests if r["kind"] == "fix"]
    assert fixes and all("Residents were consulted." in json.dumps(r["messages"]) for r in fixes)


def test_cli_json_and_report_dir(monkeypatch, tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.cli import main
    from synesis_coder.modes import critique_mode

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    syn = tmp_path / "c.syn"
    syn.write_text(textwrap.dedent(f"""\
        ITEM @{BIBREF}
            text: a
        END ITEM
        """), encoding="utf-8")

    class _Critic:
        model, backend = "critic", "anthropic"

        def __init__(self):
            self.usage = MagicMock()
            self.usage.summary_line.return_value = "tokens: -"

        async def call_async(self, messages, **kw):
            return "# $divergence: 0.05"

    summary_file = tmp_path / "summary.json"
    reports = tmp_path / "agent_run" / "report"
    with patch.object(critique_mode, "LLMClient", return_value=_Critic()), \
         patch.object(critique_mode, "runtime_banner"):
        r = CliRunner().invoke(main, ["critique", str(syn), "--project", str(PROJECT_SOCIAL),
                                      "--concurrent", "1", "--json", str(summary_file),
                                      "--report-dir", str(reports)])
    assert r.exit_code == 0, r.output
    data = json.loads(summary_file.read_text(encoding="utf-8"))
    assert data["mode"] == "critique" and data["tasks_recorded"] == 1
    assert Path(data["run_dir"]).parent == reports.resolve()
    assert (Path(data["run_dir"]) / run_state.UNITS).is_file()
    assert run_state.REPORT_DIR_ENV not in __import__("os").environ  # restaurado
