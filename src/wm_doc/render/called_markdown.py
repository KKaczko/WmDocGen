"""What a service calls, for readers: every call with its context and what it does.

A description is complete only when it says what the called services do for it. A model leaves
calls out or sums them up, so the tool writes this list itself: each call in the order it runs,
the conditions around it, what its input map passes, what the called service declares to return
and what it is for. The last comes from the called service's own description; without one, from
the facts. Service pages and the facts block of description files show the same list.

Platform helpers (string, date, list and similar services) say little one by one, so they share
one line with their number of calls. Nothing is left out.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING

from wm_doc.builtins import EFFECT_FAMILIES, builtin_effect
from wm_doc.external_systems import EMPTY_CATALOG, ExternalSystemCatalog, system_label
from wm_doc.flow_logic import FlowLogic, Reach, code_span
from wm_doc.ir import CallType, FlowService
from wm_doc.pseudocode import call_annotation, callee_outputs_lookup, passed_inputs
from wm_doc.render.flow_markdown import plain_guard_text
from wm_doc.render.service_summary import adapter_sentence, render_service_summary

if TYPE_CHECKING:
    from wm_doc.effects import ServiceFacts
    from wm_doc.service_docs import ServiceDoc

INTRO = (
    "Every service it calls, in the order they run. What a called service does is taken from "
    "its own description, which may be a draft nobody has reviewed."
)
NOT_DESCRIBED = "not described yet"


@dataclass(frozen=True)
class CalledContext:
    """Where the list looks up the services a service calls."""

    services: Mapping[str, FlowService]
    doc_of: Callable[[str], ServiceDoc | None]
    facts: Mapping[str, ServiceFacts]
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG

    def external_note(self, target: str) -> str | None:
        system = self.external_systems.match(target)
        return system_label(system) if system is not None else None


@dataclass(frozen=True)
class _Call:
    target: str
    remark: str  # how it is called, when not as a step of its own
    when: str
    passes: tuple[str, ...]

    @property
    def head(self) -> str:
        return code_span(self.target) + self.remark + (f", {self.when}" if self.when else "")


def purpose_of(target: str, resolved: bool, context: CalledContext) -> str:
    """What a called service is for: its description, else what is known without one."""
    service = context.services.get(target) if resolved else None
    if service is None:
        text = call_annotation(target, False, lambda _name: None, context.external_note)
        return text.removeprefix("platform: ").rstrip(".") + "."
    doc = context.doc_of(target)
    known = adapter_sentence(service)
    if doc is not None and usable(doc):
        written = doc.purpose()
        if written:
            return f"{written} {known}" if known else written
    known = known or render_service_summary(service, context.facts.get(target))
    return f"{NOT_DESCRIBED}. {known}".strip()


def usable(doc: ServiceDoc) -> bool:
    """Whether other descriptions may repeat this one: not a draft that failed the checks."""
    return doc.protected or not (doc.unverified_names or doc.unverified_flow)


def render_called_services(
    service: FlowService, logic: FlowLogic | None, context: CalledContext
) -> str:
    """The list as Markdown (without a heading), or "" when the service calls nothing."""
    resolved = {item.target_service: item.resolved for item in service.unique_dependencies}
    returned = callee_outputs_lookup(context.services)
    helpers: dict[str, int] = {}
    calls: dict[_Call, int] = {}
    for call in _calls(service, logic):
        if is_helper(call.target):
            helpers[call.target] = helpers.get(call.target, 0) + 1
        else:
            calls[call] = calls.get(call, 0) + 1
    lines: list[str] = []
    told: dict[str, int] = {}  # called service -> the item that says what it does
    for number, (call, times) in enumerate(calls.items(), 1):
        head = call.head + (f" ({times} calls)" if times > 1 else "")
        first = told.setdefault(call.target, number)
        if first == number:
            text = purpose_of(call.target, resolved.get(call.target, False), context)
        else:
            text = f"see {first}."
        lines.append(f"{number}. {head}: {text}")
        pad = " " * (len(str(number)) + 2)
        if call.passes:
            lines.append(f"{pad}- Passes: {'; '.join(call.passes)}")
        outputs = returned(call.target) if resolved.get(call.target) else None
        if outputs and first == number:
            lines.append(f"{pad}- Declared outputs: {outputs}")
    blocks = ["\n".join(lines)] if lines else []
    if helpers:
        blocks.append(f"Platform helpers: {'; '.join(_helper(*item) for item in helpers.items())}.")
    return "\n\n".join([INTRO, *blocks]) if blocks else ""


def is_helper(target: str) -> bool:
    """A platform service known to move no data and to change nothing on the server."""
    effect = builtin_effect(target)
    return effect is not None and effect.family not in EFFECT_FAMILIES


def _helper(target: str, times: int) -> str:
    text = call_annotation(target, False, lambda _name: None).removeprefix("platform: ")
    return f"{code_span(target)} ({text}{f', {times} calls' if times > 1 else ''})"


def _calls(service: FlowService, logic: FlowLogic | None) -> list[_Call]:
    if logic is None:
        return [_Call(call.target, "", "", ()) for call in service.call_occurrences]
    found = []
    for call in logic.calls:
        never = call.reach is Reach.UNREACHABLE
        remark = " (as a transformer in a map)" if call.call_type is CallType.MAPINVOKE else ""
        found.append(
            _Call(
                call.target,
                remark + (" (never runs)" if never else ""),
                "" if never else plain_guard_text(logic, call.guard),
                passed_inputs(service, call.call_occurrence_id),
            )
        )
    return found
