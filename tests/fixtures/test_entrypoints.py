"""Entry points: what is found, which facts are stated, and the description files."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from entryflows import (
    CANCEL,
    EVENT,
    HANDLE_STATUS,
    JMS,
    MESSAGING,
    NO_HANDLER,
    NOTIFY,
    POST,
    SOAP,
    SOAP_OPERATION,
    node,
    order_analysis,
    order_package,
)
from fake_model import FakeModel
from flowxml import FlowPackage, branch, case, invoke, set_, string
from typer.testing import CliRunner

from wm_doc.cli import app
from wm_doc.config import ExtractionMode, load_config
from wm_doc.describer import (
    DescribeError,
    DescribeOptions,
    DescribeOutcome,
    TextLength,
    approve_docs,
)
from wm_doc.effects import compute_service_facts
from wm_doc.entrypoint_docs import (
    CUT_NOTE,
    NO_DECISIONS,
    NO_ERRORS,
    NO_SYSTEMS,
    answer_from_payload,
    complete_answer,
    describe_entry_points,
    entry_states,
    hashed_facts,
)
from wm_doc.entrypoints import (
    LIMITS_LADDER,
    TRIGGER_LIMIT,
    EntryLimits,
    EntryPointFacts,
    EntryPointReader,
    find_entry_points,
)
from wm_doc.glossary import load_glossary
from wm_doc.ir import AnalysisResult
from wm_doc.service_docs import DocState, doc_path, entry_doc_path, new_doc, read_doc, write_doc


@pytest.fixture(scope="module")
def analysis(tmp_path_factory: pytest.TempPathFactory) -> AnalysisResult:
    return order_analysis(tmp_path_factory.mktemp("entries"))


@pytest.fixture(scope="module")
def reader(analysis: AnalysisResult) -> EntryPointReader:
    return EntryPointReader(analysis, compute_service_facts(analysis))


def _section(facts: EntryPointFacts, key: str) -> str:
    return next(section.markdown() for section in facts.sections if section.key == key)


# --- what is an entry point ----------------------------------------------------------------


def test_triggers_and_exposed_services_are_entry_points(analysis: AnalysisResult) -> None:
    sources = find_entry_points(analysis)

    assert {name: (item.kind, item.label) for name, item in sources.items()} == {
        POST: ("REST v1 handler", "`HTTP POST /rest/orders/rest/order`"),
        MESSAGING: ("webMethods messaging trigger", f"document `{EVENT}`"),
        JMS: ("JMS trigger", "queue `orders/StatusQueue`"),
        SOAP_OPERATION: ("webServiceDescriptor", f"named by `{SOAP}`"),
    }
    # No handler, or reached only from another service: nothing starts there from outside.
    assert not {NO_HANDLER, HANDLE_STATUS, CANCEL} & set(sources)


def test_a_declared_process_start_is_an_entry_point(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.api:start", invoke("orders.api:next"))
    package.service("orders.api:next")
    (tmp_path / "processes.yml").write_text(
        "version: 1\nprocesses:\n  - id: intake\n    name: Order intake\n"
        "    entrypoints:\n      - orders.api:start\n",
        encoding="utf-8",
    )

    (source,) = find_entry_points(package.analyze()).values()

    assert (source.name, source.kind) == ("orders.api:start", "declared process")
    assert "Order intake" in source.label


# --- facts ---------------------------------------------------------------------------------


def test_arrival_and_data_of_a_jms_trigger(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[JMS])

    assert _section(facts, "arrival").splitlines() == [
        f"- JMS trigger: `{JMS}`",
        "- listens to queue `orders/StatusQueue`",
        "- JMS connection alias `ORDERS_JMS`",
        f"- starts `{HANDLE_STATUS}`",
    ]
    assert "- `order`: record\n  - `id`: string" in _section(facts, "input")
    assert "  - `lines`: string list" in _section(facts, "input")
    assert "output" not in [section.key for section in facts.sections]


def test_a_messaging_trigger_shows_the_fields_of_its_document(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[MESSAGING])

    assert f"- subscribes to document `{EVENT}`" in _section(facts, "arrival")
    assert _section(facts, "input") == f"- document `{EVENT}`\n  - `orderId`: string"


def test_an_endpoint_shows_what_is_returned(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[POST])

    assert _section(facts, "output") == "- `result`: string"


def test_calls_are_nested_in_order_with_their_conditions(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[JMS])

    assert _section(facts, "calls").splitlines() == [
        f"- `{HANDLE_STATUS}`",
        f"  - `{CANCEL}`, when `/order/status` is `CANCELLED`",
        "    - `erp.orders:cancel`, when `/orderId` matches no other case: outside the "
        "analysed packages",
        f"    - `{NOTIFY}`, unless `/orderId` is missing or null (that case leaves first)",
        "      - `pub.client:http`: platform: calls an external HTTP endpoint",
        f"  - `{NOTIFY}`, when `/order/status` is `SHIPPED`, once per element of "
        "`/order/lines` (its steps are listed once)",
    ]
    assert facts.services == (HANDLE_STATUS, CANCEL, NOTIFY)


def test_decisions_are_numbered_over_all_services(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[JMS])

    assert [(item.number, item.service, item.title) for item in facts.decisions] == [
        (1, HANDLE_STATUS, "On `/order/status`"),
        (2, CANCEL, "On `/orderId`"),
    ]
    assert facts.decisions[1].outcomes == (
        "missing or null: leaves the service with failure and the message "
        "`Order number is missing`",
        "otherwise: runs `erp.orders:cancel`",
    )


def test_failures_and_effects_name_the_service_they_happen_in(reader: EntryPointReader) -> None:
    facts = reader.read(reader.sources[JMS])
    failures = _section(facts, "failures")

    assert "failed: runs `pub.flow:getLastError`, `audit.api:saveError`" in failures
    assert f"no error handling is shown in `{NOTIFY}`" in failures
    assert "retries and error settings of the trigger itself are not read" in failures
    assert f"HTTP (target not determined) (in `{NOTIFY}`)" in _section(facts, "effects")
    assert "trigger itself" not in _section(reader.read(reader.sources[POST]), "failures")


def test_decision_ids_never_reach_the_reader(reader: EntryPointReader) -> None:
    for source in reader.sources.values():
        assert not re.search(r"\b[DCE]\d+\b", reader.read(source).text())


def test_smaller_limits_state_less_and_say_so(reader: EntryPointReader) -> None:
    source = reader.sources[JMS]

    small = reader.read(source, EntryLimits(depth=0, calls=20, decisions=1, cases=1, fields=1))

    assert small.services == (HANDLE_STATUS,)
    assert "(its own calls are not listed)" in _section(small, "calls")
    assert "... and 2 more case(s)" in _section(small, "decisions")
    assert "... and 3 more field(s)" in _section(small, "input")
    full, *_, smallest = (len(reader.read(source, limits).text()) for limits in LIMITS_LADDER)
    assert smallest < full


@pytest.mark.parametrize("total", [40, 60, 90, 120])
def test_effects_left_out_are_counted(tmp_path: Path, total: int) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.out:_post", *(_send(f"Q{number}") for number in range(total)))
    analysis = package.analyze()
    reader = EntryPointReader(analysis, compute_service_facts(analysis))
    source = reader.sources["orders.out:_post"]

    for limits in LIMITS_LADDER:
        effects = _section(reader.read(source, limits), "effects").splitlines()
        left_out = total - limits.effects
        assert len(effects) == limits.effects + (left_out > 0)
        assert (effects[-1] == f"- ... and {left_out} more effect(s)") == (left_out > 0)


def test_effects_of_several_handlers_may_be_counted_twice_and_say_so(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.out:all", *(_send(f"Q{number}") for number in range(90)))
    for name in ("first", "second"):
        package.service(f"orders.on:{name}", invoke("orders.out:all"))
    rules = "".join(
        f'<record><value name="serviceName">orders.on:{name}</value></record>'
        for name in ("first", "second")
    )
    node(
        package,
        "orders.triggers:onBoth",
        '<Values version="2.0"><value name="node_type">webMethods/trigger</value>'
        '<value name="trigger_type">jms-trigger</value><record name="trigger">'
        f'<array name="routingRules" type="record" depth="1">{rules}</array></record></Values>',
    )
    analysis = package.analyze()
    reader = EntryPointReader(analysis, compute_service_facts(analysis))

    effects = _section(reader.read(reader.sources["orders.triggers:onBoth"]), "effects")

    assert effects.splitlines()[-1] == "- ... and up to 100 more effect(s)"


def _send(queue: str) -> str:
    return invoke("pub.jms:send", inputs=[set_("/destinationName", queue)])


def test_withheld_labels_and_messages_stay_withheld(tmp_path: Path) -> None:
    analysis = order_package(tmp_path).analyze(free_text=ExtractionMode.REDACT)
    reader = EntryPointReader(analysis, compute_service_facts(analysis))

    text = reader.read(reader.sources[JMS]).text()

    assert "CANCELLED" not in text and "Order number is missing" not in text
    assert "a withheld message" in text


def test_services_calling_each_other_are_listed_once(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.a:_get", invoke("orders.a:next"))
    package.service("orders.a:next", invoke("orders.a:_get"))
    analysis = package.analyze()
    reader = EntryPointReader(analysis, compute_service_facts(analysis))

    calls = _section(reader.read(reader.sources["orders.a:_get"]), "calls")

    assert calls.count("orders.a:next") == 1
    assert "`orders.a:_get` (its steps are listed once)" in calls


# --- description files ---------------------------------------------------------------------


def _answer(prompt: str) -> dict[str, Any]:
    decisions = sorted(set(re.findall(r"decision (\d+), in", prompt)))
    return {
        "purpose": "Handles order status messages.",
        "comes_in": "A message with an order.",
        "steps": [f"`{HANDLE_STATUS}` handles the status."] if HANDLE_STATUS in prompt else ["-"],
        "decisions": [
            {"decision": int(number), "text": f"Text of decision {number}."}
            for number in decisions
        ],
        "systems": "Calls the order system.",
        "errors": "The error is saved.",
    }


def _options(tmp_path: Path, **overrides: Any) -> DescribeOptions:
    values: dict[str, Any] = {
        "model": "fake-model",
        "scan_root": tmp_path,
        "config": load_config(None),
        "docs_dir": tmp_path / "service-docs",
    }
    values.update(overrides)
    return DescribeOptions(**values)


def test_a_file_is_written_with_text_and_facts(analysis: AnalysisResult, tmp_path: Path) -> None:
    results, _ = describe_entry_points(analysis, [JMS], FakeModel(_answer), _options(tmp_path))

    path = tmp_path / "service-docs" / "Orders" / "_entrypoints" / "orders" / "triggers"
    text = (path / "onStatus.md").read_text(encoding="utf-8")
    assert results[0].outcome is DescribeOutcome.GENERATED
    assert f"service: entry:{JMS}\npackage: Orders\nstatus: draft\n" in text
    assert f"# Entry point {JMS}\n" in text
    assert re.findall(r"^## (.+)$", text, re.MULTILINE) == [
        "Purpose",
        "What comes in",
        "What happens",
        "Decisions",
        "Systems and data",
        "When something fails",
        "Notes",
        "Facts",
    ]
    assert f"- On `/order/status` (`{HANDLE_STATUS}`): Text of decision 1." in text
    assert f"The error is saved. {TRIGGER_LIMIT}" in text
    assert "### What runs, in order" in text
    doc = read_doc(path / "onStatus.md")
    assert doc is not None and doc.purpose_line() == "Handles order status messages."


def _many_steps(count: int) -> FakeModel:
    steps = [f"Step {index} happens." for index in range(1, count + 1)]
    return FakeModel(lambda prompt: {**_answer(prompt), "steps": steps})


def test_steps_left_out_are_counted(analysis: AnalysisResult, tmp_path: Path) -> None:
    model = _many_steps(25)

    describe_entry_points(analysis, [JMS], model, _options(tmp_path))

    doc = read_doc(entry_doc_path(tmp_path / "service-docs", "Orders", JMS))
    assert doc is not None
    assert "three to ten short items" in model.prompts[0]
    assert "12. Step 12 happens.\n13. ... and 13 more step(s)\n\n## Decisions" in doc.narrative


def test_an_entry_point_with_many_calls_gets_more_steps(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.big:_post", *(invoke(f"ext.sys:call{i}") for i in range(40)))
    model = _many_steps(25)

    options = _options(tmp_path, length=TextLength.SHORT)
    describe_entry_points(package.analyze(), ["orders.big:_post"], model, options)

    doc = read_doc(entry_doc_path(tmp_path / "service-docs", "Orders", "orders.big:_post"))
    assert doc is not None
    assert "steps: 10 to 20 short items" in model.prompts[0]
    assert "22. Step 22 happens.\n23. ... and 3 more step(s)\n\n" in doc.narrative
    assert model.requests[0].num_predict == 3072 + 10 * 100


def test_a_decision_the_model_left_out_is_written_from_the_facts(
    reader: EntryPointReader,
) -> None:
    facts = reader.read(reader.sources[JMS])
    payload = _answer("")
    payload["decisions"] = [{"decision": 2, "text": "Refuses orders without a number."}]
    answer = answer_from_payload(payload)
    assert answer is not None

    first, second = complete_answer(answer, facts).decisions

    assert first == (
        f"On `/order/status` (`{HANDLE_STATUS}`): `CANCELLED`: runs `{CANCEL}`; "
        f"`SHIPPED`: runs `{NOTIFY}`; otherwise: runs only helper services."
    )
    assert second == f"On `/orderId` (`{CANCEL}`): Refuses orders without a number."


def test_decision_texts_follow_the_decision_not_the_number(tmp_path: Path) -> None:
    """Shorter facts list fewer services, so the same decision may carry another number."""
    package = FlowPackage(tmp_path, "Orders")

    def decide(field: str, target: str) -> str:
        return branch(case("A", invoke(target)), switch=field)

    package.service("orders.a:_get", invoke("orders.a:one"), decide("/top", "ext.sys:top"))
    package.service("orders.a:one", invoke("orders.a:two"))
    package.service("orders.a:two", decide("/deep", "ext.sys:deep"), inputs=[string("deep")])
    analysis = package.analyze()
    reader = EntryPointReader(analysis, compute_service_facts(analysis))
    source = reader.sources["orders.a:_get"]
    full = reader.read(source)
    # The deep service is only listed in the full facts.
    sent = reader.read(source, EntryLimits(depth=1))
    payload = _answer("")
    payload["decisions"] = [{"decision": 1, "text": "Text on the top field."}]
    answer = answer_from_payload(payload)
    assert answer is not None
    assert [len(full.decisions), len(sent.decisions)] == [2, 1]

    decisions = complete_answer(answer, full, sent).decisions

    assert [line for line in decisions if "Text on the top field." in line] == [
        "On `/top` (`orders.a:_get`): Text on the top field."
    ]


def test_sections_without_facts_are_not_left_to_the_model(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    describe_entry_points(analysis, [SOAP_OPERATION], FakeModel(_answer), _options(tmp_path))

    doc = read_doc(entry_doc_path(tmp_path / "service-docs", "Orders", SOAP_OPERATION))
    assert doc is not None
    for text in (NO_DECISIONS, NO_SYSTEMS, NO_ERRORS):
        assert text in doc.narrative
    assert "order system" not in doc.narrative and "saved" not in doc.narrative


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"purpose": "Calls `billing.api:sendInvoice`."}, "billing.api:sendInvoice"),
        ({"steps": ["Runs when the status is `REFUNDED`."]}, "REFUNDED"),
        ({"decisions": [{"decision": 7, "text": "Something."}]}, "decision 7"),
    ],
)
def test_text_that_does_not_match_the_facts_is_rejected_or_marked(
    analysis: AnalysisResult, tmp_path: Path, change: dict[str, Any], message: str
) -> None:
    model = FakeModel(lambda prompt: {**_answer(prompt), **change})
    path = entry_doc_path(tmp_path / "service-docs", "Orders", JMS)

    rejected, stats = describe_entry_points(analysis, [JMS], model, _options(tmp_path))
    correction = model.requests[1].messages[-1]["content"]
    assert rejected[0].outcome is DescribeOutcome.REJECTED and not path.exists()
    assert stats.retried == 1 and message in correction

    kept, _ = describe_entry_points(
        analysis, [JMS], model, _options(tmp_path, keep_unverified=True)
    )
    assert kept[0].outcome is DescribeOutcome.UNVERIFIED
    assert "> **Unverified " in path.read_text(encoding="utf-8")
    again, _ = describe_entry_points(analysis, [JMS], FakeModel(_answer), _options(tmp_path))
    assert again[0].outcome is DescribeOutcome.GENERATED
    assert "Unverified" not in path.read_text(encoding="utf-8")


def test_approved_text_is_kept_and_reported_when_the_flow_changes(tmp_path: Path) -> None:
    options = _options(tmp_path)
    first = order_analysis(tmp_path / "a")
    key = f"entry:{JMS}"

    def state(analysis: AnalysisResult) -> DocState:
        facts = compute_service_facts(analysis)
        return entry_states(analysis, options.docs_dir, facts)[key]

    assert state(first) is DocState.MISSING
    describe_entry_points(first, [JMS], FakeModel(_answer), options)
    assert state(first) is DocState.DRAFT
    assert approve_docs(options.docs_dir, services=[key]) == ([key], [])
    assert state(first) is DocState.APPROVED
    # Steps that only moved to other lines are no change.
    assert state(order_analysis(tmp_path / "b", moved=True)) is DocState.APPROVED
    changed = order_analysis(tmp_path / "c", new_case=True)
    assert state(changed) is DocState.STALE

    model = FakeModel(_answer)
    results, _ = describe_entry_points(changed, [JMS], model, options)

    doc = read_doc(entry_doc_path(options.docs_dir, "Orders", JMS))
    assert results[0].outcome is DescribeOutcome.PROTECTED and not model.requests
    assert doc is not None and "`RETURNED`" in doc.facts_markdown


def test_an_unchanged_draft_is_not_asked_again(analysis: AnalysisResult, tmp_path: Path) -> None:
    describe_entry_points(analysis, [JMS, POST], FakeModel(_answer), _options(tmp_path))
    path = entry_doc_path(tmp_path / "service-docs", "Orders", JMS)
    before = path.read_bytes()
    model = FakeModel(_answer)

    results, _ = describe_entry_points(
        analysis, [JMS, POST], model, _options(tmp_path, parallel=2)
    )

    assert [result.outcome for result in results] == [DescribeOutcome.UNCHANGED] * 2
    assert not model.requests and path.read_bytes() == before


def test_service_descriptions_and_glossary_reach_the_prompt(
    analysis: AnalysisResult, tmp_path: Path
) -> None:
    options = _options(tmp_path)
    describe_entry_points(analysis, [JMS], FakeModel(_answer), options)

    class Purpose:
        def markdown(self) -> str:
            return "## Purpose\n\nCancels an order in the ERP. More text."

    write_doc(
        doc_path(options.docs_dir, "Orders", CANCEL),
        new_doc(CANCEL, "Orders", Purpose(), model="m", facts="", facts_markdown=""),
    )
    glossary = tmp_path / "glossary.yml"
    glossary.write_text("ERP: the order system\nSARA: not used here\n", encoding="utf-8")
    model = FakeModel(_answer)

    # A purpose line is context: the draft stays, until the glossary asks for a new one.
    unchanged, _ = describe_entry_points(analysis, [JMS], model, options)
    describe_entry_points(
        analysis, [JMS], model, _options(tmp_path, glossary=load_glossary(glossary))
    )

    assert unchanged[0].outcome is DescribeOutcome.UNCHANGED
    (prompt,) = model.prompts
    assert f"`{CANCEL}`, when `/order/status` is `CANCELLED` | purpose: Cancels an order" in prompt
    assert "  ERP: the order system" in prompt and "SARA" not in prompt


def test_long_facts_are_shortened_to_the_window(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    many = [string(f"fieldNumber{index}") for index in range(60)]
    package.service("orders.big:_post", *(invoke(f"ext.sys:call{i}") for i in range(70)),
                    inputs=many)  # fmt: skip
    analysis = package.analyze()
    model = FakeModel(_answer)

    results, _ = describe_entry_points(
        analysis,
        ["orders.big:_post"],
        model,
        _options(tmp_path, num_ctx=4608, length=TextLength.SHORT),
    )

    assert results[0].facts_shortened
    prompt = model.prompts[0]
    assert len(prompt) < 4608 * 3
    assert CUT_NOTE in prompt or "more call(s)" in prompt
    doc = read_doc(entry_doc_path(tmp_path / "service-docs", "Orders", "orders.big:_post"))
    assert doc is not None and "ext.sys:call69" in doc.facts_markdown


def test_unknown_names_are_an_error(analysis: AnalysisResult, tmp_path: Path) -> None:
    with pytest.raises(DescribeError, match="Not an entry point: orders.api:cancelOrder"):
        describe_entry_points(analysis, [CANCEL], FakeModel(_answer), _options(tmp_path))


def test_facts_are_deterministic(tmp_path: Path) -> None:
    texts = []
    for name in ("a", "b"):
        analysis = order_analysis(tmp_path / name)
        reader = EntryPointReader(analysis, compute_service_facts(analysis))
        texts.append([hashed_facts(reader.read(source)) for source in reader.sources.values()])

    assert texts[0] == texts[1]


# --- the command ---------------------------------------------------------------------------


def test_command_status_and_approval(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    root = tmp_path / "packages"
    order_package(root)
    model = FakeModel(_answer)
    monkeypatch.setattr("wm_doc.cli.DESCRIBE_PROVIDER_FACTORY", lambda *a, **k: model)
    docs = tmp_path / "service-docs"

    def run(*arguments: str) -> Any:
        return CliRunner().invoke(app, [*arguments, "--docs-dir", str(docs)])

    ask = ("entrypoints", str(root), "--model", "m", "--no-cache")
    nothing = run(*ask)
    unknown = run(*ask, "--entry", CANCEL)
    one = run(*ask, "--entry", JMS)
    every = run(*ask, "--package", "Orders")
    status = run("status", str(root))
    approved = run("approve", "--service", f"entry:{JMS}")

    assert nothing.exit_code == 2 and unknown.exit_code == 2
    assert f"not an entry point or package: {CANCEL}" in unknown.output
    assert one.exit_code == 0, one.output
    assert f"[1/1] {JMS}: generated" in one.output
    assert "Described 4 entry point(s)" in every.output
    assert "- drafts kept (facts unchanged): 1" in every.output
    assert status.exit_code == 0, status.output
    assert "Entry points: 4" in status.output and "without a service" not in status.output
    assert f"| `entry:{JMS}` | draft |" in (docs / "STATUS.md").read_text(encoding="utf-8")
    assert approved.exit_code == 0 and f"approved: entry:{JMS}" in approved.output


def test_the_answer_must_have_every_field() -> None:
    good = json.loads(json.dumps(_answer("decision 1, in")))

    assert answer_from_payload(good) is not None
    for name in good:
        assert answer_from_payload({key: good[key] for key in good if key != name}) is None
    assert answer_from_payload({**good, "decisions": [{"decision": "1", "text": "x"}]}) is None


# --- the site ------------------------------------------------------------------------------


def test_the_site_has_a_page_per_entry_point(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "packages"
    order_package(root)
    docs, site = tmp_path / "service-docs", tmp_path / "site"
    monkeypatch.setattr(
        "wm_doc.cli.DESCRIBE_PROVIDER_FACTORY", lambda *a, **k: FakeModel(_answer)
    )
    publish = ["analyze", str(root), "--output", str(site)]

    plain = CliRunner().invoke(app, publish)
    page = site / "entry-points" / "orders.triggers_onStatus.md"
    without = page.read_text(encoding="utf-8")
    listed = (site / "entry-points.md").read_text(encoding="utf-8")
    CliRunner().invoke(
        app,
        ["entrypoints", str(root), "--model", "m", "--entry", JMS, "--no-cache",
         "--docs-dir", str(docs)],
    )  # fmt: skip
    changed = tmp_path / "changed"
    order_package(changed, new_case=True)
    publish[1] = str(changed)
    described = CliRunner().invoke(app, [*publish, "--docs-dir", str(docs)])
    approve_docs(docs, services=[f"entry:{JMS}"])
    CliRunner().invoke(app, [*publish, "--docs-dir", str(docs)])

    assert plain.exit_code == 0, plain.output
    assert "4 entry point markdown file(s)" in plain.output
    assert "No description yet" not in without and "| Description |" not in listed
    assert f"[`{CANCEL}`](../services/orders.api_cancelOrder.md), when `/order/status`" in without
    assert "[Orders](../packages/Orders.md)" in without
    assert f"| [`{JMS}`](entry-points/orders.triggers_onStatus.md) | JMS trigger |" in listed
    assert described.exit_code == 0, described.output
    with_text = page.read_text(encoding="utf-8")
    assert "**Approved, but the facts have changed since.**" in with_text
    assert "### What happens\n\n1. " in with_text and "### What runs, in order" in with_text
    listed = (site / "entry-points.md").read_text(encoding="utf-8")
    assert "| Handles order status messages. |" in listed and "| not written |" in listed
    package = (site / "packages" / "Orders.md").read_text(encoding="utf-8")
    assert f"- [`{JMS}`](../entry-points/orders.triggers_onStatus.md): JMS trigger" in package
    index = (site / "index.md").read_text(encoding="utf-8")
    assert "[what happens when work arrives](entry-points.md)" in index
    assert "Found: 4 (JMS trigger: 1, REST v1 handler: 1," in index


def test_old_entry_point_pages_are_removed(tmp_path: Path) -> None:
    root, site = tmp_path / "packages", tmp_path / "site"
    order_package(root)
    (site / "entry-points").mkdir(parents=True)
    (site / "entry-points" / "gone.md").write_text("old", encoding="utf-8")
    (site / "notes.md").write_text("mine", encoding="utf-8")

    result = CliRunner().invoke(app, ["analyze", str(root), "--output", str(site)])

    assert result.exit_code == 0, result.output
    assert not (site / "entry-points" / "gone.md").exists()
    assert (site / "notes.md").read_text(encoding="utf-8") == "mine"
