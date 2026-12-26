"""Entry points in the explorer: the search entries and one `entries/<id>.json` each.

The facts are those of the entry-point pages (`wm_doc.entrypoints`), so a trigger or endpoint
reads the same everywhere; mapping literals and EXIT messages are never exported, and case
labels follow `--condition-values`.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from entryflows import HANDLE_STATUS, JMS, POST, order_analysis
from flowxml import FlowPackage, branch, case, exit_, invoke, set_

from wm_doc.analysis import analyze_path
from wm_doc.config import load_config
from wm_doc.effects import compute_service_facts
from wm_doc.entrypoints import EntryPointReader
from wm_doc.explorer.build import ExplorerInputs, ExplorerOptions, build_bundle
from wm_doc.explorer.contract import EntryDetail
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.synthetic import FAKE_SECRETS, write_demo_entries, write_demo_packages
from wm_doc.explorer.write import render_data_files
from wm_doc.ir import AnalysisResult

RECEIVED = "orders.triggers:onOrderReceived"
CANCELLED = "orders.triggers:onOrderCancelled"
REST_POST = "orders.rest.order:_post"
REST_GET = "orders.rest.order:_get"


@pytest.fixture(scope="module")
def packages(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("synthetic-entries") / "packages"
    write_demo_packages(root)
    return root


@pytest.fixture(scope="module")
def analysis(packages: Path) -> AnalysisResult:
    return analyze_path(packages, load_config(None), None, processes_file_explicit=False)


@pytest.fixture(scope="module")
def docs_dir(analysis: AnalysisResult, tmp_path_factory: pytest.TempPathFactory) -> Path:
    docs = tmp_path_factory.mktemp("synthetic-entry-docs")
    assert write_demo_entries(docs, analysis) == 2
    return docs


def _build(
    packages: Path, analysis: AnalysisResult, docs_dir: Path | None, **options: Any
) -> dict[str, bytes]:
    inputs = explorer_inputs(analysis, packages, load_config(None), docs_dir=docs_dir)
    chosen = {"dataset_kind": "synthetic", "descriptions": "all", **options}
    return render_data_files(build_bundle(inputs, ExplorerOptions(**chosen)))


@pytest.fixture(scope="module")
def files(packages: Path, analysis: AnalysisResult, docs_dir: Path) -> dict[str, bytes]:
    return _build(packages, analysis, docs_dir)


def _search(files: dict[str, bytes]) -> dict[str, dict[str, Any]]:
    return {item["name"]: item for item in json.loads(files["search.json"])["entries"]}


def _entry(files: dict[str, bytes], name: str) -> dict[str, Any]:
    entry: dict[str, Any] = json.loads(files[f"entries/{_search(files)[name]['id']}.json"])
    return entry


def _text(segments: list[dict[str, Any]]) -> str:
    return "".join(
        item["text"] if item["kind"] == "text" else f"`{item['code']}`" for item in segments
    )


def _lines(entry: dict[str, Any], key: str) -> list[str]:
    section = next(item for item in entry["sections"] if item["key"] == key)
    return ["  " * line["depth"] + _text(line["text"]) for line in section["lines"]]


def _entry_files(files: dict[str, bytes]) -> str:
    return b"".join(data for path, data in files.items() if path.startswith("entries/")).decode()


def test_every_trigger_and_endpoint_is_in_the_search_index(files: dict[str, bytes]) -> None:
    found = _search(files)

    assert list(found) == [REST_GET, REST_POST, CANCELLED, RECEIVED]
    assert found[CANCELLED]["kind"] == "JMS trigger"
    assert found[CANCELLED]["label"] == "queue orders/CancelQueue"
    assert found[REST_POST]["label"] == "HTTP POST /rest/orders/rest/order"
    assert {item["package"] for item in found.values()} == {"OrdersApi"}
    for item in found.values():
        EntryDetail.model_validate_json(files[f"entries/{item['id']}.json"])


def test_the_facts_are_those_of_the_entry_point_pages(
    analysis: AnalysisResult, files: dict[str, bytes]
) -> None:
    reader = EntryPointReader(analysis, compute_service_facts(analysis))
    for name in (REST_GET, CANCELLED):  # neither shows a literal or an EXIT message
        facts = reader.read(reader.sources[name])
        entry = _entry(files, name)
        assert [item["heading"] for item in entry["sections"]] == [
            section.title for section in facts.sections
        ]
        for section in facts.sections:
            assert _lines(entry, section.key) == [
                "  " * line.depth + line.text for line in section.lines
            ]


def test_services_link_to_their_pages(files: dict[str, bytes]) -> None:
    services = {item["name"]: item["id"] for item in json.loads(files["search.json"])["services"]}
    calls = next(s for s in _entry(files, RECEIVED)["sections"] if s["key"] == "calls")
    refs = {
        item["code"]: item["ref"]
        for line in calls["lines"]
        for item in line["text"]
        if item["kind"] == "code" and item["ref"] is not None
    }

    assert refs["orders.api:processOrder"] == services["orders.api:processOrder"]
    assert refs["orders.db:insertOrder"] == services["orders.db:insertOrder"]


def test_descriptions_carry_their_review_state(
    packages: Path, analysis: AnalysisResult, docs_dir: Path, files: dict[str, bytes]
) -> None:
    states = {name: item["description"] for name, item in _search(files).items()}
    assert states == {
        REST_GET: "none",
        REST_POST: "approved",
        CANCELLED: "draft",
        RECEIVED: "none",
    }
    assert _search(files)[REST_POST]["purpose"].startswith("Takes a new order over REST")
    description = _entry(files, REST_POST)["description"]
    assert [section["key"] for section in description["sections"]] == [
        "purpose",
        "comesIn",
        "whatHappens",
        "decisions",
        "systemsAndData",
        "failures",
    ]

    approved = _build(packages, analysis, docs_dir, descriptions="approved")
    assert _search(approved)[CANCELLED]["description"] == "none"
    assert _entry(approved, CANCELLED)["description"] is None
    assert _entry(approved, REST_POST)["description"]["state"] == "approved"


def test_literals_messages_and_secrets_are_never_exported(files: dict[str, bytes]) -> None:
    text = _entry_files(files)

    # The literal processOrder sets, its EXIT message, and the invented secrets.
    for value in ("UNCHECKED", "Rejected", *FAKE_SECRETS):
        assert value not in text, value
    assert "(literal, not exported)" in "\n".join(_lines(_entry(files, REST_POST), "effects"))


def test_condition_values_can_be_left_out(
    packages: Path, analysis: AnalysisResult, files: dict[str, bytes]
) -> None:
    assert "  `ACTIVE`: runs `orders.api:validateOrder`" in _lines(
        _entry(files, RECEIVED), "decisions"
    )
    hidden = _build(packages, analysis, None, condition_values="excluded")
    text = _entry_files(hidden)

    for value in ("ACTIVE", "CANCELLED", '"true"', '"false"'):
        assert value not in text, value
    # The same facts, without the values.
    shown_lines = _lines(_entry(files, RECEIVED), "decisions")
    hidden_lines = _lines(_entry(hidden, RECEIVED), "decisions")
    assert len(hidden_lines) == len(shown_lines)
    assert hidden_lines[1] == "  a withheld value: runs `orders.api:validateOrder`"


def test_labels_of_expressions_and_exits_are_left_out_too(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path, "Labels")
    pkg.service(
        "labels.rest:_post",
        branch(
            case("two spaced words", invoke("erp.a:one")),
            case("/^PATTERNVALUE.*/", invoke("erp.a:two")),
            switch="/kind",
        ),
        branch(
            case('%kind% == "EXPRVALUE"', set_("/x", "MAPVALUE"), invoke("erp.a:three")),
            case("$default", exit_("$flow", "FAILURE", "EXITMESSAGE")),
            expressions=True,
        ),
    )
    analysis = pkg.analyze()
    inputs = ExplorerInputs(analysis=analysis, facts=compute_service_facts(analysis))
    options = ExplorerOptions(dataset_kind="synthetic", condition_values="excluded")
    text = _entry_files(render_data_files(build_bundle(inputs, options)))

    assert "erp.a:three" in text
    for value in ("spaced", "PATTERNVALUE", "EXPRVALUE", "MAPVALUE", "EXITMESSAGE"):
        assert value not in text, value


def test_a_package_with_every_kind_of_entry_point(tmp_path: Path) -> None:
    analysis = order_analysis(tmp_path)
    inputs = ExplorerInputs(analysis=analysis, facts=compute_service_facts(analysis))
    files = render_data_files(build_bundle(inputs, ExplorerOptions(dataset_kind="synthetic")))

    assert {JMS, POST} <= set(_search(files))
    services = {s["name"]: s["id"] for s in json.loads(files["search.json"])["services"]}
    handler = json.loads(files[f"services/{services[HANDLE_STATUS]}.json"])
    assert {entry["entry"] for entry in handler["entryPoints"]} <= set(_search(files))
    assert "Order number is missing" not in _entry_files(files)  # an EXIT message
