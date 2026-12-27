"""Facts must never disappear without a trace: depth, names, long lists, SQL naming a secret."""

from __future__ import annotations

import base64
from pathlib import Path

import pytest
from flowxml import FlowPackage, invoke

from wm_doc.describer import coverage_targets
from wm_doc.disclosure import unsafe_disclosure_label, unsafe_sql_label
from wm_doc.effects import ServiceFacts, compute_service_facts
from wm_doc.entrypoints import EntryPointReader
from wm_doc.idata_binary import BinaryArray, BinaryDocument, encode_idata
from wm_doc.ir import AnalysisResult, TextDisclosure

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


def test_no_service_is_left_out_by_its_name(tmp_path: Path) -> None:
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
    assert coverage_targets(service, _facts(analysis)) == [
        "orders.api:convertOrderToInvoice",
        "orders.utils:formatDate",
    ]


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


SHOWN = [
    "SELECT ID, STATUS FROM ORDERS WHERE SESSION_ID = ?",
    "SELECT ID FROM PAYMENT_TOKENS WHERE STATUS = 'NEW'",
    "SELECT PASSWORD_EXPIRED FROM USERS WHERE ID = ?",
    "UPDATE USERS SET AUTHORIZATION_CODE = ? WHERE ID = ?",
    "SELECT * FROM A JOIN B ON A.SESSION_ID = B.SESSION_ID",
    "INSERT INTO LOGINS (SESSION_ID, STATUS) VALUES (?, 'NEW')",
    "SELECT ID FROM SESSIONS WHERE SESSION_ID IS NULL",
    "SELECT ID FROM T WHERE TOKEN = :token AND KIND = 'A'",
]
WITHHELD = [
    "SELECT ID FROM USERS WHERE PASSWORD = 'hunter2'",
    "SELECT ID FROM USERS WHERE HASLO = 'hunter2'",
    'SELECT ID FROM USERS WHERE PASSWORD = "hunter2"',
    "SELECT ID FROM USERS WHERE 'hunter2' = PASSWORD",
    "SELECT ID FROM USERS WHERE PASSWORD IN ('hunter2', 'hunter2')",
    "SELECT ID FROM USERS WHERE U.PASSWORD LIKE 'hunter2%'",
    "UPDATE USERS SET API_KEY = 'hunter2' WHERE ID = ?",
    "INSERT INTO USERS (NAME, PASSWORD) VALUES ('a', 'hunter2')",
    "SELECT DECRYPT(PASSWORD, 'hunter2') FROM USERS",
    "SELECT ID FROM T WHERE URL = 'https://bob:hunter2@example.com'",
    "SELECT ID FROM T WHERE X = 'password=hunter2'",
    "SELECT ID FROM T -- password: hunter2",
    "ALTER USER BOB IDENTIFIED BY hunter2",
    "SELECT ID FROM USERS WHERE PASSWORD = 'hunter2",  # not closed: not readable
]


@pytest.mark.parametrize("sql", SHOWN)
def test_sql_that_only_names_a_secret_is_shown(tmp_path: Path, sql: str) -> None:
    package = FlowPackage(tmp_path, "Orders")
    _adapter(tmp_path, "query", sql)
    [service] = package.analyze().services
    assert service.adapter is not None and service.adapter.jdbc is not None
    text = service.adapter.jdbc.sql
    assert text is not None and text.disclosure is TextDisclosure.INCLUDED and text.value == sql
    assert unsafe_sql_label(sql) is None  # the Explorer checks the text a second time


@pytest.mark.parametrize("sql", WITHHELD)
def test_sql_that_holds_a_secret_value_stays_withheld(tmp_path: Path, sql: str) -> None:
    package = FlowPackage(tmp_path, "Orders")
    _adapter(tmp_path, "query", sql)
    analysis = package.analyze()
    [service] = analysis.services
    assert service.adapter is not None and service.adapter.jdbc is not None
    text = service.adapter.jdbc.sql
    assert text is not None and text.disclosure is TextDisclosure.BLOCKED_SECRET
    assert "hunter2" not in analysis.model_dump_json()
    assert unsafe_sql_label(sql) is not None


def test_a_description_may_name_a_condition_on_a_bind_parameter() -> None:
    assert unsafe_disclosure_label("Reads the row where `SESSION_ID = ?`.") is None
    assert unsafe_disclosure_label("Uses `password = hunter2`.") is not None
