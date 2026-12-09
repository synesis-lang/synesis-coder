"""--verify (frente C, 0.17.0): triagem, crítico só nos suspeitos, reparo; e o modelo do crítico."""

from __future__ import annotations

import asyncio
import textwrap
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from synesis_coder.modes import refine_mode
from synesis_coder.verify import Verifier, triage

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")
SOURCE = "Community trust enables social acceptance of wind energy. Costs matter too."


class _T:
    def __init__(self, name):
        self.name = name


class _Spec:
    def __init__(self, t):
        self.type = _T(t)


CTX = {"item_fields": {"text": _Spec("QUOTATION"), "note": _Spec("MEMO"), "chain": _Spec("CHAIN")},
       "code_index": {"codes": ["Trust", "Social_Acceptance"]}}
KNOWN = {"trust", "social_acceptance"}

GOOD = textwrap.dedent("""\
    ITEM @smith2024
        text: Community trust enables social acceptance of wind energy.
        note: Trust is presented as enabling social acceptance.
        chain: Trust -> ENABLES -> Social_Acceptance
    END ITEM""")


def _block(text="Community trust enables social acceptance of wind energy.",
           note="Trust is presented as enabling social acceptance.",
           chain="Trust -> ENABLES -> Social_Acceptance"):
    return f"ITEM @smith2024\n    text: {text}\n    note: {note}\n    chain: {chain}\nEND ITEM"


# --- triagem ---------------------------------------------------------------------------

def test_clean_item_has_no_suspicion():
    assert triage(GOOD, CTX, SOURCE, KNOWN) == []


def test_anchoring_suspicion():
    s = triage(_block(text="A sentence that is not in the abstract."), CTX, SOURCE, KNOWN)
    assert any(x.startswith("anchoring") for x in s)


def test_memo_that_paraphrases_the_chain_is_not_suspect():
    # regra memo × chain retirada: paráfrase não é motivo para chamar o crítico
    assert triage(_block(note="The memo talks about something else."), CTX, SOURCE, KNOWN) == []


def test_new_concept_suspicion():
    s = triage(_block(chain="Trust -> ENABLES -> Brand_New", note="Trust and brand new."), CTX, SOURCE, KNOWN)
    assert s == ["new concept: `Brand_New` is not in the project's concept list"]


def test_no_source_text_skips_anchoring():
    assert triage(_block(text="not in source"), CTX, None, KNOWN) == []


# --- verificador ---------------------------------------------------------------------------

class _Critic:
    model, backend = "critic-m", "anthropic"

    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = 0
        self.usage = MagicMock()

    def supports_json_schema(self):
        return False

    async def call_async(self, messages, **kw):
        self.calls += 1
        a = self.answers.pop(0) if self.answers else "# $divergence: 0.0"
        if isinstance(a, Exception):
            raise a
        return a


async def _passthrough(candidate, ctx, client, **kw):
    return candidate, True


def _verify(syn, critic_answers, repaired_block=None):
    critic = _Critic(critic_answers)

    async def re_extract(*a, **k):
        return repaired_block or GOOD

    from synesis_coder.modes import critique_mode

    v = Verifier(critic=critic, generator=_Critic([]), threshold=0.20, rounds=2)
    prompt = [{"role": "user", "content": "structured critique"}]
    with patch.object(refine_mode, "validate_and_fix_async", _passthrough), \
         patch.object(refine_mode, "_re_extract", re_extract), \
         patch.object(refine_mode, "_get_source_text", return_value=SOURCE), \
         patch.object(critique_mode, "build_critique_prompt", return_value=prompt):
        out, summary = asyncio.run(v.verify(syn, "smith2024", CTX, SOURCE))
    return out, summary, critic, v


def test_items_without_suspicion_never_reach_the_critic():
    out, summary, critic, _ = _verify(GOOD, [])
    assert critic.calls == 0 and summary["suspects"] == 0 and out == GOOD


def test_suspect_with_low_divergence_is_kept():
    bad = _block(chain="Trust -> ENABLES -> Unrelated_Concept")
    out, summary, critic, _ = _verify(bad, ["# $divergence: 0.05"])
    assert critic.calls == 1 and summary["kept"] == 1 and out == bad
    assert summary["unresolved"] == 0


def test_suspect_is_repaired_when_the_candidate_scores_better():
    bad = _block(chain="Trust -> ENABLES -> Unrelated_Concept")
    out, summary, _, v = _verify(bad, ["# $divergence: 0.70", "# $divergence: 0.10"], repaired_block=GOOD)
    assert summary["repaired"] == 1 and out.strip() == GOOD
    assert v.stats["repaired"] == 1


def test_candidate_that_does_not_improve_is_not_adopted():
    bad = _block(chain="Trust -> ENABLES -> Unrelated_Concept")
    worse = _block(chain="Trust -> CAUSES -> Still_Unrelated")
    out, summary, _, _ = _verify(bad, ["# $divergence: 0.70", "# $divergence: 0.90"], repaired_block=worse)
    assert summary["repaired"] == 0 and out == bad
    # mantido com nota acima do limiar: não é aprovação
    assert summary["kept"] == 1 and summary["unresolved"] == 1


def test_critic_failure_is_inconclusive_and_keeps_the_item():
    bad = _block(chain="Trust -> ENABLES -> Unrelated_Concept")
    out, summary, _, _ = _verify(bad, [RuntimeError("down")])
    assert summary["inconclusive"] == 1 and out == bad


def test_only_the_suspect_block_changes_in_a_multi_item_text():
    bad = _block(chain="Trust -> ENABLES -> Unrelated_Concept")
    syn = "SOURCE @smith2024\nEND SOURCE\n\n" + GOOD + "\n\n" + bad
    out, summary, _, _ = _verify(syn, ["# $divergence: 0.70", "# $divergence: 0.10"], repaired_block=GOOD)
    assert summary == {**summary, "items": 2, "suspects": 1, "repaired": 1}
    assert out.startswith("SOURCE @smith2024") and out.count("ITEM @smith2024") == 2
    assert "Unrelated_Concept" not in out


# --- modelo do crítico ----------------------------------------------------------------------

def test_critique_model_env_is_used(monkeypatch):
    from synesis_coder.llm_client import get_critique_model

    monkeypatch.setenv("SYNESIS_CODER_CRITIQUE_MODEL", "critic/big")
    assert get_critique_model() == "critic/big"
    monkeypatch.delenv("SYNESIS_CODER_CRITIQUE_MODEL")
    assert get_critique_model() is None


# --- integração com o abstract ------------------------------------------------------------------

def test_abstract_with_verify_records_the_critic_in_the_report(monkeypatch, tmp_path):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder import run_state
    from synesis_coder.modes import abstract_mode
    from synesis_coder.project_loader import load_project

    ctx = load_project(PROJECT_SOCIAL, load_annotations=True)
    item_values = {"text": "Trust shapes acceptance.", "note": "Unrelated memo.",
                   "chain": [{"source": "Trust", "relation": "INFLUENCES", "target": "Brand_New_Concept"}]}

    class _Gen:
        model, backend, recorder = "gen-m", "anthropic", None

        def __init__(self):
            self.usage = MagicMock()

        def supports_json_schema(self):
            return True

        async def call_json_async(self, messages, schema, **kw):
            src = {k: "x" for k in ctx.get("required_source", [])}
            return {"source": src, "items": [item_values], "absence_reason": ""}

    critic = _Critic(["# $divergence: 0.05"])
    verifier = Verifier(critic=critic, generator=_Gen())
    with patch.object(abstract_mode, "validate_and_fix_async", _passthrough):
        bibref, out, ok = asyncio.run(abstract_mode._process_one_abstract(
            "abdin2024", "Trust shapes acceptance.", ctx, _Gen(), asyncio.Semaphore(1), 0, 1,
            verifier=verifier))
    assert ok and critic.calls == 1
    assert verifier.per_ref["abdin2024"]["suspects"] == 1

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    rep = run_state.RunReport.start(PROJECT_SOCIAL, "abstract", ["abdin2024"])
    from unittest.mock import AsyncMock

    with patch.object(abstract_mode, "_process_one_abstract", AsyncMock(return_value=(bibref, out, True))):
        asyncio.run(abstract_mode._process_batch(
            [{"bibref": "abdin2024", "abstract": "x"}], ctx, _Gen(), 1, tmp_path, True,
            report=rep, verifier=verifier))
    rec = rep._records[-1]
    assert rec["evaluation"]["interpretation"] == "accepted"
    assert rec["judged_by"] == {"interpretation": "critic:critic-m"}
    assert "1 suspect(s) of 1" in rec["note"]


# --- rótulo de campo TEXT fora do trecho (lacuna 2) ----------------------------------------------

CTX_T = {"item_fields": {**CTX["item_fields"], "theory": _Spec("TEXT"), "comment": _Spec("TEXT")},
         "code_index": CTX["code_index"]}


def _block_t(theory=None, comment=None, text="Community trust enables social acceptance of wind energy."):
    extra = "".join(f"\n    {k}: {v}" for k, v in (("theory", theory), ("comment", comment)) if v)
    return _block(text=text).replace("\nEND ITEM", extra + "\nEND ITEM")


def test_short_text_label_absent_from_the_excerpt_is_suspect():
    s = triage(_block_t(theory="Lean"), CTX_T, SOURCE, KNOWN, {"theory"})
    assert s == ["label outside excerpt: `theory: Lean` does not appear in the excerpt"]


def test_short_text_label_present_in_the_excerpt_is_not_suspect():
    # sem acento, caixa e aspas tipográficas diferentes: continua sendo o mesmo rótulo
    text = "O “Lean” na gestão: community trust enables social acceptance of wind energy."
    assert triage(_block_t(theory="lean", text=text), CTX_T, None, KNOWN, {"theory"}) == []
    text2 = "A Teoria da Contingencia explica a confianca."
    assert triage(_block_t(theory="teoria da contingência", text=text2), CTX_T, None, KNOWN, {"theory"}) == []


def test_each_listed_label_is_checked():
    text = "Lean and trust enable social acceptance of wind energy."
    s = triage(_block_t(theory="Lean; Six Sigma", text=text), CTX_T, None, KNOWN, {"theory"})
    assert s == ["label outside excerpt: `theory: Six Sigma` does not appear in the excerpt"]


def test_text_fields_are_not_checked_unless_the_project_shows_them_literal():
    assert triage(_block_t(theory="Lean"), CTX_T, SOURCE, KNOWN) == []
    assert triage(_block_t(theory="Lean"), CTX_T, SOURCE, KNOWN, {"comment"}) == []


def _ann(n_inside, n_outside, field="theory", value="Lean"):
    inside = "Lean thinking helps trust."
    other = "Trust enables acceptance."
    blocks = [f"ITEM @r{i}\n    text: {inside}\n    {field}: {value}\nEND ITEM" for i in range(n_inside)]
    blocks += [f"ITEM @s{i}\n    text: {other}\n    {field}: {value}\nEND ITEM" for i in range(n_outside)]
    return {"a.syn": "\n\n".join(blocks)}


def test_literal_field_is_learned_from_the_project_annotations():
    from synesis_coder.verify import literal_text_fields

    ctx = {**CTX_T, "annotation_contents": _ann(19, 1)}  # 95% dentro do trecho
    got = literal_text_fields(ctx)
    assert set(got) == {"theory"} and got["theory"][:2] == (20, 0.95)


def test_analytic_field_is_not_literal():
    from synesis_coder.verify import literal_text_fields

    # como `condition` no Social Acceptance 2.0: rótulo analítico, quase nunca no trecho
    ctx = {**CTX_T, "annotation_contents": _ann(3, 40, value="study scope")}
    assert literal_text_fields(ctx) == {}


def test_too_few_items_is_not_evidence():
    from synesis_coder.verify import literal_text_fields

    assert literal_text_fields({**CTX_T, "annotation_contents": _ann(10, 0)}) == {}
    assert literal_text_fields({**CTX_T}) == {}


def test_long_text_is_prose_and_is_not_checked():
    prose = "A longer free comment that paraphrases the passage in other words entirely"
    assert triage(_block_t(comment=prose), CTX_T, SOURCE, KNOWN, {"comment"}) == []


def test_label_check_needs_a_quotation_field():
    ctx = {"item_fields": {"theory": _Spec("TEXT")}, "code_index": {}}
    assert triage("ITEM @x\n    theory: Lean\nEND ITEM", ctx, SOURCE, set(), {"theory"}) == []


# --- tokens do crítico (lacuna 1) ---------------------------------------------------------------

def test_critic_usage_is_reported_apart_from_the_generator():
    from synesis_coder.token_usage import TokenUsage

    critic, gen = _Critic([]), _Critic([])
    critic.usage, gen.usage = TokenUsage(), TokenUsage()
    critic.usage.record(1200, 80)
    v = Verifier(critic=critic, generator=gen)
    assert v.critic_usage() is critic.usage
    d = v.critic_usage().as_dict()
    assert d["input_tokens"] == 1200 and d["output_tokens"] == 80 and d["api_calls"] == 1


def test_critic_that_is_the_generator_is_not_counted_twice():
    from synesis_coder.token_usage import TokenUsage

    same = _Critic([])
    same.usage = TokenUsage()
    v = Verifier(critic=same, generator=same)
    assert v.critic_shares_generator and v.critic_usage() is None


def test_mock_usage_is_ignored():
    v = Verifier(critic=_Critic([]), generator=_Critic([]))  # usage = MagicMock
    assert v.critic_usage() is None


def test_finish_keeps_extra_keys_without_overriding_derived_ones(monkeypatch, tmp_path):
    import json

    from synesis_coder import run_state

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"])
    rep.record("a", structure="accepted")
    usage = {"generator": {"input_tokens": 10}, "critic": {"input_tokens": 5}}
    s = rep.finish(extra={"usage": usage, "mode": "spoofed"})
    assert s["usage"] == usage and s["mode"] == "abstract"
    on_disk = json.loads((rep.run_dir / run_state.SUMMARY).read_text(encoding="utf-8"))
    assert on_disk["usage"]["critic"]["input_tokens"] == 5


def test_unresolved_suspect_goes_to_the_reading_queue(monkeypatch, tmp_path):
    from unittest.mock import AsyncMock

    from synesis_coder import run_state
    from synesis_coder.modes import abstract_mode

    monkeypatch.setenv(run_state.REPORT_ENV, "1")
    monkeypatch.setattr(run_state, "runs_dir", lambda p: tmp_path / "runs")
    rep = run_state.RunReport.start(tmp_path / "p.synp", "abstract", ["a"])
    v = Verifier(critic=_Critic([]), generator=_Critic([]))
    v.per_ref["a"] = {"items": 2, "suspects": 1, "repaired": 0, "kept": 1, "unresolved": 1,
                      "inconclusive": 0, "notes": ["kept (0.55): new concept: `x`"]}
    out = "SOURCE @a\nEND SOURCE\n\nITEM @a\n    text: t\nEND ITEM\n"
    with patch.object(abstract_mode, "_process_one_abstract", AsyncMock(return_value=("a", out, True))):
        asyncio.run(abstract_mode._process_batch(
            [{"bibref": "a", "abstract": "x"}], {}, _Critic([]), 1, tmp_path, True,
            report=rep, verifier=v))
    rec = rep._records[-1]
    assert rec["evaluation"]["interpretation"] == "rejected" and rec["queue"] == "pending"
    assert "1 unresolved" in rec["note"]
    s = rep.finish()
    assert s["pending"] == ["a"] and s["incomplete"] == []  # leitura pendente, não falha


def test_label_matches_by_word_start_and_ignores_accents():
    from synesis_coder.verify import _label_in, _norm

    assert _label_in("Teoria Marxiana", _norm("uma leitura marxista do trabalho"), frozenset({"teoria"}))
    assert not _label_in("Teoria Marxiana", _norm("a teoria do valor"), frozenset({"teoria"}))


def test_generic_words_are_learned_and_do_not_count():
    from synesis_coder.verify import literal_text_fields

    # 20 rótulos "Teoria <nome>" com o nome no trecho: "teoria" vira palavra genérica
    names = [f"Nome{chr(97 + i)}ximo" for i in range(20)]
    blocks = [f"ITEM @r{i}\n    text: Segundo {n}, a confiança cresce.\n    theory: Teoria {n}\nEND ITEM"
              for i, n in enumerate(names)]
    ctx = {**CTX_T, "annotation_contents": {"a.syn": "\n\n".join(blocks)}}
    got = literal_text_fields(ctx)
    assert "teoria" in got["theory"][2]
    # o trecho cita "teoria", mas não Lean: só a palavra genérica não basta
    block = _block_t(theory="Teoria Lean", text="A teoria explica a confiança.")
    s = triage(block, CTX_T, None, KNOWN, {"theory": got["theory"][2]})
    assert s == ["label outside excerpt: `theory: Teoria Lean` does not appear in the excerpt"]
