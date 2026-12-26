"""How a FLOW service runs, in plain words, for the explorer (`flows/<id>.json`).

The same view as the service page's "How It Runs" (`render.flow_outline`), computed by Python;
the app only shows it.

What is never exported: mapping literals (a field set to one reads "a fixed value set in this
service"), EXIT failure messages and designer comments. Branch condition values (case labels)
are shown, as on the pages, unless the build excludes them: the facts are then computed from
the real labels and only shown with the values withheld, and steps named after a case label
lose that name. Every text that may hold a label passes the disclosure scan (`TextGuard`).
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import replace

from wm_doc.explorer.contract import (
    ConditionValues,
    FlowRef,
    FlowSource,
    FlowStep,
    FlowView,
    Segment,
)
from wm_doc.explorer.text import TextGuard
from wm_doc.flow_lineage import compute_flow_lineage
from wm_doc.flow_logic import (
    CaseCondition,
    ConditionKind,
    FlowLogic,
    compute_flow_logic,
    step_form,
)
from wm_doc.flow_writes import PipelineWrites
from wm_doc.ir import FlowNode, FlowNodeType, FlowService, ServiceSignature
from wm_doc.render.flow_outline import (
    INTRO,
    OutlineStep,
    count_steps,
    fields_intro,
    flow_outline,
)

MAX_FLOW_STEPS = 1_500
MAX_FLOW_TEXT = 1_200
# Bytes of JSON the steps of a flow file may use, so one file stays well under 200 KB however
# large the service is; what does not fit is counted as "and N more".
STEP_BYTES = 120_000

# Step names as flow_logic writes them, for steps whose label is a case label.
_STEP_KINDS = {
    FlowNodeType.SEQUENCE: "SEQUENCE",
    FlowNodeType.BRANCH: "BRANCH",
    FlowNodeType.BRANCH_CASE: "case",
    FlowNodeType.LOOP: "LOOP",
    FlowNodeType.REPEAT: "REPEAT",
    FlowNodeType.MAP: "MAP",
    FlowNodeType.INVOKE: "INVOKE",
    FlowNodeType.MAPINVOKE: "transformer",
    FlowNodeType.EXIT: "EXIT",
}


def flow_view(
    service: FlowService,
    service_id: str,
    refs: Mapping[str, str],
    guard: TextGuard,
    signatures: Mapping[str, ServiceSignature],
    *,
    condition_values: ConditionValues,
    writes: Mapping[str, PipelineWrites] | None = None,
) -> tuple[FlowRef, FlowView] | None:
    """The flow file of a service with decisions, EXITs or TRY/CATCH; None otherwise."""
    logic = compute_flow_logic(service)
    if logic is None or not logic.significant:
        return None
    lineage = compute_flow_lineage(service, logic, signatures, writes=writes)
    shown = logic if condition_values == "included" else without_condition_values(logic, service)
    outline = flow_outline(service, shown, lineage, literals=False, limit=MAX_FLOW_STEPS)
    if outline is None:
        return None

    def segments(text: str) -> list[Segment]:
        # Labels are designer text, so every line is disclosure-scanned as a whole.
        return guard.segments(text, refs, prose=True, limit=MAX_FLOW_TEXT)

    left = STEP_BYTES

    def steps(items: Iterable[OutlineStep]) -> list[FlowStep]:
        nonlocal left
        found: list[FlowStep] = []
        for item in items:
            step = FlowStep(
                kind=item.kind,
                text=segments(item.text),
                target_id=refs.get(item.target) if item.target else None,
                never=item.never,
            )
            left -= len(step.model_dump_json(by_alias=True)) + 1
            if left < 0:
                break
            found.append(step.model_copy(update={"children": steps(item.children)}))
        return found

    kept = steps(outline.steps)
    view = FlowView(
        service_id=service_id,
        intro=INTRO,
        steps=kept,
        steps_hidden=outline.hidden + count_steps(outline.steps) - _count(kept),
        sources_intro=fields_intro(outline),
        sources=[
            FlowSource(path=guard.name(field.path), text=segments(field.text))
            for field in outline.fields
        ],
        sources_hidden=outline.fields_hidden,
        limits=[segments(limit) for limit in outline.limits],
    )
    ref = FlowRef(decisions=len(logic.decisions), calls=len(logic.calls), exits=len(logic.exits))
    return ref, view


def _count(steps: Iterable[FlowStep]) -> int:
    return sum(1 + _count(step.children) for step in steps)


# --- condition values left out ------------------------------------------------------------------


def without_condition_values(logic: FlowLogic, service: FlowService) -> FlowLogic:
    """The same logic with every case label shown as withheld, for display only."""
    decisions = tuple(
        replace(
            decision,
            cases=tuple(
                replace(case, condition=_hidden(case.condition)) for case in decision.cases
            ),
        )
        for decision in logic.decisions
    )
    named = _named_after_labels(service.flow_tree)
    step_text = {
        node_id: _unlabelled(named[node_id]) if node_id in named else text
        for node_id, text in logic.step_text.items()
    }
    return replace(logic, decisions=decisions, step_text=step_text)


def _hidden(condition: CaseCondition) -> CaseCondition:
    if condition.withheld or condition.kind not in (
        ConditionKind.VALUE,
        ConditionKind.PATTERN,
        ConditionKind.EXPRESSION,
    ):
        return condition
    if condition.kind is ConditionKind.EXPRESSION and (condition.text or "").strip() in (
        "",
        "$null",
    ):
        return condition  # keywords, not values
    return replace(condition, text=None, withheld=True)


def _named_after_labels(root: FlowNode | None) -> dict[str, FlowNode]:
    """Case nodes and the steps that carry their label: in Designer the step a BRANCH runs is
    named after its case, so the parser gives a case's direct children the same label."""
    found: dict[str, FlowNode] = {}
    stack = [root] if root is not None else []
    while stack:
        node = stack.pop()
        if node.type is FlowNodeType.BRANCH_CASE:
            found[node.id] = node
            found.update((child.id, child) for child in node.children)
        stack.extend(node.children)
    return found


def _unlabelled(node: FlowNode) -> str:
    """How a reader finds the step without its label, written from the step itself."""
    kind = _STEP_KINDS.get(node.type, "step")
    form = step_form(node)
    if form is not None:
        kind = f"{form} block"
    line = f" (line {node.source.line})" if node.source.line else ""
    withheld = " (label withheld)" if node.label is not None else ""
    return f"the {kind}{line}{withheld}"
