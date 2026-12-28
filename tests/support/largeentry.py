"""Entry points with long call chains (test-only; every name is invented).

A claim arrives over REST and passes through four stages. Each stage has a branch, calls of its
own and a deeper service, down to seven levels below the handler.
"""

from __future__ import annotations

from pathlib import Path

from flowxml import FlowPackage, branch, case, exit_, invoke, set_, string, try_catch

from wm_doc.ir import AnalysisResult

CLAIM = "claims.rest.claim:_post"
STAGES = ("register", "check", "settle", "archive")
DEEPEST = "claims.settle:level6"


def send(queue: str) -> str:
    return invoke("pub.jms:send", inputs=[set_("/destinationName", queue)])


def claim_package(
    root: Path, *, deep_target: str = "ext.ledger:book", deep_case: str = "PAID"
) -> FlowPackage:
    """39 calls below the handler; `deep_target` is called on the seventh level, in the case
    `deep_case`."""
    package = FlowPackage(root, "Claims")
    package.service(
        CLAIM,
        *(invoke(f"claims.{stage}:run") for stage in STAGES),
        inputs=[string("claimId"), string("kind")],
        outputs=[string("status")],
    )
    for stage in STAGES:
        package.service(
            f"claims.{stage}:run",
            *(invoke(f"claims.{stage}:step{index}") for index in range(1, 4)),
            branch(
                case(f"{stage.upper()}_A", *(invoke(f"claims.{stage}:a{i}") for i in range(1, 4))),
                case("$null", exit_("$flow", "FAILURE", f"No kind in {stage}")),
                switch="/kind",
            ),
            try_catch([send(f"claims/{stage}")], [invoke("pub.flow:getLastError")]),
            inputs=[string("kind")],
        )
        for name in ("step1", "step2", "step3", "a1", "a2", "a3"):
            # The third step of `settle` starts a chain of services, one below the other.
            deeper = (stage, name) == ("settle", "step3")
            called = "claims.settle:level3" if deeper else "pub.string:concat"
            package.service(f"claims.{stage}:{name}", invoke(called))
    for level in range(3, 6):
        package.service(f"claims.settle:level{level}", invoke(f"claims.settle:level{level + 1}"))
    package.service(
        DEEPEST,
        branch(
            case(deep_case, invoke(deep_target)),
            case("REFUSED", invoke("claims.settle:refuse")),
            switch="/state",
        ),
        inputs=[string("state")],
    )
    package.service("claims.settle:refuse", send("claims/refused"))
    return package


def claim_analysis(root: Path, **options: str) -> AnalysisResult:
    return claim_package(root, **options).analyze()
