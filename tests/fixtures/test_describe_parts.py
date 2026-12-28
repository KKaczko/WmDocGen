"""Large FLOW services described part by part (`describe_parts`, `flow_parts`).

One request per part, one for the whole; the ids of the analysis stay between the tool and the
model, every call is described once, and one bad part never loses the others.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml
from describe_answers import call_id, flow_items, item, prompt_calls
from fake_model import FakeModel
from flowxml import FlowPackage, branch, case, invoke
from largeflow import SUBJECT, large_package
from typer.testing import CliRunner

from wm_doc.cli import app
from wm_doc.config import load_config
from wm_doc.describe_parts import parts_prompt_hash
from wm_doc.describer import (
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    DescribeStats,
    DetailLevel,
    TextLength,
    coverage_targets,
    describe_services,
)
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.contract import ServiceDetail
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.write import render_data_files
from wm_doc.flow_answers import check_items, coverage_call_ids, flow_item
from wm_doc.flow_logic import compute_flow_logic
from wm_doc.flow_parts import (
    MAX_PARTS,
    PART_CALLS,
    PART_CHARS,
    SMALL_REST_CALLS,
    FlowPart,
    split_steps,
)
from wm_doc.ir import AnalysisResult
from wm_doc.ollama_provider import OllamaProviderError, ProviderErrorCode
from wm_doc.pseudocode import (
    LineKind,
    StepLine,
    callee_outputs_lookup,
    flow_step_lines,
)
from wm_doc.refresh import failure_in_text, without_good_text
from wm_doc.render.service_markdown import render_service_markdown
from wm_doc.service_docs import TOOL_SUMMARY, DocState, doc_path, read_doc

Payload = dict[str, Any]
ID_RE = re.compile(r"\b(?:D\d+(?:\.c\d+)?|C\d+|E\d+)\b")
PART_RE = re.compile(r"^steps of part (\d+):$", re.MULTILINE)
WHOLE = {
    "purpose": "Settles a batch of invoices.",
    "usage": "Not shown in the facts.",
    "data_effects": "Not shown in the facts.",
    "steps": ["Reads the batch.", "Handles each kind of invoice.", "Books the batch."],
    "error_handling": "Undoes the booking when it fails.",
    "designer_comment": "Settles a batch of invoices.",
}


def part_number(prompt: str) -> int | None:
    """The part a prompt asks for; None for the whole service."""
    match = PART_RE.search(prompt)
    return int(match.group(1)) if match else None


def good_part(prompt: str) -> Payload:
    number = part_number(prompt)
    # Lines around the part are context, so the items cover its own calls only.
    own = PART_RE.split(prompt)[-1]
    return {
        "heading": f"Part {number}: Group {number}",
        "summary": f"Runs the calls of group {number}.",
        "detailed_steps": flow_items(own),
    }


def good(prompt: str) -> Payload:
    return good_part(prompt) if part_number(prompt) is not None else dict(WHOLE)


class Setup:
    def __init__(self, tmp_path: Path, package: FlowPackage | None = None) -> None:
        self.root = tmp_path / "packages"
        self.package = package or large_package(self.root)
        self.analysis: AnalysisResult = self.package.analyze()
        self.docs = tmp_path / "service-docs"
        self.cache = tmp_path / "cache"
        self.stats = DescribeStats()

    def describe(
        self, answer: Callable[[str], Payload] = good, **overrides: Any
    ) -> tuple[FakeModel, DescribeResult]:
        provider = FakeModel(answer)
        values: dict[str, Any] = {
            "model": "fake-model",
            "scan_root": self.root,
            "config": load_config(None),
            "docs_dir": self.docs,
            "cache_dir": self.cache,
        }
        values.update(overrides)
        results, self.stats = describe_services(
            self.analysis, [SUBJECT], provider, DescribeOptions(**values)
        )
        return provider, results[0]

    def text(self) -> str:
        return doc_path(self.docs, self.package.name, SUBJECT).read_text(encoding="utf-8")

    def narrative(self) -> str:
        return self.text().split("## Notes")[0]

    def lines(self) -> tuple[list[StepLine], tuple[str, ...]]:
        """The pseudo-code of the service, and the ids of the calls that matter."""
        by_name = {service.identity.full_name: service for service in self.analysis.services}
        service = by_name[SUBJECT]
        logic = compute_flow_logic(service)
        assert logic is not None
        lines = flow_step_lines(
            service,
            lambda _name: None,
            logic=logic,
            callee_outputs=callee_outputs_lookup(by_name),
        )
        return lines, coverage_call_ids(logic, coverage_targets(service))


# --- splitting ------------------------------------------------------------------------------


@pytest.mark.parametrize("max_chars", [PART_CHARS, 4_000, 900])
def test_parts_keep_every_line_once_and_cut_between_steps(tmp_path: Path, max_chars: int) -> None:
    lines, coverage = Setup(tmp_path).lines()

    parts = split_steps(lines, coverage, max_chars)

    assert [line for part in parts for line in part.lines] == lines
    assert 2 <= len(parts) <= MAX_PARTS
    for part in parts:
        assert len(part.refs & set(coverage)) <= PART_CALLS + SMALL_REST_CALLS
        # A part starts with a step of its own: not with a mapping line, and never right after
        # the heading of the block it belongs to.
        assert part.lines[0].kind is not LineKind.DETAIL
        assert part.lines[-1].kind is not LineKind.BLOCK
        for heading in part.around:
            assert f"{heading.text}  (around this part)" in part.text()


def test_a_part_inside_a_block_shows_the_conditions_around_it(tmp_path: Path) -> None:
    lines, coverage = Setup(tmp_path).lines()

    parts = split_steps(lines, coverage, 900)

    inside = [part for part in parts if part.around]
    assert inside
    assert any(part.shown > part.refs for part in inside)  # a BRANCH or case has an id
    for part in inside:
        depths = [line.depth for line in part.around]
        assert depths == sorted(set(depths)) and depths[-1] < part.lines[0].depth


def test_a_step_larger_than_a_part_stays_whole() -> None:
    step = [StepLine("[C1] CALL a:b", 0, LineKind.STEP, "C1", "a:b")]
    mappings = [StepLine(f"  /f{n} -> /g{n}", 1, LineKind.DETAIL) for n in range(50)]
    lines = [*step, *mappings, StepLine("[C2] CALL a:c", 0, LineKind.STEP, "C2", "a:c")]

    parts: tuple[FlowPart, ...] = split_steps(lines, ("C1", "C2"), 100)

    assert [part.refs for part in parts] == [{"C1"}, {"C2"}]


def test_a_very_large_flow_gets_larger_parts_not_more_of_them() -> None:
    count = 600
    lines = [StepLine(f"[C{n}] CALL a:s{n}", 0, LineKind.STEP, f"C{n}") for n in range(count)]

    parts = split_steps(lines, [line.ref or "" for line in lines], PART_CHARS)

    assert len(parts) <= MAX_PARTS
    assert sum(len(part.lines) for part in parts) == count


# --- the requests ---------------------------------------------------------------------------


def test_a_large_service_is_asked_part_by_part_and_then_as_a_whole(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    provider, result = setup.describe()

    assert result.outcome is DescribeOutcome.GENERATED
    numbers = [part_number(prompt) for prompt in provider.prompts]
    total = len(numbers) - 1
    assert total >= 3
    assert numbers == [*range(1, total + 1), None]
    assert result.note == f"{total} parts"
    assert (setup.stats.in_parts, setup.stats.parts, setup.stats.parts_by_tool) == (1, total, 0)

    # Every call is asked about in exactly one part.
    asked = [
        found
        for prompt in provider.prompts[:-1]
        for found, _target, _case in prompt_calls(PART_RE.split(prompt)[-1])
    ]
    _lines, coverage = setup.lines()
    assert sorted(asked) == sorted(set(asked))
    assert set(coverage) <= set(asked)


def test_later_parts_know_what_ran_before_and_what_it_returned(tmp_path: Path) -> None:
    provider, _result = Setup(tmp_path).describe()

    first, second = provider.prompts[:2]
    assert "earlier parts:" not in first and "returned by calls of earlier parts" not in first
    assert "part 1, Group 1: Runs the calls of group 1." in second
    assert "returned by calls of earlier parts (now in the pipeline):" in second
    assert re.search(r"^  billing\.batch:readBatch: .*status", second, re.MULTILINE)


def test_the_last_request_reads_the_described_parts_without_ids(tmp_path: Path) -> None:
    provider, _result = Setup(tmp_path).describe()

    whole = provider.prompts[-1]
    facts = whole.split("```")[1]
    assert "the flow, part by part:" in facts and "structure of the flow:" in facts
    assert "Runs the calls of group 1." in facts
    assert not ID_RE.search(facts)
    assert "CALL billing" not in facts  # no pseudo-code
    assert "detailed_steps" not in provider.requests[-1].schema["properties"]


def test_an_ordinary_service_is_still_asked_once(tmp_path: Path) -> None:
    root = tmp_path / "packages"
    pkg = FlowPackage(root, "Billing")
    calls = [invoke(f"x.api:step{index}") for index in range(20)]  # the limit itself
    pkg.service(SUBJECT, branch(case("A", *calls), switch="/kind"))
    setup = Setup(tmp_path, pkg)

    def answer(prompt: str) -> Payload:
        assert part_number(prompt) is None
        return {**WHOLE, "detailed_steps": flow_items(prompt)}

    provider, result = setup.describe(answer)

    assert result.outcome is DescribeOutcome.GENERATED
    assert len(provider.requests) == 1
    assert "### Part" not in setup.text()
    assert setup.stats.in_parts == 0


def test_a_brief_description_needs_no_parts(tmp_path: Path) -> None:
    provider, result = Setup(tmp_path).describe(
        lambda _prompt: dict(WHOLE), detail=DetailLevel.BRIEF
    )

    assert result.outcome is DescribeOutcome.GENERATED
    assert len(provider.requests) == 1


# --- the description ------------------------------------------------------------------------


def test_the_file_holds_one_text_with_every_call_and_no_ids(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    setup.describe()

    text = setup.text()
    assert not ID_RE.search(text), ID_RE.findall(text)
    narrative = setup.narrative()
    assert narrative.index("## Main steps") < narrative.index("## Detailed flow")
    assert narrative.index("### Part 1: Group 1") < narrative.index("### Part 2: Group 2")
    assert narrative.index("### Part 2") < narrative.index("## Error handling")
    called = {
        dependency.target_service
        for dependency in setup.analysis.unique_dependencies
        if dependency.source_service == SUBJECT
    }
    assert len(called) == 36
    assert not [target for target in called if f"`{target}`" not in narrative]
    # The tool writes the condition, in words, once for the calls of the same case.
    assert "When `/kind` is `EXPORT`: Calls `billing.export:step1`. Calls" in narrative


def test_the_parts_reach_the_page_and_the_explorer(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe()
    doc = read_doc(doc_path(setup.docs, setup.package.name, SUBJECT))
    assert doc is not None and doc.state() is DocState.DRAFT
    service = next(
        item for item in setup.analysis.services if item.identity.full_name == SUBJECT
    )

    page = render_service_markdown(service, doc=doc)
    assert "\n### Detailed flow\n" in page and "\n#### Part 1: Group 1\n" in page

    inputs = explorer_inputs(setup.analysis, setup.root, load_config(None), docs_dir=setup.docs)
    options = ExplorerOptions(dataset_kind="synthetic", descriptions="all")
    [detail] = [
        detail
        for path, content in render_data_files(build_bundle(inputs, options)).items()
        if path.startswith("services/")
        for detail in [ServiceDetail.model_validate_json(content)]
        if detail.name == SUBJECT
    ]
    assert detail.description is not None
    [flow] = [part for part in detail.description.sections if part.key == "detailedFlow"]
    assert [segment.model_dump()["text"] for segment in flow.parts[0].heading] == [
        "Part 1: Group 1"
    ]
    assert flow.parts[0].paragraphs and flow.parts[0].items and not flow.items
    linked = [segment for item in flow.parts[0].items for segment in item if segment.kind == "code"]
    assert any(segment.ref for segment in linked)  # calls link to their service pages


def test_the_same_answers_give_the_same_file(tmp_path: Path) -> None:
    first, second = Setup(tmp_path / "a"), Setup(tmp_path / "b")
    first.describe()
    second.describe()

    assert first.text() == second.text()


def test_ids_in_the_models_text_become_names(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    def answer(prompt: str) -> Payload:
        payload = good(prompt)
        if part_number(prompt) == 1:
            payload["summary"] = f"Starts with {call_id(prompt, 'billing.batch:readBatch')}."
        return payload

    setup.describe(answer)

    assert "Starts with `billing.batch:readBatch`." in setup.narrative()


def test_services_the_model_sums_up_are_named_by_the_tool(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    def answer(prompt: str) -> Payload:
        payload = good(prompt)
        if part_number(prompt) == 2:
            export = [
                found
                for found, target, _case in prompt_calls(PART_RE.split(prompt)[-1])
                if target.startswith("billing.export:")
            ]
            steps = payload["detailed_steps"]
            others = [step for step in steps if step["calls"][0] not in export]
            case_id = next(step["case"] for step in steps if step["calls"][0] in export)
            payload["detailed_steps"] = [
                item("Runs the six export steps", *export, case=case_id),
                *others,
            ]
        return payload

    _provider, result = setup.describe(answer)

    assert result.outcome is DescribeOutcome.GENERATED
    names = ", ".join(f"`billing.export:step{index}`" for index in range(1, 7))
    assert (
        f"When `/kind` is `EXPORT`: Runs the six export steps. Services called: {names}."
    ) in setup.narrative()


def test_a_part_says_nothing_about_the_cases_of_other_parts(tmp_path: Path) -> None:
    # A small model wrote "nothing runs" about a BRANCH whose other cases it had not seen.
    setup = Setup(tmp_path)

    def answer(prompt: str) -> Payload:
        payload = good(prompt)
        if part_number(prompt) == 1:
            payload["detailed_steps"] += [
                {"text": "Nothing else runs.", "decision": "D2", "case": "", "calls": []},
                {"text": "Rejected ones end here.", "decision": "D1", "case": "", "calls": []},
            ]
        return payload

    provider, result = setup.describe(answer)

    assert "its other cases are in other parts: say nothing about them" in provider.prompts[0]
    assert result.outcome is DescribeOutcome.GENERATED
    assert "Nothing else runs." not in setup.narrative()
    assert "Rejected ones end here." in setup.narrative()  # D1 is in this part as a whole


# --- answers that fail ----------------------------------------------------------------------


def _one_item_for_all(prompt: str, part: int) -> Payload:
    """A good answer, except that `part` puts all its calls in one item without a case."""
    payload = good(prompt)
    if part_number(prompt) == part:
        own = PART_RE.split(prompt)[-1]
        payload["detailed_steps"] = [
            item("Calls every service.", *(found for found, *_ in prompt_calls(own)))
        ]
    return payload


def test_a_rejected_part_is_written_by_the_tool(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    provider, result = setup.describe(lambda prompt: _one_item_for_all(prompt, 2))

    assert result.outcome is DescribeOutcome.GENERATED
    assert result.note is not None and result.note.endswith("1 written by the tool")
    assert setup.stats.parts_by_tool == 1
    second = [prompt for prompt in provider.prompts if part_number(prompt) == 2]
    assert len(second) == 2  # one corrective retry
    narrative = setup.narrative()
    part = narrative.split("### Part 2")[1].split("### Part 3")[0]
    assert TOOL_SUMMARY in part and "Calls every service." not in narrative
    for _found, target, _case in prompt_calls(PART_RE.split(second[0])[-1]):
        assert f"`{target}`" in part
    assert not ID_RE.search(narrative)


def test_an_unverified_part_is_kept_and_marked_on_request(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    _provider, result = setup.describe(
        lambda prompt: _one_item_for_all(prompt, 2), keep_unverified=True
    )

    assert result.outcome is DescribeOutcome.UNVERIFIED
    doc = read_doc(doc_path(setup.docs, setup.package.name, SUBJECT))
    assert doc is not None and doc.unverified_flow
    assert all(problem.startswith("part 2, ") for problem in doc.unverified_flow)
    assert "Calls every service." in setup.narrative()
    assert not ID_RE.search(setup.text())


def test_all_parts_rejected_writes_nothing(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    def answer(prompt: str) -> Payload:
        assert part_number(prompt) is not None, "the whole is not asked without any part"
        return {"heading": "Any", "summary": "Calls `made.up:service`.", "detailed_steps": []}

    _provider, result = setup.describe(answer)

    assert result.outcome is DescribeOutcome.REJECTED
    assert not doc_path(setup.docs, setup.package.name, SUBJECT).exists()


def test_a_run_that_stopped_halfway_continues_from_the_cache(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    def failing(prompt: str) -> Payload:
        if part_number(prompt) == 3:
            raise OllamaProviderError(ProviderErrorCode.TIMEOUT, "Timed out.")
        return good(prompt)

    _provider, stopped = setup.describe(failing)
    assert stopped.outcome is DescribeOutcome.FAILED
    assert stopped.note is not None and stopped.note.startswith("part 3 of ")
    assert not doc_path(setup.docs, setup.package.name, SUBJECT).exists()

    provider, result = setup.describe()
    assert result.outcome is DescribeOutcome.GENERATED
    assert [part_number(prompt) for prompt in provider.prompts][0] == 3  # 1 and 2 are cached

    again, cached = setup.describe(redo_drafts=True)
    assert cached.outcome is DescribeOutcome.CACHED and again.requests == []


def test_a_call_of_another_part_is_a_violation(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    lines, coverage = setup.lines()
    first, second = split_steps(lines, coverage, PART_CHARS)[:2]
    service = next(
        item for item in setup.analysis.services if item.identity.full_name == SUBJECT
    )
    logic = compute_flow_logic(service)
    assert logic is not None
    own = sorted(first.refs & set(coverage), key=lambda ref: int(ref[1:]))
    other = min(second.refs & set(coverage), key=lambda ref: int(ref[1:]))

    def problems(*calls: str) -> list[str]:
        items = [flow_item("Calls it.", "", "", [ref]) for ref in calls]
        found = check_items(items, logic, coverage, first.text(), part=first.refs)
        return [problem.message for problem in found if other in problem.message]

    assert problems(*own) == []
    assert problems(*own, other)


# --- wider runs and the preview -------------------------------------------------------------


def test_a_clean_generation_continues_inside_a_large_service(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe()

    def fails(prompt: str) -> Payload:
        if part_number(prompt) == 3:
            raise OllamaProviderError(ProviderErrorCode.TIMEOUT, "Timed out.")
        return good(prompt)

    provider, result = setup.describe(fails, regenerate=True)
    assert result.outcome is DescribeOutcome.FAILED
    assert len(provider.requests) == 3

    provider, result = setup.describe(regenerate=True)
    assert result.outcome is DescribeOutcome.GENERATED
    asked = [part_number(prompt) for prompt in provider.prompts]
    assert 1 not in asked and 2 not in asked  # the first run wrote these two
    assert asked[0] == 3 and asked[-1] is None

    provider, result = setup.describe(regenerate=True)
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []


def test_a_dry_run_counts_the_parts(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    provider, result = setup.describe(dry_run=True)
    planned = setup.stats.planned_requests
    assert result.outcome is DescribeOutcome.PLANNED and provider.requests == []

    provider, _result = setup.describe()
    assert planned == len(provider.requests)


@pytest.mark.parametrize("keep_unverified", [False, True])
def test_a_text_with_more_failed_parts_never_replaces_a_better_one(
    tmp_path: Path, keep_unverified: bool
) -> None:
    setup = Setup(tmp_path)
    setup.describe()
    text = setup.narrative().split("---", 2)[2]

    def one_fails(prompt: str) -> Payload:
        return _one_item_for_all(prompt, 2)

    options = {"regenerate": True, "keep_unverified": keep_unverified}
    _provider, result = setup.describe(one_fails, **options)
    assert result.outcome is DescribeOutcome.KEPT
    assert setup.narrative().split("---", 2)[2] == text

    provider, result = setup.describe(one_fails, **options)
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []


def test_a_stronger_model_writes_the_parts_the_usual_one_failed_at(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(lambda prompt: _one_item_for_all(prompt, 2))
    doc = read_doc(doc_path(setup.docs, setup.package.name, SUBJECT))
    assert doc is not None and doc.tool_parts == 1
    assert without_good_text([SUBJECT], {}, {SUBJECT: doc}) == [SUBJECT]
    assert failure_in_text(doc) == "1 part(s) written by the tool, not by the model"

    # A normal run is content with it.
    provider, result = setup.describe(model="strong")
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []

    provider, result = setup.describe(model="strong", rejected=True)
    assert result.outcome is DescribeOutcome.GENERATED and provider.requests
    assert TOOL_SUMMARY not in setup.narrative()


# --- a paragraph per part (`--length`: auto and long, not short) ----------------------------

PARAGRAPH_ASKED = "- summary: a paragraph of three to six sentences"
SENTENCE = "It reads the invoice, checks its kind and hands the status to the next step. "


def long_answer(prompt: str) -> Payload:
    payload = good(prompt)
    if PARAGRAPH_ASKED in prompt:
        payload["summary"] = f"Runs the calls of group {part_number(prompt)}. " + SENTENCE * 9
    return payload


def front_matter(setup: Setup) -> dict[str, Any]:
    found: dict[str, Any] = yaml.safe_load(setup.text().split("---")[1])
    return found


@pytest.mark.parametrize("length", [None, TextLength.AUTO, TextLength.LONG])
def test_a_large_service_gets_a_paragraph_for_every_part(
    tmp_path: Path, length: TextLength | None
) -> None:
    setup = Setup(tmp_path)

    provider, result = setup.describe(long_answer, length=length)

    assert result.outcome is DescribeOutcome.GENERATED
    parts = [prompt for prompt in provider.prompts if part_number(prompt) is not None]
    assert len(parts) == len(provider.prompts) - 1 > 2
    assert all(PARAGRAPH_ASKED in prompt for prompt in parts)
    assert setup.narrative().count(SENTENCE.strip()) == 9 * len(parts)
    assert front_matter(setup).get("length") == ("long" if length is TextLength.LONG else None)
    # Later parts get the short version, so that more of the earlier parts fit.
    context = next(line for line in parts[1].splitlines() if line.startswith("  part 1, Group 1:"))
    assert len(context) < 450


def test_short_runs_ask_the_same_questions_as_before(tmp_path: Path) -> None:
    """The prompts of `--length short`, frozen: a change here makes every short draft older."""
    hashes = {
        level.value: parts_prompt_hash(level, "system", full=False) for level in DetailLevel
    }
    assert hashes == {
        "brief": "08eb32637b3f",
        "standard": "3d5962b1339d",
        "thorough": "fe4190ac1ec8",
        "deep": "19669f953be5",
    }
    setup = Setup(tmp_path)
    provider, _result = setup.describe(length=TextLength.SHORT)
    assert not any(PARAGRAPH_ASKED in prompt for prompt in provider.prompts)
    assert front_matter(setup)["length"] == "short"


def test_the_file_keeps_its_length(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(long_answer, length=TextLength.SHORT)

    # Neither a normal run nor `--update-drafts` takes a short text for an older one.
    provider, result = setup.describe(long_answer, update_drafts=True)
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []
    provider, result = setup.describe(long_answer, redo_drafts=True, refresh=True)
    assert result.outcome is DescribeOutcome.GENERATED
    assert not any(PARAGRAPH_ASKED in prompt for prompt in provider.prompts)
    assert front_matter(setup)["length"] == "short"

    provider, _result = setup.describe(long_answer, update_drafts=True, length=TextLength.AUTO)
    assert PARAGRAPH_ASKED in provider.prompts[0]
    assert "length" not in front_matter(setup)


def test_an_existing_draft_gets_longer_only_on_request(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(length=TextLength.SHORT)

    provider, result = setup.describe(long_answer, length=TextLength.LONG)
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []
    assert setup.stats.older == 1

    _provider, result = setup.describe(long_answer, length=TextLength.LONG, update_drafts=True)
    assert result.outcome is DescribeOutcome.GENERATED
    assert SENTENCE.strip() in setup.narrative()


def test_auto_and_long_are_the_same_for_an_ordinary_service(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path / "packages", "Billing")
    pkg.service(SUBJECT, *(invoke(f"x.api:step{index}") for index in range(5)))
    setup = Setup(tmp_path, pkg)

    def answer(prompt: str) -> Payload:
        return {**WHOLE, "detailed_steps": flow_items(prompt)}

    first, _result = setup.describe(answer)
    options = {"length": TextLength.LONG, "update_drafts": True}
    again, result = setup.describe(answer, **options)
    assert result.outcome is DescribeOutcome.UNCHANGED and again.requests == []
    assert setup.stats.older == 0

    again, _result = setup.describe(answer, length=TextLength.LONG, redo_drafts=True, refresh=True)
    assert again.prompts == first.prompts
    assert "length" not in front_matter(setup)


def test_a_clean_generation_of_another_length_is_another_one(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(regenerate=True, length=TextLength.SHORT)

    _provider, result = setup.describe(long_answer, regenerate=True, length=TextLength.LONG)
    assert result.outcome is DescribeOutcome.GENERATED
    assert SENTENCE.strip() in setup.narrative()

    provider, result = setup.describe(long_answer, regenerate=True, length=TextLength.LONG)
    assert result.outcome is DescribeOutcome.UNCHANGED and provider.requests == []


def test_the_describe_command_has_a_length(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    setup = Setup(tmp_path)
    model = FakeModel(long_answer)
    monkeypatch.setattr("wm_doc.cli.DESCRIBE_PROVIDER_FACTORY", lambda *a, **k: model)
    command = ["describe", str(setup.root), "--model", "m", "--no-cache", "--service", SUBJECT]
    command += ["--docs-dir", str(setup.docs), "--length", "long"]

    refused = CliRunner().invoke(app, [*command, "--detail", "brief"])
    assert refused.exit_code == 2
    assert "--length long needs a detailed flow" in refused.output
    assert model.requests == []

    result = CliRunner().invoke(app, command)
    assert result.exit_code == 0, result.output
    assert SENTENCE.strip() in setup.narrative()
