"""The calls of an entry point as a tree, and the tree in chapters.

The facts of an entry point (`wm_doc.entrypoints`) list its calls down to a fixed level, and a
level less when that is too long. That suits a page, but the more an entry point does, the less
those facts say about it. A long description needs all of it, so :func:`read_tree` follows the
calls level by level for as long as they fit a number of calls. What does not fit are the steps
of the deepest services, and the facts say how many services that concerns.

The tree is then cut into chapters a model can describe one at a time: at most
:data:`CHAPTER_CALLS` calls in the order they run. Calls under the same condition stay in one
chapter, and a service with more calls than that is cut inside, between its own calls. A chapter
carries the decisions that choose among its calls, the effects of its calls, and what the
services do on an error whose steps start in it.

Everything here is a fact without the wording of any description, and deterministic.
"""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field

from wm_doc.builtins import is_builtin_name
from wm_doc.effects import platform_call_effect
from wm_doc.entrypoints import (
    FULL_LIMITS,
    LISTED_ONCE,
    NO_CALLS,
    NO_DECISION,
    NOT_LISTED,
    TRIGGER_LINE,
    UNKNOWN_TARGET,
    EntryDecision,
    EntryPointFacts,
    EntryPointReader,
    EntryPointSource,
    EntrySection,
    FactLine,
    calls_unknown_target,
)
from wm_doc.external_systems import system_label
from wm_doc.flow_logic import Decision, Reach
from wm_doc.ir import FlowService, ServiceType

CALL_BUDGET = 144  # calls listed for one entry point
CHAPTER_CALLS = 12
SMALL_REST_CALLS = 2  # a chapter this small joins the one before it


@dataclass(eq=False)
class TreeCall:
    """A call, or a service the entry point starts, with the calls below it."""

    target: str
    caller: str = ""  # "" for a service the entry point starts
    when: str = ""
    ids: tuple[str, ...] = ()  # the call occurrences in the caller
    below: list[TreeCall] = field(default_factory=list)
    left_out: int = 0  # calls of a started service that did not fit

    @property
    def calls(self) -> int:
        """The calls of this subtree, itself included unless the entry point starts it."""
        return bool(self.caller) + sum(call.calls for call in self.below)


@dataclass(frozen=True, eq=False)
class TreeLine:
    text: str
    depth: int
    call: TreeCall | None = None  # None: a remark

    @property
    def fact(self) -> FactLine:
        return FactLine(self.text, self.depth)


@dataclass(frozen=True)
class Chapter:
    number: int
    around: tuple[TreeLine, ...]  # the services its first line is inside of, outermost first
    lines: tuple[TreeLine, ...]
    decisions: tuple[EntryDecision, ...]
    decision_lines: tuple[FactLine, ...]
    effects: tuple[FactLine, ...]
    failures: tuple[FactLine, ...]

    @property
    def made(self) -> list[TreeCall]:
        """Its calls in order, without the services the entry point starts."""
        return [line.call for line in self.lines if line.call is not None and line.call.caller]

    @property
    def calls(self) -> int:
        return len(self.made)


@dataclass(frozen=True)
class EntryTree:
    facts: EntryPointFacts  # like `EntryPointReader.read`, as deep as the calls go
    lines: tuple[TreeLine, ...]
    chapters: tuple[Chapter, ...]
    unlisted: int = 0  # called services whose steps did not fit

    @property
    def calls(self) -> int:
        return sum(chapter.calls for chapter in self.chapters)


def read_tree(
    reader: EntryPointReader, source: EntryPointSource, budget: int = CALL_BUDGET
) -> EntryTree:
    """Every fact about the entry point that `budget` calls have room for, also by chapter."""
    roots, listed, unlisted = _grow(reader, source, budget)
    lines = _lines(reader, roots, listed)
    bounds = _bounds(roots, lines)
    chapter_of = {
        id(line.call): number
        for number, (start, stop) in enumerate(_ranges(bounds, len(lines)))
        for line in lines[start:stop]
        if line.call is not None
    }
    # In reading order; the calls of a service may be spread over several chapters.
    services = [
        line.call.target
        for line in lines
        if line.call and listed.get(line.call.target) is line.call
    ]
    decisions = _decisions(reader, services, listed, chapter_of)
    effects, hidden = _effects(reader, lines, listed, chapter_of)
    homes = {name: _home(listed[name], chapter_of) for name in services}

    chapters = []
    for number, (start, stop) in enumerate(_ranges(bounds, len(lines))):
        here = [item for item in decisions if item.chapter == number]
        chapters.append(
            Chapter(
                number=number + 1,
                around=_around(lines, start),
                lines=tuple(lines[start:stop]),
                decisions=tuple(item.decision for item in here),
                decision_lines=tuple(line for item in here for line in item.lines),
                effects=_facts(text for text, chapter in effects.items() if chapter == number),
                failures=reader.failures([name for name in services if homes[name] == number])[0],
            )
        )
    calls = [line.fact for line in lines]
    if unlisted:
        calls.append(FactLine(f"the steps of {unlisted} more called service(s) are not listed"))
    failures, shows_errors = reader.failures(services)
    all_effects = _facts(effects)
    if hidden:
        all_effects += (FactLine(f"... and up to {hidden} more effect(s)"),)
    sections = (
        EntrySection("arrival", "How work arrives", _facts(source.arrival)),
        *reader.data_sections(source, FULL_LIMITS),
        EntrySection("calls", "What runs, in order", tuple(calls)),
        EntrySection(
            "decisions",
            "Decisions",
            tuple(line for item in decisions for line in item.lines) or _facts([NO_DECISION]),
        ),
        EntrySection("effects", "Data and systems touched", all_effects or _facts(["none found"])),
        EntrySection(
            "failures",
            "When something fails",
            (*failures, TRIGGER_LINE) if source.is_trigger else failures,
        ),
    )
    return EntryTree(
        EntryPointFacts(
            source=source,
            sections=sections,
            decisions=tuple(item.decision for item in decisions),
            services=tuple(services),
            touches_data=bool(effects),
            shows_errors=shows_errors,
            calls=sum(root.calls for root in roots),
        ),
        tuple(lines),
        tuple(chapters),
        unlisted,
    )


def _facts(texts: Iterable[str]) -> tuple[FactLine, ...]:
    return tuple(FactLine(text) for text in texts)


# --- the tree ------------------------------------------------------------------------------


def _grow(
    reader: EntryPointReader, source: EntryPointSource, budget: int
) -> tuple[list[TreeCall], dict[str, TreeCall], int]:
    """The calls level by level; the call under which the steps of each service are listed;
    and how many called services were left without their steps."""
    roots = [TreeCall(name) for name in dict.fromkeys(item.service for item in source.handlers)]
    waiting = deque(root for root in roots if root.target in reader.services)
    seen = {root.target for root in waiting}
    listed: dict[str, TreeCall] = {}
    unlisted = 0
    while waiting:
        call = waiting.popleft()
        service = reader.services[call.target]
        found = [
            TreeCall(target, call.target, when, ids)
            for (target, when), ids in reader.calls_of(service).items()
        ]
        if len(found) > budget:
            if call.caller:
                unlisted += 1
                continue
            call.left_out = len(found) - budget
            found = found[:budget]
        budget -= len(found)
        call.below = found
        listed[call.target] = call
        for item in found:
            callee = reader.services.get(item.target)
            if callee is None or item.target in seen or callee.service_type is ServiceType.OPAQUE:
                continue
            seen.add(item.target)
            waiting.append(item)
    return roots, listed, unlisted


def _lines(
    reader: EntryPointReader, roots: Sequence[TreeCall], listed: dict[str, TreeCall]
) -> list[TreeLine]:
    """The tree in reading order. Remarks about a service follow its calls."""
    lines: list[TreeLine] = []

    def add(call: TreeCall, depth: int) -> None:
        service = reader.services.get(call.target)
        if not call.caller:
            known = "" if service is not None else ": outside the analysed packages"
            lines.append(TreeLine(f"`{call.target}`{known}", depth, call))
        else:
            text = reader.call_text(reader.services[call.caller], call.target, call.when, {})
            if service is not None and service.service_type is not ServiceType.OPAQUE:
                if call.target not in listed:
                    text += NOT_LISTED
                elif listed[call.target] is not call:
                    text += LISTED_ONCE
            lines.append(TreeLine(text, depth, call))
        if service is None or listed.get(call.target) is not call:
            return
        for item in call.below:
            add(item, depth + 1)
        if call.left_out:
            more = f"{call.left_out} more call(s) of `{call.target}` are not listed"
            lines.append(TreeLine(more, depth + 1))
        if calls_unknown_target(service):
            lines.append(TreeLine(UNKNOWN_TARGET, depth + 1))
        elif not call.caller and not call.below:
            lines.append(TreeLine(NO_CALLS, depth + 1))

    for root in roots:
        add(root, 0)
    return lines


# --- the chapters --------------------------------------------------------------------------


def _bounds(roots: Sequence[TreeCall], lines: Sequence[TreeLine]) -> list[int]:
    """Where each chapter starts, as indexes of `lines`."""
    starts = {id(line.call): index for index, line in enumerate(lines) if line.call is not None}
    bounds = [0]
    sizes = [0]
    only_headings = True  # the chapter has no call yet besides services it goes into

    def begin(call: TreeCall, needed: int) -> None:
        """Start a chapter at `call` when `needed` more calls do not fit the current one."""
        nonlocal only_headings
        if sizes[-1] + needed > CHAPTER_CALLS and not only_headings:
            bounds.append(starts[id(call)])
            sizes.append(0)
            only_headings = True

    def place(groups: Iterable[list[TreeCall]]) -> None:
        nonlocal only_headings
        for group in groups:
            size = _size(group)
            if size <= CHAPTER_CALLS:
                begin(group[0], size)
                sizes[-1] += size
                only_headings = only_headings and size == 0
            elif len(group) > 1:
                place([call] for call in group)
            else:
                begin(group[0], _first_piece(group))
                sizes[-1] += bool(group[0].caller)
                place(_groups(group[0].below))

    place([root] for root in roots)
    for index in range(len(bounds) - 1, 0, -1):
        # Two are left at least: what fills a single chapter needs no chapters.
        joined = sizes[index - 1] + sizes[index]
        if (
            len(bounds) > 2
            and sizes[index] <= SMALL_REST_CALLS
            and joined <= CHAPTER_CALLS + SMALL_REST_CALLS
        ):
            sizes[index - 1] = joined
            del bounds[index], sizes[index]
    return bounds


def _groups(calls: Sequence[TreeCall]) -> Iterator[list[TreeCall]]:
    """Neighbours that run under the same condition, together; every other call on its own."""
    group: list[TreeCall] = []
    for call in calls:
        if group and not (call.when and call.when == group[-1].when):
            yield group
            group = []
        group.append(call)
    if group:
        yield group


def _size(group: Sequence[TreeCall]) -> int:
    return sum(call.calls for call in group)


def _first_piece(group: Sequence[TreeCall]) -> int:
    """The calls a chapter needs room for when it starts with `group`: down to the first
    calls that stay together, so that it does not end with the service around them."""
    if _size(group) <= CHAPTER_CALLS:
        return _size(group)
    if len(group) > 1:
        return _first_piece(group[:1])
    return bool(group[0].caller) + _first_piece(next(_groups(group[0].below)))


def _ranges(bounds: Sequence[int], end: int) -> list[tuple[int, int]]:
    return list(zip(bounds, [*bounds[1:], end], strict=True))


def _around(lines: Sequence[TreeLine], start: int) -> tuple[TreeLine, ...]:
    found: list[TreeLine] = []
    depth = lines[start].depth if start < len(lines) else 0
    for line in reversed(lines[:start]):
        if line.depth < depth:
            found.append(line)
            depth = line.depth
    return tuple(reversed(found))


def _home(call: TreeCall, chapter_of: dict[int, int]) -> int:
    """The chapter in which the steps of a service start."""
    return chapter_of[id(call.below[0] if call.below else call)]


# --- decisions and effects ------------------------------------------------------------------


@dataclass(frozen=True)
class _Placed:
    decision: EntryDecision
    lines: list[FactLine]
    chapter: int


def _decisions(
    reader: EntryPointReader,
    services: Sequence[str],
    listed: dict[str, TreeCall],
    chapter_of: dict[int, int],
) -> list[_Placed]:
    placed: list[_Placed] = []
    for name in services:
        for decision in reader.deciding(name):
            stated, lines = reader.decision_facts(
                len(placed) + 1, name, decision, FULL_LIMITS.cases
            )
            call = _decided_call(reader, listed[name], decision)
            placed.append(_Placed(stated, lines, chapter_of[id(call)]))
    return placed


def _decided_call(reader: EntryPointReader, inside: TreeCall, decision: Decision) -> TreeCall:
    """The first listed call the decision chooses; without one, the call that follows it."""
    logic = reader.logic(inside.target)
    assert logic is not None  # only a FLOW has decisions
    chosen = {
        logic.call(call_id).call_occurrence_id
        for case in decision.cases
        for call_id in case.call_ids
    }
    for call in inside.below:
        if chosen.intersection(call.ids):
            return call
    line = decision.source.line or 0
    after = {call.call_occurrence_id for call in logic.calls if (call.source.line or 0) > line}
    for call in inside.below:
        if after.intersection(call.ids):
            return call
    return inside.below[-1] if inside.below else inside


def _effects(
    reader: EntryPointReader,
    lines: Sequence[TreeLine],
    listed: dict[str, TreeCall],
    chapter_of: dict[int, int],
) -> tuple[dict[str, int], int]:
    """Every effect -> the chapter it is in, and how many more there may be: those that the
    facts of services without listed steps only count."""
    found: dict[str, int] = {}
    counted: dict[str, int] = {}  # called service -> its effects that are only counted

    def add(caller: FlowService, target: str, ids: Sequence[str], chapter: int) -> None:
        texts = _call_effects(reader, caller, target, ids)
        facts = reader.facts.get(target)
        if target not in listed and facts is not None:
            texts += [reader.effect_text(target, item) for item in facts.effects if item.propagates]
            counted[target] = facts.hidden_effects
        for text in texts:
            found.setdefault(text, chapter)

    for call in (line.call for line in lines):
        if call is None:
            continue
        if call.caller:
            add(reader.services[call.caller], call.target, call.ids, chapter_of[id(call)])
        if listed.get(call.target) is call:
            for target, call_id in _calls_without_line(reader, call):
                add(reader.services[call.target], target, (call_id,), _home(call, chapter_of))
    return found, sum(counted.values())


def _calls_without_line(reader: EntryPointReader, call: TreeCall) -> list[tuple[str, str]]:
    """Calls a listed service makes that the tree does not show, such as those after a failure
    and helpers of the platform. Calls that never run are left out."""
    service, logic = reader.services[call.target], reader.logic(call.target)
    skipped = {call_id for item in call.below for call_id in item.ids}
    if logic is not None:
        skipped |= {
            item.call_occurrence_id for item in logic.calls if item.reach is Reach.UNREACHABLE
        }
    return [(item.target, item.id) for item in service.call_occurrences if item.id not in skipped]


def _call_effects(
    reader: EntryPointReader, caller: FlowService, target: str, ids: Sequence[str]
) -> list[str]:
    """What a call does by itself; the effects of an analysed service come from its steps."""
    name = caller.identity.full_name
    if target in reader.services:
        wanted = f"service `{target}`"
        own = [item for item in reader.facts[name].effects if not item.via]
        return [reader.effect_text(name, item) for item in own if item.object == wanted]
    effects = [platform_call_effect(caller, call_id, target) for call_id in ids]
    texts = [reader.effect_text(name, effect) for effect in effects if effect is not None]
    if texts or is_builtin_name(target):
        return texts
    system = reader.external_systems.match(target)
    where = system_label(system) if system is not None else "outside the analysed packages"
    return [f"calls: service `{target}`, {where} (in `{name}`)"]
