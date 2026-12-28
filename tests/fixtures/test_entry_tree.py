"""The calls of an entry point as a tree, and its split into chapters (`wm_doc.entry_tree`)."""

from __future__ import annotations

from pathlib import Path

import pytest
from flowxml import FlowPackage, branch, case, invoke, string
from largeentry import CLAIM, DEEPEST, STAGES, claim_analysis, send

from wm_doc.effects import compute_service_facts
from wm_doc.entry_tree import CALL_BUDGET, CHAPTER_CALLS, EntryTree, read_tree
from wm_doc.entrypoints import EntryPointFacts, EntryPointReader
from wm_doc.ir import AnalysisResult


def _tree(analysis: AnalysisResult, name: str, budget: int = CALL_BUDGET) -> EntryTree:
    reader = EntryPointReader(analysis, compute_service_facts(analysis))
    return read_tree(reader, reader.sources[name], budget)


def _section(facts: EntryPointFacts, key: str) -> str:
    return next(section for section in facts.sections if section.key == key).markdown()


@pytest.fixture(scope="module")
def claim(tmp_path_factory: pytest.TempPathFactory) -> EntryTree:
    return _tree(claim_analysis(tmp_path_factory.mktemp("claims")), CLAIM)


def test_the_tree_goes_as_deep_as_the_calls_do(claim: EntryTree) -> None:
    calls = _section(claim.facts, "calls")

    assert f"            - `{DEEPEST}`" in calls
    assert "              - `ext.ledger:book`, when `/state` is `PAID`: outside the " in calls
    assert "not listed" not in calls
    assert f"in `{DEEPEST}`: on `/state`" in _section(claim.facts, "decisions")
    assert DEEPEST in claim.facts.services
    assert claim.facts.calls == claim.calls


def test_the_same_facts_in_the_same_order_as_the_short_ones(claim: EntryTree) -> None:
    """Down to the depth both list, the tree says what the short facts say."""
    keys = [section.key for section in claim.facts.sections]
    first = _section(claim.facts, "calls").splitlines()[:3]

    assert keys == ["arrival", "input", "output", "calls", "decisions", "effects", "failures"]
    assert first[0] == f"- `{CLAIM}`"
    assert first[1] == "  - `claims.register:run`"
    assert first[2] == "    - `claims.register:step1`"


def test_what_does_not_fit_is_the_deepest_and_is_counted(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", *(invoke(f"orders.a:s{i}") for i in range(5)))
    for outer in range(5):
        package.service(f"orders.a:s{outer}", *(invoke(f"orders.b:s{outer}x{i}") for i in range(4)))
        for inner in range(4):
            package.service(f"orders.b:s{outer}x{inner}", invoke(f"ext.sys:s{outer}x{inner}"))

    tree = _tree(package.analyze(), "orders.a:_get", budget=30)
    calls = _section(tree.facts, "calls")

    # 5 + 20 calls, then room for the steps of 5 of the 20 services of the third level.
    assert tree.calls == 30
    assert all(f"`orders.a:s{i}`" in calls for i in range(5))
    assert all(f"`orders.b:s{o}x{i}`" in calls for o in range(5) for i in range(4))
    assert calls.count("(its own calls are not listed)") == 15
    assert calls.splitlines()[-1] == "- the steps of 15 more called service(s) are not listed"


def test_the_calls_of_a_huge_handler_are_cut_and_counted(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", *(invoke(f"ext.sys:s{i}") for i in range(200)))

    tree = _tree(package.analyze(), "orders.a:_get")

    assert tree.calls == CALL_BUDGET
    assert "- 56 more call(s) of `orders.a:_get` are not listed" in _section(tree.facts, "calls")


def test_a_service_called_twice_is_listed_once(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", invoke("orders.a:one"), invoke("orders.a:two"))
    package.service("orders.a:one", invoke("orders.a:shared"))
    package.service("orders.a:two", invoke("orders.a:shared"), invoke("orders.a:one"))
    package.service("orders.a:shared", invoke("ext.sys:call"))

    calls = _section(_tree(package.analyze(), "orders.a:_get").facts, "calls")

    assert calls.count("`ext.sys:call`") == 1
    assert calls.count("`orders.a:shared` (its steps are listed once)") == 1
    assert calls.count("`orders.a:one` (its steps are listed once)") == 1


def test_every_effect_is_listed_with_the_service_that_has_it(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", *(invoke(f"orders.a:s{i}") for i in range(3)))
    for outer in range(3):
        package.service(f"orders.a:s{outer}", *(send(f"q/{outer}/{i}") for i in range(30)))

    effects = _section(_tree(package.analyze(), "orders.a:_get").facts, "effects")

    assert len(effects.splitlines()) == 90
    assert "`q/2/29`" in effects.splitlines()[-1]
    assert effects.splitlines()[-1].endswith("(in `orders.a:s2`)")


# --- chapters ------------------------------------------------------------------------------


def test_chapters_hold_every_call_once_in_order(claim: EntryTree) -> None:
    lines = [line for chapter in claim.chapters for line in chapter.lines]

    assert lines == list(claim.lines)
    assert len(claim.chapters) > 2
    assert all(0 < chapter.calls <= CHAPTER_CALLS for chapter in claim.chapters)


def test_calls_under_one_condition_stay_together(claim: EntryTree) -> None:
    for stage in STAGES:
        chapters = {
            chapter.number
            for chapter in claim.chapters
            for line in chapter.lines
            if line.call and line.call.target.startswith(f"claims.{stage}:a")
        }
        assert len(chapters) == 1


def test_a_condition_with_too_many_calls_is_split_inside(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service(
        "orders.a:_get",
        invoke("ext.sys:first"),
        invoke("orders.a:route"),
    )
    package.service(
        "orders.a:route",
        branch(case("A", *(invoke(f"ext.sys:s{i}") for i in range(30))), switch="/kind"),
        inputs=[string("kind")],
    )

    tree = _tree(package.analyze(), "orders.a:_get")

    assert [chapter.calls for chapter in tree.chapters] == [12, 12, 8]
    # The calls say their condition themselves; the service around them is shown again.
    assert [line.call.target for line in tree.chapters[1].around if line.call] == [
        "orders.a:_get",
        "orders.a:route",
    ]


def test_a_chapter_never_ends_right_after_a_service_it_goes_into(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service(
        "orders.a:_get",
        *(invoke(f"ext.sys:s{i}") for i in range(11)),
        invoke("orders.a:big"),
    )
    package.service("orders.a:big", *(invoke(f"ext.big:s{i}") for i in range(14)))

    first, second = _tree(package.analyze(), "orders.a:_get").chapters[:2]

    assert first.calls == 11
    assert second.lines[0].call is not None and second.lines[0].call.target == "orders.a:big"


def test_a_small_rest_joins_the_chapter_before_it(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", *(invoke(f"ext.sys:s{i}") for i in range(26)))

    tree = _tree(package.analyze(), "orders.a:_get")

    assert [chapter.calls for chapter in tree.chapters] == [12, 14]


def test_decisions_effects_and_failures_stand_where_they_happen(claim: EntryTree) -> None:
    for stage in STAGES:
        name = f"claims.{stage}:run"
        decided = [
            chapter
            for chapter in claim.chapters
            if any(item.service == name for item in chapter.decisions)
        ]
        sends = [
            chapter
            for chapter in claim.chapters
            if any(f"`claims/{stage}`" in line.text for line in chapter.effects)
        ]
        failing = [
            chapter
            for chapter in claim.chapters
            if any(line.text.startswith(f"`{name}` has ") for line in chapter.failures)
        ]

        assert len(decided) == len(sends) == len(failing) == 1
        targets = {line.call.target for line in decided[0].lines if line.call}
        assert f"claims.{stage}:a1" in targets  # the chapter with the calls it decides about
        starts = {line.call.target for line in failing[0].lines if line.call}
        assert f"claims.{stage}:step1" in starts


def test_chapter_decisions_keep_the_numbers_of_the_facts(claim: EntryTree) -> None:
    numbered = {item.number: item.key for item in claim.facts.decisions}
    in_chapters = [item for chapter in claim.chapters for item in chapter.decisions]

    assert {item.number: item.key for item in in_chapters} == numbered
    assert len(in_chapters) == len(numbered)
    assert "decision" in claim.chapters[0].decision_lines[0].text
