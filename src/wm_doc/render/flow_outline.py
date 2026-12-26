"""How a FLOW service runs, in plain words: the one view of the flow that readers see.

Built from the control model (`flow_logic`) and the origins of the fields decisions test
(`flow_lineage`). It keeps what a reader needs, in the order it runs: the calls, the
conditions they run under, loops, what happens after a failure and where the flow leaves.
Mapping steps and platform transformers are left out. It never shows the ids of the control
model (`D1`, `C3`, `E1`), a rule or a certainty: those serve the model prompt, the answer
checks and the technical section of `--verbose` pages (`render.flow_markdown`).

Service pages, the facts block of description files and the explorer all use this view, so
they say the same. Conditions are shown as written, under the free-text policy, and are never
evaluated.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from typing import Literal

from wm_doc.call_targets import TargetStatus
from wm_doc.flow_lineage import FlowLineage, MapRole, Origin, OriginKind, VariableOrigins
from wm_doc.flow_logic import (
    CallContext,
    ConditionKind,
    Decision,
    DecisionCase,
    DecisionMode,
    ExitEffect,
    ExitScope,
    FlowLogic,
    Reach,
    code_span,
    step_form,
)
from wm_doc.flow_paths import path_ref
from wm_doc.ir import FlowNode, FlowNodeType, FlowService

MAX_OUTLINE_STEPS = 400
MAX_FIELDS = 20
MAX_FIELD_ORIGINS = 4
MAX_INLINE_CHILDREN = 3

NOTHING = "Nothing runs"
ONLY_MAPS = "Only maps data"
IN_ORDER = "In this order"

INTRO = (
    "The steps in the order they run, read from the FLOW. Conditions are shown as written and "
    "never evaluated; steps that only map data are left out."
)
FIELDS_INTRO = "Where the values it decides on may come from:"
FIELDS_INTRO_CALLS = (
    "Where the values it decides on may come from (a service called before the decision may "
    "also change them):"
)

_LABEL_RE = re.compile(r"^the [A-Za-z]+(?: block)? (`[^`]+`)")
_LINE_RE = re.compile(r" \(line \d+\)")


StepKind = Literal[
    "sequence",
    "try",
    "catch",
    "finally",
    "branch",
    "case",
    "loop",
    "repeat",
    "map",
    "call",
    "transformer",
    "exit",
    "none",  # a remark: nothing runs, the step fails
]
_FORMS: dict[str, tuple[StepKind, str]] = {
    "TRY": ("try", "Tries"),
    "CATCH": ("catch", "If that fails"),
    "FINALLY": ("finally", "Afterwards, also after a failure"),
}


@dataclass(frozen=True, slots=True)
class OutlineStep:
    """One step in words. `text` is a phrase without a closing colon or full stop."""

    kind: StepKind
    text: str
    target: str | None = None  # a call: the called service, when it is an analysed one
    never: bool = False
    children: tuple[OutlineStep, ...] = ()


@dataclass(frozen=True, slots=True)
class FieldSource:
    """A field some decision tests, and where its value may come from."""

    path: str
    text: str


@dataclass(frozen=True, slots=True)
class FlowOutline:
    steps: tuple[OutlineStep, ...]
    hidden: int  # steps left out because the outline reached its limit
    fields: tuple[FieldSource, ...]
    fields_hidden: int
    calls_between: bool = False  # a call before a decision may change a field it tests
    limits: tuple[str, ...] = ()  # what the analysis did not follow


def flow_outline(
    service: FlowService,
    logic: FlowLogic | None,
    lineage: FlowLineage | None = None,
    *,
    literals: bool = True,
    limit: int = MAX_OUTLINE_STEPS,
) -> FlowOutline | None:
    """The readable flow of a service with something conditional in it; None otherwise.

    `literals=False` never names a mapping literal (the explorer).
    """
    if logic is None or not logic.significant or service.flow_tree is None:
        return None
    steps = _Builder(logic).steps(service.flow_tree.children)
    kept = _first(steps, [limit])
    fields, hidden = _fields(logic, lineage, literals)
    between = lineage is not None and any(item.calls_in_between for item in lineage.variables)
    limits = (*logic.limits, *(lineage.limits if lineage is not None else ()))
    return FlowOutline(
        kept, count_steps(steps) - count_steps(kept), fields, hidden, between, limits
    )


def count_steps(steps: Iterable[OutlineStep]) -> int:
    return sum(1 + count_steps(step.children) for step in steps)


def _first(steps: Iterable[OutlineStep], left: list[int]) -> tuple[OutlineStep, ...]:
    """The first steps in reading order, at most `left[0]` of them, nested ones included."""
    kept = []
    for step in steps:
        if left[0] <= 0:
            break
        left[0] -= 1
        kept.append(replace(step, children=_first(step.children, left)))
    return tuple(kept)


# --- Markdown ------------------------------------------------------------------------------


def render_flow_outline(outline: FlowOutline | None) -> str:
    """The outline as Markdown (without a heading), or "" when there is none."""
    if outline is None or not (outline.steps or outline.fields):
        return ""
    parts = [INTRO]
    lines = outline_lines(outline.steps)
    if outline.hidden:
        lines.append(f"{len(outline.steps) + 1}. ... and {outline.hidden} more step(s) not shown")
    if lines:
        parts.append("\n".join(lines))
    if outline.fields:
        shown = [f"- {code_span(item.path)}: {item.text}" for item in outline.fields]
        if outline.fields_hidden:
            shown.append(f"- and {outline.fields_hidden} more field(s)")
        parts += [fields_intro(outline), "\n".join(shown)]
    if outline.limits:
        parts.append(f"Limits of the analysis: {'; '.join(outline.limits)}.")
    return "\n\n".join(parts)


def fields_intro(outline: FlowOutline) -> str:
    return FIELDS_INTRO_CALLS if outline.calls_between else FIELDS_INTRO


def render_flow_facts(outline: FlowOutline | None) -> str:
    """The "### How it runs" part of a description file's facts block, or ""."""
    text = render_flow_outline(outline)
    return f"### How it runs\n\n{text}" if text else ""


def outline_lines(steps: Iterable[OutlineStep]) -> list[str]:
    """A numbered list of the top steps, with nested bullet lists."""
    lines: list[str] = []
    for number, step in enumerate(steps, 1):
        marker = f"{number}. "
        lines += _step_lines(step, marker, " " * len(marker))
    return lines


def shallow(steps: Iterable[OutlineStep], levels: int) -> tuple[OutlineStep, ...]:
    """The steps without what is nested deeper than `levels`."""
    return tuple(
        replace(step, children=shallow(step.children, levels - 1) if levels > 1 else ())
        for step in steps
    )


def _step_lines(step: OutlineStep, marker: str, pad: str) -> list[str]:
    head = f"{marker}{step.text}"
    if step.never:
        return [f"{head} (never runs)"]
    if not step.children:
        return [head]
    inline = _inline(step)
    if inline is not None:
        return [f"{head}: {inline}"]
    lines = [f"{head}:"]
    for child in step.children:
        lines += [f"{pad}{line}" for line in _step_lines(child, "- ", "  ")]
    return lines


def _inline(step: OutlineStep) -> str | None:
    """A few plain steps on the line of their condition: "calls `a`, then calls `b`"."""
    if step.kind in ("branch", "sequence") and step.text != IN_ORDER:
        return None
    if len(step.children) > MAX_INLINE_CHILDREN:
        return None
    if any(child.children or child.never for child in step.children):
        return None
    return ", then ".join(child.text[:1].lower() + child.text[1:] for child in step.children)


# --- steps ---------------------------------------------------------------------------------


class _Builder:
    def __init__(self, logic: FlowLogic) -> None:
        self.logic = logic
        self.decisions = {item.node_id: item for item in logic.decisions}
        self.cases = {case.node_id: case for item in logic.decisions for case in item.cases}
        self.calls = {item.node_id: item for item in logic.calls}
        self.exits = {item.node_id: item for item in logic.exits}
        self.unreachable = {item.node_id for item in logic.unreachable}

    def steps(self, nodes: Iterable[FlowNode], case_label: str | None = None) -> list[OutlineStep]:
        return [item for node in nodes for item in self.step(node, case_label)]

    def step(self, node: FlowNode, case_label: str | None = None) -> list[OutlineStep]:
        """`node` in words: nothing for a mapping step, its children for a plain SEQUENCE."""
        never = node.id in self.unreachable
        if node.type is FlowNodeType.MAP:
            return self._transformers(node)
        if not never and self._is_plain(node, case_label):
            return self.steps(node.children)
        if not never and self._is_try_wrapper(node):
            return self.steps(node.children)
        step = self._describe(node)
        if step is None:
            return []
        return [replace(step, never=True, children=()) if never or step.never else step]

    def _describe(self, node: FlowNode) -> OutlineStep | None:
        kind = node.type
        if kind in (FlowNodeType.INVOKE, FlowNodeType.MAPINVOKE):
            return self._call(node)
        if kind is FlowNodeType.EXIT:
            item = self.exits.get(node.id)
            return OutlineStep("exit", exit_words(self.logic, item) if item else "Leaves a step")
        if kind is FlowNodeType.BRANCH:
            return self._branch(node)
        if kind is FlowNodeType.LOOP:
            array = path_ref(node.in_array)
            text = f"For each element of {code_span(array.text())}" if array else "In a loop"
            return OutlineStep("loop", text, children=self._body(node))
        if kind is FlowNodeType.REPEAT:
            return OutlineStep("repeat", _repeat_words(node), children=self._body(node))
        return self._sequence(node)

    def _body(self, node: FlowNode, case_label: str | None = None) -> tuple[OutlineStep, ...]:
        """The steps inside `node`; when none is shown, whether it maps data or is empty."""
        found = self.steps(node.children, case_label)
        if found:
            return tuple(found)
        return (OutlineStep("map", ONLY_MAPS) if _has_map(node) else OutlineStep("none", NOTHING),)

    def _is_plain(self, node: FlowNode, case_label: str | None) -> bool:
        """A SEQUENCE that adds nothing: no TRY/CATCH, stops at a failure, no name of its own."""
        if node.type is not FlowNodeType.SEQUENCE or step_form(node) is not None:
            return False
        label = self._label(node.id)
        return _exit_on(node) == "FAILURE" and (label is None or label == case_label)

    def _is_try_wrapper(self, node: FlowNode) -> bool:
        """An unnamed SEQUENCE around one TRY and its CATCH: they already say what it does."""
        if node.type is not FlowNodeType.SEQUENCE or step_form(node) is not None:
            return False
        forms = [step_form(child) for child in node.children]
        return self._label(node.id) is None and forms == ["TRY", "CATCH"]

    def _label(self, node_id: str) -> str | None:
        """The step's own name in a code span, as the free-text policy allows."""
        match = _LABEL_RE.match(self.logic.step_text.get(node_id, ""))
        return match.group(1) if match else None

    def _sequence(self, node: FlowNode) -> OutlineStep | None:
        form = step_form(node)
        label = self._label(node.id)
        named = f" ({label})" if label else ""
        if form is not None:
            kind, text = _FORMS[form]
            if label and label.strip("`").casefold() == form.casefold():
                named = ""  # a block called "Try" says nothing new
            return OutlineStep(kind, text + named, children=self._body(node))
        exit_on = _exit_on(node)
        if exit_on in ("SUCCESS", "DONE"):
            children = self._separate(node)
            if exit_on == "SUCCESS":
                text = f"Tries these in turn until one succeeds{named}"
            else:
                text = f"Runs each of these, even when one fails{named}"
        else:
            children = tuple(self.steps(node.children))
            text = f"Step group {label}" if label else "Step group"
        if not children:
            return None  # a group of mapping steps
        return OutlineStep("sequence", text, children=children)

    def _separate(self, node: FlowNode) -> tuple[OutlineStep, ...]:
        """The children of a SEQUENCE that stops at a success or ignores failures.

        Each child counts on its own there, so a plain SEQUENCE stays one group and a mapping
        step is shown: leaving either out would say that something else ends the SEQUENCE.
        """
        found: list[OutlineStep] = []
        for child in node.children:
            plain = self._is_plain(child, None) and child.id not in self.unreachable
            if plain or child.type is FlowNodeType.MAP:
                body = self._body(child) if plain else tuple(self._transformers(child))
                body = body or (OutlineStep("map", ONLY_MAPS),)
                one = len(body) == 1
                found.append(body[0] if one else OutlineStep("sequence", IN_ORDER, children=body))
            else:
                found += self.step(child)
        return tuple(found)

    def _call(self, node: FlowNode) -> OutlineStep:
        call = self.calls.get(node.id)
        target = call.target if call is not None else node.target
        if not target:
            return OutlineStep("call", "Calls a service that is not named")
        never = call is not None and _never(call)
        analysed = call is not None and call.target_status is TargetStatus.RESOLVED
        link = target if analysed else None
        if node.type is FlowNodeType.MAPINVOKE:
            return OutlineStep("transformer", f"Maps data with {code_span(target)}", link, never)
        inner = () if never else tuple(self._transformers(node))
        return OutlineStep("call", f"Calls {code_span(target)}", link, never, inner)

    def _transformers(self, node: FlowNode) -> list[OutlineStep]:
        """The transformers in a map or in the maps of a call, without the platform's helpers."""
        found: list[OutlineStep] = []
        for child in node.children:
            if child.type is FlowNodeType.MAP:
                found += self._transformers(child)
            elif child.type is FlowNodeType.MAPINVOKE:
                call = self.calls.get(child.id)
                if call is not None and call.target_status is not TargetStatus.PLATFORM:
                    found += self.step(child)
        return found

    def _branch(self, node: FlowNode) -> OutlineStep:
        decision = self.decisions.get(node.id)
        if decision is None:
            return OutlineStep("branch", "Takes one of these ways", children=self._body(node))
        children: list[OutlineStep] = []
        for child in node.children:
            case = self.cases.get(child.id)
            if case is None:
                children += self.step(child)
            else:
                never = case.unreachable_rule is not None or child.id in self.unreachable
                body = () if never else self._body(child, self._label(child.id))
                children.append(OutlineStep("case", case_words(case), None, never, body))
        return OutlineStep(
            "branch", decision_words(decision), children=(*children, *_no_match(decision))
        )


def _never(call: CallContext) -> bool:
    return call.reach is Reach.UNREACHABLE


def _exit_on(node: FlowNode) -> str:
    return (node.exit_on or "FAILURE").strip().upper()


def _has_map(node: FlowNode) -> bool:
    return any(child.type is FlowNodeType.MAP or _has_map(child) for child in node.children)


def _repeat_words(node: FlowNode) -> str:
    """S23: the steps run once and then again, at most COUNT times, on SUCCESS or FAILURE."""
    count = (node.attributes.get("COUNT") or "").strip()
    on_success = (node.attributes.get("LOOP-ON") or "FAILURE").strip().upper() == "SUCCESS"
    if count in ("", "-1"):
        limit = ""
    elif count.isdigit():
        limit = f", at most {count} more time(s)"
    else:
        limit = ", at most a configured number of times"
    return f"Repeats while it {'succeeds' if on_success else 'fails'}{limit}"


# --- conditions, in the reader's words -------------------------------------------------------


def decision_words(decision: Decision) -> str:
    """`Depending on /status`: what a BRANCH decides on."""
    if decision.mode is DecisionMode.EXPRESSIONS:
        return "The first of these conditions that holds"
    if decision.switch is None:
        return "Takes one of these ways (the BRANCH names no field)"
    ordered = any(
        case.excludes and case.condition.kind is not ConditionKind.DEFAULT
        for case in decision.cases
    )
    first = ", the first match" if ordered else ""
    return f"Depending on {code_span(decision.switch.text())}{first}"


def case_words(case: DecisionCase) -> str:
    """The case, read under its decision: a value, "missing", "otherwise", ..."""
    condition = case.condition
    kind = condition.kind
    if kind is ConditionKind.VALUE:
        return "a withheld value" if condition.withheld else code_span(condition.text or "")
    if kind is ConditionKind.NULL:
        return "missing"
    if kind is ConditionKind.EMPTY:
        return "empty"
    if kind is ConditionKind.PATTERN:
        if condition.withheld:
            return "matches a withheld pattern"
        return f"matches {code_span(condition.text or '')}"
    if kind is ConditionKind.EXPRESSION:
        if not condition.withheld:
            return code_span(condition.text or "")
        fields = ", ".join(code_span(ref.text()) for ref in condition.refs)
        return f"a withheld condition on {fields}" if fields else "a withheld condition"
    if kind is ConditionKind.DEFAULT:
        return "otherwise"
    if kind is ConditionKind.UNLABELLED:
        return "no condition written"
    return "a withheld value"


def _no_match(decision: Decision) -> list[OutlineStep]:
    """What happens when no case matches (S7), and when the tested field is missing (S31)."""
    if not decision.falls_through:
        return []
    nothing = OutlineStep("none", NOTHING)
    if decision.mode is DecisionMode.EXPRESSIONS or decision.switch is None:
        return [OutlineStep("case", "none of them", children=(nothing,))]
    found = [OutlineStep("case", "any other value", children=(nothing,))]
    if decision.missing_fails:
        # A withheld label may be the `$null` case, so failing is then only possible.
        unknown = any(case.condition.kind is ConditionKind.WITHHELD for case in decision.cases)
        fails = OutlineStep("none", "This step may fail" if unknown else "This step fails")
        found.append(OutlineStep("case", "missing", children=(fails,)))
    return found


def exit_words(logic: FlowLogic, item: ExitEffect) -> str:
    """`Leaves the service with failure`: where an EXIT goes."""
    signal = {"SUCCESS": "success", "FAILURE": "failure"}.get(item.signal, "an unknown signal")
    if item.target_id is None:
        return f"Leaves a step that cannot be determined, with {signal}"
    if item.scope is ExitScope.ITERATION:
        return f"Ends this round of the loop with {signal} and goes on with the next"
    text = f"Leaves {step_words(logic, item.target_id)} with {signal}"
    if item.reach_id is not None and item.reach_id != item.target_id:
        text += f", which ends {step_words(logic, item.reach_id)}"
    return text


def step_words(logic: FlowLogic, node_id: str | None) -> str:
    """An enclosing step as a reader finds it: by its name, else by what kind of step it is."""
    text = _LINE_RE.sub("", logic.step_text.get(node_id or "", "a step"))
    if text in ("a step", "the service") or _LABEL_RE.match(text):
        return text
    return f"{text} around it"


# --- where the tested fields come from -------------------------------------------------------


def _fields(
    logic: FlowLogic, lineage: FlowLineage | None, literals: bool
) -> tuple[tuple[FieldSource, ...], int]:
    """One entry per tested field, over all decisions that test it, in document order."""
    if lineage is None:
        return (), 0
    found: dict[str, list[str]] = {}
    for decision in logic.decisions:
        for variable in lineage.for_decision(decision.id):
            words = found.setdefault(variable.path.text(), [])
            for text in _variable_words(logic, lineage, variable, literals):
                if text not in words:
                    words.append(text)
    fields = []
    for path, words in list(found.items())[:MAX_FIELDS]:
        shown = words[:MAX_FIELD_ORIGINS]
        if len(words) > len(shown):
            shown.append(f"{len(words) - len(shown)} more")
        fields.append(FieldSource(path, "; or ".join(shown)))
    return tuple(fields), max(0, len(found) - MAX_FIELDS)


def _variable_words(
    logic: FlowLogic, lineage: FlowLineage, variable: VariableOrigins, literals: bool
) -> list[str]:
    if any(note in variable.notes for note in ("scope", "too_deep", "not_followed")):
        return ["not followed"]
    if not variable.reached:
        return ["not known, because no path to the decision was found"]
    return [
        _origin_words(logic, lineage.origin(origin_id), literals) for origin_id in variable.origins
    ]


def _origin_words(logic: FlowLogic, origin: Origin, literals: bool) -> str:
    kind = origin.kind
    call = code_span(logic.call(origin.call_id).target) if origin.call_id else "a called service"
    if kind is OriginKind.SET:
        if origin.value is None or not literals:
            return "a fixed value set in this service"
        return f"{code_span(origin.value)}, set in this service"
    if kind is OriginKind.COPY:
        source = code_span(origin.source_path.text()) if origin.source_path else "another field"
        if origin.map_role is MapRole.CALL_OUTPUT:
            same = origin.source_path == origin.path
            return f"what {call} returns" + ("" if same else f" in {source}")
        return f"{source}, copied in this service"
    if kind is OriginKind.TRANSFORMER:
        return f"the result of {call}"
    if kind is OriginKind.CALL_RESPONSE:
        return f"what {call} returns"
    if kind in (OriginKind.DROPPED, OriginKind.CLEARED):
        return "nothing, because it was removed before"
    if kind is OriginKind.RESTORED:
        return f"a value put back by {call}"
    if kind is OriginKind.COLLECTED:
        return "what a loop collects"
    if kind is OriginKind.SERVICE_INPUT:
        field = origin.declared_path
        if field is None or field == origin.path:
            return "the input of this service"
        return f"the input {code_span(field.text())} of this service"
    if kind is OriginKind.CALLER:
        return "the caller"
    if kind in (OriginKind.PARTIAL, OriginKind.LINKED, OriginKind.SHARED):
        return "a change inside a document it belongs to or shares"
    return "a step that is not followed"
