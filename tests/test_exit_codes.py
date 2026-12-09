"""Códigos de saída (A9, 0.16.0).

0 concluído; 1 erro; 2 erro de uso (click); 3 comando em lote concluído com tarefas
incompletas (falha, inconclusiva ou sem linha) ou `anchor --strict` não verificado;
4 conflito de entrada (nada gravado). Antes, o conflito saía com 2, o mesmo código do
erro de uso, e um lote com falhas saía com 0.
"""

from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import click
import pytest
from click.testing import CliRunner

from synesis_coder import run_state
from synesis_coder.cli import EXIT_CONFLICT, EXIT_PENDING, _batch_exit, main
from synesis_coder.ontology_publish import InputsChanged

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")


def _cmd(summary):
    @click.command()
    @_batch_exit
    def cmd():
        if summary is not None:
            run_state.LAST_SUMMARY = summary
        click.echo("done")

    return cmd


def _summary(**kw):
    base = {"incomplete": [], "not_recorded": [], "pending": []}
    base.update(kw)
    return base


def test_codes_are_distinct_from_click_usage_error():
    assert (EXIT_PENDING, EXIT_CONFLICT) == (3, 4)
    assert issubclass(InputsChanged, RuntimeError)


@pytest.mark.parametrize("summary, code", [
    (None, 0),
    (_summary(), 0),
    (_summary(pending=["a#1"]), 0),            # sugestão de revisão: não é incompleta
    (_summary(incomplete=["a"]), EXIT_PENDING),
    (_summary(not_recorded=["b"]), EXIT_PENDING),
])
def test_batch_exit(summary, code):
    r = CliRunner().invoke(_cmd(summary))
    assert r.exit_code == code
    assert "done" in r.stdout


def test_batch_exit_ignores_a_previous_summary():
    run_state.LAST_SUMMARY = _summary(incomplete=["old"])
    assert CliRunner().invoke(_cmd(None)).exit_code == 0


def test_usage_error_is_still_2():
    assert CliRunner().invoke(main, ["abstract", "--no-such-option"]).exit_code == 2


def test_consolidate_conflict_exits_4(tmp_path):
    synp = tmp_path / "p.synp"
    synp.write_text("PROJECT p\nEND PROJECT\n", encoding="utf-8")
    with patch("synesis_coder.modes.consolidate_mode.consolidate",
               side_effect=InputsChanged("inputs changed")):
        r = CliRunner().invoke(main, ["consolidate", str(synp), "x", "--into", "y"])
    assert r.exit_code == EXIT_CONFLICT and "Conflict" in r.stderr


def test_phase_conflict_exits_4(tmp_path):
    synp = tmp_path / "p.synp"
    synp.write_text("PROJECT p\nEND PROJECT\n", encoding="utf-8")
    with patch("synesis_coder.modes.phase_mode.run_phase", side_effect=InputsChanged("inputs changed")):
        r = CliRunner().invoke(main, ["phase", str(synp), "definicoes"])
    assert r.exit_code == EXIT_CONFLICT, r.output


def _critique_cli(tmp_path, answers):
    from synesis_coder.modes import critique_mode

    syn = tmp_path / "c.syn"
    syn.write_text(textwrap.dedent("""\
        ITEM @abdin2024
            text: a
        END ITEM

        ITEM @abdin2024
            text: b
        END ITEM
        """), encoding="utf-8")

    class _Critic:
        model, backend = "critic-m", "anthropic"

        def __init__(self):
            self.usage = MagicMock()
            self.usage.summary_line.return_value = "tokens: -"

        async def call_async(self, messages, **kw):
            a = answers.pop(0)
            if isinstance(a, Exception):
                raise a
            return a

    with patch.object(critique_mode, "LLMClient", return_value=_Critic()), \
         patch.object(critique_mode, "runtime_banner"):
        return CliRunner().invoke(main, ["critique", str(syn), "--project", str(PROJECT_SOCIAL),
                                         "--concurrent", "1"])


def test_critique_with_suggestions_only_exits_0(tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    r = _critique_cli(tmp_path, ["# $divergence: 0.9", "# $divergence: 0.05"])
    assert r.exit_code == 0, r.output


def test_critique_with_failed_call_exits_3(tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    r = _critique_cli(tmp_path, [RuntimeError("down"), "# $divergence: 0.05"])
    assert r.exit_code == EXIT_PENDING, r.output
    assert "incomplete task" in r.stderr
