"""An invented package with every kind of entry point (test-only)."""

from __future__ import annotations

from pathlib import Path

from flowxml import (
    FlowPackage,
    branch,
    case,
    copy,
    exit_,
    invoke,
    loop,
    record,
    recref,
    string,
    try_catch,
)

from wm_doc.ir import AnalysisResult

JMS = "orders.triggers:onStatus"
MESSAGING = "orders.triggers:onOrderEvent"
NO_HANDLER = "orders.triggers:unused"
POST = "orders.rest.order:_post"
SOAP = "orders.ws:orderService"
SOAP_OPERATION = "orders.ws.impl:getOrder"
HANDLE_STATUS = "orders.api:handleStatus"
CANCEL = "orders.api:cancelOrder"
NOTIFY = "orders.api:notify"
ON_EVENT = "orders.api:onEvent"
EVENT = "orders.events:OrderEvent"
HELPER_FLOW = "orders.api:plain"

_JMS_TRIGGER = f"""<Values version="2.0">
  <value name="node_type">webMethods/trigger</value>
  <value name="trigger_type">jms-trigger</value>
  <record name="trigger">
    <value name="aliasName">ORDERS_JMS</value>
    <array name="routingRules" type="record" depth="1">
      <record><value name="serviceName">{HANDLE_STATUS}</value></record>
    </array>
    <array name="destinations" type="record" depth="1">
      <record>
        <value name="destination">orders/StatusQueue</value>
        <number name="destinationType" type="Integer">0</number>
      </record>
    </array>
  </record>
</Values>"""

_MESSAGING_TRIGGER = f"""<Values version="2.0">
  <value name="node_type">webMethods/trigger</value>
  <value name="trigger_type">broker-trigger</value>
  <record name="trigger">
    <array name="conditions" type="record" depth="1">
      <record>
        <record name="data">
          <record name="messageTypeFilterPair">
            <value name="messageType">{EVENT}</value>
          </record>
          <value name="serviceName">{ON_EVENT}</value>
        </record>
      </record>
    </array>
  </record>
</Values>"""

_EMPTY_TRIGGER = """<Values version="2.0">
  <value name="node_type">webMethods/trigger</value>
  <value name="trigger_type">jms-trigger</value>
  <record name="trigger"></record>
</Values>"""

_DESCRIPTOR = f"""<Values version="2.0">
  <value name="node_type">webServiceDescriptor</value>
  <record name="operation"><value name="implementation">{SOAP_OPERATION}</value></record>
</Values>"""

_EVENT_TYPE = """<Values version="2.0">
  <record name="record">
    <value name="node_type">record</value>
    <value name="field_type">record</value>
    <value name="field_dim">0</value>
    <array name="rec_fields" type="record" depth="1">
      <record>
        <value name="node_type">unknown</value>
        <value name="field_name">orderId</value>
        <value name="field_type">string</value>
        <value name="field_dim">0</value>
      </record>
    </array>
  </record>
</Values>"""


def node(package: FlowPackage, full_name: str, xml: str) -> None:
    """A namespace node that is not a service: a trigger, a descriptor, a document type."""
    namespace, name = full_name.split(":")
    folder = package.root / package.name / "ns" / Path(*namespace.split(".")) / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "node.ndf").write_text(xml, encoding="utf-8")


def order_package(root: Path, *, moved: bool = False, new_case: bool = False) -> FlowPackage:
    """The package; `moved` shifts lines only, `new_case` changes what the handler does."""
    package = FlowPackage(root, "Orders")
    package.service(NOTIFY, invoke("pub.client:http"), inputs=[string("orderId")])
    package.service(HELPER_FLOW, invoke("pub.string:concat"))
    package.service(
        CANCEL,
        branch(
            case("$null", exit_("$flow", "FAILURE", "Order number is missing")),
            case("$default", invoke("erp.orders:cancel")),
            switch="/orderId",
        ),
        invoke(NOTIFY),
        inputs=[string("orderId")],
    )
    cases = [
        case("CANCELLED", invoke(CANCEL, inputs=[copy("/order/id", "/orderId")])),
        case("SHIPPED", loop(invoke(NOTIFY), in_array="/order/lines")),
        case("$default", invoke("pub.flow:debugLog")),
    ]
    if new_case:
        cases.insert(2, case("RETURNED", invoke("erp.orders:return")))
    package.service(
        HANDLE_STATUS,
        *(["\n\n"] if moved else []),
        try_catch(
            [branch(*cases, switch="/order/status")],
            [invoke("pub.flow:getLastError"), invoke("audit.api:saveError")],
        ),
        inputs=[record("order", [string("id"), string("status"), string("lines", 1)])],
    )
    package.service(ON_EVENT, invoke(HANDLE_STATUS), inputs=[recref("event", EVENT)])
    package.service(
        POST,
        invoke(HANDLE_STATUS),
        inputs=[record("order", [string("id")])],
        outputs=[string("result")],
    )
    package.service(SOAP_OPERATION, invoke(HELPER_FLOW), outputs=[string("orderId")])
    for name, xml in (
        (JMS, _JMS_TRIGGER),
        (MESSAGING, _MESSAGING_TRIGGER),
        (NO_HANDLER, _EMPTY_TRIGGER),
        (SOAP, _DESCRIPTOR),
        (EVENT, _EVENT_TYPE),
    ):
        node(package, name, xml)
    return package


def order_analysis(root: Path, *, moved: bool = False, new_case: bool = False) -> AnalysisResult:
    return order_package(root, moved=moved, new_case=new_case).analyze()
