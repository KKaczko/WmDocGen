"""When descriptions are written again, and what is remembered about refused answers."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from fake_model import FakeModel
from flowxml import FlowPackage, invoke, map_, set_
from typer.testing import CliRunner

from wm_doc import cli, refresh
from wm_doc.config import load_config
from wm_doc.describer import (
    UNKNOWN_NAMES_REASON,
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    DescribeStats,
    DetailLevel,
    describe_services,
)
from wm_doc.entrypoint_docs import describe_entry_points
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.contract import ServiceDetail
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.write import render_data_files
from wm_doc.glossary import load_glossary
from wm_doc.ir import AnalysisResult
from wm_doc.ollama_provider import OllamaProviderError, ProviderCheckResult, ProviderErrorCode
from wm_doc.overviews import describe_overviews
from wm_doc.refresh import (
    GENERATION_KEY,
    KEPT_AGAINST_KEY,
    REJECTED_FILE,
    WRITTEN_WITH_KEY,
    Need,
    RejectionLog,
)
from wm_doc.render.service_markdown import doc_badge
from wm_doc.service_docs import DocState, ServiceDoc, doc_path, read_doc, write_doc

Payload = dict[str, Any]
Reply = Callable[[str], Payload]
CALLER = "orders.api:createOrder"
CALLEE = "orders.db:storeOrder"
INVENTED = "customerAccountTable"

GENERATED = DescribeOutcome.GENERATED.value
CACHED = DescribeOutcome.CACHED.value
UNCHANGED = DescribeOutcome.UNCHANGED.value
PROTECTED = DescribeOutcome.PROTECTED.value
REJECTED = DescribeOutcome.REJECTED.value
BEFORE = DescribeOutcome.REJECTED_BEFORE.value
UNVERIFIED = DescribeOutcome.UNVERIFIED.value
KEPT = DescribeOutcome.KEPT.value
PLANNED = DescribeOutcome.PLANNED.value


def answer(prompt: str, purpose: str = "Does the work of one service.") -> Payload:
    calls = [f"C{number}" for number in range(1, 40) if f"[C{number}]" in prompt]
    return {
        "purpose": purpose,
        "usage": "Not shown in the facts.",
        "data_effects": "Not shown in the facts.",
        "steps": ["Does the work."],
        "detailed_steps": [
            {"text": "Calls the services.", "decision": "", "case": "", "calls": calls}
        ],
        "error_handling": "Not shown in the facts.",
        "designer_comment": "Does the work.",
    }


def good(prompt: str) -> Payload:
    return answer(prompt)


def better(prompt: str) -> Payload:
    return answer(prompt, "Does the work of one service well.")


def bad(prompt: str) -> Payload:
    return answer(prompt, f"Writes to {INVENTED}.")


def overview_answer(purpose: str) -> Payload:
    return {
        "purpose": purpose,
        "items": ["Stores orders."],
        "entry_points": "Not shown in the facts.",
        "systems_and_data": "Not shown in the facts.",
    }


def about(name: str, prompt: str) -> bool:
    return f"service {name}  [" in prompt


def package(root: Path, value: str = "NEW") -> FlowPackage:
    pkg = FlowPackage(root, "Orders")
    pkg.service(CALLEE, map_(set_("/status", value)))
    pkg.service(CALLER, invoke(CALLEE))
    return pkg


class Run:
    """One descriptions folder and one answer cache, described again and again."""

    def __init__(self, tmp_path: Path) -> None:
        self.tmp_path = tmp_path
        self.root = tmp_path / "packages"
        self.analysis: AnalysisResult = package(self.root).analyze()
        self.docs = tmp_path / "service-docs"
        self.stats = DescribeStats()
        self.model = FakeModel(good)

    def options(self, **overrides: Any) -> DescribeOptions:
        values: dict[str, Any] = {
            "model": "small",
            "scan_root": self.root,
            "config": load_config(None),
            "docs_dir": self.docs,
            "cache_dir": self.tmp_path / "cache",
        }
        return DescribeOptions(**{**values, **overrides})

    def describe(self, names: list[str], reply: Reply, **overrides: Any) -> dict[str, str]:
        self.model = FakeModel(reply)
        results: list[DescribeResult]
        results, self.stats = describe_services(
            self.analysis, names, self.model, self.options(**overrides)
        )
        return {item.service: item.outcome.value for item in results}

    def both(self, reply: Reply = good, **overrides: Any) -> dict[str, str]:
        return self.describe([CALLEE, CALLER], reply, **overrides)

    def one(self, reply: Reply = good, **overrides: Any) -> tuple[int, str]:
        """Describe the called service: (requests sent, outcome)."""
        outcome = self.describe([CALLEE], reply, **overrides)[CALLEE]
        return len(self.model.requests), outcome

    def change_service(self) -> None:
        self.analysis = package(self.tmp_path / "changed", "PAID").analyze()

    def path(self, name: str = CALLEE) -> Path:
        return doc_path(self.docs, "Orders", name)

    def text(self, name: str = CALLEE) -> str:
        return self.path(name).read_text(encoding="utf-8")

    def doc(self, name: str = CALLEE) -> ServiceDoc:
        doc = read_doc(self.path(name))
        assert doc is not None
        return doc

    def refused(self) -> dict[str, refresh.Rejection]:
        return RejectionLog(self.docs).read()


@pytest.fixture
def run(tmp_path: Path) -> Run:
    return Run(tmp_path)


# --- refused answers -------------------------------------------------------------------------


def test_a_refused_question_is_not_asked_again(run: Run) -> None:
    assert run.one(bad) == (2, REJECTED)
    assert run.one(bad) == (0, BEFORE)
    assert not run.path().exists()

    # Only the kind of problem is stored, never what the model wrote.
    stored = [path.read_text(encoding="utf-8") for path in run.tmp_path.rglob("*.json")]
    assert sum(UNKNOWN_NAMES_REASON in text for text in stored) == 2  # the cache and the list
    assert not any(INVENTED in text for text in stored)
    assert run.refused()[CALLEE].reason == UNKNOWN_NAMES_REASON


@pytest.mark.parametrize(
    "changes",
    [
        {"model": "strong"},
        {"detail": DetailLevel.THOROUGH},
        {"instructions": "Write for new colleagues."},
        {"refresh": True},
    ],
)
def test_another_question_or_a_wish_asks_again(run: Run, changes: dict[str, Any]) -> None:
    run.one(bad)

    requests, outcome = run.one(good, **changes)

    assert outcome == GENERATED and requests >= 1
    assert run.refused() == {}
    assert not (run.docs / REJECTED_FILE).exists()


def test_a_changed_service_and_an_updated_wm_doc_ask_again(
    run: Run, monkeypatch: pytest.MonkeyPatch
) -> None:
    run.one(bad)
    monkeypatch.setattr("wm_doc.describer.checks_version", lambda: "newer")
    assert run.one(bad) == (2, REJECTED)
    assert run.one(bad) == (0, BEFORE)

    run.change_service()
    assert run.one(good) == (1, GENERATED)


def test_a_new_text_of_a_called_service_asks_again(run: Run) -> None:
    def caller_fails(prompt: str) -> Payload:
        return bad(prompt) if about(CALLER, prompt) else good(prompt)

    def callee_reworded(prompt: str) -> Payload:
        return bad(prompt) if about(CALLER, prompt) else better(prompt)

    assert run.both(caller_fails) == {CALLEE: GENERATED, CALLER: REJECTED}
    assert run.both(caller_fails) == {CALLEE: UNCHANGED, CALLER: BEFORE}

    assert run.one(callee_reworded, redo_drafts=True, refresh=True) == (1, GENERATED)
    assert run.both(callee_reworded) == {CALLEE: UNCHANGED, CALLER: REJECTED}


def test_keep_unverified_fills_the_gap_and_then_rests(run: Run) -> None:
    run.one(bad)

    assert run.one(bad, keep_unverified=True) == (2, UNVERIFIED)
    assert run.doc().unverified_names == [INVENTED]
    assert run.one(bad, keep_unverified=True) == (0, BEFORE)
    assert run.one(bad) == (0, BEFORE)
    assert run.doc().unverified_names == [INVENTED]
    assert CALLEE in run.refused()


def test_an_unsafe_answer_is_never_kept_and_not_asked_again(run: Run) -> None:
    def leaks(prompt: str) -> Payload:
        return answer(prompt, "Reads jdbc:mysql://dbhost/orders.")

    assert run.one(leaks, keep_unverified=True) == (2, REJECTED)
    assert run.one(leaks, keep_unverified=True) == (0, BEFORE)
    assert not run.path().exists()


@pytest.mark.parametrize("wider", ["redo_drafts", "regenerate", "update_drafts"])
@pytest.mark.parametrize("keep_unverified", [False, True])
def test_a_good_draft_is_never_replaced_by_a_refused_answer(
    run: Run, wider: str, keep_unverified: bool
) -> None:
    run.one(good)
    text = run.doc().narrative
    options: dict[str, Any] = {"model": "other", wider: True, "keep_unverified": keep_unverified}

    assert run.one(bad, **options) == (2, KEPT)
    assert run.doc().narrative == text
    assert (run.doc().model, run.doc().unverified_names) == ("small", [])
    assert run.doc().state() is DocState.DRAFT
    assert run.refused() == {}  # it has a good description
    assert run.one(bad, **options) == (0, UNCHANGED)


def test_an_old_text_that_could_not_be_replaced_says_so(run: Run) -> None:
    run.one(good)
    run.change_service()

    assert run.one(bad) == (2, REJECTED)

    doc = run.doc()
    assert doc.state() is DocState.DRAFT_STALE
    assert "> **Older than the facts:**" in run.text()
    assert "older than the facts" in doc_badge(doc)
    assert CALLEE in run.refused()
    # There is no good text to protect now, so a marked one may replace it.
    assert run.one(bad, keep_unverified=True) == (2, UNVERIFIED)
    assert run.doc().state() is DocState.DRAFT
    assert "Older than the facts" not in run.text()


def test_the_explorer_says_that_a_draft_is_older_than_its_facts(run: Run) -> None:
    def exported() -> tuple[str, bool]:
        inputs = explorer_inputs(run.analysis, run.root, load_config(None), docs_dir=run.docs)
        options = ExplorerOptions(dataset_kind="synthetic", descriptions="all")
        [detail] = [
            detail
            for path, content in render_data_files(build_bundle(inputs, options)).items()
            if path.startswith("services/")
            for detail in [ServiceDetail.model_validate_json(content)]
            if detail.name == CALLEE
        ]
        assert detail.description is not None
        return detail.description.state, detail.description.facts_changed

    run.one(good)
    assert exported() == ("draft", False)
    run.change_service()
    assert exported() == ("draft", True)


def test_the_site_compares_texts_with_the_packages_as_they_are(run: Run) -> None:
    run.both(good)
    describe_overviews(
        run.analysis,
        ["Orders"],
        FakeModel(lambda _prompt: overview_answer("Stores orders.")),
        run.options(),
        server=True,
    )
    files = _files(run.docs)
    # Nothing was described since this service was added and the other one changed.
    package(run.tmp_path / "later", "PAID").service("orders.api:closeOrder", invoke(CALLEE))
    site = run.tmp_path / "site"

    result = CliRunner().invoke(
        cli.app,
        ["analyze", str(run.tmp_path / "later"), "-o", str(site), "--docs-dir", str(run.docs)],
    )

    assert result.exit_code == 0, result.output
    catalogue = (site / "service-catalogue.md").read_text(encoding="utf-8")
    assert "| draft (not reviewed), facts changed | 1 |" in catalogue
    for page in ("index.md", "packages/Orders.md"):
        assert "older than the facts" in (site / page).read_text(encoding="utf-8"), page
    assert _files(run.docs) == files  # only read


def test_an_edited_text_keeps_its_words_and_shows_that_the_facts_changed(run: Run) -> None:
    run.one(good)
    run.path().write_text(
        run.text().replace("Does the work of one service.", "Stores an order."), encoding="utf-8"
    )
    run.change_service()

    assert run.one(good) == (0, PROTECTED)
    assert run.doc().state() is DocState.EDITED_STALE
    assert "Stores an order." in run.text()


def test_a_stronger_model_repairs_and_the_usual_one_leaves_it_alone(run: Run) -> None:
    run.one(bad)

    assert run.one(better, model="strong") == (1, GENERATED)
    assert run.refused() == {}
    # The usual model failed here, so its next update does not see an older draft.
    assert run.one(good, update_drafts=True) == (0, UNCHANGED)
    assert run.doc().model == "strong"
    assert run.stats.older == 0


def test_a_changed_glossary_with_a_refused_answer_keeps_the_text(run: Run) -> None:
    run.one(good)
    file = run.tmp_path / "glossary.yml"
    file.write_text("status: state of an order\n", encoding="utf-8")
    glossary = load_glossary(file)

    assert run.one(bad, glossary=glossary) == (2, KEPT)
    assert run.one(bad, glossary=glossary)[0] == 0
    assert run.doc().state() is DocState.DRAFT


# --- wider runs ------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "changes",
    [{"model": "other"}, {"detail": DetailLevel.THOROUGH}, {"instructions": "Be brief."}],
)
def test_a_normal_run_only_counts_drafts_written_with_something_else(
    run: Run, changes: dict[str, Any]
) -> None:
    run.one(good)
    assert run.one(better) == (0, UNCHANGED)
    assert run.stats.older == 0

    assert run.one(better, **changes) == (0, UNCHANGED)
    assert run.stats.older == 1


def test_update_drafts_writes_only_older_ones_and_continues(run: Run) -> None:
    run.both(good)
    assert run.one(better, model="other", update_drafts=True) == (1, GENERATED)

    # The first one was done before, so the second run only does the other one.
    assert run.both(better, model="other", update_drafts=True) == {
        CALLEE: UNCHANGED,
        CALLER: GENERATED,
    }
    assert run.doc(CALLER).model == "other"


def test_a_draft_from_before_this_was_recorded_is_older_but_costs_nothing(run: Run) -> None:
    run.one(good)
    doc = run.doc()
    del doc.extra_front_matter[WRITTEN_WITH_KEY]
    write_doc(run.path(), doc)

    assert run.one(good) == (0, UNCHANGED)
    assert run.stats.older == 1
    # The question is the same, so the answer is in the cache.
    assert run.one(good, update_drafts=True) == (0, CACHED)
    assert WRITTEN_WITH_KEY in run.doc().extra_front_matter


def test_a_clean_generation_asks_anew_once(run: Run, monkeypatch: pytest.MonkeyPatch) -> None:
    run.both(good)

    assert run.one(better, regenerate=True) == (1, GENERATED)
    # The same command continues where the first run stopped.
    assert run.both(better, regenerate=True) == {CALLEE: UNCHANGED, CALLER: GENERATED}
    assert "one service well" in run.text(CALLER)
    assert run.one(good, regenerate=True) == (0, UNCHANGED)
    # A normal run leaves the new texts alone, and an updated wm-doc starts over.
    assert run.one(good) == (0, UNCHANGED)
    monkeypatch.setattr(refresh, "code_fingerprint", lambda *_modules: "newer")
    assert run.one(good, regenerate=True) == (1, GENERATED)


def test_a_clean_generation_leaves_approved_texts_alone(run: Run) -> None:
    run.one(good)
    run.path().write_text(
        run.text().replace("status: draft", "status: approved"), encoding="utf-8"
    )

    assert run.one(better, regenerate=True) == (0, PROTECTED)


# --- the preview -----------------------------------------------------------------------------


def _files(root: Path) -> dict[str, bytes]:
    return {
        path.relative_to(root).as_posix(): path.read_bytes()
        for path in root.rglob("*")
        if path.is_file()
    }


def test_a_dry_run_asks_nothing_and_says_why(run: Run) -> None:
    assert run.both(good, dry_run=True) == {CALLEE: PLANNED, CALLER: PLANNED}
    assert run.model.requests == []
    assert dict(run.stats.needs) == {Need.NEW: 2}
    assert run.stats.planned_requests == 2
    assert not run.docs.exists()


def test_a_dry_run_changes_no_file(run: Run) -> None:
    run.both(good)
    run.change_service()
    before = _files(run.tmp_path)

    run.both(good, dry_run=True)
    assert run.stats.needs[Need.CHANGED] >= 1
    run.both(good, dry_run=True, regenerate=True)
    assert sum(run.stats.needs.values()) == 2

    assert run.model.requests == []
    assert _files(run.tmp_path) == before


def test_a_dry_run_recognises_answers_in_the_cache(run: Run) -> None:
    run.both(good)
    for name in (CALLEE, CALLER):
        run.path(name).unlink()

    assert run.both(good, dry_run=True) == {CALLEE: CACHED, CALLER: CACHED}


def test_a_dry_run_counts_the_server_overview_after_its_packages(run: Run) -> None:
    def outcomes(**overrides: Any) -> list[str]:
        model = FakeModel(lambda _prompt: overview_answer("Stores orders."))
        results, _stats = describe_overviews(
            run.analysis, ["Orders"], model, run.options(**overrides), server=True
        )
        return [item.outcome.value for item in results]

    assert outcomes() == [GENERATED, GENERATED]
    assert outcomes(dry_run=True) == [UNCHANGED, UNCHANGED]
    # The answer for the server is in the cache, but its prompt quotes the package overview.
    (run.docs / "_server.md").unlink()
    assert outcomes(dry_run=True) == [UNCHANGED, CACHED]
    assert outcomes(dry_run=True, regenerate=True) == [PLANNED, PLANNED]
    (run.docs / "Orders" / "_package.md").unlink()
    assert outcomes(dry_run=True, refresh=True) == [PLANNED, PLANNED]


class Offline(FakeModel):
    def check(self, model: str) -> ProviderCheckResult:
        raise OllamaProviderError(ProviderErrorCode.PROVIDER_UNAVAILABLE, "Not reachable.")


def test_a_dry_run_works_without_the_model_server(run: Run) -> None:
    results, stats = describe_services(
        run.analysis, [CALLEE], Offline(good), run.options(dry_run=True)
    )
    assert results[0].outcome is DescribeOutcome.PLANNED
    assert not stats.server_checked
    with pytest.raises(OllamaProviderError):
        describe_services(run.analysis, [CALLEE], Offline(good), run.options())


# --- overviews and entry points --------------------------------------------------------------


def test_overviews_follow_the_same_rules(run: Run) -> None:
    def write(purpose: str, **overrides: Any) -> tuple[int, str]:
        model = FakeModel(lambda _prompt: overview_answer(purpose))
        results, run.stats = describe_overviews(
            run.analysis, ["Orders"], model, run.options(**overrides)
        )
        return len(model.requests), results[0].outcome.value

    wrong = f"Writes to {INVENTED}."
    assert write(wrong) == (2, REJECTED)
    assert write(wrong) == (0, BEFORE)
    assert list(run.refused()) == ["package:Orders"]
    assert write("Stores orders.", dry_run=True, model="strong") == (0, PLANNED)
    assert write("Stores orders.", model="strong") == (1, GENERATED)
    assert run.refused() == {}
    assert write(wrong, model="other", regenerate=True, keep_unverified=True) == (2, KEPT)
    assert write(wrong, model="other", regenerate=True) == (0, UNCHANGED)
    doc = read_doc(run.docs / "Orders" / "_package.md")
    assert doc is not None and "Stores orders." in doc.narrative
    assert {GENERATION_KEY, KEPT_AGAINST_KEY, WRITTEN_WITH_KEY} <= set(doc.extra_front_matter)


def test_entry_points_follow_the_same_rules(run: Run) -> None:
    name = "orders.rest.status:_get"
    pkg = package(run.tmp_path / "with-rest")
    pkg.service(name, invoke(CALLEE))
    analysis = pkg.analyze()

    def write(purpose: str, **overrides: Any) -> tuple[int, str]:
        payload = {
            "purpose": purpose,
            "comes_in": "A request.",
            "steps": ["Stores the order."],
            "decisions": [],
            "systems": "Not shown in the facts.",
            "errors": "Not shown in the facts.",
        }
        model = FakeModel(lambda _prompt: payload)
        results, _stats = describe_entry_points(analysis, [name], model, run.options(**overrides))
        return len(model.requests), results[0].outcome.value

    wrong = f"Writes to {INVENTED}."
    assert write(wrong) == (2, REJECTED)
    assert write(wrong) == (0, BEFORE)
    assert list(run.refused()) == [f"entry:{name}"]
    assert write(wrong, keep_unverified=True) == (2, UNVERIFIED)
    assert write("Returns a status.", model="strong") == (1, GENERATED)
    assert write(wrong, redo_drafts=True, refresh=True, keep_unverified=True) == (2, KEPT)


# --- commands --------------------------------------------------------------------------------


@pytest.fixture
def command(run: Run, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Any]:
    def call(name: str, *extra: str, reply: Reply = good) -> Any:
        run.model = FakeModel(reply)
        monkeypatch.setattr(cli, "DESCRIBE_PROVIDER_FACTORY", lambda *_a, **_k: run.model)
        arguments = [name, str(run.root), "--docs-dir", str(run.docs), *extra]
        if name != "status":
            arguments += ["--cache-dir", str(run.tmp_path / "cache")]
        return CliRunner().invoke(cli.app, arguments)

    return call


def test_rejected_ones_are_listed_and_described_alone(run: Run, command: Any) -> None:
    def callee_fails(prompt: str) -> Payload:
        return bad(prompt) if about(CALLEE, prompt) else good(prompt)

    first = command("describe", "--model", "small", "--all", reply=callee_fails)
    assert first.exit_code == 0, first.output
    assert "add --rejected and a stronger --model" in " ".join(first.output.split())

    status = command("status")
    assert "Answers that did not pass the checks: 1" in status.output
    report = (run.docs / "STATUS.md").read_text(encoding="utf-8")
    assert f"| `{CALLEE}` | {UNKNOWN_NAMES_REASON} | `small` |" in report

    strong = command("describe", "--model", "strong", "--all", "--rejected")
    assert strong.exit_code == 0, strong.output
    assert len(run.model.requests) == 1
    assert run.doc(CALLEE).model == "strong" and run.doc(CALLER).model == "small"
    again = command("describe", "--model", "strong", "--all", "--rejected")
    assert "Nothing to do" in again.output
    assert "did not pass" not in command("status").output


def test_the_preview_command_counts_and_lists(run: Run, command: Any) -> None:
    result = command("describe", "--model", "small", "--all", "--dry-run")

    assert result.exit_code == 0, result.output
    assert "Dry run for 2 service(s)" in result.output
    assert "- would be written: 2, in about 2 request(s)" in result.output
    assert "  no description yet: 2" in result.output
    assert f"- {CALLER}: no description yet" in result.output
    assert not run.docs.exists() and run.model.requests == []


@pytest.mark.parametrize("name", ["describe", "entrypoints", "overview"])
def test_only_one_kind_of_wider_run_at_a_time(command: Any, name: str) -> None:
    result = command(name, "--model", "small", "--all", "--regenerate", "--update-drafts")

    assert result.exit_code == 2
    assert "choose at most one of" in result.output


def test_an_older_draft_is_pointed_out(command: Any) -> None:
    command("describe", "--model", "small", "--all")
    result = command("describe", "--model", "other", "--all")

    assert "prompts or instructions: 2 (--update-drafts writes them again)" in result.output


def test_a_damaged_list_of_rejections_is_ignored(run: Run) -> None:
    run.docs.mkdir()
    for content in ("", "[]", '{"items": []}', '{"items": {"a:b": 1}}'):
        (run.docs / REJECTED_FILE).write_text(content, encoding="utf-8")
        assert run.refused() == {}
    run.one(bad)
    payload = json.loads((run.docs / REJECTED_FILE).read_text(encoding="utf-8"))
    assert list(payload["items"]) == [CALLEE]
