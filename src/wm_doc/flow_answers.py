"""The detailed flow of a description as structured items, checked against the control model.

Stage 4 of the conditional-flow work. The model returns each detailed-flow item as text plus
the ids it is about: the decision (`D1`), the case whose steps it describes (`D1.c2`) and the
calls it describes (`C3`). The tool, not the model, writes the condition of a case in front
of the text, so a condition is never paraphrased or invented. The ids are only for the model
and these checks: no reader sees them (`item_texts`, `name_ids`). Before an answer is accepted
the items are checked against the facts (`flow_logic`):

- R1: every id exists, and a case belongs to the decision the item names, or one of the two
  lies inside the other: "in the case where the call worked, D2 looks at the type" is right.
- R2: a call or EXIT sits in an item about the innermost case it runs in (or about no case).
- R3: every call that matters is listed by some item; one item does not mix calls that run
  only after a failure with calls that run otherwise.
- R4: every decision that decides something (its cases call services or leave) has an item.
- R5: a quoted or all-capitals value in the text occurs in the facts.
- R6: an item about a call that runs only under a condition does not say it always runs.
- R7: the text does not name a call that runs only in another case than the item's.
- R8: the items follow the order the steps run: a later item does not list a call that runs
  before one an earlier item lists. Cases of one decision are alternatives, and the
  transformers of one MAP run in no guaranteed order (S18), so neither is compared.

What an answer still leaves out after the retry (a call, R3, or a decision, R4) the tool adds
where it runs (`complete_items`), so an omission never costs a service its description. An
answer that says something wrong is refused.

Only calls and decisions whose ids the prompt shows are required (R3, R4). Ids the model
writes are normalised (`[c3]` is `C3`), read by their shape (`flow_item`: small models put
case and EXIT ids into `calls`) and echoed in corrections only in the shape of an id.

`standard` enforces R1-R3; `thorough` and `deep` enforce all; rules not enforced are only
counted. A failed check shares the one corrective retry of the answer, and a cached answer
is checked again before it is used, so a rule added later never lets an old answer through.

`logic_json` is the canonical form of the control model hashed into description files with
facts basis 2. It carries behaviour only (decisions, cases, calls, exits and the conditions
they run under), never a rule id, a rule status or an assumption label, so confirming a rule
on IS 10.15 never marks an approved description as changed.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass, replace
from enum import StrEnum

from wm_doc.flow_logic import (
    CallContext,
    Decision,
    DecisionCase,
    DecisionMode,
    ExitEffect,
    FlowLogic,
    GuardKind,
    GuardTerm,
    Reach,
)
from wm_doc.render.flow_markdown import (
    case_short,
    code_span,
    condition_text,
    guard_text,
    plain_condition,
)
from wm_doc.render.flow_outline import exit_words

MAX_ITEM_CALLS = 12
MAX_SIGNIFICANT = 10  # decisions R4 asks an item for
MAX_PROMPT_DECISIONS = 30
MAX_PROMPT_CALL_LINES = 40
MAX_VIOLATIONS_SHOWN = 8
MAX_ID_CHARS = 12
MAX_JOINED_CHARS = 400  # items about one case are joined up to this length

_ID_TOKEN_RE = re.compile(r"\[(?:D\d+(?:\.c\d+)?|C\d+|E\d+)\]\s*")
_ID_SHAPE_RE = re.compile(r"D\d{1,4}(?:\.c\d{1,4})?|C\d{1,5}|E\d{1,4}")
_ID_LOOSE_RE = re.compile(
    r"\[?\s*([dce])\s*(\d{1,5})(?:\s*\.\s*c\s*(\d{1,4}))?\s*\]?\.?", re.IGNORECASE
)
_CASE_ID_RE = re.compile(r"D\d+\.c\d+")
_DECISION_ID_RE = re.compile(r"D\d+")
_EXIT_ID_RE = re.compile(r"E\d+")
_SHOWN_ID_RE = re.compile(r"(?<![\w.])(D\d+(?:\.c\d+)?|C\d+|E\d+)(?!\w)")
_ID = r"(?:D\d+(?:\.c\d+)?|C\d+|E\d+)"
_ID_ASIDE_RE = re.compile(rf"\s*[(\[]\s*{_ID}(?:(?:\s*,\s*|\s+and\s+){_ID})*\s*[)\]]")
_NAMED_ID_RE = re.compile(
    r"(?:\b(?:the\s+)?(?:decision|branch|call|case|exit)\s+)?"
    rf"(?P<tick>`?)(?<![\w.])(?P<id>{_ID})(?!\w)(?P=tick)",
    re.IGNORECASE,
)
_ID_WITH_NAME_RE = re.compile(rf"(?<![\w.])(?P<id>{_ID}) \((?P<name>`[^`]+`)\)")
_IN_PATH_RE = re.compile(r"(?:^|[\s`(\"'])/[^\s`]*$")
_CONDITION_WORD_RE = re.compile(r"\b(?:when|if)\s+$", re.IGNORECASE)
_QUOTED_RE = re.compile(r"\"([^\"\n]{1,80})\"|“([^”\n]{1,80})”")
_CAPS_RE = re.compile(r"(?<![\w$/.:`])[A-Z][A-Z0-9_]+(?![\w$])")
_ALWAYS_RE = re.compile(
    r"\b(always|unconditionally|regardless|in (?:all|every) cases?|in any case)\b",
    re.IGNORECASE,
)
# Guards that make a call conditional; a LOOP, REPEAT or FINALLY alone does not.
_CONDITION_GUARDS = frozenset(
    {
        GuardKind.IN_CASE,
        GuardKind.NOT_CASES,
        GuardKind.ON_FAILURE_OF,
        GuardKind.ONLY_IF_SUCCEEDED,
        GuardKind.MAY_BE_SKIPPED,
    }
)
# Words a description uses for FLOW structure and common formats, never condition values.
_CAPS_ALLOWED = frozenset(
    {
        "BRANCH", "LOOP", "REPEAT", "MAP", "EXIT", "TRY", "CATCH", "FINALLY", "SEQUENCE",
        "CALL", "TRANSFORM", "SUCCESS", "FAILURE", "DONE", "FLOW", "JSON", "XML", "HTTP",
        "HTTPS", "SQL", "ID", "IDS", "API", "URL", "URI", "REST", "SOAP", "JDBC", "JMS", "FTP",
        "SFTP", "CSV", "PDF", "UTF", "IS", "IO", "UUID", "DB", "ERP", "CRM", "UI",
        "NULL", "TRUE", "FALSE", "AND", "OR", "NOT", "IF", "GET", "POST", "PUT", "PATCH",
        "DELETE", "HEAD", "HTML", "XSLT", "WSDL", "SMTP", "TLS", "SSL", "MQ", "EDI", "ASCII",
        "EOF", "ZIP", "YAML",
    }
)  # fmt: skip


class FlowRule(StrEnum):
    R1 = "R1"
    R2 = "R2"
    R3 = "R3"
    R4 = "R4"
    R5 = "R5"
    R6 = "R6"
    R7 = "R7"
    R8 = "R8"


STANDARD_RULES = frozenset({FlowRule.R1, FlowRule.R2, FlowRule.R3})
ALL_RULES = frozenset(FlowRule)


@dataclass(frozen=True, slots=True)
class FlowItem:
    """One detailed-flow item as the model returns it."""

    text: str
    decision: str = ""
    case: str = ""
    calls: tuple[str, ...] = ()
    exits: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class Violation:
    rule: FlowRule
    message: str


# --- reading -------------------------------------------------------------------------------


def normalize_id(value: object) -> str:
    """An id as the model wrote it, in the form the facts use: `[c3]` and `C3.` are `C3`."""
    text = str(value if value is not None else "").strip()
    match = _ID_LOOSE_RE.fullmatch(text)
    if match is None:
        return text[: MAX_ID_CHARS + 1]  # never a valid id; reported without echoing it
    letter, number, case = match.groups()
    found = f"{letter.upper()}{int(number)}"
    return f"{found}.c{int(case)}" if case is not None else found


def flow_item(text: str, decision: object, case: object, refs: Iterable[object]) -> FlowItem:
    """An item from the model's fields, each id in `calls` read by its shape.

    An EXIT id is an EXIT the item describes. A case or decision id fills an empty `case` or
    `decision`, or is dropped when it repeats it; any other one stays and is reported (R1).
    """
    decision_id = normalize_id(decision)
    case_id = normalize_id(case)
    calls: list[str] = []
    exits: list[str] = []
    for ref in refs:
        found = normalize_id(ref)
        if not found:
            continue
        if _EXIT_ID_RE.fullmatch(found):
            exits.append(found)
        elif _CASE_ID_RE.fullmatch(found) and case_id in ("", found):
            case_id = found
        elif _DECISION_ID_RE.fullmatch(found) and decision_id in ("", found):
            decision_id = found
        else:
            calls.append(found)
    return FlowItem(
        text,
        decision_id,
        case_id,
        tuple(dict.fromkeys(calls))[:MAX_ITEM_CALLS],
        tuple(dict.fromkeys(exits))[:MAX_ITEM_CALLS],
    )


def _not_a_call(value: str) -> str:
    if _CASE_ID_RE.fullmatch(value):
        return f"{value} is a case id, not a call id; one item describes one case, given in case"
    if _DECISION_ID_RE.fullmatch(value):
        return f"{value} is a decision id, not a call id; give it in decision"
    return f"{_echo(value)} is not a call id"


def _echo(value: str) -> str:
    """An id the model wrote, repeated only when it has the shape of an id."""
    return value if _ID_SHAPE_RE.fullmatch(value) else "an id that is not in the facts"


def strip_ids(text: str) -> str:
    """The text without `[D1]`, `[D1.c2]`, `[C3]` or `[E1]` tokens copied from the facts."""
    return " ".join(_ID_TOKEN_RE.sub("", text).split())


def item_texts(
    items: Iterable[FlowItem], logic: FlowLogic | None, *, join: bool = True
) -> tuple[str, ...]:
    """The items as stored in a description: the tool's condition, then the model's text.

    Items in a row about the same case become one, as long as it stays short, so its
    condition is not repeated. `join=False` keeps them apart, so a message about "item 3"
    still names the third one.
    """
    found: list[str] = []
    previous = ""
    for item in items:
        text = strip_ids(item.text)
        case = _case(logic, item.case) if logic is not None else None
        if logic is None or case is None:
            previous = ""
            found.append(_about_decision(text, _decision(logic, item.decision)) if logic else text)
            continue
        if join and case.id == previous and len(found[-1]) + len(text) < MAX_JOINED_CHARS:
            found[-1] = f"{_sentence(found[-1])} {text}"
            continue
        previous = case.id
        found.append(f"When {case_conditions(logic, case)}: {text}")
    return tuple(found)


def with_services(item: FlowItem, logic: FlowLogic) -> FlowItem:
    """The item, its text followed by the services it is about but does not name.

    A model asked about many calls sums them up ("runs the six export steps"). It gave their
    ids, which the reader does not see, so the tool writes the names. Used on the text as it is
    stored: a cut may take a name away.
    """
    targets = dict.fromkeys(call.target for call in logic.calls if call.id in item.calls)
    if all(target in item.text for target in targets):
        return item
    names = ", ".join(map(code_span, targets))
    return replace(item, text=f"{_sentence(item.text)} Services called: {names}.")


def _sentence(text: str) -> str:
    return text if text.endswith((".", "!", "?")) else f"{text}."


def _about_decision(text: str, decision: Decision | None) -> str:
    """The text of an item about a decision, naming the field it tests unless it does so."""
    if decision is None or decision.switch is None:
        return text
    field = decision.switch.text()
    return text if field in text else f"Depending on {code_span(field)}: {text}"


def case_conditions(logic: FlowLogic, case: DecisionCase) -> str:
    """Everything that must hold for a case to run: the cases around it, then its own."""
    owner = logic.decision(case.id.split(".", 1)[0])
    outer = [
        " or ".join(
            plain_condition(logic.decision(term.decision_id), logic.case(case_id))
            for case_id in term.case_ids
        )
        for term in owner.guard.terms
        if term.kind is GuardKind.IN_CASE and term.decision_id
    ]
    return ", and ".join(dict.fromkeys([*outer, plain_condition(owner, case)]))


def name_ids(text: str, logic: FlowLogic | None, facts: str) -> str:
    """`text` with the ids the model copied from the prompt replaced by what they stand for.

    `facts` are the facts without ids: an id that is also a word there (a field called `E1`)
    is left alone, and so is one the control model does not have.
    """
    if logic is None:
        return text

    def name(value: str) -> str | None:
        if re.search(rf"(?<![\w.]){re.escape(value)}(?!\w)", facts):
            return None
        if (call := _call(logic, value)) is not None:
            return code_span(call.target)
        if (case := _case(logic, value)) is not None:
            condition = plain_condition(logic.decision(value.split(".", 1)[0]), case)
            return f"the case where {condition}"
        if (decision := _decision(logic, value)) is not None:
            field = decision.switch
            return f"the decision on {code_span(field.text())}" if field else "the decision"
        return "the exit" if _exit(logic, value) is not None else None

    def aside(match: re.Match[str]) -> str:
        """`(C3)` or `(D1, D1.c2)` after a name adds nothing once the ids are gone."""
        ids = _SHOWN_ID_RE.findall(match.group(0))
        return "" if all(name(value) for value in ids) else match.group(0)

    def explained(match: re.Match[str]) -> str:
        """`C3 (`orders.db:insertOrder`)` already says what the id stands for."""
        return match.group("name") if name(match.group("id")) else match.group(0)

    def named(match: re.Match[str]) -> str:
        found = name(match.group("id"))
        if found is None:
            return match.group(0)
        before = text_so_far[: match.start()]
        if _IN_PATH_RE.search(before):
            return match.group(0)  # a field such as `/C1/id`
        if _CONDITION_WORD_RE.search(before):
            return found.removeprefix("the case where ")
        starts = not before.strip() or before.rstrip().endswith((".", "!", "?"))
        return found[:1].upper() + found[1:] if starts else found

    text_so_far = _ID_ASIDE_RE.sub(aside, _ID_WITH_NAME_RE.sub(explained, text))
    return _NAMED_ID_RE.sub(named, text_so_far)


def readable_problem(message: str, logic: FlowLogic | None, facts: str) -> str:
    """A check's message for a person: without the advice to the model and without ids."""
    return name_ids(message.rsplit("; ", 1)[0], logic, facts)


def _branch_name(decision: Decision) -> str:
    if decision.mode is DecisionMode.EXPRESSIONS:
        return "the BRANCH with label expressions"
    if decision.switch is not None:
        return f"the BRANCH on {code_span(decision.switch.text())}"
    return "the BRANCH without a switch"


def _decision(logic: FlowLogic, decision_id: str) -> Decision | None:
    try:
        return logic.decision(decision_id) if decision_id else None
    except KeyError:
        return None


def _case(logic: FlowLogic, case_id: str) -> DecisionCase | None:
    try:
        return logic.case(case_id) if case_id else None
    except KeyError:
        return None


def _call(logic: FlowLogic, call_id: str) -> CallContext | None:
    try:
        return logic.call(call_id)
    except KeyError:
        return None


def _exit(logic: FlowLogic, exit_id: str) -> ExitEffect | None:
    try:
        return logic.exit(exit_id)
    except KeyError:
        return None


# --- checks --------------------------------------------------------------------------------


def coverage_call_ids(logic: FlowLogic, targets: Collection[str]) -> tuple[str, ...]:
    """Calls a complete detailed flow lists: those to the coverage targets that can run."""
    wanted = set(targets)
    return tuple(
        call.id
        for call in logic.calls
        if call.target in wanted and call.reach is not Reach.UNREACHABLE
    )


def check_items(
    items: Iterable[FlowItem],
    logic: FlowLogic,
    coverage: Collection[str],
    facts: str,
    *,
    part: Collection[str] | None = None,
) -> list[Violation]:
    """Every way the items disagree with the facts, in rule order.

    `part` holds the ids of the steps a prompt about one part of a large flow asks for: calls
    and EXITs of other parts are then not accepted, and only its own decisions need an item.
    """
    items = list(items)
    found: list[Violation] = []
    earlier: list[tuple[int, CallContext]] = []
    for number, item in enumerate(items, 1):
        found += _references(logic, number, item)
        if part is not None:
            found += _outside(number, item, logic, part)
        calls = [call for call_id in item.calls if (call := _call(logic, call_id)) is not None]
        exits = [step for exit_id in item.exits if (step := _exit(logic, exit_id)) is not None]
        found += _placement(logic, number, item, calls, exits)
        found += _wording(logic, number, item, calls, facts)
        found += _sequence(number, calls, earlier)
        earlier += [(number, call) for call in calls]
    found += [
        Violation(
            FlowRule.R3,
            f"no item lists call {call.id} ({code_span(call.target)}); add it where it runs",
        )
        for call in _left_out_calls(items, logic, coverage, facts, part)
    ]
    found += [
        Violation(
            FlowRule.R4,
            f"no item is about decision {decision.id} ({_branch_name(decision)}); add one",
        )
        for decision in _left_out_decisions(items, logic, facts, part)
    ]
    order = list(FlowRule)
    return sorted(found, key=lambda item: order.index(item.rule))


def _required(facts: str, part: Collection[str] | None) -> set[str]:
    """The ids an answer can be asked about: a step cut from the prompt is not one of them."""
    shown = set(_SHOWN_ID_RE.findall(facts))
    return shown if part is None else shown & set(part)


def _left_out_calls(
    items: Iterable[FlowItem],
    logic: FlowLogic,
    coverage: Collection[str],
    facts: str,
    part: Collection[str] | None,
) -> list[CallContext]:
    required = _required(facts, part)
    listed = {call_id for item in items for call_id in item.calls}
    return [
        logic.call(call_id)
        for call_id in coverage
        if call_id in required and call_id not in listed
    ]


def _left_out_decisions(
    items: Iterable[FlowItem], logic: FlowLogic, facts: str, part: Collection[str] | None
) -> list[Decision]:
    required = _required(facts, part)
    covered = {item.decision for item in items if item.decision}
    covered |= {item.case.split(".", 1)[0] for item in items if item.case}
    return [
        decision
        for decision in significant_decisions(logic, None if part is None else required)
        if decision.id in required and decision.id not in covered
    ]


# --- what an answer leaves out ---------------------------------------------------------------


def complete_items(
    items: Iterable[FlowItem],
    logic: FlowLogic,
    coverage: Collection[str],
    facts: str,
    *,
    say: Callable[[CallContext], str],
    part: Collection[str] | None = None,
) -> tuple[FlowItem, ...]:
    """The items, and one more for every call and decision they leave out, where it runs.

    `say` words a call without the condition of its case, which `item_texts` adds. A call
    between two that one item is about joins that item. The arguments are those of
    `check_items`, which decides whether the result is accepted.
    """
    found = list(items)
    for call in _left_out_calls(found, logic, coverage, facts, part):
        _place(found, logic, call, say(call), (call.id,), ())
    for decision in _left_out_decisions(found, logic, facts, part):
        for case in decision.cases:
            if case.unreachable_rule is not None:
                continue
            for exit_id in case.ends_with:
                step = logic.exit(exit_id)
                _place(found, logic, step, f"{exit_words(logic, step)}.", (), (exit_id,))
            if not case.ends_with:
                for call_id in case.call_ids:
                    call = logic.call(call_id)
                    if call.reach is not Reach.UNREACHABLE:
                        _place(found, logic, call, say(call), (call_id,), ())
    return tuple(found)


def _place(
    items: list[FlowItem],
    logic: FlowLogic,
    step: CallContext | ExitEffect,
    text: str,
    calls: tuple[str, ...],
    exits: tuple[str, ...],
) -> None:
    """Put a step after the last item with a step that runs before it."""
    term = _innermost_case(step)
    case_id = term.case_ids[0] if term is not None else ""
    decision_id = term.decision_id or "" if term is not None else ""
    place = _place_of(logic, step)
    index = 0
    for number, item in enumerate(items, 1):
        if any(before < place for before in _places(logic, item, step)):
            index = number
    if index:
        item = items[index - 1]
        spans = any(after > place for after in _places(logic, item, step))
        if spans and item.case == case_id:
            items[index - 1] = replace(
                item,
                text=f"{_sentence(item.text)} {text}",
                calls=item.calls + calls,
                exits=item.exits + exits,
            )
            return
    items.insert(index, FlowItem(text, decision_id, case_id, calls, exits))


def _place_of(logic: FlowLogic, step: CallContext | ExitEffect) -> float:
    """Where a step runs, on the scale of `CallContext.order`; an EXIT follows the last call
    above it in the file."""
    if isinstance(step, CallContext):
        return step.order
    line = step.source.line or 0
    above = [call.order for call in logic.calls if (call.source.line or 0) < line]
    return max(above, default=-1) + 0.5


def _places(logic: FlowLogic, item: FlowItem, step: CallContext | ExitEffect) -> list[float]:
    """Where the steps of an item run, without those that are alternatives to `step`.

    An item that only names a decision or a case stands just before the calls it is about.
    """
    steps: list[CallContext | ExitEffect] = []
    steps += [call for call_id in item.calls if (call := _call(logic, call_id)) is not None]
    steps += [found for exit_id in item.exits if (found := _exit(logic, exit_id)) is not None]
    if steps:
        return [_place_of(logic, other) for other in steps if not _alternatives(other, step)]
    decision = _decision(logic, item.case.split(".", 1)[0] or item.decision)
    inside = [call_id for case in decision.cases for call_id in case.call_ids] if decision else []
    orders = [logic.call(call_id).order for call_id in inside]
    return [min(orders) - 0.25] if orders else []


def _references(logic: FlowLogic, number: int, item: FlowItem) -> list[Violation]:
    found: list[Violation] = []
    decision = _decision(logic, item.decision)
    if item.decision and decision is None:
        found.append(
            Violation(FlowRule.R1, f"item {number}: {_echo(item.decision)} is not a decision id")
        )
    case = _case(logic, item.case)
    if item.case and case is None:
        found.append(
            Violation(FlowRule.R1, f"item {number}: {_echo(item.case)} is not a case id")
        )
    if case is not None and decision is not None and not _related(logic, decision, case):
        found.append(
            Violation(
                FlowRule.R1, f"item {number}: case {case.id} does not belong to {decision.id}"
            )
        )
    for call_id in item.calls:
        if _call(logic, call_id) is None:
            found.append(Violation(FlowRule.R1, f"item {number}: {_not_a_call(call_id)}"))
    for exit_id in item.exits:
        if _exit(logic, exit_id) is None:
            found.append(Violation(FlowRule.R1, f"item {number}: {exit_id} is not an EXIT id"))
    return found


def _related(logic: FlowLogic, decision: Decision, case: DecisionCase) -> bool:
    """Whether the case is one of the decision's, or one lies inside the other.

    The condition in front of the text comes from the case alone, and R2 places the calls, so
    naming the decision inside the case, or the one around it, states nothing wrong.
    """
    owner = logic.decision(case.id.split(".", 1)[0])
    return (
        owner.id == decision.id
        or any(case.id in term.case_ids for term in _cases_around(decision))
        or any(term.decision_id == decision.id for term in _cases_around(owner))
    )


def _cases_around(decision: Decision) -> list[GuardTerm]:
    return [term for term in decision.guard.terms if term.kind is GuardKind.IN_CASE]


def _outside(
    number: int, item: FlowItem, logic: FlowLogic, part: Collection[str]
) -> list[Violation]:
    """Calls and EXITs that exist but belong to another part of the flow."""
    known = [call_id for call_id in item.calls if _call(logic, call_id) is not None]
    known += [exit_id for exit_id in item.exits if _exit(logic, exit_id) is not None]
    return [
        Violation(
            FlowRule.R1,
            f"item {number}: {step_id} is not a step of this part; leave it out",
        )
        for step_id in known
        if step_id not in part
    ]


def _innermost_case(step: CallContext | ExitEffect) -> GuardTerm | None:
    terms = [term for term in step.guard.terms if term.kind is GuardKind.IN_CASE]
    return terms[-1] if terms else None


def _placement(
    logic: FlowLogic,
    number: int,
    item: FlowItem,
    calls: list[CallContext],
    exits: list[ExitEffect],
) -> list[Violation]:
    found: list[Violation] = []
    case_text = _echo(item.case)
    steps: list[CallContext | ExitEffect] = [*calls, *exits]
    for call in steps:
        term = _innermost_case(call)
        if term is None:
            if item.case:
                found.append(
                    Violation(
                        FlowRule.R2,
                        f"item {number}: {call.id} does not run inside a case, so it does not "
                        f"belong to {case_text}; list it in an item whose case is empty",
                    )
                )
            continue
        if item.case not in term.case_ids:
            cases = " or ".join(term.case_ids)
            when = " or ".join(case_short(logic.case(case_id)) for case_id in term.case_ids)
            found.append(
                Violation(
                    FlowRule.R2,
                    f"item {number}: {call.id} runs only when {term.decision_id} = {when}; "
                    f"list it in an item whose case is {cases}",
                )
            )
    failure = [call.id for call in calls if call.reach is Reach.FAILURE_PATH]
    normal = [call.id for call in calls if call.reach is not Reach.FAILURE_PATH]
    if failure and normal:
        found.append(
            Violation(
                FlowRule.R3,
                f"item {number} mixes calls that run only after a failure "
                f"({', '.join(failure)}) with calls that run otherwise ({', '.join(normal)}); "
                "split it",
            )
        )
    return found


def unknown_values(text: str, facts: str) -> list[str]:
    """Quoted and all-capitals values in *text* that the facts do not contain."""
    found: list[str] = []
    for match in _QUOTED_RE.finditer(text):
        value = match.group(1) or match.group(2) or ""
        if value.strip() and value not in facts:
            found.append(f'"{value}"')
    for match in _CAPS_RE.finditer(text):
        word = match.group(0)
        if word in _CAPS_ALLOWED or re.search(rf"(?<![\w$]){re.escape(word)}(?![\w$])", facts):
            continue
        found.append(word)
    return found


def _wording(
    logic: FlowLogic, number: int, item: FlowItem, calls: list[CallContext], facts: str
) -> list[Violation]:
    text = item.text
    found = [
        Violation(FlowRule.R5, f"item {number} names the value {value}, which is not in the facts")
        for value in unknown_values(text, facts)
    ]
    guarded = [
        call.id
        for call in calls
        if any(term.kind in _CONDITION_GUARDS for term in call.guard.terms)
    ]
    if (guarded or item.case) and _ALWAYS_RE.search(text):
        what = ", ".join(guarded) if guarded else f"the steps of {_echo(item.case)}"
        found.append(
            Violation(
                FlowRule.R6,
                f"item {number} says something always runs, but {what} run only under "
                "conditions; do not say always",
            )
        )
    # Naming a later call that uses a result is fine; naming one that runs only in another
    # case attributes it to the wrong condition.
    listed = {call.target for call in calls}
    for call in logic.calls:
        term = _innermost_case(call)
        if call.target in listed or term is None or item.case in term.case_ids:
            continue
        short = call.target.rsplit(":", 1)[-1]
        named = re.search(rf"(?<![\w.:$/]){re.escape(call.target)}(?![\w$])", text)
        if named or f"`{short}`" in text:
            when = " or ".join(case_short(logic.case(case_id)) for case_id in term.case_ids)
            found.append(
                Violation(
                    FlowRule.R7,
                    f"item {number} names {code_span(call.target)}, but {call.id} runs only "
                    f"when {term.decision_id} = {when}; describe it in its own item",
                )
            )
            listed.add(call.target)
    return found


def _alternatives(
    first: CallContext | ExitEffect, second: CallContext | ExitEffect
) -> bool:
    """Whether the two steps run in different cases of one decision."""
    cases = {
        term.decision_id: set(term.case_ids)
        for term in first.guard.terms
        if term.kind is GuardKind.IN_CASE
    }
    return any(
        term.kind is GuardKind.IN_CASE
        and term.decision_id in cases
        and not cases[term.decision_id] & set(term.case_ids)
        for term in second.guard.terms
    )


def _sequence(
    number: int, calls: list[CallContext], earlier: list[tuple[int, CallContext]]
) -> list[Violation]:
    """R8: the first call of this item that runs before a call an earlier item lists."""
    for call in calls:
        for before_number, before in earlier:
            if call.order < before.order and not _alternatives(call, before):
                return [
                    Violation(
                        FlowRule.R8,
                        f"item {number} lists {call.id} ({code_span(call.target)}), which runs "
                        f"before {before.id} that item {before_number} lists; put the items in "
                        "the order the steps run",
                    )
                ]
    return []


def significant_decisions(
    logic: FlowLogic, among: Collection[str] | None = None
) -> list[Decision]:
    """Decisions whose cases call services that can run, or leave; the first few.

    `among` limits them to the decisions with these ids (one part of a large flow).
    """
    found: list[Decision] = []
    for decision in logic.decisions:
        if among is not None and decision.id not in among:
            continue
        decides = any(
            case.ends_with
            or any(logic.call(call_id).reach is not Reach.UNREACHABLE for call_id in case.call_ids)
            for case in decision.cases
            if case.unreachable_rule is None
        )
        if decides:
            found.append(decision)
        if len(found) >= MAX_SIGNIFICANT:
            break
    return found


def correction_prompt(problems: list[str]) -> str:
    """The corrective request for an answer whose detailed flow does not match the facts."""
    shown = problems[:MAX_VIOLATIONS_SHOWN]
    lines = "\n".join(f"- {item}" for item in shown)
    more = len(problems) - len(shown)
    tail = f"\n- and {more} more" if more else ""
    return (
        "Your detailed_steps do not match the facts:\n"
        f"{lines}{tail}\n"
        "Return the complete JSON again. In detailed_steps, give each item the ids it is about "
        "(decision, case, calls), list every call where it runs, and use only names and values "
        "that appear in the facts."
    )


# --- the prompt ----------------------------------------------------------------------------


def decisions_block(logic: FlowLogic, only: Collection[str] | None = None) -> str:
    """The decisions and their cases with the calls in each, for the model to reference.

    `only` holds the ids shown in a prompt about one part of a large flow: other decisions,
    cases, calls and EXITs are left out.
    """
    if not logic.decisions and not logic.calls:
        return ""
    lines = [
        "decisions (ids for detailed_steps; conditions as written, the tool adds them to the "
        "text):"
    ]
    if only is not None:
        return _part_decisions(logic, only, lines)
    for decision in logic.decisions[:MAX_PROMPT_DECISIONS]:
        head = f"  {decision.id} {_branch_name(decision).removeprefix('the ')}"
        if decision.guard.terms:
            head += f" (only when {guard_text(logic, decision.guard)})"
        lines.append(head + ":")
        for case in decision.cases:
            calls = ", ".join(case.call_ids) or "no calls"
            ends = f"; then {', '.join(case.ends_with)} leaves" if case.ends_with else ""
            never = " (never runs)" if case.unreachable_rule else ""
            lines.append(f"    {case.id} {condition_text(decision, case)}{never}: {calls}{ends}")
        if decision.falls_through:
            text = "    no case matches: nothing runs"
            if decision.missing_fails:
                field = code_span(decision.switch.text()) if decision.switch else "the switch"
                text += f", or the BRANCH fails if {field} is missing"
            lines.append(text)
    hidden = len(logic.decisions) - min(len(logic.decisions), MAX_PROMPT_DECISIONS)
    if hidden:
        lines.append(f"  ... and {hidden} more decision(s)")
    others = [call for call in logic.calls if call.guard.terms and _innermost_case(call) is None]
    if others:
        lines.append("other calls with conditions:")
        for call in others[:MAX_PROMPT_CALL_LINES]:
            when = "never" if call.reach is Reach.UNREACHABLE else guard_text(logic, call.guard)
            lines.append(f"  {call.id} {code_span(call.target)}: {when}")
        hidden = len(others) - min(len(others), MAX_PROMPT_CALL_LINES)
        if hidden:
            lines.append(f"  ... and {hidden} more call(s)")
    return "\n".join(lines)


def _part_decisions(logic: FlowLogic, only: Collection[str], lines: list[str]) -> str:
    """`decisions_block` for the ids one part shows; "" when none of them has a condition."""
    decisions = [item for item in logic.decisions if item.id in only]
    for decision in decisions[:MAX_PROMPT_DECISIONS]:
        head = f"  {decision.id} {_branch_name(decision).removeprefix('the ')}"
        lines.append(f"{head}:")
        shown = [case for case in decision.cases if case.id in only]
        for case in shown:
            calls = ", ".join(item for item in case.call_ids if item in only)
            ends = ", ".join(item for item in case.ends_with if item in only)
            never = " (never runs)" if case.unreachable_rule else ""
            lines.append(
                f"    {case.id} {condition_text(decision, case)}{never}: {calls or 'no calls'}"
                + (f"; then {ends} leaves" if ends else "")
            )
        if len(shown) < len(decision.cases):
            lines.append(
                "    its other cases are in other parts: say nothing about them, nor about no "
                "case matching"
            )
        elif decision.falls_through:
            lines.append("    no case matches: nothing runs")
    others = [
        call
        for call in logic.calls
        if call.id in only and call.guard.terms and _innermost_case(call) is None
    ]
    if others:
        lines.append("other calls with conditions:")
        for call in others[:MAX_PROMPT_CALL_LINES]:
            when = "never" if call.reach is Reach.UNREACHABLE else guard_text(logic, call.guard)
            lines.append(f"  {call.id} {code_span(call.target)}: {when}")
    return "\n".join(lines) if decisions or others else ""


# --- the facts hash ------------------------------------------------------------------------


def logic_json(logic: FlowLogic | None) -> str:
    """The control model as canonical JSON: behaviour only, never rules or their status."""
    if logic is None:
        return "null"

    def terms(items: Iterable[GuardTerm]) -> list[list[object]]:
        return [
            [
                term.kind.value,
                term.decision_id,
                list(term.case_ids),
                list(term.step_ids),
                list(term.exit_ids),
                term.loop_path.text() if term.loop_path is not None else None,
            ]
            for term in items
        ]

    payload = {
        "decisions": [
            {
                "id": decision.id,
                "mode": decision.mode.value,
                "switch": decision.switch.text() if decision.switch is not None else None,
                "guard": terms(decision.guard.terms),
                "falls_through": decision.falls_through,
                "missing_fails": decision.missing_fails,
                "cases": [
                    {
                        "id": case.id,
                        "kind": case.condition.kind.value,
                        "label": case.condition.text,
                        "excludes": list(case.excludes),
                        "never": case.unreachable_rule is not None,
                        "ends": list(case.ends_with),
                        "calls": list(case.call_ids),
                    }
                    for case in decision.cases
                ],
            }
            for decision in logic.decisions
        ],
        "calls": [
            {
                "id": call.id,
                "target": call.target,
                "reach": call.reach.value,
                "guard": terms(call.guard.terms),
            }
            for call in logic.calls
        ],
        "exits": [
            {
                "id": item.id,
                "scope": item.scope.value,
                "signal": item.signal,
                "target": item.target_id,
                "reach": item.reach_id,
            }
            for item in logic.exits
        ],
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
