"""Entry points the owner declares with patterns (`entryPoints` in the configuration).

A package pattern takes the FLOW services of matching packages that nothing starts; a service
pattern names services outright. Declaring them changes neither the analysis nor any service
description.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from entryflows import ON_EVENT, SOAP_OPERATION, order_analysis
from flowxml import FlowPackage, invoke, string
from typer.testing import CliRunner

from wm_doc import analysis_cache
from wm_doc.cli import app
from wm_doc.config import AppConfig, ConfigError, EntryPointConfig, load_config
from wm_doc.effects import compute_service_facts
from wm_doc.entrypoints import (
    DECLARED_KIND,
    EntryPointReader,
    declared_summary,
    find_entry_points,
)
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.write import render_data_files
from wm_doc.ir import AnalysisResult

RECEIVE = "acme.channel.orders:receive"
CHECK = "acme.channel.orders:check"
ROUTE = "acme.hub.orders:route"
NIGHTLY = "acme.hub.jobs:nightly"
TEST = "acme.hub.jobs:testNightly"
STORE = "acme.core.orders:store"
REST = "acme.channel.rest:_post"


def _packages(root: Path) -> AnalysisResult:
    channel = FlowPackage(root, "AcmeOrderChannel")
    channel.service(RECEIVE, invoke(CHECK), invoke(ROUTE), inputs=[string("orderId")])
    channel.service(CHECK, invoke("pub.string:concat"))
    channel.service(REST, invoke(ROUTE))
    hub = FlowPackage(root, "Acme_HUB")
    hub.service(ROUTE, invoke(STORE))
    hub.service(NIGHTLY, invoke(STORE))
    hub.service(TEST, invoke(STORE))
    core = FlowPackage(root, "AcmeCore")
    core.service(STORE, invoke("erp.orders:save"))
    core.service("acme.core.orders:unused")
    return core.analyze()


@pytest.fixture(scope="module")
def analysis(tmp_path_factory: pytest.TempPathFactory) -> AnalysisResult:
    return _packages(tmp_path_factory.mktemp("patterns"))


def _declared(analysis: AnalysisResult, **patterns: list[str]) -> list[str]:
    sources = find_entry_points(analysis, EntryPointConfig(**patterns))
    return sorted(name for name, item in sources.items() if item.kind == DECLARED_KIND)


def test_without_patterns_only_the_packages_decide(analysis: AnalysisResult) -> None:
    assert set(find_entry_points(analysis)) == {REST}


def test_a_package_pattern_takes_flows_nothing_starts(analysis: AnalysisResult) -> None:
    # Without case, and without the helpers and steps that another service calls.
    assert _declared(analysis, packages=["*channel*", "*hub*"]) == [RECEIVE, NIGHTLY, TEST]
    assert _declared(analysis, packages=["*Channel*", "*HUB*"], exclude=["*:test*"]) == [
        RECEIVE,
        NIGHTLY,
    ]


def test_a_service_pattern_takes_called_services_too(analysis: AnalysisResult) -> None:
    assert _declared(analysis, services=["acme.hub.orders:*"]) == [ROUTE]
    assert _declared(analysis, services=["*:route"], exclude=["acme.hub.*"]) == []


def test_what_the_packages_show_comes_first(analysis: AnalysisResult, tmp_path: Path) -> None:
    patterns = EntryPointConfig(packages=["*"], services=["*"])
    assert find_entry_points(analysis, patterns)[REST].kind == "REST v1 handler"

    # The handler of a trigger is described on the page of the trigger.
    orders = order_analysis(tmp_path)
    declared = _declared(orders, packages=["Orders"])
    assert ON_EVENT not in declared
    assert SOAP_OPERATION not in declared
    assert _declared(orders, services=[ON_EVENT]) == [ON_EVENT]


def test_the_page_says_who_declared_it_and_what_is_not_known(analysis: AnalysisResult) -> None:
    patterns = EntryPointConfig(packages=["*HUB*"], services=[ROUTE])
    reader = EntryPointReader(analysis, compute_service_facts(analysis), declared=patterns)

    arrival = reader.read(reader.sources[NIGHTLY]).sections[0].markdown()
    assert "declared as an entry point in the configuration" in arrival
    assert "what starts it is not shown in the packages" in arrival
    # The pattern itself is not a fact: rewording it must not mark approved texts.
    assert "HUB" not in arrival
    called = reader.read(reader.sources[ROUTE]).sections[0].markdown()
    assert "not shown" not in called


def test_the_summary_tells_what_each_pattern_matched(analysis: AnalysisResult) -> None:
    patterns = EntryPointConfig(packages=["*HUB*", "*Chanel*"], services=["*:route", "*:x"])
    sources = find_entry_points(analysis, patterns)

    assert declared_summary(analysis, patterns, sources) == [
        "packages `*HUB*`: 1 package(s), 3 declared entry point(s)",
        "packages `*Chanel*`: matches no analysed package",
        "services `*:route`: 1 service(s), 1 declared entry point(s)",
        "services `*:x`: matches no FLOW or Java service",
    ]


def test_the_explorer_shows_declared_entry_points(analysis: AnalysisResult) -> None:
    config = AppConfig(entryPoints=EntryPointConfig(packages=["*HUB*"]))
    inputs = explorer_inputs(analysis, Path("packages"), config)
    files = render_data_files(build_bundle(inputs, ExplorerOptions(dataset_kind="synthetic")))

    entries = {item["name"]: item for item in json.loads(files["search.json"])["entries"]}
    assert entries[NIGHTLY]["kind"] == DECLARED_KIND
    assert entries[NIGHTLY]["label"] == "declared in the configuration"


# --- the configuration file ----------------------------------------------------------------


def _config(tmp_path: Path, text: str) -> Path:
    path = tmp_path / "wm-doc.yml"
    path.write_text(text, encoding="utf-8")
    return path


def test_a_file_with_patterns_alone_changes_nothing_else(tmp_path: Path) -> None:
    config = load_config(
        _config(tmp_path, 'entryPoints:\n  packages: ["*Channel*"]\n  services: "*:start*"\n')
    )

    assert config.entryPoints.packages == ["*Channel*"]
    assert config.entryPoints.services == ["*:start*"]  # one pattern needs no list
    default = load_config(None)
    assert config.model_copy(update={"entryPoints": default.entryPoints}) == default
    # Nor does it make a cached analysis useless.
    settings = analysis_cache._config_settings
    assert settings(config) == settings(default)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("entryPoints:\n  packages: [*Channel*]\n", "(line 2). Put patterns with `*` in quotes"),
        ("entryPoints:\n  package: ['*HUB*']\n", "entryPoints.package: Extra inputs"),
        ("entryPoints:\n  packages: {a: SECRETVALUE}\n", "entryPoints.packages: Input should be"),
        ("- 1\n", "must be a mapping"),
    ],
)
def test_mistakes_in_the_file_are_explained(tmp_path: Path, text: str, expected: str) -> None:
    with pytest.raises(ConfigError) as error:
        load_config(_config(tmp_path, text))
    assert expected in str(error.value)
    assert "SECRETVALUE" not in str(error.value)


def test_the_commands_use_and_report_the_patterns(tmp_path: Path) -> None:
    packages = tmp_path / "packages"
    _packages(packages)
    config = _config(tmp_path, 'entryPoints:\n  packages: ["*Channel*", "*HUBB*"]\n')
    runner = CliRunner()
    common = [str(packages), "--config", str(config), "--no-analysis-cache"]

    site = runner.invoke(app, ["analyze", *common, "-o", str(tmp_path / "site")])
    assert site.exit_code == 0, site.output
    assert "packages `*Channel*`: 1 package(s), 1 declared entry point(s)" in site.output
    assert "packages `*HUBB*`: matches no analysed package" in site.output
    listed = (tmp_path / "site" / "entry-points.md").read_text(encoding="utf-8")
    assert RECEIVE in listed
    assert "declared in the configuration" in listed

    docs = tmp_path / "service-docs"
    status = runner.invoke(app, ["status", *common, "--docs-dir", str(docs)])
    assert status.exit_code == 0, status.output
    assert f"entry:{RECEIVE}" in (docs / "STATUS.md").read_text(encoding="utf-8")

    explorer = runner.invoke(app, ["explorer", "build", *common, "-o", str(tmp_path / "explorer")])
    assert explorer.exit_code == 0, explorer.output
    search = json.loads((tmp_path / "explorer" / "data" / "search.json").read_text("utf-8"))
    assert RECEIVE in {item["name"] for item in search["entries"]}

    config.write_text("entryPoints:\n  packages: [*Channel*]\n", encoding="utf-8")
    broken = runner.invoke(app, ["analyze", *common, "-o", str(tmp_path / "site")])
    assert broken.exit_code == 2
    assert "CONFIG_INVALID" in broken.output
