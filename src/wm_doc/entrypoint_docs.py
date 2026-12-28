"""Entry-point descriptions: one file per trigger or exposed service, read before the services.

`<docs-dir>/<Package>/_entrypoints/<namespace folders>/<name>.md`, front matter
`service: entry:<full name>`. The text says what comes in, what happens in order, what the
decisions choose, which systems are touched and what happens on an error. It follows the rules
of service descriptions: a draft until approved, never overwritten once approved or edited, and
"approved, facts changed" when the facts change.

The model writes from the facts of :mod:`wm_doc.entrypoints`, with the Purpose lines of the
described services as context. What the facts leave no room for is written by the tool: which
field a decision tests, the cases of a decision the model left out, and the sections for which
there is nothing to describe.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from wm_doc.config import EntryPointConfig
from wm_doc.describer import (
    AnswerSpec,
    DescribeError,
    DescribeOptions,
    DescribeResult,
    DescribeStats,
    ProgressCallback,
    clean_text,
    open_session,
    system_prompt,
)
from wm_doc.drafting import DraftJob, budget_chars, write_draft
from wm_doc.effects import ServiceFacts, compute_service_facts
from wm_doc.entrypoints import (
    LIMITS_LADDER,
    NO_PATTERNS,
    TRIGGER_LIMIT,
    EntryPointFacts,
    EntryPointReader,
    EntryPointSource,
)
from wm_doc.external_systems import EMPTY_CATALOG, ExternalSystemCatalog
from wm_doc.flow_answers import unknown_values
from wm_doc.ir import AnalysisResult
from wm_doc.ollama_provider import ModelProvider
from wm_doc.service_docs import (
    ENTRY_PREFIX,
    DocState,
    ServiceDoc,
    entry_doc_path,
    facts_hash,
    load_service_docs,
    read_doc,
)
from wm_doc.summarizer import CHARS_PER_TOKEN

ENTRY_PROMPT_VERSION = "entrypoint-prompt.v1"
ENTRY_NUM_PREDICT = 3072
FEW_CALLS = 20  # up to this many calls the steps asked for stay the same
MAX_STEPS = 12
MOST_STEPS = 25  # asked for, however many calls there are
STEP_TOKENS = 100  # room in the answer for each step beyond MAX_STEPS
MAX_STEP_CHARS = 300
MAX_DECISION_CHARS = 500
ENTRY_FIELD_LIMITS = {"purpose": 700, "comes_in": 700, "systems": 900, "errors": 900}
CUT_NOTE = "... the rest is left out to fit the context window"
NO_DECISIONS = "No decision in the analysed flows changes which services run."
NO_SYSTEMS = "No data or external system is known to be touched."
NO_ERRORS = "The analysed flows show no error handling."

_LINE_RE = re.compile(r" \(line \d+\)")
_SPAN_RE = re.compile(r"`([^`\n]+)`")
_WORD_RE = re.compile(r"[\w$]+")

ENTRY_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "purpose": {"type": "string"},
        "comes_in": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "decisions": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"decision": {"type": "integer"}, "text": {"type": "string"}},
                "required": ["decision", "text"],
            },
        },
        "systems": {"type": "string"},
        "errors": {"type": "string"},
    },
    "required": ["purpose", "comes_in", "steps", "decisions", "systems", "errors"],
}

ENTRY_SYSTEM_PROMPT = (
    "You write the documentation people read first about a webMethods Integration Server: what "
    "happens when a message or a request arrives at one entry point. You are given facts "
    "established by static analysis. Use only these facts. Do not invent systems, users, "
    "schedules, tables or business rules. Copy service, document, field, table and queue names "
    "exactly as written, in backticks; never translate or shorten them. The facts show which "
    "conditions exist, not which ones hold. If the business purpose is not clear from the "
    "facts, describe what the flow does technically."
)

ENTRY_PROMPT_TEMPLATE = (
    "Facts about one entry point:\n```\n{facts}\n```\n"
    "Return JSON with these fields, in English:\n"
    "- purpose: one to three sentences on what this entry point is for: what arrives and what "
    "comes of it.\n"
    "- comes_in: one to three sentences on how the work arrives and which data it brings.\n"
    "- steps: {steps} short items in the order of the facts, what happens to the data and "
    "which service does it. Say when a step runs only under a condition.\n"
    "- decisions: one item for each numbered decision in the facts, with its number and one to "
    "three sentences on what each case leads to; an empty list when there are none.\n"
    "- systems: one to four sentences on the data and systems that are read, changed or "
    "called.\n"
    "- errors: one to four sentences on what happens when something fails, and which services "
    "show no error handling."
)


def step_range(calls: int) -> tuple[str, int]:
    """How many steps to ask for, in words, and how many to keep: slightly more."""
    if calls <= FEW_CALLS:
        return "three to ten", MAX_STEPS
    most = min(calls // 2, MOST_STEPS)
    return f"{most // 2} to {most}", most + 2


def entry_template(calls: int) -> str:
    return ENTRY_PROMPT_TEMPLATE.replace("{steps}", step_range(calls)[0])


@dataclass(frozen=True)
class EntryAnswer:
    """What the model wrote, all of it: the checks also cover steps that are left out later."""

    purpose: str
    comes_in: str
    steps: tuple[str, ...]
    decisions: tuple[tuple[int, str], ...]
    systems: str
    errors: str


@dataclass(frozen=True)
class EntryNarrative:
    """The text of the file: the answer, completed from the facts."""

    purpose: str
    comes_in: str
    steps: tuple[str, ...]
    decisions: tuple[str, ...]
    systems: str
    errors: str

    def markdown(self) -> str:
        steps = "\n".join(f"{index}. {step}" for index, step in enumerate(self.steps, 1))
        decisions = "\n".join(f"- {item}" for item in self.decisions) or NO_DECISIONS
        return (
            f"## Purpose\n\n{self.purpose}\n\n"
            f"## What comes in\n\n{self.comes_in}\n\n"
            f"## What happens\n\n{steps or '-'}\n\n"
            f"## Decisions\n\n{decisions}\n\n"
            f"## Systems and data\n\n{self.systems}\n\n"
            f"## When something fails\n\n{self.errors}\n"
        )


def answer_from_payload(payload: Any) -> EntryAnswer | None:
    if not isinstance(payload, dict):
        return None
    texts: dict[str, str] = {}
    for name, limit in ENTRY_FIELD_LIMITS.items():
        value = payload.get(name)
        if not isinstance(value, str):
            return None
        texts[name] = clean_text(value, limit)
    steps, decisions = payload.get("steps"), payload.get("decisions")
    if not isinstance(steps, list) or not isinstance(decisions, list) or not texts["purpose"]:
        return None
    cleaned = [clean_text(item, MAX_STEP_CHARS) for item in steps if isinstance(item, str)]
    found: dict[int, str] = {}
    for item in decisions:
        number = item.get("decision") if isinstance(item, dict) else None
        text = item.get("text") if isinstance(item, dict) else None
        if not isinstance(number, int) or isinstance(number, bool) or not isinstance(text, str):
            return None
        if text.strip():
            joined = f"{found[number]} {text}" if number in found else text
            found[number] = clean_text(joined, MAX_DECISION_CHARS)
    return EntryAnswer(
        purpose=texts["purpose"],
        comes_in=texts["comes_in"],
        steps=tuple(item for item in cleaned if _has_words(item)),
        decisions=tuple(sorted(found.items())),
        systems=texts["systems"],
        errors=texts["errors"],
    )


def answer_payload(answer: EntryAnswer) -> dict[str, Any]:
    return {
        "purpose": answer.purpose,
        "comes_in": answer.comes_in,
        "steps": list(answer.steps),
        "decisions": [{"decision": number, "text": text} for number, text in answer.decisions],
        "systems": answer.systems,
        "errors": answer.errors,
    }


def answer_text(answer: EntryAnswer) -> str:
    return "\n".join(
        [
            answer.purpose,
            answer.comes_in,
            *answer.steps,
            *(text for _number, text in answer.decisions),
            answer.systems,
            answer.errors,
        ]
    )


def _correction(problems: list[str]) -> str:
    lines = "\n".join(f"- {item}" for item in problems[:12])
    return (
        f"Your answer does not match the facts:\n{lines}\n"
        "Return the complete JSON again. Use only names, values and decision numbers that "
        "appear in the facts."
    )


ENTRY_SPEC: AnswerSpec[EntryAnswer] = AnswerSpec(
    prompt_version=ENTRY_PROMPT_VERSION,
    schema=ENTRY_SCHEMA,
    num_predict=ENTRY_NUM_PREDICT,
    from_payload=answer_from_payload,
    to_payload=answer_payload,
    text_of=answer_text,
    problem_note="the text does not match the facts",
    correction=_correction,
)


def answer_problems(answer: EntryAnswer, facts: EntryPointFacts, prompt_facts: str) -> list[str]:
    """Values and decision numbers in the answer that the facts do not contain."""
    text = answer_text(answer)
    # Names and values stand in backticks in the facts, so whatever the answer puts there must
    # be made of words from the facts.
    words = {word.casefold() for word in _WORD_RE.findall(prompt_facts)}
    spans = [
        f"`{span}`"
        for span in _SPAN_RE.findall(text)
        if any(word.casefold() not in words for word in _WORD_RE.findall(span))
    ]
    problems = [
        f"it names {value}, which is not in the facts"
        for value in dict.fromkeys([*unknown_values(text, prompt_facts), *spans])
    ]
    known = {item.number for item in facts.decisions}
    problems += [
        f"it describes decision {number}, but the facts have "
        + (f"decisions 1 to {len(known)}" if known else "no numbered decision")
        for number, _text in answer.decisions
        if number not in known
    ]
    return problems


def complete_answer(
    answer: EntryAnswer, facts: EntryPointFacts, sent: EntryPointFacts | None = None
) -> EntryNarrative:
    """The narrative: the answer, with what the tool knows better written from the facts.

    `sent` is what the model saw when that was less than `facts`: its decisions may carry
    other numbers.
    """
    sent = sent or facts
    by_number = dict(answer.decisions)
    texts = {item.key: by_number.get(item.number) for item in sent.decisions}
    items = {item.key: item for item in (*facts.decisions, *sent.decisions)}
    decisions = tuple(
        f"{item.title} (`{item.service}`): "
        + (texts.get(key) or f"{'; '.join(item.outcomes)}.")
        for key, item in items.items()
    )
    errors = answer.errors if facts.shows_errors and answer.errors else NO_ERRORS
    if facts.source.is_trigger:
        errors += f" {TRIGGER_LIMIT}"
    _asked, most = step_range(sent.calls)
    steps = answer.steps[:most]
    if left_out := len(answer.steps) - len(steps):
        steps = (*steps, f"... and {left_out} more step(s)")
    return EntryNarrative(
        purpose=answer.purpose,
        comes_in=answer.comes_in or f"{facts.source.kind}: {facts.source.label}.",
        steps=steps,
        decisions=decisions,
        systems=answer.systems if facts.touches_data and answer.systems else NO_SYSTEMS,
        errors=errors,
    )


def hashed_facts(facts: EntryPointFacts) -> str:
    """What the facts hash covers: line numbers in `flow.xml` are left out, since a step that
    only moved is not a change."""
    return _LINE_RE.sub("", facts.text())


def facts_block(facts: EntryPointFacts) -> str:
    return (
        "## Facts\n\n"
        "Generated by wm-doc from the package files and refreshed on every run. Conditions are "
        "shown as written and never evaluated; the service pages give the reasons.\n\n"
        f"{facts.markdown()}"
    )


def describe_entry_points(
    analysis: AnalysisResult,
    names: Iterable[str],
    provider: ModelProvider,
    options: DescribeOptions,
    *,
    progress: ProgressCallback | None = None,
) -> tuple[list[DescribeResult], DescribeStats]:
    """Write the descriptions of the named entry points (trigger or service full names)."""
    if not options.model.strip():
        raise DescribeError("--model must not be blank.")
    reader = EntryPointReader(
        analysis,
        compute_service_facts(analysis, options.external_systems),
        options.external_systems,
        options.config.entryPoints,
    )
    wanted = sorted(set(names), key=lambda name: (name.casefold(), name))
    unknown = [name for name in wanted if name not in reader.sources]
    if unknown:
        raise DescribeError(f"Not an entry point: {', '.join(unknown[:5])}.")
    session = open_session(provider, options)
    purposes = _purposes(load_service_docs(options.docs_dir, analysis.services))
    jobs = [_job(reader, reader.sources[name], purposes, options) for name in wanted]
    results: list[DescribeResult] = []

    def report(result: DescribeResult) -> None:
        session.stats.add(result)
        results.append(result)
        if progress is not None:
            progress(len(results), len(jobs), result)

    if options.parallel > 1 and len(jobs) > 1:
        with ThreadPoolExecutor(max_workers=options.parallel) as pool:
            for result in pool.map(lambda job: write_draft(job, session, options), jobs):
                report(result)
    else:
        for job in jobs:
            report(write_draft(job, session, options))
    return results, session.stats


def _job(
    reader: EntryPointReader,
    source: EntryPointSource,
    purposes: Mapping[str, str],
    options: DescribeOptions,
) -> DraftJob[EntryAnswer]:
    facts = reader.read(source)
    hashed = hashed_facts(facts)
    glossary = options.glossary.note(hashed)
    system = system_prompt(ENTRY_SYSTEM_PROMPT, options.instructions)
    overhead = len(system) + len(ENTRY_PROMPT_TEMPLATE) + len(glossary.text)
    budget = budget_chars(options.num_ctx, ENTRY_NUM_PREDICT, overhead)
    sent, prompt_facts, shortened = facts, "", False
    for rung, limits in enumerate(LIMITS_LADDER):
        sent = reader.read(source, limits, purposes)
        prompt_facts, shortened = sent.text(), rung > 0
        if len(prompt_facts) <= budget:
            break
    else:
        cut = prompt_facts[: budget - len(CUT_NOTE)].rsplit("\n", 1)[0]
        prompt_facts = f"{cut}\n{CUT_NOTE}"
    # More steps need a longer answer, but only the room the facts leave free is used for it.
    more_steps = STEP_TOKENS * (step_range(sent.calls)[1] - MAX_STEPS)
    spare = max(budget - len(prompt_facts), 0) // CHARS_PER_TOKEN
    return DraftJob(
        key=f"{ENTRY_PREFIX}{source.name}",
        package=source.package,
        path=entry_doc_path(options.docs_dir, source.package, source.name),
        facts=hashed,
        prompt_facts=prompt_facts,
        block=facts_block(facts),
        system=system,
        template=entry_template(sent.calls),
        spec=replace(ENTRY_SPEC, num_predict=ENTRY_NUM_PREDICT + min(more_steps, spare)),
        finish=lambda answer: complete_answer(answer, facts, sent),
        shortened=shortened,
        glossary=glossary,
        check=lambda answer, text: answer_problems(answer, sent, text),
    )


def _purposes(docs: Mapping[str, ServiceDoc]) -> dict[str, str]:
    """Purpose lines of the described services; an unverified draft is no context."""
    return {
        name: line
        for name, doc in docs.items()
        if not doc.unverified_names and not doc.unverified_flow and (line := doc.purpose_line())
    }


def load_entry_docs(
    docs_dir: Path, sources: Mapping[str, EntryPointSource]
) -> dict[str, ServiceDoc]:
    """Entry-point full name -> its description file, for those that have one."""
    found: dict[str, ServiceDoc] = {}
    for name, source in sources.items():
        doc = read_doc(entry_doc_path(docs_dir, source.package, name))
        if doc is not None:
            found[name] = doc
    return found


def entry_states(
    analysis: AnalysisResult,
    docs_dir: Path,
    facts: Mapping[str, ServiceFacts],
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG,
    declared: EntryPointConfig = NO_PATTERNS,
) -> dict[str, DocState]:
    """`entry:<full name>` -> state of its description, for every entry point."""
    reader = EntryPointReader(analysis, facts, external_systems, declared)
    docs = load_entry_docs(docs_dir, reader.sources)
    states: dict[str, DocState] = {}
    for name, source in reader.sources.items():
        doc = docs.get(name)
        states[f"{ENTRY_PREFIX}{name}"] = (
            doc.state(facts_hash(hashed_facts(reader.read(source))))
            if doc is not None
            else DocState.MISSING
        )
    return states


def _has_words(text: str) -> bool:
    return sum(char.isalpha() for char in text) >= 3
