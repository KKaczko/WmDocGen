"""How a FLOW service runs in the explorer (`flows/<id>.json`).

Python derives the steps and the sources of the tested fields and writes every text, in the
words of the service page's "How It Runs"; the app only shows them. Mapping literals are never
exported; condition values (case labels) are shown unless the build excludes them. The ids of
the analysis (D1, C3) are for the model and are never shown.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from flowxml import FlowPackage, branch, case, exit_, invoke, map_, record, set_, string
from typer.testing import CliRunner

from wm_doc.analysis import analyze_path
from wm_doc.cli import app
from wm_doc.config import load_config
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.contract import FlowView
from wm_doc.explorer.flow import MAX_FLOW_STEPS, flow_view
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.synthetic import FAKE_SECRETS, write_demo_packages
from wm_doc.explorer.text import TextGuard
from wm_doc.explorer.write import dump, render_data_files
from wm_doc.ir import AnalysisResult

PROCESS = "orders.api:processOrder"
MAPSET_LITERAL = "UNCHECKED"  # set by processOrder before its decisions; never exported
ID_RE = re.compile(r"\b(?:D\d+(?:\.c\d+)?|C\d+|E\d+|S\d+)\b")


@pytest.fixture(scope="module")
def packages(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("synthetic-flow") / "packages"
    write_demo_packages(root)
    return root


@pytest.fixture(scope="module")
def analysis(packages: Path) -> AnalysisResult:
    return analyze_path(packages, load_config(None), None, processes_file_explicit=False)


def _build(
    packages: Path, analysis: AnalysisResult, condition_values: str = "included"
) -> dict[str, bytes]:
    inputs = explorer_inputs(analysis, packages, load_config(None))
    options = ExplorerOptions(
        dataset_kind="synthetic",
        condition_values=condition_values,  # type: ignore[arg-type]
    )
    return render_data_files(build_bundle(inputs, options))


@pytest.fixture(scope="module")
def built(packages: Path, analysis: AnalysisResult) -> dict[str, bytes]:
    return _build(packages, analysis)


def _detail(files: dict[str, bytes], name: str) -> dict[str, Any]:
    search = json.loads(files["search.json"])
    identifier = next(item["id"] for item in search["services"] if item["name"] == name)
    detail: dict[str, Any] = json.loads(files[f"services/{identifier}.json"])
    return detail


def _flow(files: dict[str, bytes], name: str) -> dict[str, Any]:
    flow: dict[str, Any] = json.loads(files[f"flows/{_detail(files, name)['id']}.json"])
    return flow


def _plain(segments: list[dict[str, Any]]) -> str:
    return "".join(
        item["text"] if item["kind"] == "text" else f"`{item['code']}`" for item in segments
    )


def _lines(steps: list[dict[str, Any]], depth: int = 0) -> list[str]:
    """The steps as an indented list, the way the app nests them."""
    found = []
    for step in steps:
        found.append("  " * depth + _plain(step["text"]) + (" (never)" if step["never"] else ""))
        found += _lines(step["children"], depth + 1)
    return found


def _steps(steps: list[dict[str, Any]]) -> list[dict[str, Any]]:
    found = []
    for step in steps:
        found.append(step)
        found += _steps(step["children"])
    return found


# --- the files --------------------------------------------------------------------------------


def test_a_branching_service_has_a_flow_file(built: dict[str, bytes]) -> None:
    detail = _detail(built, PROCESS)

    assert detail["flow"] == {"decisions": 2, "calls": 5, "exits": 1}
    flow = FlowView.model_validate_json(built[f"flows/{detail['id']}.json"])
    assert flow.service_id == detail["id"]


def test_a_service_without_conditional_logic_has_no_flow_file(built: dict[str, bytes]) -> None:
    detail = _detail(built, "orders.api:validateOrder")

    assert detail["flow"] is None
    assert f"flows/{detail['id']}.json" not in built


def test_the_manifest_digest_covers_the_flow_files(built: dict[str, bytes]) -> None:
    lines = "".join(
        f"{path} {hashlib.sha256(content).hexdigest()}\n"
        for path, content in sorted(built.items())
        if path != "manifest.json"
    )
    manifest = json.loads(built["manifest.json"])

    assert any(path.startswith("flows/") for path in built)
    assert manifest["digest"] == hashlib.sha256(lines.encode("utf-8")).hexdigest()
    assert manifest["disclosure"]["conditionValues"] == "included"


# --- what a flow file says ---------------------------------------------------------------------


def test_the_steps_are_in_plain_words(built: dict[str, bytes]) -> None:
    flow = _flow(built, PROCESS)

    assert _lines(flow["steps"]) == [
        "Depending on `/order/status`",
        "  `ACTIVE`",
        "    Calls `orders.api:validateOrder`",
        "  `CANCELLED`",
        "    Calls `orders.api:cancelOrder`",
        "  otherwise",
        "    Calls `common.log:logEvent`",
        "Depending on `/validationStatus`",
        "  `true`",
        "    Calls `orders.db:insertOrder`",
        "  `false`",
        "    Calls `common.error:handleError`",
        "    Leaves the service with failure",
        "  any other value",
        "    Nothing runs",
        "  missing",
        "    This step fails",
    ]
    assert flow["stepsHidden"] == 0
    assert "in the order they run" in flow["intro"]


def test_calls_link_the_analysed_service(built: dict[str, bytes]) -> None:
    validate = _detail(built, "orders.api:validateOrder")["id"]

    [step] = [
        step
        for step in _steps(_flow(built, PROCESS)["steps"])
        if "orders.api:validateOrder" in _plain(step["text"])
    ]

    assert step["kind"] == "call"
    assert step["targetId"] == validate
    assert {"kind": "code", "code": "orders.api:validateOrder", "ref": validate} in step["text"]
    # A platform or outside service is named, not linked.
    outside = [
        step
        for step in _steps(_flow(built, "orders.api:createOrder")["steps"])
        if "pub.client:http" in _plain(step["text"])
    ]
    assert [step["targetId"] for step in outside] == [None]


def test_the_tested_fields_say_where_they_may_come_from(built: dict[str, bytes]) -> None:
    flow = _flow(built, PROCESS)

    assert {item["path"]: _plain(item["text"]) for item in flow["sources"]} == {
        "/order/status": "the input `/order` of this service",
        "/validationStatus": (
            "a fixed value set in this service; or what `orders.api:validateOrder` returns in "
            "`/valid`"
        ),
    }
    assert "called before the decision may also change them" in flow["sourcesIntro"]


def test_no_id_of_the_analysis_reaches_a_flow_file(built: dict[str, bytes]) -> None:
    for path, content in built.items():
        if path.startswith("flows/"):
            flow = json.loads(content)
            shown = [_plain(step["text"]) for step in _steps(flow["steps"])]
            shown += [_plain(item["text"]) for item in flow["sources"]]
            assert not [text for text in shown if ID_RE.search(text)], path


def test_a_field_set_to_a_literal_never_names_it(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path, "Lit")
    pkg.service(
        "lit.api:route",
        branch(
            case("A", map_(set_("/s", "lit-value-one"))),
            case("B", map_(set_("/s", "lit-value-two"))),
            switch="/a",
        ),
        branch(case("ok", invoke("lit.api:x")), case("$default", invoke("lit.api:y")), switch="/s"),
        inputs=[string("a")],
    )
    service = pkg.analyze().services[0]

    found = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="included")

    assert found is not None
    payload = json.loads(dump(found[1]))
    sources = {item["path"]: _plain(item["text"]) for item in payload["sources"]}
    assert sources["/s"].startswith("a fixed value set in this service")
    text = dump(found[1]).decode("utf-8")
    assert "lit-value-one" not in text and "lit-value-two" not in text


def test_mapping_literals_and_secrets_never_reach_a_flow_file(built: dict[str, bytes]) -> None:
    text = b"".join(content for path, content in built.items() if path.startswith("flows/"))

    assert MAPSET_LITERAL.encode() not in text
    for secret in FAKE_SECRETS:
        assert secret.encode() not in text
    assert b"Rejected" not in text  # the EXIT failure message


# --- condition values --------------------------------------------------------------------------


def test_condition_values_can_be_left_out(packages: Path, analysis: AnalysisResult) -> None:
    files = _build(packages, analysis, "excluded")

    flow = _flow(files, PROCESS)
    text = b"".join(content for path, content in files.items() if path.startswith("flows/"))

    assert json.loads(files["manifest.json"])["disclosure"]["conditionValues"] == "excluded"
    lines = _lines(flow["steps"])
    assert lines[:2] == ["Depending on `/order/status`", "  a withheld value"]
    assert "  otherwise" in lines
    for value in (b"ACTIVE", b"CANCELLED", b"`true`", b"`false`"):
        assert value not in text, value
    # The facts are the same; only the values are not shown.
    included = _flow(_build(packages, analysis), PROCESS)
    assert [step["kind"] for step in _steps(flow["steps"])] == [
        step["kind"] for step in _steps(included["steps"])
    ]
    assert flow["sources"] == included["sources"]


LONG_LABEL = "LONGLABEL-" + "q" * 130  # shortened in code spans; never shown in part either


def test_no_case_label_reaches_a_flow_file_when_values_are_left_out(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path, "Labels")
    pkg.service(
        "labels.api:route",
        branch(
            case(LONG_LABEL, invoke("labels.api:a"), exit_(LONG_LABEL), invoke("labels.api:b")),
            case("two spaced words", invoke("labels.api:c")),
            case("/^PATTERNVALUE.*/", invoke("labels.api:d")),
            switch="/kind",
        ),
        branch(
            case('%kind% == "EXPRVALUE"', invoke("labels.api:e")),
            case("$default", invoke("labels.api:f")),
            expressions=True,
        ),
        inputs=[string("kind")],
    )
    service = pkg.analyze().services[0]

    found = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="excluded")
    shown = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="included")

    assert found is not None and shown is not None
    text = dump(found[1]).decode("utf-8")
    for fragment in ("LONGLABEL", "qqqqqqqq", "spaced words", "PATTERNVALUE", "EXPRVALUE"):
        assert fragment not in text, fragment
        assert fragment in dump(shown[1]).decode("utf-8") or fragment == "qqqqqqqq"
    view = json.loads(text)
    # The facts are the same: the EXIT leaves the case's step and the call after it never runs.
    lines = _lines(view["steps"])
    assert "    Leaves the SEQUENCE (label withheld) around it with success" in lines
    assert "    Calls `labels.api:b` (never)" in lines
    assert "  a withheld condition on `/kind`" in lines


def test_hidden_steps_are_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import wm_doc.explorer.flow as flow_module

    service = _wide_service(tmp_path, cases=4, calls_per_case=10).services[0]

    def view(steps: int, size: int) -> FlowView:
        monkeypatch.setattr(flow_module, "MAX_FLOW_STEPS", steps)
        monkeypatch.setattr(flow_module, "STEP_BYTES", size)
        found = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="included")
        assert found is not None
        return found[1]

    whole = view(100_000, 100_000_000)
    total = _count(whole)
    assert whole.steps_hidden == 0
    capped = view(300, 100_000_000)
    assert _count(capped) == 300 and capped.steps_hidden == total - 300
    # The same when the bytes run out first: what is left out is always counted.
    small = view(100_000, 20_000)
    assert 0 < _count(small) < 300 and small.steps_hidden == total - _count(small)


def test_the_cli_takes_the_condition_values_option(packages: Path, tmp_path: Path) -> None:
    runner = CliRunner()
    output = tmp_path / "explorer"

    result = runner.invoke(
        app,
        ["explorer", "build", str(packages), "-o", str(output), "--condition-values", "exclude"],
    )
    wrong = runner.invoke(
        app,
        ["explorer", "build", str(packages), "-o", str(output), "--condition-values", "maybe"],
    )

    assert result.exit_code == 0, result.output
    manifest = json.loads((output / "data" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["disclosure"]["conditionValues"] == "excluded"
    assert wrong.exit_code == 2


# --- limits ------------------------------------------------------------------------------------


def _wide_service(root: Path, cases: int, calls_per_case: int) -> AnalysisResult:
    def calls(decision: int, number: int) -> list[str]:
        return [invoke(f"wide.api:c{decision}x{number}x{n}") for n in range(calls_per_case)]

    pkg = FlowPackage(root, "Wide")
    pkg.service(
        "wide.api:route",
        *[
            branch(
                *[case(f"V{number}", *calls(decision, number)) for number in range(cases)],
                switch=f"/kind{decision}",
            )
            for decision in range(45)
        ],
        inputs=[record("request", [string("kind")])],
    )
    return pkg.analyze()


def _count(view: FlowView) -> int:
    return len(_steps([step.model_dump(by_alias=True) for step in view.steps]))


def test_a_large_flow_is_capped(tmp_path: Path) -> None:
    service = _wide_service(tmp_path, cases=4, calls_per_case=10).services[0]

    found = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="included")

    assert found is not None
    _ref, view = found
    assert _count(view) <= MAX_FLOW_STEPS
    assert view.steps_hidden > 0
    assert len(view.sources) == 20 and view.sources_hidden == 25
    assert len(dump(view)) < 200_000


@pytest.mark.slow
def test_no_flow_file_is_over_200_kb(tmp_path: Path) -> None:
    service = _wide_service(tmp_path, cases=30, calls_per_case=4).services[0]

    found = flow_view(service, "svc", {}, TextGuard(), {}, condition_values="included")

    assert found is not None
    assert len(dump(found[1])) < 200_000
