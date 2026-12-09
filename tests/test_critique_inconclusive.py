"""A crítica que falha, ou que não dá nota legível, não conta como aprovação (A1, 0.16.0).

Antes: a chamada que falhava e a resposta sem nota viravam "sem suspeita" (nota 0,0)
no critique e no refine, e entravam na concordância como ITEMs aprovados.
Agora ficam inconclusivas: contadas à parte e fora do denominador.
"""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from synesis_coder.modes import critique_mode, refine_mode
from synesis_coder.modes.critique_mode import (
    CRITIQUE_INCONCLUSIVE,
    _critique_single_item,
    _score_or_none,
)
from synesis_coder.modes.refine_mode import _build_metrics_header, _refine_single_item

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")

_ITEM = textwrap.dedent("""\
    ITEM @smith2024
        text: Community trust enables social acceptance of wind energy.
        chain: Trust -> ENABLES -> Social_Acceptance
    END ITEM""")

_SYN = textwrap.dedent("""\
    SOURCE @smith2024
        description: Study on community trust.
        method: survey
    END SOURCE

    ITEM @smith2024
        text: Community trust enables social acceptance of wind energy.
        chain: Trust -> ENABLES -> Social_Acceptance
    END ITEM

    ITEM @smith2024
        text: Environmental concern co-enables participation.
        chain: Environmental_Concern -> ENABLES -> Participation
    END ITEM
""")

_MIN_CTX = {"project_description": "test", "item_fields": {}, "source_fields": {},
            "bib_content": "", "required_item": []}


class _Critic:
    """Cliente fake: devolve, em ordem, respostas scriptadas ou exceções."""

    def __init__(self, answers, model="fake-critic"):
        self._answers = list(answers)
        self.model = model
        self.backend = "anthropic"
        self.usage = MagicMock(api_calls=0, input_tokens=0, output_tokens=0)
        self.usage.summary_line.return_value = "tokens: -"

    def supports_json_schema(self):
        return False

    async def call_async(self, messages, **kwargs):
        answer = self._answers.pop(0) if self._answers else "# $divergence: 0.0"
        if isinstance(answer, Exception):
            raise answer
        return answer


def _run(coro):
    return asyncio.run(coro)


def _single(answer, threshold=0.20):
    with patch.object(critique_mode, "_build_critique_source", return_value=("SRC", True)):
        return _run(_critique_single_item(_ITEM, "smith2024", _MIN_CTX, _Critic([answer]),
                                          asyncio.Semaphore(1), threshold))


# --- nota -----------------------------------------------------------------

@pytest.mark.parametrize("tags, expected", [
    (None, None),
    ({"reason": "none"}, None),
    ({"divergence": "high", "reason": "none"}, None),
    ({"divergence": "0.35"}, 0.35),
    ({"divergence": "0"}, 0.0),
])
def test_score_or_none(tags, expected):
    assert _score_or_none(tags) == expected


# --- critique: um ITEM ----------------------------------------------------

def test_failed_call_is_inconclusive_not_approved():
    assert _single(RuntimeError("API down")) is CRITIQUE_INCONCLUSIVE


def test_response_without_score_is_inconclusive():
    assert _single("# $reason: none\n# $comment: looks fine") is CRITIQUE_INCONCLUSIVE


def test_non_numeric_score_is_inconclusive():
    assert _single("# $divergence: high\n# $reason: wrong_direction") is CRITIQUE_INCONCLUSIVE


def test_score_below_threshold_is_judged_and_unmarked():
    assert _single("# $divergence: 0.05\n# $reason: none") is None


def test_score_above_threshold_returns_tags():
    tags = _single("# $divergence: 0.60\n# $reason: wrong_direction")
    assert isinstance(tags, dict) and tags["divergence"] == "0.60"


# --- critique: execução inteira -------------------------------------------

def test_process_critique_counts_inconclusive_apart(tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    syn = tmp_path / "corpus.syn"
    syn.write_text(_SYN, encoding="utf-8")
    critic = _Critic([RuntimeError("API down"), "# $divergence: 0.05\n# $reason: none"])

    with patch.object(critique_mode, "LLMClient", return_value=critic), \
         patch.object(critique_mode, "runtime_banner"):
        out = critique_mode.process_critique(syn_path=syn, project_path=PROJECT_SOCIAL,
                                             concurrent=1)

    synr = (tmp_path / "corpus.synr").read_text(encoding="utf-8")
    assert "metrics.items_inconclusive: 1" in synr
    # concordância sobre o único ITEM julgado (1 de 1), não sobre 2
    assert "metrics.agreement: 1.000" in synr
    assert "1 inconclusive" in out
    assert "over 1 judged" in out


def test_process_critique_all_failed_has_no_agreement(tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    syn = tmp_path / "corpus.syn"
    syn.write_text(_SYN, encoding="utf-8")
    critic = _Critic([RuntimeError("down"), RuntimeError("down")])

    with patch.object(critique_mode, "LLMClient", return_value=critic), \
         patch.object(critique_mode, "runtime_banner"):
        out = critique_mode.process_critique(syn_path=syn, project_path=PROJECT_SOCIAL,
                                             concurrent=1)

    synr = (tmp_path / "corpus.synr").read_text(encoding="utf-8")
    assert "metrics.agreement: n/a" in synr
    assert "metrics.items_inconclusive: 2" in synr
    assert "Agreement: n/a" in out


# --- refine ---------------------------------------------------------------

async def _passthrough_validate(candidate, ctx, client, **kwargs):
    return candidate, True


def _refine(critic_answers, gen_blocks=()):
    gen = _Critic([], model="fake-gen")
    blocks = list(gen_blocks)

    async def _re_extract(*args, **kwargs):
        return blocks.pop(0) if blocks else _ITEM

    with patch.object(refine_mode, "validate_and_fix_async", _passthrough_validate), \
         patch.object(refine_mode, "_re_extract", _re_extract), \
         patch.object(refine_mode, "_get_source_text", return_value="SRC"):
        return _run(_refine_single_item(_ITEM, "smith2024", _MIN_CTX, _Critic(critic_answers), gen,
                                        asyncio.Semaphore(1), suspicion_threshold=0.20,
                                        max_iter=2, thinking_budget=0))


def test_refine_initial_failure_keeps_item_and_is_inconclusive():
    res = _refine([RuntimeError("down")])
    assert res.inconclusive is True
    assert res.improved is False
    assert res.final_block == _ITEM
    assert res.trace == []


def test_refine_initial_without_score_is_inconclusive():
    res = _refine(["# $reason: none"])
    assert res.inconclusive is True


def test_refine_candidate_failure_keeps_previous_and_is_inconclusive():
    fixed = _ITEM.replace("ENABLES", "INFLUENCES")
    res = _refine(["# $divergence: 0.70\n# $reason: wrong_direction", RuntimeError("down")],
                  gen_blocks=[fixed])
    assert res.inconclusive is True
    assert res.final_block == _ITEM
    assert res.improved is False


def test_refine_judged_item_is_not_inconclusive():
    res = _refine(["# $divergence: 0.05\n# $reason: none"])
    assert res.inconclusive is False


def test_refine_metrics_count_inconclusive_and_skip_it_in_means():
    judged = refine_mode.RefineResult("a", "X", 0.1, 0.1, [refine_mode.IterationRecord(0, 0.1)])
    failed = refine_mode.RefineResult("b", "Y", 0.0, 0.0, [], inconclusive=True)
    header = _build_metrics_header([judged, failed], Path("c.syn"), "c", "g", 2, 0.20)
    assert "metrics.refine.items_inconclusive: 1" in header
    assert "metrics.refine.iterations_mean: 0.000" in header
    assert "$refine.@b.trace: n/a (inconclusive: critique failed)" in header
