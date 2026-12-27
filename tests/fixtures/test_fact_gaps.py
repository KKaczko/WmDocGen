"""Facts must never disappear without a trace: depth, names, long lists, SQL naming a secret."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from flowxml import FlowPackage, invoke

from wm_doc.describer import coverage_targets
from wm_doc.effects import ServiceFacts, compute_service_facts
from wm_doc.entrypoints import EntryPointReader
from wm_doc.idata_binary import BinaryArray, BinaryDocument, encode_idata
from wm_doc.ir import AnalysisResult

MEM = "com.wm.data.ISMemDataImpl"


def _adapter(root: Path, name: str, sql: str) -> None:
    """A CustomSQL adapter service without parameters in package Orders."""
    template = "com.wm.adapter.wmjdbc.services.CustomSQL"
    empty = BinaryArray("java.lang.String", ())
    properties = BinaryDocument(MEM, (("sql", sql), ("inputField", empty), ("outputField", empty)))
    document = BinaryDocument(
        MEM,
        (
            ("adapterType", "JDBCAdapter"),
            ("serviceTemplateName", template),
            ("connectionName", "orders.db:Main"),
            ("templateProperties", properties),
        ),
    )
    blob = base64.b64encode(encode_idata(document)).decode()
    folder = root / "Orders" / "ns" / "orders" / "db" / name
    folder.mkdir(parents=True)
    (folder / "node.ndf").write_text(
        '<Values version="2.0"><value name="svc_type">AdapterService</value>'
        f'<value name="IRTNODE_PROPERTY">{blob}</value></Values>',
        encoding="utf-8",
    )


def _jms_trigger(root: Path, name: str, handler: str) -> None:
    folder = root / "Orders" / "ns" / "orders" / "triggers" / name
    folder.mkdir(parents=True)
    (folder / "node.ndf").write_text(
        '<Values version="2.0"><value name="node_type">webMethods/trigger</value>'
        '<value name="trigger_type">jms-trigger</value><record name="trigger">'
        '<value name="aliasName">A</value><array name="routingRules" type="record" depth="1">'
        f'<record><value name="serviceName">{handler}</value></record></array>'
        '<array name="destinations" type="record" depth="1"><record>'
        f'<value name="destination">{name}</value></record></array></record></Values>',
        encoding="utf-8",
    )


def _facts(analysis: AnalysisResult) -> dict[str, ServiceFacts]:
    return compute_service_facts(analysis)


def test_an_effect_far_down_a_call_chain_is_kept(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    _adapter(tmp_path, "updateOrder", "UPDATE ORDERS SET STATUS = 'X' WHERE ID = 1")
    for level in range(1, 21):
        below = f"orders.api:s{level + 1}" if level < 20 else "orders.db:updateOrder"
        package.service(f"orders.api:s{level}", invoke(below))
    _jms_trigger(tmp_path, "onOrder", "orders.api:s1")
    analysis = package.analyze()
    facts = _facts(analysis)
    for level in range(1, 21):
        assert "ORDERS" in facts[f"orders.api:s{level}"].text(), f"s{level} lost the UPDATE"
    reader = EntryPointReader(analysis, facts)
    page = reader.read(reader.sources["orders.triggers:onOrder"]).markdown()
    assert "`ORDERS`" in page.split("Data and systems touched")[1]


@pytest.mark.parametrize(
    "target",
    [
        "wms.api:logisticsCreateShipment",  # log*
        "erp.api:convertQuoteToOrder",  # convert*
        "erp.utils.sap:createInvoice",  # *utils*
        "crm.api:createLead",
    ],
)
def test_a_call_outside_the_packages_is_never_hidden_by_its_name(
    tmp_path: Path, target: str
) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.api:ship", invoke(target))
    analysis = package.analyze()
    facts = _facts(analysis)
    assert target in facts["orders.api:ship"].text()
    [service] = [s for s in analysis.services if s.identity.full_name == "orders.api:ship"]
    assert target in coverage_targets(service, facts)


def test_only_a_helper_that_touches_nothing_is_left_out_by_its_name(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    _adapter(tmp_path, "insertInvoice", "INSERT INTO INVOICES (ID) VALUES (?)")
    package.service("orders.api:convertOrderToInvoice", invoke("orders.db:insertInvoice"))
    package.service("orders.utils:formatDate", invoke("pub.string:trim"))
    package.service(
        "orders.api:handle",
        invoke("orders.api:convertOrderToInvoice"),
        invoke("orders.utils:formatDate"),
    )
    analysis = package.analyze()
    [service] = [s for s in analysis.services if s.identity.full_name == "orders.api:handle"]
    assert coverage_targets(service, _facts(analysis)) == ["orders.api:convertOrderToInvoice"]


def test_every_entry_point_is_counted_even_when_only_some_are_listed(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    package.service("orders.api:hub", "")
    for number in range(40):
        _jms_trigger(tmp_path, f"t{number:02d}", "orders.api:hub")
    facts = _facts(package.analyze())["orders.api:hub"]
    assert len(facts.entry_points) + facts.hidden_entry_points == 40
    assert "... and 34 more entry point(s)" in facts.text()  # 6 of the 40 are written out


def test_a_descriptor_starts_every_service_it_names(tmp_path: Path) -> None:
    package = FlowPackage(tmp_path, "Orders")
    names = [f"orders.ops:op{number:02d}" for number in range(60)]
    for name in names:
        package.service(name, "")
    folder = tmp_path / "Orders" / "ns" / "orders" / "ws" / "OrdersWsd"
    folder.mkdir(parents=True)
    operations = "".join(
        f'<record><value name="serviceName">{name}</value></record>' for name in names
    )
    (folder / "node.ndf").write_text(
        '<Values version="2.0"><value name="node_type">webServiceDescriptor</value>'
        f'<array name="operations" type="record" depth="1">{operations}</array></Values>',
        encoding="utf-8",
    )
    facts = _facts(package.analyze())
    assert [name for name in names if not facts[name].entry_points] == []
