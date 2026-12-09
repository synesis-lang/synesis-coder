"""Codebook interno (`codebook.py`): fichas montadas na memória a partir dos .syn."""

from __future__ import annotations

from pathlib import Path

import pytest

from synesis_coder import codebook

PROJECT_SOCIAL = Path("d:/GitHub/case-studies/Sociology/Social_Acceptance/social_acceptance.synp")


class _T:
    def __init__(self, name):
        self.name = name


class _V:
    def __init__(self, label, index=-1):
        self.label, self.index = label, index


class _Spec:
    def __init__(self, t, relations=None, values=None):
        self.type = _T(t)
        self.relations = relations
        self.values = values


def _item(ref, text, chains, status=None, zone=None, codes=None):
    lines = [f"ITEM @{ref}", f"    text: {text}"]
    if zone:
        lines.append(f"    zone: {zone}")
    for i, c in enumerate(chains):
        lines.append(f"    chain: {c}")
        if status:
            lines.append(f"    status: {status[i]}")
    if codes:
        lines.append(f"    code: {codes}")
    return "\n".join(lines + ["END ITEM"])


def _ctx(contents, code=False):
    fields = {
        "text": _Spec("QUOTATION"),
        "zone": _Spec("ENUMERATED", values=[_V("Aim"), _V("Result")]),
        "chain": _Spec("CHAIN", relations={"INFLUENCES": "affects", "ENABLES": "makes possible"}),
        "status": _Spec("ORDERED", values=[_V("Affirmed", 0), _V("Negated", 1)]),
    }
    if code:
        fields["code"] = _Spec("CODE")
    return {"item_fields": fields, "annotation_contents": contents}


CONTENTS = {
    "b.syn": _item("r2", "Trust raises acceptance in town B.", ["trust -> INFLUENCES -> acceptance"], ["0"], "Result")
    + "\n\n" + _item("r3", "Cost blocks deployment.", ["cost -> INFLUENCES -> deployment"], ["1"], "Result"),
    "a.syn": _item("r1", "Trust enables acceptance here.", ["trust -> ENABLES -> acceptance",
                                                            "trust -> INFLUENCES -> acceptance"], ["0", "0"], "Aim"),
}


def test_cards_rank_by_use_and_never_show_chains():
    text = codebook.concept_cards(_ctx(CONTENTS), 10)
    lines = text.splitlines()
    assert lines[0] == codebook.CARDS_HEADER
    assert lines[1] == "- acceptance (3 uses, 2 sources)"
    assert lines[3] == "- trust (3 uses, 2 sources)"
    assert "->" not in text and "chains:" not in text  # F2: sem cadeias


def test_card_example_comes_from_the_most_common_chain():
    text = codebook.concept_cards(_ctx(CONTENTS), 10)
    # a cadeia mais comum de trust é INFLUENCES (2×): o trecho é do primeiro ITEM com ela, em ordem de arquivo
    trust = text.split("- trust")[1].splitlines()[1]
    assert trust == '    example: "Trust enables acceptance here."'


def test_limit_and_empty():
    assert codebook.concept_cards(_ctx(CONTENTS), 1).count("\n- ") == 1
    assert codebook.concept_cards(_ctx(CONTENTS), 0) == ""
    assert codebook.concept_cards(_ctx({}), 10) == ""


def test_output_does_not_depend_on_file_order():
    reordered = dict(reversed(list(CONTENTS.items())))
    assert codebook.concept_cards(_ctx(CONTENTS), 10) == codebook.concept_cards(_ctx(reordered), 10)
    assert codebook.closed_list_examples(_ctx(CONTENTS)) == codebook.closed_list_examples(_ctx(reordered))


def test_code_values_get_cards():
    contents = {"a.syn": _item("r1", "Participation matters.", [], codes="participation, trust")}
    text = codebook.concept_cards(_ctx(contents, code=True), 10)
    assert "- participation (1 uses, 1 sources)" in text and 'example: "Participation matters."' in text


def test_closed_lists_have_the_same_number_per_value_from_distinct_sources():
    ex = codebook.closed_list_examples(_ctx(CONTENTS), per_value=2)
    rel = ex["chain"].splitlines()
    assert rel[0] == codebook.EXAMPLES_HEADER
    assert sum(1 for line in rel if line.strip().startswith("INFLUENCES:")) == 2  # 3 usos, teto 2, fontes distintas
    assert sum(1 for line in rel if line.strip().startswith("ENABLES:")) == 1     # raro: o que existe
    assert all("(" in line and "->" in line for line in rel[1:])                  # relação mostra a tripla


def test_bundle_value_is_paired_with_its_chain_and_ordered_uses_the_index():
    status = codebook.closed_list_examples(_ctx(CONTENTS))["status"].splitlines()
    negated = [line for line in status if line.strip().startswith("1:")]
    assert negated == ['      1: "Cost blocks deployment." (cost -> INFLUENCES -> deployment)']
    assert not any(line.strip().startswith("Affirmed") for line in status)  # ORDERED: escreve o número


def test_item_level_value_has_no_chain_when_the_item_has_several():
    zone = codebook.closed_list_examples(_ctx(CONTENTS))["zone"]
    aim = [line for line in zone.splitlines() if line.strip().startswith("Aim:")]
    assert aim == ['      Aim: "Trust enables acceptance here."']


def test_comment_lines_are_not_part_of_values():
    contents = {"a.syn": "ITEM @r1\n    text: Trust here.\n    # a note\n    chain: trust -> ENABLES -> acceptance\nEND ITEM"}
    assert 'example: "Trust here."' in codebook.concept_cards(_ctx(contents), 5)


def test_env_switch_and_limit(monkeypatch):
    ctx = _ctx(CONTENTS)
    monkeypatch.setenv(codebook.ENV, "0")
    assert codebook.for_prompt(ctx) == ("", {})
    monkeypatch.setenv(codebook.ENV, "1")
    cards, examples = codebook.for_prompt(ctx)
    assert cards.count("\n- ") == 1 and examples
    monkeypatch.delenv(codebook.ENV)
    assert codebook.max_cards() == codebook.DEFAULT_MAX_CARDS


def test_for_prompt_is_cached_per_context(monkeypatch):
    monkeypatch.delenv(codebook.ENV, raising=False)
    ctx = _ctx(CONTENTS)
    first = codebook.for_prompt(ctx)
    ctx["annotation_contents"] = {}  # mesmo ctx: não recalcula
    assert codebook.for_prompt(ctx) == first


def test_extraction_prompt_has_the_codebook_and_the_critic_does_not(monkeypatch):
    if not PROJECT_SOCIAL.exists():
        pytest.skip("Projeto social_acceptance não encontrado")
    from synesis_coder.project_loader import load_project
    from synesis_coder.prompt_builder import build_abstract_values_prompt, build_critique_prompt

    monkeypatch.delenv(codebook.ENV, raising=False)
    ctx = load_project(PROJECT_SOCIAL, load_annotations=True)
    system = build_abstract_values_prompt(ctx, "x", "abstract")[0]["content"]
    assert codebook.CARDS_HEADER in system and codebook.EXAMPLES_HEADER in system
    assert system.index("EXISTING PROJECT CONCEPTS") < system.index(codebook.CARDS_HEADER)
    critic = "\n".join(m["content"] for m in build_critique_prompt(ctx, "ITEM @x\n    text: t\nEND ITEM", "src"))
    assert codebook.CARDS_HEADER not in critic and codebook.EXAMPLES_HEADER not in critic

    monkeypatch.setenv(codebook.ENV, "off")
    ctx2 = load_project(PROJECT_SOCIAL, load_annotations=True)
    system2 = build_abstract_values_prompt(ctx2, "x", "abstract")[0]["content"]
    assert codebook.CARDS_HEADER not in system2 and codebook.EXAMPLES_HEADER not in system2


# --- a referência em codificação não serve de exemplo a si mesma -----------------------------

def test_excluded_reference_leaves_cards_and_examples(monkeypatch):
    monkeypatch.delenv(codebook.ENV, raising=False)
    ctx = _ctx(CONTENTS)
    codebook.exclude(ctx, ["@r1"])
    cards, examples = codebook.for_prompt(ctx)
    assert "Trust enables acceptance here." not in cards
    assert "- trust (1 uses, 1 sources)" in cards  # contagem também sem r1
    assert all("Trust enables acceptance here." not in v for v in examples.values())


def test_cache_follows_the_excluded_set(monkeypatch):
    monkeypatch.delenv(codebook.ENV, raising=False)
    ctx = _ctx(CONTENTS)
    codebook.exclude(ctx, ["r1"])
    first = codebook.for_prompt(ctx)[0]
    codebook.exclude(ctx, ["r2"])
    second = codebook.for_prompt(ctx)[0]
    assert first != second and "Trust raises acceptance in town B." not in second


def test_abstract_batch_excludes_its_own_references(monkeypatch, tmp_path):
    import asyncio
    from unittest.mock import AsyncMock, patch

    from synesis_coder.modes import abstract_mode

    seen = {}

    async def fake(bibref, abstract, ctx, *a, **k):
        seen[bibref] = ctx.get("codebook_exclude")
        return bibref, f"SOURCE @{bibref}\nEND SOURCE\n", True

    ctx = _ctx(CONTENTS)
    with patch.object(abstract_mode, "_process_one_abstract", AsyncMock(side_effect=fake)):
        asyncio.run(abstract_mode._process_batch(
            [{"bibref": "r1", "abstract": "x"}, {"bibref": "@r9", "abstract": "y"}],
            ctx, object(), 2, tmp_path, True))
    assert seen["r1"] == frozenset({"r1", "r9"})
