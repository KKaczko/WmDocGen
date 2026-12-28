"""Describing an entry point that runs many services: chapter by chapter, then as a whole.

One prompt with everything a large entry point does would get a short, general answer, so
`entrypoints` asks like this:

1. One question per chapter of the call tree (`entry_tree`), in order. It carries the chapter's
   calls, decisions, effects and error handling, what the descriptions of the called services say
   (purpose, data, main steps), and what earlier chapters do. The answer is a heading, a summary,
   one to three paragraphs and a text for each decision.
2. One question for the whole, from the chapters as described: purpose, what comes in, the systems
   and what happens on a failure.

The tool puts the text together. "What happens" has one line per chapter, made of its heading and
summary. A call the model did not mention is added to its chapter. A chapter whose answer fails
the checks after the correction is written from the facts and says so; the others stay. Each
accepted answer is cached on its own, so an interrupted run continues where it stopped.
"""

from __future__ import annotations

import re
import time
from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from wm_doc.describer import (
    NOT_JSON_NOTE,
    AnswerSpec,
    DescribeOutcome,
    ModelSession,
    Written,
    clean_text,
)
from wm_doc.drafting import MAX_UNVERIFIED_SHOWN, budget_chars
from wm_doc.entry_tree import Chapter, EntryTree
from wm_doc.entrypoint_docs import (
    ENTRY_FIELD_LIMITS,
    ENTRY_SCHEMA,
    comes_in_text,
    decision_text,
    entry_correction,
    errors_text,
    read_decisions,
    systems_text,
    text_problems,
)
from wm_doc.entrypoints import FactLine, purpose_note
from wm_doc.glossary import GlossaryNote
from wm_doc.refresh import short_hash
from wm_doc.service_docs import TOOL_SUMMARY, ServiceDoc
from wm_doc.summarizer import cut_lines, unknown_names

CHAPTER_PROMPT_VERSION = "entrypoint-part-prompt.v1"
WHOLE_PROMPT_VERSION = "entrypoint-whole-prompt.v1"
CHAPTER_NUM_PREDICT = 3072
WHOLE_NUM_PREDICT = 2048

MAX_HEADING_CHARS = 80
MAX_SUMMARY_CHARS = 400
MAX_PARAGRAPH_CHARS = 1_500
MAX_EARLIER_CHARS = 3_000  # summaries of earlier chapters in a chapter's prompt
MAX_CHAPTER_EFFECTS = 40
MAX_NAMED = 6  # services in one line the tool writes
AROUND = "  (around this part)"
# How much of a called service's description a chapter's prompt quotes, in characters: what it
# does to data, its main steps, and whether its purpose. The first that fits is used.
CONTEXT_LADDER = ((500, 1_000, True), (300, 400, True), (200, 0, True), (0, 0, True), (0, 0, False))
# The same for the whole: the text of the chapters or only their summaries, and the effects.
WHOLE_LADDER = ((True, 40), (False, 40), (False, 15))

_DECISION_SCHEMA = ENTRY_SCHEMA["properties"]["decisions"]
CHAPTER_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "heading": {"type": "string"},
        "summary": {"type": "string"},
        "text": {"type": "array", "items": {"type": "string"}},
        "decisions": _DECISION_SCHEMA,
    },
    "required": ["heading", "summary", "text", "decisions"],
}
CHAPTER_PROMPT_TEMPLATE = (
    "Facts about one part of what happens at an entry point:\n```\n{facts}\n```\n"
    "This entry point runs many services, so it is described part by part. Describe only what "
    "runs in this part. Earlier parts and lines marked `(around this part)` are context: do not "
    "describe them again.\n"
    "Return JSON with these fields, in English:\n"
    "- heading: two to six words saying what this part does, without a number.\n"
    "- summary: one sentence saying what this part does and earlier parts do not. Start with a "
    "verb.\n"
    "- text: a list of one to three paragraphs on what happens in this part, in the order of the "
    "facts: what each called service does, with which data, and what comes of it. Name every "
    "service. Say when something runs only under a condition. What the cases of a numbered "
    "decision lead to belongs in `decisions`, not here.\n"
    "- decisions: one item for each numbered decision in the facts, with its number and one to "
    "three sentences on what each case leads to; an empty list when there are none."
)
WHOLE_FIELDS = ("purpose", "comes_in", "systems", "errors")
WHOLE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {name: {"type": "string"} for name in WHOLE_FIELDS},
    "required": list(WHOLE_FIELDS),
}
WHOLE_PROMPT_TEMPLATE = (
    "Facts about one entry point:\n```\n{facts}\n```\n"
    "This entry point runs many services. What happens was described part by part, and the facts "
    "contain those descriptions.\n"
    "Return JSON with these fields, in English:\n"
    "- purpose: one to three sentences on what this entry point is for: what arrives and what "
    "comes of it. The first sentence must say this on its own.\n"
    "- comes_in: one to three sentences on how the work arrives and which data it brings.\n"
    "- systems: one to five sentences on the data and systems that are read, changed or "
    "called.\n"
    "- errors: one to four sentences on what happens when something fails, and which services "
    "show no error handling."
)

_PART_NUMBER_RE = re.compile(r"^part\s+\d+\s*[:.\-]*\s*", re.IGNORECASE)
_SERVICE_NAME_RE = re.compile(r"[\w$]+(?:\.[\w$]+)*(?::[\w$]+)?")


@dataclass(frozen=True)
class ChapterAnswer:
    heading: str
    summary: str
    text: tuple[str, ...]
    decisions: tuple[tuple[int, str], ...]


@dataclass(frozen=True)
class WholeAnswer:
    purpose: str
    comes_in: str
    systems: str
    errors: str


@dataclass(frozen=True)
class ChapterText:
    heading: str
    summary: str  # its line under "What happens"
    paragraphs: tuple[str, ...]
    steps: tuple[str, ...]  # written by the tool instead of paragraphs
    decisions: tuple[str, ...]

    def markdown(self, number: int) -> str:
        heading = f"### Part {number}" + (f": {self.heading}" if self.heading else "")
        steps = "\n".join(f"{index}. {step}" for index, step in enumerate(self.steps, 1))
        decisions = "\n".join(f"- {item}" for item in self.decisions)
        return "\n\n".join(filter(None, [heading, *self.paragraphs, steps, decisions]))


@dataclass(frozen=True)
class LongNarrative:
    """The text of the file. Its decisions stand in the chapters that take them."""

    purpose: str
    comes_in: str
    chapters: tuple[ChapterText, ...]
    systems: str
    errors: str

    def markdown(self) -> str:
        steps = "\n".join(
            f"{number}. " + (f"{item.heading}: " if item.heading else "") + item.summary
            for number, item in enumerate(self.chapters, 1)
        )
        flow = "\n\n".join(item.markdown(number) for number, item in enumerate(self.chapters, 1))
        return (
            f"## Purpose\n\n{self.purpose}\n\n"
            f"## What comes in\n\n{self.comes_in}\n\n"
            f"## What happens\n\n{steps}\n\n"
            f"## Detailed flow\n\n{flow}\n\n"
            f"## Systems and data\n\n{self.systems}\n\n"
            f"## When something fails\n\n{self.errors}\n"
        )


# --- the answers ---------------------------------------------------------------------------


def _chapter_from_payload(payload: Any) -> ChapterAnswer | None:
    if not isinstance(payload, dict):
        return None
    heading, summary, text = (payload.get(name) for name in ("heading", "summary", "text"))
    decisions = read_decisions(payload.get("decisions"))
    if isinstance(text, str):
        text = text.split("\n\n")
    if not isinstance(heading, str) or not isinstance(summary, str) or not isinstance(text, list):
        return None
    paragraphs = tuple(
        cleaned
        for item in text
        if isinstance(item, str) and (cleaned := clean_text(item, MAX_PARAGRAPH_CHARS))
    )
    if decisions is None or not paragraphs:
        return None
    heading = _PART_NUMBER_RE.sub("", heading.strip().lstrip("#").strip())
    return ChapterAnswer(
        clean_text(heading, MAX_HEADING_CHARS).rstrip(":"),
        clean_text(summary, MAX_SUMMARY_CHARS),
        paragraphs,
        decisions,
    )


def _chapter_payload(answer: ChapterAnswer) -> dict[str, Any]:
    return {
        "heading": answer.heading,
        "summary": answer.summary,
        "text": list(answer.text),
        "decisions": [{"decision": number, "text": text} for number, text in answer.decisions],
    }


def _chapter_text(answer: ChapterAnswer) -> str:
    decisions = (text for _number, text in answer.decisions)
    return "\n".join([answer.heading, answer.summary, *answer.text, *decisions])


def _whole_from_payload(payload: Any) -> WholeAnswer | None:
    if not isinstance(payload, dict):
        return None
    texts = [payload.get(name) for name in WHOLE_FIELDS]
    cleaned = [
        clean_text(text, ENTRY_FIELD_LIMITS[name])
        for name, text in zip(WHOLE_FIELDS, texts, strict=True)
        if isinstance(text, str)
    ]
    if len(cleaned) < len(WHOLE_FIELDS) or not cleaned[0]:
        return None
    return WholeAnswer(*cleaned)


def _whole_payload(answer: WholeAnswer) -> dict[str, Any]:
    return {name: getattr(answer, name) for name in WHOLE_FIELDS}


CHAPTER_SPEC: AnswerSpec[ChapterAnswer] = AnswerSpec(
    prompt_version=CHAPTER_PROMPT_VERSION,
    schema=CHAPTER_SCHEMA,
    num_predict=CHAPTER_NUM_PREDICT,
    from_payload=_chapter_from_payload,
    to_payload=_chapter_payload,
    text_of=_chapter_text,
    problem_note="the text does not match the facts",
    correction=entry_correction,
)
WHOLE_SPEC: AnswerSpec[WholeAnswer] = AnswerSpec(
    prompt_version=WHOLE_PROMPT_VERSION,
    schema=WHOLE_SCHEMA,
    num_predict=WHOLE_NUM_PREDICT,
    from_payload=_whole_from_payload,
    to_payload=_whole_payload,
    text_of=lambda answer: "\n".join(_whole_payload(answer).values()),
    problem_note="the text does not match the facts",
    correction=entry_correction,
)


# --- the run -------------------------------------------------------------------------------


@dataclass
class _Progress:
    """The chapters written so far, and what is known to be wrong with them."""

    chapters: list[ChapterText]
    context: list[str]  # one line per chapter for later prompts
    unverified: list[str]
    wrong: list[str]
    by_tool: int = 0
    all_cached: bool = True
    shortened: bool = False
    note: str = ""  # about the last refused chapter
    reason: str = ""


@dataclass(frozen=True)
class ChaptersJob:
    """A long text about one entry point: how `write_draft` has it written."""

    tree: EntryTree
    called: Mapping[str, ServiceDoc]  # descriptions of services that may serve as context
    glossary: GlossaryNote
    system: str

    @property
    def prompts(self) -> str:
        return short_hash(
            CHAPTER_SPEC.prompt_hash(self.system, CHAPTER_PROMPT_TEMPLATE),
            WHOLE_SPEC.prompt_hash(self.system, WHOLE_PROMPT_TEMPLATE),
        )

    def write(self, session: ModelSession, keep_unverified: bool, ask_again: bool) -> Written:
        """Ask for every chapter and then for the whole; see the module description."""
        started = time.perf_counter()
        done = _Progress([], [], [], [])
        total = len(self.tree.chapters)
        for chapter in self.tree.chapters:
            outcome, note = self._chapter(chapter, session, done, keep_unverified, ask_again)
            if outcome is DescribeOutcome.FAILED:
                note = f"part {chapter.number} of {total}: {note}"
                return self._result(None, outcome, note, done, started)
            if outcome is DescribeOutcome.PLANNED:
                # Later prompts carry what this chapter says, so they are new questions too.
                planned = total - chapter.number + 2
                return self._result(None, outcome, "", done, started, planned=planned)
        if done.by_tool == total:
            outcome = (
                DescribeOutcome.REJECTED_BEFORE if done.all_cached else DescribeOutcome.REJECTED
            )
            return self._result(None, outcome, done.note, done, started)

        facts = self._whole_facts(
            done, self._budget(session, WHOLE_NUM_PREDICT, WHOLE_PROMPT_TEMPLATE)
        )
        answer, cached, (outcome, note, reason) = WHOLE_SPEC.ask(
            session,
            self._messages(WHOLE_PROMPT_TEMPLATE, facts),
            facts,
            keep_unverified=keep_unverified,
            ask_again=ask_again,
            check=lambda answer: text_problems(WHOLE_SPEC.text_of(answer), facts),
        )
        done.all_cached = done.all_cached and cached
        done.reason = reason or done.reason
        if answer is None:
            planned = int(outcome is DescribeOutcome.PLANNED)
            return self._result(None, outcome, note, done, started, planned=planned)
        if outcome is DescribeOutcome.UNVERIFIED:
            text = WHOLE_SPEC.text_of(answer)
            done.unverified += unknown_names(text, facts)
            done.wrong += text_problems(text, facts)
        about = self.tree.facts
        narrative = LongNarrative(
            purpose=answer.purpose,
            comes_in=comes_in_text(answer.comes_in, about),
            chapters=tuple(done.chapters),
            systems=systems_text(answer.systems, about),
            errors=errors_text(answer.errors, about),
        )
        with session.lock:
            session.stats.in_parts += 1
            session.stats.parts += total
            session.stats.parts_by_tool += done.by_tool
        if done.unverified or done.wrong:
            outcome = DescribeOutcome.UNVERIFIED
            note = note or f"{total} parts: some do not match the facts"
        else:
            outcome = DescribeOutcome.CACHED if done.all_cached else DescribeOutcome.GENERATED
            by_tool = f", {done.by_tool} written by the tool" if done.by_tool else ""
            note = f"{total} parts{by_tool}"
        return self._result(narrative, outcome, note, done, started)

    def _result(
        self,
        narrative: LongNarrative | None,
        outcome: DescribeOutcome,
        note: str,
        done: _Progress,
        started: float,
        *,
        planned: int = 0,
    ) -> Written:
        return Written(
            narrative,
            outcome,
            note,
            done.shortened,
            None if done.all_cached else time.perf_counter() - started,
            tuple(dict.fromkeys(done.unverified)),
            tuple(done.wrong[:MAX_UNVERIFIED_SHOWN]),
            done.reason,
            requests=len(self.tree.chapters) + 1,
            planned=planned,
            by_tool=done.by_tool,
        )

    def _chapter(
        self,
        chapter: Chapter,
        session: ModelSession,
        done: _Progress,
        keep_unverified: bool,
        ask_again: bool,
    ) -> tuple[DescribeOutcome, str]:
        """Add one chapter to `done`, unless the provider failed or a dry run stops here."""
        budget = self._budget(session, CHAPTER_NUM_PREDICT, CHAPTER_PROMPT_TEMPLATE)
        facts = self._chapter_facts(chapter, done, budget)

        def problems(answer: ChapterAnswer) -> list[str]:
            return _chapter_problems(answer, chapter, facts)

        session.count_glossary(self.glossary)
        answer, cached, (outcome, note, reason) = CHAPTER_SPEC.ask(
            session,
            self._messages(CHAPTER_PROMPT_TEMPLATE, facts),
            facts,
            keep_unverified=keep_unverified,
            ask_again=ask_again,
            check=problems,
        )
        done.all_cached = done.all_cached and cached
        done.reason = reason or done.reason
        if outcome is DescribeOutcome.PLANNED or (
            outcome is DescribeOutcome.FAILED and note != NOT_JSON_NOTE
        ):
            return outcome, note
        if answer is None:
            done.by_tool += 1
            done.note = note
            text = tool_chapter(chapter)
        else:
            text = model_chapter(answer, chapter)
        if answer is not None and outcome is DescribeOutcome.UNVERIFIED:
            done.unverified += unknown_names(_chapter_text(answer), facts)
            done.wrong += [f"part {chapter.number}, {item}" for item in problems(answer)]
        done.chapters.append(text)
        title = f"part {chapter.number}" + (f", {text.heading}" if text.heading else "")
        done.context.append(f"- {title}: {text.summary}")
        return DescribeOutcome.GENERATED, ""

    def _budget(self, session: ModelSession, num_predict: int, template: str) -> int:
        overhead = len(self.system) + len(template) + len(self.glossary.text)
        return budget_chars(session.num_ctx, num_predict, overhead)

    def _messages(self, template: str, facts: str) -> list[dict[str, str]]:
        return [
            {"role": "system", "content": self.system},
            {"role": "user", "content": template.format(facts=facts)},
        ]

    # what a question carries ---------------------------------------------------------------

    def _chapter_facts(self, chapter: Chapter, done: _Progress, budget: int) -> str:
        source = self.tree.facts.source
        number = chapter.number
        before = [
            f"entry point {source.name}: {source.kind}, {source.label}",
            f"what happens is described in {len(self.tree.chapters)} parts",
        ]
        earlier = _latest(done.context, min(MAX_EARLIER_CHARS, budget // 6))
        if earlier:
            before += ["earlier parts:", *earlier]
        after = [
            f"decisions taken in part {number}:",
            *_bullets(chapter.decision_lines),
            f"data and systems touched in part {number}:",
            *_bullets(_first(chapter.effects, MAX_CHAPTER_EFFECTS)),
            f"when something fails in part {number}:",
            *_bullets(chapter.failures),
        ]
        text = ""
        for rung, quoted in enumerate(CONTEXT_LADDER):
            calls = self._call_lines(chapter, *quoted)
            heading = f"what runs in part {number}, in order:"
            text = "\n".join([*before, heading, *calls, *after])
            if len(text) <= budget:
                done.shortened = done.shortened or rung > 0
                break
        else:
            done.shortened = True
        return self.glossary.after(cut_lines(text, budget))

    def _call_lines(
        self, chapter: Chapter, data_chars: int, steps_chars: int, with_purpose: bool
    ) -> list[str]:
        """The calls of a chapter, each service with what its description says about it."""
        purposes = {name: doc.purpose_line() or "" for name, doc in self.called.items()}
        quoted = (
            ("what it does to data", "## What it does to data", data_chars),
            ("main steps", "## Main steps", steps_chars),
        )
        lines = [f"{'  ' * line.depth}- {line.text}{AROUND}" for line in chapter.around]
        seen: set[str] = set()
        for line in chapter.lines:
            text = f"{'  ' * line.depth}- {line.text}"
            target = line.call.target if line.call is not None else ""
            doc = self.called.get(target)
            if doc is None or target in seen:
                lines.append(text)
                continue
            seen.add(target)
            lines.append(text + (purpose_note(target, purposes) if with_purpose else ""))
            for label, heading, limit in quoted:
                found = " ".join(doc.section(heading).split())
                if limit and found.strip("- "):
                    lines.append(f"{'  ' * line.depth}    {label}: {clean_text(found, limit)}")
        return lines

    def _whole_facts(self, done: _Progress, budget: int) -> str:
        facts = self.tree.facts
        sections = {section.key: section for section in facts.sections}
        head = [f"entry point {facts.source.name}: {facts.source.kind}"]
        for key in ("arrival", "input", "output"):
            if key in sections:
                head += [f"{sections[key].title.lower()}:", sections[key].markdown()]
        text = ""
        for rung, (with_text, effects) in enumerate(WHOLE_LADDER):
            lines = [*head, "what happens, part by part:"]
            for context, chapter in zip(done.context, done.chapters, strict=True):
                lines.append(context)
                if with_text:
                    said = (*chapter.paragraphs, *chapter.steps, *chapter.decisions)
                    lines += [f"  {item}" for item in said if item != TOOL_SUMMARY]
            if self.tree.unlisted:
                lines.append(
                    f"- not described: the steps of {self.tree.unlisted} more called service(s)"
                )
            for key, limit in (("effects", effects), ("failures", 60)):
                shown = _bullets(_first(sections[key].lines, limit))
                lines += [f"{sections[key].title.lower()}:", *shown]
            text = "\n".join(lines)
            if len(text) <= budget:
                done.shortened = done.shortened or rung > 0
                break
        else:
            done.shortened = True
        return self.glossary.after(cut_lines(text, budget))


def _bullets(lines: Sequence[FactLine]) -> list[str]:
    return [f"{'  ' * line.depth}- {line.text}" for line in lines] or ["- none"]


def _first(lines: Sequence[FactLine], limit: int) -> list[FactLine]:
    left_out = len(lines) - limit
    more = [FactLine(f"... and {left_out} more line(s)")] if left_out > 0 else []
    return [*lines[:limit], *more]


def _latest(lines: Sequence[str], limit: int) -> list[str]:
    """The last lines that fit in `limit` characters, in their order."""
    kept: list[str] = []
    for line in reversed(lines):
        limit -= len(line) + 1
        if limit < 0:
            break
        kept.append(line)
    return kept[::-1]


# --- the text of a chapter -------------------------------------------------------------------


def _chapter_problems(answer: ChapterAnswer, chapter: Chapter, facts: str) -> list[str]:
    known = {item.number for item in chapter.decisions}
    numbers = ", ".join(map(str, sorted(known)))
    return text_problems(_chapter_text(answer), facts) + [
        f"it describes decision {number}, but this part has "
        + (f"decision(s) {numbers}" if known else "no numbered decision")
        for number, _text in answer.decisions
        if number not in known
    ]


def model_chapter(answer: ChapterAnswer, chapter: Chapter) -> ChapterText:
    """The answer, completed with the decisions and the calls the model left out."""
    by_number = dict(answer.decisions)
    decisions = tuple(decision_text(item, by_number.get(item.number)) for item in chapter.decisions)
    also = []
    for target in unmentioned(chapter, "\n".join([*answer.text, *decisions])):
        conditions = [call.when for call in chapter.made if call.target == target]
        if len(set(conditions)) > 1:
            also.append(f"`{target}` ({len(conditions)} calls under different conditions)")
        else:
            also.append(f"`{target}`" + (f", {conditions[0]}" if conditions[0] else ""))
    paragraphs = (*answer.text, *([f"Also runs here: {'; '.join(also)}."] if also else []))
    return ChapterText(
        answer.heading,
        answer.summary or f"Runs {_named(chapter)}.",
        paragraphs,
        (),
        decisions,
    )


def unmentioned(chapter: Chapter, text: str) -> list[str]:
    """The services a chapter calls that a text about it does not name.

    A name without its folder counts only when no other service of the chapter has it.
    """
    targets = list(dict.fromkeys(call.target for call in chapter.made))
    short = Counter(target.rpartition(":")[2].casefold() for target in targets)
    named = {name.casefold() for name in _SERVICE_NAME_RE.findall(text)}

    def is_named(target: str) -> bool:
        name = target.rpartition(":")[2].casefold()
        return target.casefold() in named or (short[name] == 1 and name in named)

    return [target for target in targets if not is_named(target)]


def tool_chapter(chapter: Chapter) -> ChapterText:
    """A chapter written from the facts: which service calls what, and under which condition."""
    steps: list[tuple[str, str, list[str]]] = []
    for call in chapter.made:
        if not steps or steps[-1][:2] != (call.caller, call.when) or len(steps[-1][2]) == MAX_NAMED:
            steps.append((call.caller, call.when, []))
        steps[-1][2].append(f"`{call.target}`")
    texts = []
    for caller, when, targets in steps:
        action = f"`{caller}` calls {', then '.join(targets)}."
        texts.append(f"{when[:1].upper()}{when[1:]}: {action}" if when else action)
    return ChapterText(
        "",
        f"Runs {_named(chapter)}.",
        (TOOL_SUMMARY,),
        tuple(texts),
        tuple(decision_text(item, None) for item in chapter.decisions),
    )


def _named(chapter: Chapter) -> str:
    targets = list(dict.fromkeys(call.target for call in chapter.made))
    shown = ", ".join(f"`{target}`" for target in targets[:MAX_NAMED])
    more = len(targets) - MAX_NAMED
    return (shown or "no other service") + (f" and {more} more" if more > 0 else "")
