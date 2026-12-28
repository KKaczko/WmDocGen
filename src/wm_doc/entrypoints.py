"""Entry points: how work reaches the analysed packages, and what happens then.

One entry point per trigger, and one per service that an endpoint exposes: a legacy REST v1
handler (`_get`, `_post`, ...), a service that a REST or SOAP descriptor or another artifact
names, a service declared in `processes.yml`, or one that the owner's patterns in the
configuration declare (`entryPoints`, :class:`wm_doc.config.EntryPointConfig`). Services that
merely have no caller are not entry points here: nothing in the packages says how they are
started.

For each one :class:`EntryPointReader` states, from analysed facts only and across every service
the work passes through:

- how work arrives (queue, topic, subscribed document, HTTP method and path);
- what comes in, and for endpoints what is returned: the fields of the subscribed documents or
  of the service signature;
- the calls that matter, in order and nested under the service that makes them, each with the
  conditions under which it runs;
- the decisions (BRANCH steps) that choose which services run or end the flow;
- the data and systems touched;
- what the flows do when something fails.

Conditions are shown as written and never evaluated. Nothing is stored in `analysis.json`; the
model text written from these facts lives in description files (:mod:`wm_doc.entrypoint_docs`).
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field

from wm_doc.adapters import CONNECTION_NODE_TYPE
from wm_doc.builtins import BuiltinFamily, builtin_effect
from wm_doc.config import EntryPointConfig, glob_match
from wm_doc.describer import coverage_targets
from wm_doc.effects import (
    REST_V1_KIND,
    DataEffect,
    ServiceFacts,
    direct_callers,
    notification_publishers,
    rest_v1_endpoint,
    without_literals,
)
from wm_doc.external_systems import EMPTY_CATALOG, ExternalSystemCatalog, system_label
from wm_doc.flow_answers import significant_decisions
from wm_doc.flow_logic import (
    CallContext,
    Decision,
    DecisionCase,
    DecisionMode,
    ExitEffect,
    FlowLogic,
    Reach,
    code_span,
    compute_flow_logic,
)
from wm_doc.ir import (
    AnalysisResult,
    DocumentDimensionKind,
    DocumentField,
    FlowNode,
    FlowService,
    ReferenceTargetKind,
    ServiceType,
    SignatureField,
    TextDisclosure,
    TriggerDetails,
)
from wm_doc.pseudocode import call_annotation
from wm_doc.render.flow_markdown import case_short, plain_guard_text
from wm_doc.render.service_summary import adapter_sentence, error_handling_mechanisms

MAX_CASE_TARGETS = 8
MAX_FAILURES_PER_SERVICE = 10
MAX_SERVICES_NAMED = 12
MAX_FIELD_DEPTH = 2  # levels below a top-level field
SIGNAL_FAILURE = "FAILURE"
PROCESS_KIND = "declared process"
DECLARED_KIND = "declared entry point"
NO_PATTERNS = EntryPointConfig()
TRIGGER_LIMIT = "Retries and error settings of the trigger itself are not read by wm-doc."
LISTED_ONCE = " (its steps are listed once)"
NOT_LISTED = " (its own calls are not listed)"
UNKNOWN_TARGET = "a service whose name is computed at run time"
NO_CALLS = "calls no other service that matters"
NO_DECISION = "no decision that changes which services run"


@dataclass(frozen=True)
class EntryHandler:
    """A service the entry point starts, and the subscribed documents that lead to it."""

    service: str
    documents: tuple[str, ...] = ()


@dataclass(frozen=True)
class EntryPointSource:
    """One trigger or exposed service, and how work arrives there."""

    name: str  # full name of the trigger or of the exposed service
    package: str
    kind: str  # "JMS trigger", "REST v1 handler", the node type of a descriptor, ...
    label: str  # what it listens to, in one line of Markdown
    arrival: tuple[str, ...]
    handlers: tuple[EntryHandler, ...]
    is_trigger: bool = False


@dataclass(frozen=True)
class FactLine:
    text: str  # Markdown inline text
    depth: int = 0


TRIGGER_LINE = FactLine(TRIGGER_LIMIT[:1].lower() + TRIGGER_LIMIT[1:-1])


@dataclass(frozen=True)
class EntrySection:
    key: str
    title: str
    lines: tuple[FactLine, ...]

    def markdown(self) -> str:
        return "\n".join(f"{'  ' * line.depth}- {line.text}" for line in self.lines)


@dataclass(frozen=True)
class EntryDecision:
    """A decision on the way, numbered over all services of the entry point."""

    number: int
    key: str  # the service and the step, the same however much of the facts is stated
    service: str
    title: str  # "On `/status`"
    outcomes: tuple[str, ...]


@dataclass(frozen=True)
class EntryPointFacts:
    source: EntryPointSource
    sections: tuple[EntrySection, ...]
    decisions: tuple[EntryDecision, ...]
    services: tuple[str, ...]  # analysed services whose steps are included, in call order
    touches_data: bool
    shows_errors: bool  # some analysed flow does something when a step fails
    calls: int = 0  # calls listed below the handlers

    def text(self) -> str:
        """Plain text for a prompt and for the facts hash."""
        lines = [f"entry point {self.source.name}: {self.source.kind}"]
        for section in self.sections:
            lines += [f"{section.title.lower()}:", section.markdown()]
        return "\n".join(lines)

    def markdown(self, level: int = 3) -> str:
        """The sections as Markdown, one heading each."""
        heading = "#" * level
        return "\n\n".join(
            f"{heading} {section.title}\n\n{section.markdown()}" for section in self.sections
        )


@dataclass(frozen=True)
class EntryLimits:
    """How much of an entry point is stated; lowered when a prompt must shrink."""

    depth: int = 3  # levels of called services whose own steps are listed
    calls: int = 80
    decisions: int = 12
    cases: int = 15
    fields: int = 40
    effects: int = 40


FULL_LIMITS = EntryLimits()
LIMITS_LADDER = (
    FULL_LIMITS,
    EntryLimits(depth=2, calls=50, decisions=10, cases=10, fields=30, effects=30),
    EntryLimits(depth=1, calls=30, decisions=8, cases=8, fields=20, effects=20),
    EntryLimits(depth=0, calls=20, decisions=5, cases=6, fields=12, effects=12),
)


# --- finding entry points ------------------------------------------------------------------


def find_entry_points(
    analysis: AnalysisResult, declared: EntryPointConfig = NO_PATTERNS
) -> dict[str, EntryPointSource]:
    """Every trigger with a handler and every exposed or declared service, by full name."""
    packages = {service.identity.full_name: service.identity.package for service in _all(analysis)}
    artifacts = {artifact.full_name: artifact for artifact in analysis.namespace_artifacts}
    named: dict[str, list[str]] = {}
    exposed: dict[str, list[tuple[str, str]]] = {}
    for reference in analysis.artifact_references:
        artifact = artifacts.get(reference.source_name)
        if reference.target_kind is not ReferenceTargetKind.SERVICE or artifact is None:
            continue  # a reference inside a service is a call or a configuration, not an entry
        if artifact.trigger is not None:
            targets = named.setdefault(artifact.full_name, [])
            if reference.target_name not in targets:
                targets.append(reference.target_name)
        elif artifact.node_type != CONNECTION_NODE_TYPE:
            way = (reference.source_kind, f"named by `{reference.source_name}`")
            ways = exposed.setdefault(reference.target_name, [])
            if way not in ways:
                ways.append(way)
    for name in packages:
        endpoint = rest_v1_endpoint(name)
        if endpoint is not None:
            exposed.setdefault(name, []).insert(0, (REST_V1_KIND, f"`{endpoint}`"))
    titles = {process.process_id: process.name for process in analysis.processes}
    for entrypoint in analysis.process_entrypoints:
        if entrypoint.resolved_service:
            title = titles.get(entrypoint.process_id) or entrypoint.process_id
            way = (PROCESS_KIND, f"start of process {code_span(title)} (`processes.yml`)")
            exposed.setdefault(entrypoint.resolved_service, []).append(way)
    publishers = notification_publishers(analysis)
    found = [
        _trigger_source(artifact.full_name, artifact.package, artifact.trigger, targets, publishers)
        for artifact in analysis.namespace_artifacts
        if artifact.trigger is not None
        and (targets := _trigger_targets(artifact.trigger, named.get(artifact.full_name, [])))
    ]
    found += [
        EntryPointSource(
            name=name,
            package=packages[name],
            kind=ways[0][0],
            label=ways[0][1] + (f" and {len(ways) - 1} more" if len(ways) > 1 else ""),
            arrival=(*(f"{kind}: {text}" for kind, text in ways), f"starts `{name}`"),
            handlers=(EntryHandler(name),),
        )
        for name, ways in exposed.items()
        if name in packages
    ]
    found += _declared_sources(analysis, declared, found)
    return {
        source.name: source
        for source in sorted(found, key=lambda item: (item.name.casefold(), item.name))
    }


def _declared_sources(
    analysis: AnalysisResult, declared: EntryPointConfig, found: Sequence[EntryPointSource]
) -> list[EntryPointSource]:
    """The services the owner's patterns add to those the packages show.

    A package pattern takes the FLOW services that nothing starts: no analysed service calls
    them and no trigger hands them work, so a helper inside such a package is not an entry
    point. A service pattern names services outright and takes called ones too.
    """
    if not declared.packages and not declared.services:
        return []
    known = {source.name for source in found}
    handled = {handler.service for source in found for handler in source.handlers}
    services = {service.identity.full_name: service for service in _all(analysis)}
    started = handled | set(direct_callers(services))
    sources = []
    for name, service in services.items():
        if name in known or _matches(declared.exclude, name):
            continue
        by_package = (
            service.service_type is ServiceType.FLOW
            and name not in started
            and _matches(declared.packages, service.identity.package)
        )
        if not by_package and not (_nameable(service) and _matches(declared.services, name)):
            continue
        arrival = ["declared as an entry point in the configuration (`entryPoints`)"]
        if name not in started:
            arrival.append("what starts it is not shown in the packages")
        sources.append(
            EntryPointSource(
                name=name,
                package=service.identity.package,
                kind=DECLARED_KIND,
                label="declared in the configuration",
                arrival=(*arrival, f"starts `{name}`"),
                handlers=(EntryHandler(name),),
            )
        )
    return sources


def _nameable(service: FlowService) -> bool:
    return service.service_type in (ServiceType.FLOW, ServiceType.JAVA)


def _matches(patterns: Sequence[str], value: str) -> bool:
    return any(glob_match(pattern, value) for pattern in patterns)


def declared_summary(
    analysis: AnalysisResult,
    declared: EntryPointConfig,
    sources: Mapping[str, EntryPointSource],
) -> list[str]:
    """What each of the owner's patterns matched, one line each, so a typo shows at once."""
    added = [source for source in sources.values() if source.kind == DECLARED_KIND]
    lines = []
    for pattern in declared.packages:
        matched = sum(1 for package in analysis.packages if glob_match(pattern, package.name))
        count = sum(1 for source in added if glob_match(pattern, source.package))
        lines.append(
            f"packages `{pattern}`: {matched} package(s), {count} declared entry point(s)"
            if matched
            else f"packages `{pattern}`: matches no analysed package"
        )
    for pattern in declared.services:
        matched = sum(
            1
            for service in _all(analysis)
            if _nameable(service) and glob_match(pattern, service.identity.full_name)
        )
        count = sum(1 for source in added if glob_match(pattern, source.name))
        lines.append(
            f"services `{pattern}`: {matched} service(s), {count} declared entry point(s)"
            if matched
            else f"services `{pattern}`: matches no FLOW or Java service"
        )
    return lines


def _all(analysis: AnalysisResult) -> list[FlowService]:
    return [service for package in analysis.packages for service in package.services]


def _trigger_targets(trigger: TriggerDetails, named: Sequence[str]) -> list[str]:
    handlers = [item.handler for item in trigger.subscriptions if item.handler]
    return list(dict.fromkeys([*handlers, *named]))


def _trigger_source(
    name: str,
    package: str,
    trigger: TriggerDetails,
    targets: Sequence[str],
    publishers: Mapping[str, str],
) -> EntryPointSource:
    destinations = [
        f"`{item.name}`" if item.kind == "not determined" else f"{item.kind} `{item.name}`"
        for item in trigger.destinations
    ]
    handlers = tuple(
        EntryHandler(
            target,
            tuple(
                dict.fromkeys(
                    item.document_type
                    for item in trigger.subscriptions
                    if item.handler == target and item.document_type
                )
            ),
        )
        for target in targets
    )
    documents = list(dict.fromkeys(name for item in handlers for name in item.documents))
    arrival = [f"{trigger.kind}: `{name}`"]
    if destinations:
        arrival.append("listens to " + ", ".join(destinations))
    if trigger.connection_alias:
        arrival.append(f"JMS connection alias `{trigger.connection_alias}`")
    for document in documents:
        publisher = f", {publishers[document]}" if document in publishers else ""
        arrival.append(f"subscribes to document `{document}`{publisher}")
    for handler in handlers:
        of = " for document " + _names(handler.documents) if len(handlers) > 1 else ""
        arrival.append(f"starts `{handler.service}`" + (of if handler.documents else ""))
    shown = destinations or [f"document `{document}`" for document in documents]
    label = ", ".join(shown[:3]) + (f" and {len(shown) - 3} more" if len(shown) > 3 else "")
    return EntryPointSource(
        name=name,
        package=package,
        kind=trigger.kind,
        label=label or "destination not determined",
        arrival=tuple(arrival),
        handlers=handlers,
        is_trigger=True,
    )


# --- the facts of one entry point ----------------------------------------------------------


@dataclass
class _Walk:
    """The calls below the handlers, and the services whose steps they come from."""

    lines: list[FactLine] = field(default_factory=list)
    services: list[str] = field(default_factory=list)


class EntryPointReader:
    """States the facts of entry points; shares the control models between them."""

    def __init__(
        self,
        analysis: AnalysisResult,
        facts: Mapping[str, ServiceFacts],
        external_systems: ExternalSystemCatalog = EMPTY_CATALOG,
        declared: EntryPointConfig = NO_PATTERNS,
        *,
        logic: Callable[[FlowService], FlowLogic | None] = compute_flow_logic,
        show_values: bool = True,
    ) -> None:
        """`logic` gives the control model of a FLOW; `show_values=False` leaves out literal
        values and EXIT messages, which the Explorer never exports."""
        self.sources = find_entry_points(analysis, declared)
        self.services = {service.identity.full_name: service for service in _all(analysis)}
        self.documents = {item.identity.full_name: item for item in analysis.document_types}
        self.facts = facts
        self.external_systems = external_systems
        self.show_values = show_values
        self._logic_of = logic
        self._logic: dict[str, FlowLogic | None] = {}

    def read(
        self,
        source: EntryPointSource,
        limits: EntryLimits = FULL_LIMITS,
        purposes: Mapping[str, str] | None = None,
    ) -> EntryPointFacts:
        """The facts within `limits`; `purposes` adds what called services are for (context)."""
        walk = self._calls(source, limits, purposes or {})
        decisions, decision_lines = self._decisions(walk.services, limits)
        effects, hidden, several = self._effects(source)
        failures, shows_errors = self.failures(walk.services)
        if source.is_trigger:
            failures += (TRIGGER_LINE,)
        sections = [EntrySection("arrival", "How work arrives", _lines(source.arrival))]
        sections += self.data_sections(source, limits)
        sections += [
            EntrySection("calls", "What runs, in order", tuple(walk.lines)),
            EntrySection("decisions", "Decisions", decision_lines),
            EntrySection(
                "effects",
                "Data and systems touched",
                _cut(effects, limits.effects, "effect", hidden=hidden, up_to=several)
                or _lines(["none found"]),
            ),
            EntrySection("failures", "When something fails", failures),
        ]
        return EntryPointFacts(
            source=source,
            sections=tuple(sections),
            decisions=decisions,
            services=tuple(walk.services),
            touches_data=bool(effects),
            shows_errors=shows_errors,
            calls=sum(1 for line in walk.lines if line.depth and line.text.startswith("`")),
        )

    # data in and out ------------------------------------------------------------------------

    def data_sections(
        self, source: EntryPointSource, limits: EntryLimits
    ) -> list[EntrySection]:
        incoming: list[FactLine] = []
        for handler in source.handlers:
            service = self.services.get(handler.service)
            if handler.documents:
                for name in handler.documents:
                    document = self.documents.get(name)
                    known = "" if document is not None else " (not in the analysed packages)"
                    incoming.append(FactLine(f"document `{name}`{known}"))
                    if document is not None:
                        incoming += self._fields(document.fields, 1, (name,))
            elif service is not None:
                fields = self._fields(service.signature.inputs, 0, ())
                if len(source.handlers) > 1:
                    incoming.append(FactLine(f"input of `{handler.service}`"))
                    fields = [FactLine(line.text, line.depth + 1) for line in fields]
                incoming += fields or [FactLine(f"`{handler.service}` declares no input")]
            else:
                incoming.append(
                    FactLine(f"`{handler.service}` is not in the analysed packages")
                )
        sections = [
            EntrySection("input", "What comes in", _cut(incoming, limits.fields, "field"))
        ]
        if not source.is_trigger:
            service = self.services[source.handlers[0].service]
            returned = self._fields(service.signature.outputs, 0, ())
            sections.append(
                EntrySection(
                    "output",
                    "What is returned",
                    _cut(returned, limits.fields, "field")
                    or _lines([f"`{source.name}` declares no output"]),
                )
            )
        return sections

    def _fields(
        self,
        fields: Sequence[SignatureField | DocumentField],
        depth: int,
        inside: tuple[str, ...],
        level: int = 0,
    ) -> list[FactLine]:
        """One line per field, the fields of nested and referenced documents below it."""
        lines: list[FactLine] = []
        for item in fields:
            lines.append(FactLine(f"`{item.name}`: {_field_kind(item)}", depth))
            if level >= MAX_FIELD_DEPTH:
                continue
            children: Sequence[SignatureField | DocumentField] = item.children
            reference = item.document_reference
            path = inside
            if not children and reference and reference not in inside:
                document = self.documents.get(reference)
                children = document.fields if document is not None else []
                path = (*inside, reference)
            lines += self._fields(children, depth + 1, path, level + 1)
        return lines

    # what runs ------------------------------------------------------------------------------

    def logic(self, name: str) -> FlowLogic | None:
        if name not in self._logic:
            self._logic[name] = self._logic_of(self.services[name])
        return self._logic[name]

    def _calls(
        self, source: EntryPointSource, limits: EntryLimits, purposes: Mapping[str, str]
    ) -> _Walk:
        """The calls below the handlers, as deep as the line limit allows."""
        for depth in range(limits.depth, -1, -1):
            walk = _Walk()
            handlers = [item.service for item in source.handlers]
            for name in handlers:
                service = self.services.get(name)
                if service is None:
                    walk.lines.append(FactLine(f"`{name}`: outside the analysed packages"))
                    continue
                walk.lines.append(FactLine(f"`{name}`{purpose_note(name, purposes)}"))
                if name not in walk.services:
                    self._below(service, 1, depth, walk, purposes, frozenset(handlers))
            if len(walk.lines) <= limits.calls:
                break
        walk.lines = list(_cut(walk.lines, limits.calls, "call"))
        return walk

    def _below(
        self,
        service: FlowService,
        indent: int,
        depth: int,
        walk: _Walk,
        purposes: Mapping[str, str],
        handlers: frozenset[str],
    ) -> None:
        walk.services.append(service.identity.full_name)
        lines_before = len(walk.lines)
        for target, when in self.calls_of(service):
            callee = self.services.get(target)
            again = callee is not None and (target in walk.services or target in handlers)
            text = self.call_text(service, target, when, purposes)
            if again:
                text += LISTED_ONCE
            walk.lines.append(FactLine(text, indent))
            if callee is None or again or callee.service_type is ServiceType.OPAQUE:
                continue
            if depth > 0:
                self._below(callee, indent + 1, depth - 1, walk, purposes, handlers)
            elif coverage_targets(callee, self.facts):
                walk.lines[-1] = FactLine(text + NOT_LISTED, indent)
        if calls_unknown_target(service):
            walk.lines.append(FactLine(UNKNOWN_TARGET, indent))
        if len(walk.lines) == lines_before and indent == 1:
            walk.lines.append(FactLine(NO_CALLS, indent))

    def calls_of(self, service: FlowService) -> dict[tuple[str, str], tuple[str, ...]]:
        """The calls of a service that matter, in order, without those that only follow a
        failure: called service and condition -> the ids of the call occurrences."""
        targets = set(coverage_targets(service, self.facts))
        logic = self.logic(service.identity.full_name)
        if logic is None:
            calls = [(call.target, "", call.id) for call in service.call_occurrences]
        else:
            calls = [
                (call.target, plain_guard_text(logic, call.guard), call.call_occurrence_id)
                for call in logic.calls
                if call.reach not in (Reach.UNREACHABLE, Reach.FAILURE_PATH)
            ]
        found: dict[tuple[str, str], tuple[str, ...]] = {}
        for target, when, call_id in calls:
            if target in targets:
                found[target, when] = (*found.get((target, when), ()), call_id)
        return found

    def call_text(
        self, service: FlowService, target: str, when: str, purposes: Mapping[str, str]
    ) -> str:
        """One call: the service, its condition, and what is known about it without its steps."""
        resolved = {item.target_service: item.resolved for item in service.unique_dependencies}
        note = call_annotation(
            target, resolved.get(target, False), self._note, self._external_note
        )
        text = f"`{target}`" + (f", {when}" if when else "")
        if target not in self.services or note != "no description available":
            return f"{text}: {note}"
        return text + purpose_note(target, purposes)

    def _note(self, target: str) -> str | None:
        """What a called adapter service does; other services are explained by their steps."""
        return adapter_sentence(self.services[target]) if target in self.services else None

    def _external_note(self, target: str) -> str | None:
        system = self.external_systems.match(target)
        return system_label(system) if system is not None else None

    # decisions ------------------------------------------------------------------------------

    def _decisions(
        self, services: Sequence[str], limits: EntryLimits
    ) -> tuple[tuple[EntryDecision, ...], tuple[FactLine, ...]]:
        found = [(name, item) for name in services for item in self.deciding(name)]
        decisions: list[EntryDecision] = []
        lines: list[FactLine] = []
        for number, (name, decision) in enumerate(found[: limits.decisions], 1):
            stated, stated_lines = self.decision_facts(number, name, decision, limits.cases)
            decisions.append(stated)
            lines += stated_lines
        hidden = len(found) - len(decisions)
        if hidden:
            lines.append(FactLine(f"{hidden} more decision(s), on the service pages"))
        if not found:
            lines = [FactLine(NO_DECISION)]
        return tuple(decisions), tuple(lines)

    def decision_facts(
        self, number: int, name: str, decision: Decision, max_cases: int
    ) -> tuple[EntryDecision, list[FactLine]]:
        """One decision of the service `name` under the number it has in the facts."""
        logic = self.logic(name)
        assert logic is not None  # only a FLOW has decisions
        title = _decision_title(decision)
        when = plain_guard_text(logic, decision.guard)
        outcomes = [
            f"{case_short(case)}: {self._outcome(name, logic, case)}"
            for case in decision.cases
            if case.unreachable_rule is None
        ]
        if decision.falls_through:
            missing = ""
            if decision.missing_fails and decision.switch is not None:
                missing = f"; a missing {code_span(decision.switch.text())} fails the step"
            outcomes.append(f"no case matches: nothing runs{missing}")
        head = f"decision {number}, in `{name}`: {title[:1].lower()}{title[1:]}"
        lines = [FactLine(head + (f", reached {when}" if when else ""))]
        lines += _cut([FactLine(text, 1) for text in outcomes], max_cases, "case", 1)
        key = f"{name}#{decision.id}"
        return EntryDecision(number, key, name, title, tuple(outcomes)), lines

    def deciding(self, name: str) -> list[Decision]:
        """Decisions whose cases differ in a call that matters or in how the flow ends."""
        logic = self.logic(name)
        if logic is None:
            return []
        return [
            decision
            for decision in significant_decisions(logic)
            if any(
                case.ends_with or self._case_targets(name, logic, case)
                for case in decision.cases
                if case.unreachable_rule is None
            )
        ]

    def _case_targets(self, name: str, logic: FlowLogic, case: DecisionCase) -> list[str]:
        targets = set(coverage_targets(self.services[name], self.facts))
        calls: list[CallContext] = [logic.call(call_id) for call_id in case.call_ids]
        return list(
            dict.fromkeys(
                call.target
                for call in calls
                if call.target in targets and call.reach is not Reach.UNREACHABLE
            )
        )

    def _outcome(self, name: str, logic: FlowLogic, case: DecisionCase) -> str:
        targets = self._case_targets(name, logic, case)
        parts = []
        if targets:
            parts.append(f"runs {_names(targets, MAX_CASE_TARGETS)}")
        elif case.call_ids:
            parts.append("runs only helper services")
        parts += [self._exit(name, logic, logic.exit(item)) for item in case.ends_with[:3]]
        return ", then ".join(dict.fromkeys(parts)) or "calls no service"

    def _exit(self, name: str, logic: FlowLogic, item: ExitEffect) -> str:
        end = item.reach_id or item.target_id
        step = logic.step_text[end] if end is not None else "a step that cannot be determined"
        text = f"leaves {step} with {item.signal.lower()}"
        node = _node(self.services[name].flow_tree, item.node_id)
        message = node.failure_message if node is not None else None
        if message is not None and item.signal == SIGNAL_FAILURE and self.show_values:
            shown = message.value if message.disclosure is TextDisclosure.INCLUDED else None
            text += f" and the message {code_span(shown)}" if shown else " and a withheld message"
        return text

    # effects --------------------------------------------------------------------------------

    def _effects(self, source: EntryPointSource) -> tuple[list[FactLine], int, bool]:
        """The effects the service facts list, how many more they count, and whether that
        number may count some twice: what several handlers leave out is not known by name."""
        lines: dict[str, None] = {}
        hidden = 0
        for handler in source.handlers:
            facts = self.facts.get(handler.service)
            if facts is None:
                continue
            hidden += facts.hidden_effects
            for effect in facts.effects:
                if effect.propagates:
                    lines.setdefault(self.effect_text(handler.service, effect))
        return [FactLine(text) for text in lines], hidden, len(source.handlers) > 1

    def effect_text(self, service: str, effect: DataEffect) -> str:
        """An effect listed for `service`, with the service below it that has the effect."""
        doer = effect.via[-1] if effect.via else service
        shown = (effect.object, effect.where) if self.show_values else without_literals(effect)
        return f"{effect.action}: {shown[0]}, {shown[1]} (in `{doer}`)"

    # failures -------------------------------------------------------------------------------

    def failures(self, services: Sequence[str]) -> tuple[tuple[FactLine, ...], bool]:
        """What the services do on an error, and whether any of them does something."""
        lines: list[FactLine] = []
        plain: list[str] = []
        unread: list[str] = []
        shows = False
        for name in services:
            service = self.services[name]
            logic = self.logic(name)
            if logic is None:
                unread.append(name)
                continue
            mechanisms = error_handling_mechanisms(service)
            if not mechanisms:
                plain.append(name)
                continue
            shows = True
            found = self._failure_lines(name, logic)
            lines.append(FactLine(f"`{name}` has {', '.join(mechanisms)}"))
            lines += _cut(
                [FactLine(text, 1) for text in found], MAX_FAILURES_PER_SERVICE, "line", 1
            )
        if plain:
            lines.append(
                FactLine(f"no error handling is shown in {_names(plain, MAX_SERVICES_NAMED)}")
            )
        if unread:
            lines.append(
                FactLine(f"error handling is not analysed in {_names(unread, MAX_SERVICES_NAMED)}")
            )
        return tuple(lines), shows

    def _failure_lines(self, name: str, logic: FlowLogic) -> list[str]:
        """What runs after a failure, and the EXITs that signal one."""
        targets = set(coverage_targets(self.services[name], self.facts))
        after: dict[str, list[str]] = {}
        for call in logic.calls:
            if call.reach is Reach.FAILURE_PATH and (
                call.target in targets or _handles_errors(call.target)
            ):
                after.setdefault(plain_guard_text(logic, call.guard), []).append(call.target)
        lines = [
            f"{when}: runs {_names(list(dict.fromkeys(called)), MAX_CASE_TARGETS)}"
            for when, called in after.items()
        ]
        for item in logic.exits:
            if item.signal != SIGNAL_FAILURE:
                continue
            when = plain_guard_text(logic, item.guard)
            lines.append(f"{when or 'on every normal run'}: {self._exit(name, logic, item)}")
        return list(dict.fromkeys(lines))


# --- helpers -------------------------------------------------------------------------------


def _lines(texts: Sequence[str]) -> tuple[FactLine, ...]:
    return tuple(FactLine(text) for text in texts)


def _cut(
    lines: Sequence[FactLine],
    limit: int,
    noun: str,
    depth: int = 0,
    *,
    hidden: int = 0,
    up_to: bool = False,
) -> tuple[FactLine, ...]:
    """At most `limit` lines and how many are left out, with the `hidden` ones not in `lines`."""
    left_out = max(len(lines) - limit, 0) + hidden
    if not left_out:
        return tuple(lines)
    number = f"up to {left_out}" if hidden and up_to else str(left_out)
    return (*lines[:limit], FactLine(f"... and {number} more {noun}(s)", depth))


def _names(names: Sequence[str], limit: int = MAX_SERVICES_NAMED) -> str:
    shown = ", ".join(f"`{name}`" for name in names[:limit])
    return shown + (f" and {len(names) - limit} more" if len(names) > limit else "")


def purpose_note(name: str, purposes: Mapping[str, str]) -> str:
    purpose = purposes.get(name)
    return f" | purpose: {purpose}" if purpose else ""


def _field_kind(item: SignatureField | DocumentField) -> str:
    if item.document_reference:
        kind = f"document `{item.document_reference}`"
    elif isinstance(item, SignatureField):
        kind = item.data_type or "unknown type"
    else:
        kind = item.raw_field_type or item.field_type.value.lower()
    if isinstance(item, SignatureField):
        several = bool(item.dimensions)
    else:
        several = item.dimension in (
            DocumentDimensionKind.LIST,
            DocumentDimensionKind.MULTIDIMENSIONAL,
        )
    return kind + (" list" if several else "") + (" (optional)" if item.optional else "")


def _decision_title(decision: Decision) -> str:
    if decision.mode is DecisionMode.EXPRESSIONS:
        return "By label expressions"
    if decision.switch is not None:
        return f"On {code_span(decision.switch.text())}"
    return "Without a switch"


def _handles_errors(target: str) -> bool:
    effect = builtin_effect(target)
    return effect is not None and effect.family is BuiltinFamily.ERROR_HANDLING


def calls_unknown_target(service: FlowService) -> bool:
    java = service.java_analysis
    return java is not None and any(
        not (item.canonical_target or item.declared_target)
        for item in java.invocation_occurrences
    )


def _node(root: FlowNode | None, node_id: str) -> FlowNode | None:
    stack = [root] if root is not None else []
    while stack:
        node = stack.pop()
        if node.id == node_id:
            return node
        stack.extend(node.children)
    return None
