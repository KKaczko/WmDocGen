"""Long entry-point descriptions: one question per chapter and one for the whole."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from entryflows import JMS, order_analysis
from fake_model import FakeModel
from flowxml import FlowPackage, invoke
from largeentry import CLAIM, claim_analysis, claim_package
from typer.testing import CliRunner

from wm_doc.cli import app
from wm_doc.config import load_config
from wm_doc.describer import (
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    TextLength,
    approve_docs,
)
from wm_doc.effects import compute_service_facts
from wm_doc.entrypoint_docs import describe_entry_points, entry_states, load_entry_docs
from wm_doc.entrypoints import EntryPointReader
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.write import render_data_files
from wm_doc.glossary import Glossary, load_glossary
from wm_doc.ir import AnalysisResult
from wm_doc.refresh import without_good_text
from wm_doc.render.entry_markdown import write_entry_point_markdown
from wm_doc.service_docs import (
    TOOL_SUMMARY,
    UNVERIFIED_KEY,
    DocState,
    ServiceDoc,
    doc_path,
    entry_doc_path,
    new_doc,
    read_doc,
    write_doc,
)

KEY = f"entry:{CLAIM}"


@pytest.fixture(scope="module")
def analysis(tmp_path_factory: pytest.TempPathFactory) -> AnalysisResult:
    return claim_analysis(tmp_path_factory.mktemp("claims"))


def _own_calls(prompt: str) -> list[str]:
    """The services called in the part a prompt is about."""
    block = prompt.split("in order:\n", 1)[1].split("\ndecisions ", 1)[0]
    lines = [line for line in block.splitlines() if "(around this part)" not in line]
    return re.findall(r"^\s*- `([^`]+)`", "\n".join(lines), re.MULTILINE)


def _is_part(prompt: str) -> bool:
    return "- heading:" in prompt


def _answer(prompt: str) -> dict[str, Any]:
    if _is_part(prompt):
        number = re.search(r"what runs in part (\d+)", prompt)
        assert number is not None
        return {
            "heading": f"Stage {number[1]}",
            "summary": f"Does the work of stage {number[1]}.",
            "text": ["Runs " + ", ".join(f"`{name}`" for name in _own_calls(prompt)) + "."],
            "decisions": [
                {"decision": int(item), "text": f"Text of decision {item}."}
                for item in re.findall(r"decision (\d+), in", prompt)
            ],
        }
    return {
        "purpose": "Settles a claim. It arrives over REST.",
        "comes_in": "A claim with its number.",
        "steps": ["Does everything."],
        "decisions": [],
        "systems": "Sends messages about the claim.",
        "errors": "A missing kind ends the service.",
    }


def _options(tmp_path: Path, **overrides: Any) -> DescribeOptions:
    values: dict[str, Any] = {
        "model": "fake-model",
        "scan_root": tmp_path,
        "config": load_config(None),
        "docs_dir": tmp_path / "service-docs",
        "cache_dir": tmp_path / "cache",
    }
    values.update(overrides)
    return DescribeOptions(**values)


def _run(
    analysis: AnalysisResult,
    tmp_path: Path,
    model: FakeModel | None = None,
    name: str = CLAIM,
    **overrides: Any,
) -> tuple[DescribeResult, FakeModel]:
    model = model or FakeModel(_answer)
    results, _ = describe_entry_points(analysis, [name], model, _options(tmp_path, **overrides))
    return results[0], model


def _path(tmp_path: Path, package: str = "Claims", name: str = CLAIM) -> Path:
    return entry_doc_path(tmp_path / "service-docs", package, name)


def _doc(tmp_path: Path, package: str = "Claims", name: str = CLAIM) -> ServiceDoc:
    doc = read_doc(_path(tmp_path, package, name))
    assert doc is not None
    return doc


# --- the text ------------------------------------------------------------------------------


def test_a_large_entry_point_is_described_in_chapters(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    result, model = _run(analysis, tmp_path)

    doc = _doc(tmp_path)
    assert result.outcome is DescribeOutcome.GENERATED and result.note == "4 parts"
    assert [_is_part(prompt) for prompt in model.prompts] == [True] * 4 + [False]
    assert re.findall(r"^#{2,3} (.+)$", doc.narrative, re.MULTILINE) == [
        "Purpose",
        "What comes in",
        "What happens",
        "Detailed flow",
        "Part 1: Stage 1",
        "Part 2: Stage 2",
        "Part 3: Stage 3",
        "Part 4: Stage 4",
        "Systems and data",
        "When something fails",
    ]
    assert (
        "## What happens\n\n"
        "1. Stage 1: Does the work of stage 1.\n"
        "2. Stage 2: Does the work of stage 2.\n"
        "3. Stage 3: Does the work of stage 3.\n"
        "4. Stage 4: Does the work of stage 4.\n"
    ) in doc.narrative
    assert "- On `/state` (`claims.settle:level6`): Text of decision 4." in doc.narrative
    assert "Also runs here" not in doc.narrative
    assert doc.extra_front_matter["length"] == "long"
    assert doc.purpose_line() == "Settles a claim."


def test_a_decision_stands_in_the_chapter_that_takes_it(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    def silent(prompt: str) -> dict[str, Any]:
        return {**_answer(prompt), "decisions": []}

    _run(analysis, tmp_path, FakeModel(silent))

    chapters = _doc(tmp_path).narrative.split("\n### ")
    assert "- On `/kind` (`claims.register:run`): `REGISTER_A`: runs" in chapters[1]
    assert "(`claims.settle:level6`): `PAID`: runs `ext.ledger:book`" in chapters[3]


def test_small_entry_points_are_described_as_before(tmp_path: Path) -> None:
    result, model = _run(order_analysis(tmp_path / "packages"), tmp_path, name=JMS)

    doc = _doc(tmp_path, "Orders", JMS)
    assert result.outcome is DescribeOutcome.GENERATED
    assert len(model.requests) == 1 and "three to ten short items" in model.prompts[0]
    assert "length" not in doc.extra_front_matter and "## Decisions" in doc.narrative


def test_later_questions_know_what_the_earlier_ones_said(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _result, model = _run(analysis, tmp_path)

    first, second, *_rest, whole = model.prompts
    assert "earlier parts" not in first.split("Return JSON")[0].split("```")[1]
    assert "part 1, Stage 1: Does the work of stage 1." in second
    assert "part 4, Stage 4: Does the work of stage 4." in whole
    assert "what comes in:\n- `claimId`: string" in whole
    assert "Text of decision 4." in whole


def test_a_chapter_knows_what_the_called_services_do(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    docs = tmp_path / "service-docs"
    for name, extra in (("claims.register:step1", {}), ("claims.register:step2", {"bad": True})):

        class Text:
            def markdown(self, name: str = name) -> str:
                return (
                    f"## Purpose\n\nPurpose of {name}. More of it.\n\n"
                    f"## What it does to data\n\nData of {name}.\n\n"
                    f"## Main steps\n\n1. First of {name}.\n2. Second.\n\n## Error handling\n\n-\n"
                )

        doc = new_doc(name, "Claims", Text(), model="m", facts="f", facts_markdown="")
        if extra:
            doc.extra_front_matter[UNVERIFIED_KEY] = ["invented.name:here"]
        write_doc(doc_path(docs, "Claims", name), doc)

    _result, model = _run(analysis, tmp_path)

    prompt = model.prompts[0]
    assert "`claims.register:step1` | purpose: Purpose of claims.register:step1." in prompt
    assert "what it does to data: Data of claims.register:step1." in prompt
    assert "main steps: 1. First of claims.register:step1. 2. Second." in prompt
    assert "of claims.register:step2" not in prompt


# --- the checks ----------------------------------------------------------------------------


def test_calls_the_model_did_not_mention_are_added(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    def terse(prompt: str) -> dict[str, Any]:
        payload = _answer(prompt)
        if _is_part(prompt):
            # `step1` is one service in part 1, but two in part 2.
            payload["text"] = ["Runs `run`, `step1` and `a1`, `a2`, `a3`, then `pub.jms:send`."]
        return payload

    _run(analysis, tmp_path, FakeModel(terse))

    _head, first, second, *_rest = _doc(tmp_path).narrative.split("\n### ")
    assert "Also runs here: `claims.register:step2`; `claims.register:step3`." in first
    assert "`claims.check:step1`; `claims.check:step2`" in second
    assert "`claims.settle:step1`" in second


def test_a_call_added_by_the_tool_says_its_condition(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    def terse(prompt: str) -> dict[str, Any]:
        payload = _answer(prompt)
        return {**payload, "text": ["Runs."], "decisions": []} if _is_part(prompt) else payload

    _run(analysis, tmp_path, FakeModel(terse))

    # The decision text the tool writes names `ext.ledger:book`, so it is not added again.
    chapters = _doc(tmp_path).narrative.split("\n### ")
    first, third = (chapters[i].split("Also runs here: ")[1].split("\n")[0] for i in (1, 3))
    assert "`pub.jms:send`, unless `/kind` is missing or null" in first
    assert "`pub.jms:send` (2 calls under different conditions)" in third
    assert "ext.ledger:book" not in third


def _invents_in_part(number: int) -> Callable[[str], dict[str, Any]]:
    def answer(prompt: str) -> dict[str, Any]:
        payload = _answer(prompt)
        if f"what runs in part {number}," in prompt:
            payload["text"] = ["Calls `invented.service:doIt`."]
        return payload

    return answer


def test_a_refused_chapter_is_written_from_the_facts(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    result, model = _run(analysis, tmp_path, FakeModel(_invents_in_part(2)))

    doc = _doc(tmp_path)
    chapters = doc.narrative.split("\n### ")
    assert result.outcome is DescribeOutcome.GENERATED
    assert result.note == "4 parts, 1 written by the tool"
    assert len(model.requests) == 6  # one correction
    assert "invented" not in doc.render()
    assert doc.tool_parts == 1 and TOOL_SUMMARY in chapters[2]
    assert f"1. `{CLAIM}` calls `claims.check:run`.\n" in chapters[2]
    assert "2. `claims.check:run` calls `claims.check:step1`, then `claims" in chapters[2]
    assert "When `/kind` is `CHECK_A`: `claims.check:run` calls `claims.check:a1`" in chapters[2]
    assert "- On `/kind` (`claims.check:run`): `CHECK_A`: runs" in chapters[2]
    assert "\n2. Runs `claims.check:run`, `claims.check:step1`" in doc.narrative
    assert "Runs `claims.settle:step3`" in chapters[3]
    assert without_good_text([KEY], [], {KEY: doc}) == [KEY]
    # The question about the whole gets what the chapter does, not who wrote it.
    assert "`claims.check:run` calls `claims.check:step1`" in model.prompts[-1]
    assert TOOL_SUMMARY not in model.prompts[-1]


def test_a_stronger_model_gets_only_the_refused_chapters_again(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _run(analysis, tmp_path, FakeModel(_invents_in_part(2)))

    again, model = _run(analysis, tmp_path, rejected=True, refresh=True)

    assert again.outcome is DescribeOutcome.GENERATED and _doc(tmp_path).tool_parts == 0
    assert len(model.requests) == 5


def test_a_text_with_more_chapters_by_the_tool_replaces_nothing(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _run(analysis, tmp_path)
    before = _doc(tmp_path).narrative

    result, _model = _run(
        analysis, tmp_path, FakeModel(_invents_in_part(1)), redo_drafts=True, refresh=True
    )

    assert result.outcome is DescribeOutcome.KEPT and _doc(tmp_path).narrative == before


def test_nothing_is_written_when_every_chapter_is_refused(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    def invents(prompt: str) -> dict[str, Any]:
        return {**_answer(prompt), "text": ["Calls `invented.service:doIt`."]}

    result, model = _run(analysis, tmp_path, FakeModel(invents))

    assert result.outcome is DescribeOutcome.REJECTED
    assert not _path(tmp_path).exists() and len(model.requests) == 8


def test_unverified_chapters_are_kept_and_marked_on_request(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    result, _model = _run(analysis, tmp_path, FakeModel(_invents_in_part(2)), keep_unverified=True)

    assert result.outcome is DescribeOutcome.UNVERIFIED
    assert _doc(tmp_path).unverified_names == ["invented.service:doIt"]


# --- which length ---------------------------------------------------------------------------


def test_short_asks_once_and_is_remembered(analysis: AnalysisResult, tmp_path: Path) -> None:
    _result, model = _run(analysis, tmp_path, length=TextLength.SHORT)
    doc = _doc(tmp_path)
    assert len(model.requests) == 1 and doc.extra_front_matter["length"] == "short"

    changed = claim_analysis(tmp_path / "changed", deep_target="ext.ledger:other")
    result, model = _run(changed, tmp_path)

    assert result.outcome is DescribeOutcome.GENERATED and len(model.requests) == 1
    assert "## Detailed flow" not in _doc(tmp_path).narrative


def test_a_long_text_stays_long_when_the_facts_change(tmp_path: Path) -> None:
    before = order_analysis(tmp_path / "a")
    _run(before, tmp_path, name=JMS, length=TextLength.LONG)
    assert "### Part 1: Stage 1" in _doc(tmp_path, "Orders", JMS).narrative

    result, _model = _run(order_analysis(tmp_path / "b", new_case=True), tmp_path, name=JMS)

    doc = _doc(tmp_path, "Orders", JMS)
    assert result.outcome is DescribeOutcome.GENERATED
    assert "### Part 1: Stage 1" in doc.narrative and doc.extra_front_matter["length"] == "long"


def _old_short_draft(analysis: AnalysisResult, tmp_path: Path) -> ServiceDoc:
    """A draft from before there were lengths."""
    _run(analysis, tmp_path, length=TextLength.SHORT)
    doc = _doc(tmp_path)
    del doc.extra_front_matter["length"]
    write_doc(_path(tmp_path), doc)
    return doc


def test_older_drafts_get_chapters_only_when_asked_for(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    old = _old_short_draft(analysis, tmp_path)
    model = FakeModel(_answer)

    results, stats = describe_entry_points(analysis, [CLAIM], model, _options(tmp_path))
    assert results[0].outcome is DescribeOutcome.UNCHANGED and stats.older == 1
    assert not model.requests and _doc(tmp_path).narrative == old.narrative

    result, _model = _run(analysis, tmp_path, update_drafts=True)
    assert result.outcome is DescribeOutcome.GENERATED
    assert "### Part 4: Stage 4" in _doc(tmp_path).narrative

    _result, model = _run(analysis, tmp_path, update_drafts=True)
    assert not model.requests


def test_an_older_draft_is_not_rewritten_for_glossary_terms_deeper_down(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _old_short_draft(analysis, tmp_path)
    path = tmp_path / "glossary.yml"
    path.write_text("PAID: The claim was paid out.\n", encoding="utf-8")
    glossary: Glossary = load_glossary(path)

    result, model = _run(analysis, tmp_path, glossary=glossary)

    assert result.outcome is DescribeOutcome.UNCHANGED and not model.requests


def test_a_long_text_replaces_a_short_one_also_with_a_chapter_by_the_tool(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    """One refused chapter of many must not keep a large entry point on its short text."""
    _old_short_draft(analysis, tmp_path)

    result, _model = _run(
        analysis, tmp_path, FakeModel(_invents_in_part(3)), update_drafts=True
    )

    assert result.outcome is DescribeOutcome.GENERATED
    assert _doc(tmp_path).tool_parts == 1 and _doc(tmp_path).length == "long"


def test_a_clean_generation_of_another_length_is_another_one(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _run(analysis, tmp_path, regenerate=True, length=TextLength.SHORT)

    result, _model = _run(analysis, tmp_path, regenerate=True, length=TextLength.LONG)

    assert result.outcome is DescribeOutcome.GENERATED
    assert "### Part 4" in _doc(tmp_path).narrative


@pytest.mark.parametrize("reviewed", ["approved", "edited"])
def test_reviewed_texts_are_never_rewritten(
    analysis: AnalysisResult, tmp_path: Path, reviewed: str
) -> None:
    _old_short_draft(analysis, tmp_path)
    if reviewed == "approved":
        approve_docs(tmp_path / "service-docs", services=[KEY])
    else:
        path = _path(tmp_path)
        path.write_text(
            path.read_text(encoding="utf-8").replace("Settles a claim", "Settles one claim"),
            encoding="utf-8",
        )
    text = _doc(tmp_path).narrative

    result, model = _run(analysis, tmp_path, regenerate=True, length=TextLength.LONG)

    assert result.outcome is DescribeOutcome.PROTECTED and not model.requests
    assert _doc(tmp_path).narrative == text


# --- facts and cost ------------------------------------------------------------------------


def test_a_deep_change_makes_only_the_long_text_outdated(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    states = {}
    for length in (TextLength.SHORT, TextLength.LONG):
        root = tmp_path / length.value
        _run(analysis, root, length=length)
        approve_docs(root / "service-docs", services=[KEY])

        def state(analysis: AnalysisResult, docs: Path = root / "service-docs") -> DocState:
            return entry_states(analysis, docs, compute_service_facts(analysis))[KEY]

        changed = claim_analysis(root / "changed", deep_case="SETTLED")
        states[length.value] = (state(analysis), state(changed))

    assert states == {
        "short": (DocState.APPROVED, DocState.APPROVED),
        "long": (DocState.APPROVED, DocState.STALE),
    }


def test_the_file_of_a_long_text_holds_the_deep_facts(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _run(analysis, tmp_path)

    facts = _doc(tmp_path).facts_markdown

    assert "decision 4, in `claims.settle:level6`: on `/state`" in facts
    assert "`ext.ledger:book`, when `/state` is `PAID`" in facts


def test_a_dry_run_counts_questions(analysis: AnalysisResult, tmp_path: Path) -> None:
    model = FakeModel(_answer)

    def planned(analysis: AnalysisResult) -> int:
        options = _options(tmp_path, dry_run=True)
        results, stats = describe_entry_points(analysis, [CLAIM], model, options)
        assert results[0].outcome is DescribeOutcome.PLANNED
        return stats.planned_requests

    assert planned(analysis) == 5
    assert not model.requests and not _path(tmp_path).exists()

    _run(analysis, tmp_path)
    # The first chapter is still in the cache; those from the changed one on are asked again.
    assert planned(claim_analysis(tmp_path / "changed", deep_case="SETTLED")) == 3


def test_an_interrupted_run_continues_from_the_cache(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    _run(analysis, tmp_path)
    text = _path(tmp_path).read_text(encoding="utf-8")
    _path(tmp_path).unlink()

    result, model = _run(analysis, tmp_path)

    assert result.outcome is DescribeOutcome.CACHED and not model.requests
    assert _path(tmp_path).read_text(encoding="utf-8") == text


def test_prompts_fit_a_small_window(analysis: AnalysisResult, tmp_path: Path) -> None:
    _result, model = _run(analysis, tmp_path, num_ctx=6144)

    assert all(
        sum(len(message["content"]) for message in request.messages)
        <= (6144 - request.num_predict) * 3
        for request in model.requests
    )


def test_a_long_text_for_one_chapter(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path / "packages", "Claims")
    package.service(CLAIM, invoke("ext.sys:one"))

    result, model = _run(package.analyze(), tmp_path, length=TextLength.LONG)

    assert result.outcome is DescribeOutcome.GENERATED and len(model.requests) == 2


# --- where it is shown ----------------------------------------------------------------------


def test_the_site_shows_the_facts_a_long_text_is_about(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    reader = EntryPointReader(analysis, compute_service_facts(analysis))

    def page() -> str:
        docs = load_entry_docs(tmp_path / "service-docs", reader.sources)
        pages = write_entry_point_markdown(
            tmp_path / "site", reader, docs, docs_enabled=True, service_filenames={}
        )
        return pages[CLAIM].read_text(encoding="utf-8")

    without = page()
    _run(analysis, tmp_path)
    approve_docs(tmp_path / "service-docs", services=[KEY])
    with_text = page()

    assert "in `claims.settle:level6`: on `/state`" not in without
    assert "in `claims.settle:level6`: on `/state`" in with_text
    assert "### Part 3: Stage 3" in with_text and "facts changed" not in with_text


def test_the_explorer_shows_the_chapters(analysis: AnalysisResult, tmp_path: Path) -> None:
    root = tmp_path / "packages"
    claim_package(root)
    _run(analysis, tmp_path)

    def entry(descriptions: str) -> dict[str, Any]:
        inputs = explorer_inputs(
            analysis, root, load_config(None), docs_dir=tmp_path / "service-docs"
        )
        options = ExplorerOptions(dataset_kind="synthetic", descriptions=descriptions)
        files = render_data_files(build_bundle(inputs, options))
        found = next(
            item for item in json.loads(files["search.json"])["entries"] if item["name"] == CLAIM
        )
        detail: dict[str, Any] = json.loads(files[f"entries/{found['id']}.json"])
        return detail

    shown, hidden = entry("all"), entry("approved")
    sections = {item["key"]: item for item in shown["description"]["sections"]}
    flow = sections["detailedFlow"]["parts"]

    assert list(sections) == [
        "purpose",
        "comesIn",
        "whatHappens",
        "detailedFlow",
        "systemsAndData",
        "failures",
    ]
    assert len(sections["whatHappens"]["items"]) == len(flow) == 4
    assert flow[2]["heading"] == [{"kind": "text", "text": "Part 3: Stage 3"}]
    assert flow[2]["paragraphs"] and len(flow[2]["items"]) == 2
    assert "claims.settle:level6" in json.dumps(shown["sections"])
    # A draft that is not exported does not change which facts are.
    assert hidden["description"] is None
    assert "in `claims.settle:level6`" not in json.dumps(hidden["sections"])


# --- the command ---------------------------------------------------------------------------


def test_the_command_has_a_length(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "packages"
    claim_package(root)
    model = FakeModel(_answer)
    monkeypatch.setattr("wm_doc.cli.DESCRIBE_PROVIDER_FACTORY", lambda *a, **k: model)

    def run(*arguments: str) -> str:
        command = ["entrypoints", str(root), "--model", "m", "--no-cache", "--entry", CLAIM]
        result = CliRunner().invoke(
            app, [*command, "--docs-dir", str(tmp_path / "service-docs"), *arguments]
        )
        assert result.exit_code == 0, result.output
        return result.output

    assert "in about 5 request(s)" in run("--dry-run")
    assert "in about 1 request(s)" in run("--dry-run", "--length", "short")
    output = run()
    assert f"[1/1] {CLAIM}: generated (4 parts)" in output
    assert "- entry points described in parts: 1 (4 parts)" in output

    monkeypatch.setattr(model, "answer", _invents_in_part(3))
    _path(tmp_path).unlink()
    run()
    assert "the model failed at a part of it: 1" in run("--rejected", "--dry-run")
