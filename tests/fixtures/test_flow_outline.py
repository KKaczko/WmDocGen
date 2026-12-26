"""How a FLOW service runs, in plain words (`render.flow_outline`), and texts without ids.

Readers see calls, conditions, loops and failures in order; the ids of the analysis (D1, C3)
stay between the tool and the model.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from flowxml import (
    FlowPackage,
    branch,
    case,
    copy,
    exit_,
    invoke,
    loop,
    map_,
    repeat,
    seq,
    set_,
    string,
    transform,
    try_catch,
)

from wm_doc.flow_answers import name_ids
from wm_doc.flow_lineage import compute_flow_lineage
from wm_doc.flow_logic import FlowLogic, compute_flow_logic
from wm_doc.ir import FlowService
from wm_doc.render.flow_outline import (
    FlowOutline,
    flow_outline,
    outline_lines,
    render_flow_facts,
    render_flow_outline,
    shallow,
)
from wm_doc.service_docs import without_flow_ids


def _service(tmp_path: Path, *steps: str) -> FlowService:
    pkg = FlowPackage(tmp_path / "packages", "Words")
    pkg.service("words.api:subject", *steps, inputs=[string("s")])
    return pkg.analyze().services[0]


def _outline(tmp_path: Path, *steps: str, limit: int = 400) -> FlowOutline:
    service = _service(tmp_path, *steps)
    logic = compute_flow_logic(service)
    lineage = compute_flow_lineage(service, logic, {})
    found = flow_outline(service, logic, lineage, limit=limit)
    assert found is not None
    return found


def _lines(tmp_path: Path, *steps: str) -> list[str]:
    return outline_lines(_outline(tmp_path, *steps).steps)


def test_conditions_calls_and_ends_read_as_sentences(tmp_path: Path) -> None:
    assert _lines(
        tmp_path,
        invoke("x.api:first"),
        branch(
            case("A", invoke("x.api:a"), invoke("x.api:b")),
            case("$null", exit_("$flow", "FAILURE")),
            case("$default", map_(set_("/r", "1"))),
            switch="/s",
        ),
    ) == [
        "1. Calls `x.api:first`",
        "2. Depending on `/s`:",
        "   - `A`: calls `x.api:a`, then calls `x.api:b`",
        "   - missing: leaves the service with failure",
        "   - otherwise: only maps data",
    ]


def test_loops_repeats_and_failures(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        loop(branch(case("K", exit_("$iteration")), switch="/k"), in_array="/items"),
        repeat(invoke("x.api:poll"), count="3"),
        try_catch([invoke("x.api:work")], [invoke("x.api:log")], [invoke("x.api:cleanup")]),
    )

    text = "\n".join(lines)
    assert "1. For each element of `/items`:" in text
    assert "`K`: ends this round of the loop with success and goes on with the next" in text
    assert "2. Repeats while it fails, at most 3 more time(s): calls `x.api:poll`" in text
    assert "Tries: calls `x.api:work`" in text
    assert "If that fails: calls `x.api:log`" in text
    assert "Afterwards, also after a failure: calls `x.api:cleanup`" in text


def test_a_sequence_that_stops_at_a_success_keeps_its_groups(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        seq(seq(invoke("x.api:a"), invoke("x.api:b")), invoke("x.api:c"), exit_on="SUCCESS"),
    )

    assert lines == [
        "1. Tries these in turn until one succeeds:",
        "   - In this order: calls `x.api:a`, then calls `x.api:b`",
        "   - Calls `x.api:c`",
    ]


def test_steps_that_never_run_say_so(tmp_path: Path) -> None:
    lines = _lines(tmp_path, exit_("$flow"), invoke("x.api:after"))

    assert lines == ["1. Leaves the service with success", "2. Calls `x.api:after` (never runs)"]


def test_mapping_steps_and_platform_transformers_are_left_out(tmp_path: Path) -> None:
    lines = _lines(
        tmp_path,
        map_(set_("/a", "1"), transform("pub.string:toUpper", inputs=[copy("/a", "/inString")])),
        branch(case("A", invoke("x.api:a")), switch="/s"),
    )

    assert not [line for line in lines if "pub.string" in line]
    assert lines[0] == "1. Depending on `/s`:"


def test_a_service_with_nothing_conditional_has_no_outline(tmp_path: Path) -> None:
    service = _service(tmp_path, map_(set_("/a", "b")), invoke("x.api:plain"))
    logic = compute_flow_logic(service)

    assert flow_outline(service, logic) is None
    assert render_flow_outline(None) == "" and render_flow_facts(None) == ""


def test_a_cut_outline_counts_what_it_leaves_out(tmp_path: Path) -> None:
    steps = [branch(case("A", invoke(f"x.api:s{n}")), switch="/s") for n in range(10)]

    whole = _outline(tmp_path / "a", *steps)
    cut = _outline(tmp_path / "b", *steps, limit=12)

    assert whole.hidden == 0
    # A BRANCH, its case and call, "any other value" and "missing" with what they do.
    assert cut.hidden == 10 * 7 - 12
    assert f"... and {cut.hidden} more step(s) not shown" in render_flow_outline(cut)
    assert cut.steps[0] == whole.steps[0]


def test_shallow_keeps_the_outer_levels(tmp_path: Path) -> None:
    outline = _outline(tmp_path, branch(case("A", invoke("x.api:a")), switch="/s"))

    [step] = shallow(outline.steps, 2)
    assert [child.text for child in step.children] == ["`A`", "any other value", "missing"]
    assert all(child.children == () for child in step.children)


# --- ids become names -----------------------------------------------------------------------


@pytest.fixture
def logic(tmp_path: Path) -> FlowLogic:
    found = compute_flow_logic(
        _service(
            tmp_path,
            branch(
                case("A", invoke("x.api:first")), case("B", invoke("x.api:second")), switch="/s"
            ),
        )
    )
    assert found is not None
    return found


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("C1 checks it.", "`x.api:first` checks it."),
        ("Calls C2 last.", "Calls `x.api:second` last."),
        ("Calls `x.api:first` (C1).", "Calls `x.api:first`."),
        ("Runs when D1.c2.", "Runs when `/s` is `B`."),
        ("Depends on D1.", "Depends on the decision on `/s`."),
        ("C9 is unknown.", "C9 is unknown."),
        ("Reads `/C1/id`.", "Reads `/C1/id`."),
    ],
)
def test_ids_in_a_text_become_what_they_stand_for(
    logic: FlowLogic, text: str, expected: str
) -> None:
    assert name_ids(text, logic, "facts without ids") == expected


def test_an_id_that_is_a_word_of_the_facts_stays(logic: FlowLogic) -> None:
    assert name_ids("Reads C1.", logic, "input: C1 (string)") == "Reads C1."


def test_ids_an_earlier_version_wrote_are_dropped() -> None:
    old = (
        "## Detailed flow\n\n1. When `/s` is `A` (D1): Calls `x.api:first`.\n"
        "2. At the BRANCH on `/s` (D2): Chooses.\n3. Reads the field (D3) of the form.\n"
    )
    new = without_flow_ids(old)

    assert "1. When `/s` is `A`: Calls" in new and "2. At the BRANCH on `/s`: Chooses." in new
    assert "(D3)" in new  # a person's own words are not touched
    assert without_flow_ids(new) == new
