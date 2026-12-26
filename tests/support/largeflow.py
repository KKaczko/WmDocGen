"""A FLOW service large enough to be described in parts (test-only; every name is invented).

Settling an invoice batch: reading and checking the batch, one way per kind of invoice, a loop
over the lines, and booking with an error path: 36 calls of analysed services.
"""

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
    map_,
    record,
    set_,
    string,
    try_catch,
)

SUBJECT = "billing.batch:settleInvoices"
KINDS = {
    "DOMESTIC": ("domestic", 6),
    "EXPORT": ("export", 6),
    "CORRECTION": ("correction", 6),
}


def _step(service: str) -> str:
    """A call that takes the invoice and returns its status."""
    return invoke(
        service,
        inputs=[copy("/invoice/id", "/id")],
        outputs=[copy("/status", "/invoice/status")],
    )


def large_package(root: Path, name: str = "Billing") -> FlowPackage:
    pkg = FlowPackage(root, name)
    called: list[str] = []

    def call(service: str) -> str:
        called.append(service)
        return _step(service)

    kinds = [
        case(label, *(call(f"billing.{folder}:step{index}") for index in range(1, count + 1)))
        for label, (folder, count) in KINDS.items()
    ]
    pkg.service(
        SUBJECT,
        call("billing.batch:readBatch"),
        call("billing.batch:checkBatch"),
        branch(
            case("REJECTED", call("billing.batch:reportRejected"), exit_("$flow", "FAILURE")),
            switch="/batch/state",
        ),
        map_(set_("/settled", "0")),
        branch(*kinds, case("$default", call("billing.batch:reportUnknown")), switch="/kind"),
        loop(
            *(call(f"billing.lines:step{index}") for index in range(1, 6)),
            in_array="/batch/lines",
        ),
        try_catch(
            [call(f"billing.booking:step{index}") for index in range(1, 7)],
            [call("billing.booking:undo"), call("billing.booking:notify")],
        ),
        call("billing.batch:closeBatch"),
        inputs=[string("batchId"), string("kind")],
        outputs=[string("settled")],
    )
    for service in called:
        pkg.service(
            service,
            inputs=[string("id")],
            outputs=[string("status"), record("result", [string("code")])],
        )
    return pkg
