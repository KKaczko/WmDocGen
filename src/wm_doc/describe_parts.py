"""Describing a large FLOW service part by part, then as a whole.

`describe` sends one prompt per service. For a flow with many calls (`flow_parts.LARGE_CALLS`)
or one that would lose its mappings to fit the context window, that prompt asks too much of a
local model: it skips calls and mixes up conditions. Such a flow is described like this:

1. The tool splits the flow into parts at its own boundaries (`flow_parts`).
2. One request per part, in order. It carries the signature, the part's steps with the ids of
   the control model, what earlier parts do and what earlier calls returned. The answer (a
   heading, a summary and detailed-flow items) passes the same checks as any other answer,
   limited to the part.
3. One request for the whole service, from the parts as described, the callers and the data it
   touches: purpose, usage, main steps, error handling and the Designer comment.

Unless a text is to be short (`--length short`), the summary of a part is a paragraph instead of
one or two sentences, and the prompt says what the services called in the part are for, as far
as there is room.

A part whose answer fails the checks after the retry is written by the tool from the control
model instead, and says so, so one bad answer does not lose the others. Each accepted answer
is cached on its own; a run that failed halfway continues where it stopped.
"""

from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace
from typing import Any

from wm_doc.config import DescribeFieldLimits
from wm_doc.describer import (
    BRIEF_NUM_PREDICT,
    BRIEF_PROMPT_TEMPLATE,
    DEEP_NUM_PREDICT,
    DESCRIBE_SPECS,
    DETAILED_STEPS_INSTRUCTION,
    EXPLAINED_STEPS_INSTRUCTION,
    FLOW_ITEM_SCHEMA,
    NOT_JSON_NOTE,
    AnswerSpec,
    DescribeAnswer,
    DescribeOutcome,
    DetailLevel,
    ModelSession,
    Written,
    call_wordings,
    called_block,
    clean_text,
    narrative_text,
    read_flow_items,
    shorten_answer,
    with_names,
)
from wm_doc.flow_answers import (
    ALL_RULES,
    STANDARD_RULES,
    FlowItem,
    check_items,
    complete_items,
    decisions_block,
    item_texts,
    name_ids,
    readable_problem,
    with_services,
)
from wm_doc.flow_logic import FlowLogic, Reach, code_span
from wm_doc.flow_parts import MAX_PARTS, PART_CHARS, FlowPart, largest_step, split_steps
from wm_doc.glossary import GlossaryNote
from wm_doc.ir import CallType, FlowService
from wm_doc.pseudocode import (
    DETAIL_LADDER,
    FULL_DETAIL,
    CalleeOutputs,
    PseudocodeDetail,
    StepLine,
    service_header,
)
from wm_doc.refresh import short_hash
from wm_doc.render.flow_markdown import plain_guard_text
from wm_doc.render.flow_outline import exit_words, flow_outline, outline_lines, shallow
from wm_doc.service_docs import TOOL_SUMMARY, NarrativePart
from wm_doc.summarizer import CHARS_PER_TOKEN, PROMPT_MARGIN_TOKENS, cut_lines, unknown_names

PART_PROMPT_VERSION = "service-part-prompt.v1"
WHOLE_PROMPT_VERSION = "service-whole-prompt.v1"

MAX_HEADING_CHARS = 80
MAX_LONG_SUMMARY_CHARS = 1_500  # unless `--length short`
MAX_EARLIER_CHARS = 3_000  # summaries of earlier parts in a part's prompt
MAX_RETURNED_CHARS = 2_000  # outputs of earlier calls in a part's prompt
MIN_STEP_CHARS = 1_500
MAX_STRUCTURE_LINES = 60
MAX_TOOL_ACTIONS = 6  # calls in one step the tool writes itself
MAX_PROBLEMS_SHOWN = 8

PART_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "heading": {"type": "string"},
        "summary": {"type": "string"},
        "detailed_steps": {"type": "array", "items": FLOW_ITEM_SCHEMA},
    },
    "required": ["heading", "summary", "detailed_steps"],
    "additionalProperties": False,
}
PART_PROMPT_TEMPLATE = (
    "Facts:\n```\n{facts}\n```\n"
    "This service is large, so it is described part by part. Describe only the steps of this "
    "part. Earlier parts and lines marked `(around this part)` are context: do not describe "
    "them again.\n"
    "Return JSON with these fields, in English:\n"
    "- heading: two to six words saying what this part does, without a number.\n"
    "- summary: one or two sentences saying what this part does and which of its results later "
    "steps can use. Start with a verb.\n"
    + DETAILED_STEPS_INSTRUCTION.replace("the whole flow", "the steps of this part").rstrip()
)
_SHORT_SUMMARY = (
    "- summary: one or two sentences saying what this part does and which of its results later "
    "steps can use. Start with a verb.\n"
)
_LONG_SUMMARY = (
    "- summary: a paragraph of three to six sentences on what this part does: which data it "
    "works on and where that comes from, what the called services do with it, what the "
    "conditions lead to, and which results later steps can use. The first sentence must say on "
    "its own what the part does; start it with a verb.\n"
)
FULL_PART_PROMPT_TEMPLATE = PART_PROMPT_TEMPLATE.replace(_SHORT_SUMMARY, _LONG_SUMMARY).replace(
    DETAILED_STEPS_INSTRUCTION.replace("the whole flow", "the steps of this part").rstrip(),
    EXPLAINED_STEPS_INSTRUCTION.replace("the whole flow", "the steps of this part").rstrip(),
)
WHOLE_PROMPT_TEMPLATE = BRIEF_PROMPT_TEMPLATE.replace(
    "Return JSON with",
    "This service is large: its steps were described part by part, and the facts contain those "
    "descriptions instead of pseudo-code.\nReturn JSON with",
    1,
)

_PART_NUMBER_RE = re.compile(r"^part\s+\d+\s*[:.\-]*\s*", re.IGNORECASE)


@dataclass(frozen=True)
class PartsJob:
    """What `describe` knows about the service, and the options of the run."""

    service: FlowService
    logic: FlowLogic
    coverage: tuple[str, ...]  # ids of the calls a detailed flow must list
    step_lines: Callable[[PseudocodeDetail], list[StepLine]]
    callee_outputs: CalleeOutputs
    callee_note: Callable[[str], str | None]  # what a called service is for, in one sentence
    facts_text: str  # usage and data effects
    readable: str  # the facts without ids (see `flow_answers.name_ids`)
    glossary: GlossaryNote
    system: str
    detail: DetailLevel
    limits: DescribeFieldLimits
    keep_unverified: bool
    ask_again: bool  # see `AnswerSpec.ask`
    # What the description of a called service says; None for a short text.
    called: Callable[[str], str] | None = None

    @property
    def full(self) -> bool:
        """A paragraph per part, and calls that are explained."""
        return self.called is not None

    @property
    def part_template(self) -> str:
        return FULL_PART_PROMPT_TEMPLATE if self.full else PART_PROMPT_TEMPLATE


@dataclass(frozen=True)
class PartsPlan:
    head: str  # name, developer description and signature
    lines: tuple[StepLine, ...]
    parts: tuple[FlowPart, ...]
    budget: int  # characters of facts in a part's prompt
    shortened: bool


@dataclass(frozen=True)
class PartAnswer:
    heading: str
    summary: str
    items: tuple[FlowItem, ...]


@dataclass
class _Progress:
    """The parts written so far and what is known to be wrong with them."""

    parts: list[NarrativePart]
    context: list[str]  # one line per part for later prompts
    unverified: list[str]
    unverified_flow: list[str]
    by_tool: int = 0
    all_cached: bool = True
    reason: str = ""  # why the last refused part was refused


def _part_from_payload(payload: Any) -> PartAnswer | None:
    if not isinstance(payload, dict):
        return None
    heading, summary = payload.get("heading"), payload.get("summary")
    items = read_flow_items(payload.get("detailed_steps"))
    if not isinstance(heading, str) or not isinstance(summary, str):
        return None
    if not items and not summary.strip():
        return None
    heading = _PART_NUMBER_RE.sub("", heading.strip().lstrip("#").strip())
    return PartAnswer(clean_text(heading, None), clean_text(summary, None), items)


def _part_payload(answer: PartAnswer) -> dict[str, Any]:
    return {
        "heading": answer.heading,
        "summary": answer.summary,
        "detailed_steps": [
            {
                "text": item.text,
                "decision": item.decision,
                "case": item.case,
                "calls": [*item.calls, *item.exits],
            }
            for item in answer.items
        ],
    }


def _part_text(answer: PartAnswer) -> str:
    return "\n".join([answer.heading, answer.summary, *(item.text for item in answer.items)])


def part_spec(detail: DetailLevel) -> AnswerSpec[PartAnswer]:
    return AnswerSpec(
        prompt_version=f"{PART_PROMPT_VERSION}-{detail.value}",
        schema=PART_SCHEMA,
        num_predict=DESCRIBE_SPECS[detail].num_predict,
        from_payload=_part_from_payload,
        to_payload=_part_payload,
        text_of=_part_text,
    )


def whole_spec(detail: DetailLevel) -> AnswerSpec[DescribeAnswer]:
    return replace(
        DESCRIBE_SPECS[DetailLevel.BRIEF],
        prompt_version=f"{WHOLE_PROMPT_VERSION}-{detail.value}",
        # Reasoning tokens count against the answer budget.
        num_predict=DEEP_NUM_PREDICT if detail is DetailLevel.DEEP else BRIEF_NUM_PREDICT,
    )


def parts_prompt_hash(detail: DetailLevel, system: str, *, full: bool) -> str:
    """What the requests for a large service say besides the facts; see `refresh.Recipe`."""
    template = FULL_PART_PROMPT_TEMPLATE if full else PART_PROMPT_TEMPLATE
    part = part_spec(detail).prompt_hash(system, template)
    return short_hash(part, whole_spec(detail).prompt_hash(system, WHOLE_PROMPT_TEMPLATE))


# --- the plan ------------------------------------------------------------------------------


def plan_parts(job: PartsJob, num_ctx: int) -> PartsPlan | None:
    """How to split the flow, or None when it makes a single part."""
    budget = _budget(job, num_ctx, part_spec(job.detail).num_predict, job.part_template)
    head = cut_lines("\n".join(service_header(job.service)), max(budget // 6, 600))
    decisions = min(len(decisions_block(job.logic)), budget // 5)
    reserved = len(head) + _earlier_chars(budget) + _returned_chars(budget) + decisions
    max_chars = min(max(budget - reserved, MIN_STEP_CHARS), PART_CHARS)
    coverage = frozenset(job.coverage)
    lines: list[StepLine] = []
    parts: tuple[FlowPart, ...] = ()
    detail = FULL_DETAIL
    for detail in DETAIL_LADDER:
        lines = job.step_lines(detail)
        if not lines:
            return None
        parts = split_steps(lines, coverage, max_chars)
        if largest_step(lines) <= max_chars and len(parts) <= MAX_PARTS:
            break
    if len(parts) < 2:
        return None
    return PartsPlan(head, tuple(lines), parts, budget, detail is not FULL_DETAIL)


def _budget(job: PartsJob, num_ctx: int, num_predict: int, template: str) -> int:
    overhead = len(job.system) + len(template) + len(job.glossary.text)
    tokens = num_ctx - num_predict - PROMPT_MARGIN_TOKENS
    return max(tokens * CHARS_PER_TOKEN - overhead, 1000)


def _earlier_chars(budget: int) -> int:
    return min(MAX_EARLIER_CHARS, budget // 6)


def _returned_chars(budget: int) -> int:
    return min(MAX_RETURNED_CHARS, budget // 8)


# --- the run -------------------------------------------------------------------------------


def write_in_parts(job: PartsJob, plan: PartsPlan, session: ModelSession) -> Written:
    """Ask for every part and then for the whole; see the module description."""
    started = time.perf_counter()
    done = _Progress([], [], [], [])
    seconds: float | None = None
    total = len(plan.parts)
    note = ""
    for number, part in enumerate(plan.parts, 1):
        outcome, note = _write_part(job, plan, session, done, number, part)
        if outcome is DescribeOutcome.FAILED:
            seconds = time.perf_counter() - started
            return Written(None, outcome, f"part {number} of {total}: {note}", True, seconds)
        if outcome is DescribeOutcome.PLANNED:
            # Later prompts carry what this part says, so they are new questions too.
            return Written(
                None,
                outcome,
                "",
                plan.shortened,
                None,
                requests=total + 1,
                planned=total - number + 2,
            )
    if done.by_tool == total:
        before = done.all_cached
        return Written(
            None,
            DescribeOutcome.REJECTED_BEFORE if before else DescribeOutcome.REJECTED,
            note,
            plan.shortened,
            None if before else time.perf_counter() - started,
            reason=done.reason,
            requests=total + 1,
        )

    spec = whole_spec(job.detail)
    budget = _budget(job, session.num_ctx, spec.num_predict, WHOLE_PROMPT_TEMPLATE)
    text, cut = _whole_facts(job, done, budget)
    facts = job.glossary.after(text)
    answer, cached, (outcome, note, reason) = spec.ask(
        session,
        _messages(job, WHOLE_PROMPT_TEMPLATE, facts),
        facts,
        keep_unverified=job.keep_unverified,
        ask_again=job.ask_again,
    )
    done.all_cached = done.all_cached and cached
    seconds = None if done.all_cached else time.perf_counter() - started
    shortened = plan.shortened or cut
    if answer is None:
        planned = 1 if outcome is DescribeOutcome.PLANNED else 0
        return Written(
            None,
            outcome,
            note,
            shortened,
            seconds,
            reason=reason,
            requests=total + 1,
            planned=planned,
        )
    if outcome is DescribeOutcome.UNVERIFIED:
        done.unverified += unknown_names(narrative_text(answer.narrative), facts)
    answer = shorten_answer(with_names(answer, _namer(job)), job.limits)
    narrative = replace(answer.narrative, detailed_steps=(), parts=tuple(done.parts))
    with session.lock:
        session.stats.in_parts += 1
        session.stats.parts += total
        session.stats.parts_by_tool += done.by_tool
    if done.unverified or done.unverified_flow:
        outcome = DescribeOutcome.UNVERIFIED
        note = note or f"{total} parts: some do not match the facts"
    else:
        outcome = DescribeOutcome.CACHED if done.all_cached else DescribeOutcome.GENERATED
        note = f"{total} parts" + (f", {done.by_tool} written by the tool" if done.by_tool else "")
    return Written(
        narrative,
        outcome,
        note,
        shortened,
        seconds,
        tuple(dict.fromkeys(done.unverified)),
        tuple(done.unverified_flow[:MAX_PROBLEMS_SHOWN]),
        reason or done.reason,
        requests=total + 1,
        by_tool=done.by_tool,
    )


def _write_part(
    job: PartsJob,
    plan: PartsPlan,
    session: ModelSession,
    done: _Progress,
    number: int,
    part: FlowPart,
) -> tuple[DescribeOutcome, str]:
    """Add one part to `done`, unless the provider failed (FAILED) or a dry run stops (PLANNED)."""
    facts = job.glossary.after(_part_facts(job, plan, done, number, part))
    enforced = STANDARD_RULES if job.detail is DetailLevel.STANDARD else ALL_RULES
    name = _namer(job)

    def problems(answer: PartAnswer) -> list[str]:
        found = check_items(answer.items, job.logic, job.coverage, facts, part=part.refs)
        return [item.message for item in found if item.rule in enforced]

    def completed(answer: PartAnswer) -> Iterator[PartAnswer]:
        for say in call_wordings(job.logic, job.callee_note):
            items = complete_items(
                answer.items, job.logic, job.coverage, facts, say=say, part=part.refs
            )
            yield replace(answer, items=items)

    answer, cached, (outcome, note, reason) = part_spec(job.detail).ask(
        session,
        _messages(job, job.part_template, facts),
        facts,
        keep_unverified=job.keep_unverified,
        ask_again=job.ask_again,
        check=problems,
        flow_retries=1 if job.detail is DetailLevel.THOROUGH else 0,
        complete=completed,
    )
    done.all_cached = done.all_cached and cached
    done.reason = reason or done.reason
    note = name(note)
    if outcome is DescribeOutcome.PLANNED:
        return outcome, note
    if answer is None:
        if outcome is DescribeOutcome.FAILED and note != NOT_JSON_NOTE:
            return outcome, note
        done.by_tool += 1
        done.parts.append(NarrativePart("", TOOL_SUMMARY, tool_steps(job, part)))
        done.context.append(f"  part {number}: calls {_called(job.logic, part)}")
        return DescribeOutcome.REJECTED, note
    wrong: list[str] = []
    if outcome is DescribeOutcome.UNVERIFIED:
        done.unverified += unknown_names(_part_text(answer), facts)
        wrong = [readable_problem(text, job.logic, job.readable) for text in problems(answer)]
        done.unverified_flow += [f"part {number}, {text}" for text in wrong]
    limit = job.limits.limit("detailedStep")
    items = [
        with_services(replace(item, text=clean_text(name(item.text), limit)), job.logic)
        for item in answer.items
        if wrong or not _about_other_parts(item, job.logic, part)
    ]
    heading = clean_text(name(answer.heading), MAX_HEADING_CHARS)
    # Later prompts always get the short form, so that more of the earlier parts fit.
    summary = clean_text(name(answer.summary), job.limits.limit("purpose"))
    text = clean_text(name(answer.summary), MAX_LONG_SUMMARY_CHARS) if job.full else summary
    steps = item_texts(items, job.logic, join=not wrong)
    done.parts.append(NarrativePart(heading, text, steps))
    done.context.append(f"  part {number}, {heading or 'next steps'}: {summary}")
    return outcome, note


def _about_other_parts(item: FlowItem, logic: FlowLogic, part: FlowPart) -> bool:
    """An item on a BRANCH as a whole when only some of its cases are in this part.

    It names no case and no call, so all it can say is about cases the model has not seen.
    """
    if not item.decision or item.case or item.calls or item.exits:
        return False
    return any(
        case.id not in part.shown
        for decision in logic.decisions
        if decision.id == item.decision
        for case in decision.cases
    )


def _namer(job: PartsJob) -> Callable[[str], str]:
    return lambda text: name_ids(text, job.logic, job.readable)


def _messages(job: PartsJob, template: str, facts: str) -> list[dict[str, str]]:
    return [
        {"role": "system", "content": job.system},
        {"role": "user", "content": template.format(facts=facts)},
    ]


# --- the facts -----------------------------------------------------------------------------


def _part_facts(
    job: PartsJob, plan: PartsPlan, done: _Progress, number: int, part: FlowPart
) -> str:
    before = [plan.head, f"its steps are described in {len(plan.parts)} parts"]
    earlier = _latest(done.context, _earlier_chars(plan.budget))
    if earlier:
        before += ["earlier parts:", *earlier]
    returned = _latest(_returned(job, plan, part), _returned_chars(plan.budget))
    if returned:
        before += ["returned by calls of earlier parts (now in the pipeline):", *returned]
    before.append(f"steps of part {number}:")
    decisions = decisions_block(job.logic, part.shown)
    fixed = sum(len(line) + 1 for line in before) + len(decisions) + 1
    steps = cut_lines(part.text(), max(plan.budget - fixed, MIN_STEP_CHARS))
    lines = [*before, steps, *([decisions] if decisions else [])]
    if job.called is not None:
        room = plan.budget - sum(len(line) + 1 for line in lines)
        block = called_block([line.target for line in part.lines if line.target], job.called, room)
        lines += [block] if block else []
    return "\n".join(lines)


def _latest(lines: list[str], limit: int) -> list[str]:
    """The last lines that fit in `limit` characters, in their order."""
    kept: list[str] = []
    for line in reversed(lines):
        limit -= len(line) + 1
        if limit < 0:
            break
        kept.append(line)
    return kept[::-1]


def _returned(job: PartsJob, plan: PartsPlan, part: FlowPart) -> list[str]:
    """What the services called before this part declare to return, one line per service."""
    found: dict[str, str] = {}
    for line in plan.lines[: part.start]:
        outputs = job.callee_outputs(line.target) if line.target else None
        if line.target and outputs:
            found.pop(line.target, None)  # the last call of a service counts
            found[line.target] = f"  {line.target}: {outputs}"
    return list(found.values())


def _whole_facts(job: PartsJob, done: _Progress, budget: int) -> tuple[str, bool]:
    """The service from its described parts; without their steps when those do not fit."""
    head = ["\n".join(service_header(job.service)), job.facts_text]
    outline = flow_outline(job.service, job.logic)
    if outline is not None:
        structure = outline_lines(shallow(outline.steps, 2))
        hidden = len(structure) - MAX_STRUCTURE_LINES
        head.append("structure of the flow:")
        head += [f"  {line}" for line in structure[:MAX_STRUCTURE_LINES]]
        if hidden > 0:
            head.append(f"  ... and {hidden} more line(s)")
    text = ""
    for with_steps in (True, False):
        lines = [*head, "the flow, part by part:"]
        for number, part in enumerate(done.parts, 1):
            summary = "" if part.summary == TOOL_SUMMARY else part.summary
            title = f"  part {number}" + (f", {part.heading}" if part.heading else "")
            lines.append(f"{title}: {summary}".rstrip())
            if with_steps or not summary:
                lines += [f"    - {step}" for step in part.steps]
        text = "\n".join(lines)
        if len(text) <= budget:
            return text, not with_steps
    return cut_lines(text, budget), True


# --- parts the tool writes -------------------------------------------------------------------


def tool_steps(job: PartsJob, part: FlowPart) -> tuple[str, ...]:
    """The calls and EXITs of a part in words, with the conditions they run under."""
    logic = job.logic
    calls = {call.id: call for call in logic.calls if call.reach is not Reach.UNREACHABLE}
    exits = {item.id: item for item in logic.exits}
    refs = [line.ref for line in part.lines if line.ref in calls or line.ref in exits]
    wanted = [ref for ref in refs if ref in exits or ref in job.coverage] or refs
    steps: list[tuple[str, list[str]]] = []
    for ref in wanted:
        if ref in calls:
            call = calls[ref]
            verb = "maps data with" if call.call_type is CallType.MAPINVOKE else "calls"
            when, action = plain_guard_text(logic, call.guard), f"{verb} {code_span(call.target)}"
        elif ref in exits:
            words = exit_words(logic, exits[ref])
            when = plain_guard_text(logic, exits[ref].guard)
            action = words[:1].lower() + words[1:]
        else:
            continue
        if steps and steps[-1][0] == when and len(steps[-1][1]) < MAX_TOOL_ACTIONS:
            steps[-1][1].append(action)
        else:
            steps.append((when, [action]))
    found = []
    for when, actions in steps:
        text = ", then ".join(actions)
        found.append(_capital(f"{when}: {text}." if when else f"{text}."))
    return tuple(found)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _called(logic: FlowLogic, part: FlowPart) -> str:
    targets = dict.fromkeys(call.target for call in logic.calls if call.id in part.refs)
    shown = [code_span(target) for target in list(targets)[:MAX_TOOL_ACTIONS]]
    more = len(targets) - len(shown)
    return (", ".join(shown) or "no service") + (f" and {more} more" if more else "")

