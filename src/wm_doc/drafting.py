"""One model-written description file from prepared facts: the part overviews and entry points
share.

The caller prepares a :class:`DraftJob`: the facts, and how to ask the model (one
:class:`Question`, or the chapters of `describe_chapters`). :func:`write_draft` applies the rules
of description files: approved and edited texts are never overwritten, their facts block is
always refreshed, an unchanged draft is kept (see :mod:`wm_doc.refresh`), and only a checked
answer is written.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path

from wm_doc.describer import (
    REFUSED,
    AnswerSpec,
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    ModelSession,
    Written,
)
from wm_doc.glossary import GLOSSARY_KEY, NO_NOTE, GlossaryNote, is_outdated
from wm_doc.refresh import (
    Need,
    Recipe,
    Rejection,
    draft_need,
    is_good,
    is_older,
    mark_kept,
    mark_written,
)
from wm_doc.service_docs import (
    UNVERIFIED_FLOW_KEY,
    UNVERIFIED_KEY,
    ServiceDoc,
    SupportsMarkdown,
    facts_hash,
    new_doc,
    read_doc,
    write_doc,
)
from wm_doc.summarizer import CHARS_PER_TOKEN, PROMPT_MARGIN_TOKENS, unknown_names

MAX_UNVERIFIED_SHOWN = 8


@dataclass(frozen=True)
class Basis:
    """The facts a text is about: what its hash covers, how the file shows them, and the
    glossary meanings that go with them."""

    facts: str
    block: str  # Markdown of the facts block
    glossary: GlossaryNote = NO_NOTE


# Asks the model: the session, whether to keep an unverified text, whether to ask a refused
# question again.
Writer = Callable[[ModelSession, bool, bool], Written]


@dataclass(frozen=True)
class DraftJob:
    key: str  # the `service` front-matter value
    package: str
    path: Path
    basis: Basis
    prompts: str  # hash of the prompts and instructions behind `write`
    write: Writer
    # The facts of the file as it is, when this run would write it from others.
    before: Basis | None = None
    # Front-matter keys the new text sets, or removes (None).
    front_matter: Mapping[str, str | None] = field(default_factory=dict)


@dataclass(frozen=True)
class Question[T]:
    """A description the model writes in one answer."""

    prompt_facts: str  # the facts as sent, with context, fitted to the window
    system: str
    template: str  # the user message, with `{facts}`
    spec: AnswerSpec[T]
    finish: Callable[[T], SupportsMarkdown]
    glossary: GlossaryNote = NO_NOTE
    shortened: bool = False
    # What else is wrong with an answer, given the facts that were sent.
    check: Callable[[T, str], list[str]] | None = None

    @property
    def prompts(self) -> str:
        return self.spec.prompt_hash(self.system, self.template)

    def write(self, session: ModelSession, keep_unverified: bool, ask_again: bool) -> Written:
        prompt_facts = self.glossary.after(self.prompt_facts)
        session.count_glossary(self.glossary)

        def problems(answer: T) -> list[str]:
            return self.check(answer, prompt_facts) if self.check is not None else []

        started = time.perf_counter()
        answer, from_cache, (outcome, note, reason) = self.spec.ask(
            session,
            [
                {"role": "system", "content": self.system},
                {"role": "user", "content": self.template.format(facts=prompt_facts)},
            ],
            prompt_facts,
            keep_unverified=keep_unverified,
            ask_again=ask_again,
            check=problems,
        )
        names: list[str] = []
        wrong: list[str] = []
        if answer is not None and outcome is DescribeOutcome.UNVERIFIED:
            names = unknown_names(self.spec.text_of(answer), prompt_facts)
            wrong = problems(answer)
        return Written(
            self.finish(answer) if answer is not None else None,
            outcome,
            note or None,
            self.shortened,
            None if from_cache else time.perf_counter() - started,
            unverified=tuple(names),
            unverified_flow=tuple(wrong[:MAX_UNVERIFIED_SHOWN]),
            reason=reason,
            planned=int(outcome is DescribeOutcome.PLANNED),
        )


def write_draft(
    job: DraftJob,
    session: ModelSession,
    options: DescribeOptions,
    *,
    context_planned: bool = False,
) -> DescribeResult:
    """Ask the model and write the draft, or refresh the facts of a text that is kept.

    `context_planned`: in a dry run, texts this prompt quotes would be written first.
    """
    existing = read_doc(job.path)
    before = job.before or job.basis
    current = facts_hash(before.facts)
    recipe = Recipe(options.model, "", job.prompts)
    need = draft_need(
        existing,
        current,
        recipe,
        options.mode,
        session.generation,
        glossary_changed=existing is not None
        and is_outdated(
            options.glossary, before.glossary, existing.extra_front_matter.get(GLOSSARY_KEY)
        ),
        retry_parts=options.rejected,
    )
    if existing is not None and need is Need.NONE:
        if not existing.protected and is_older(existing, recipe):
            with session.lock:
                session.stats.older += 1
        if not options.dry_run:
            session.rejections.drop(job.key)
            _refresh_facts(job.path, existing, before.block, current)
        outcome = DescribeOutcome.PROTECTED if existing.protected else DescribeOutcome.UNCHANGED
        return DescribeResult(job.key, outcome, job.path)
    good = is_good(existing, current)
    marked = existing is not None and need is Need.UNVERIFIED
    # An unverified text is wanted only where there is none to keep yet.
    keep_unverified = options.keep_unverified and not good
    written = job.write(session, keep_unverified, keep_unverified and not marked)
    outcome = written.outcome
    # A part the tool wrote is right but plainer, so more of them make a worse text. A text of
    # another length (`job.before`) was asked for, and has no parts to compare.
    weaker = (
        existing is not None
        and good
        and job.before is None
        and written.by_tool > existing.tool_parts
    )
    if options.dry_run:
        requests = written.planned
        if context_planned:
            outcome, requests = DescribeOutcome.PLANNED, written.requests
        elif weaker or (good and outcome is DescribeOutcome.REJECTED_BEFORE):
            outcome = DescribeOutcome.UNCHANGED  # the text it has stays
        if outcome is DescribeOutcome.PLANNED:
            with session.lock:
                session.stats.needs[need] = session.stats.needs.get(need, 0) + 1
                session.stats.planned_requests += requests
        return DescribeResult(job.key, outcome, None, need.value, written.shortened)
    refused = weaker or outcome in REFUSED
    if refused and not good:
        session.rejections.put(job.key, Rejection(written.reason, recipe.model, "", recipe.id))
    if written.narrative is None or (refused and good):
        if existing is not None:
            if refused and good:
                mark_kept(existing.extra_front_matter, recipe, session.generation)
                asked = outcome not in (DescribeOutcome.REJECTED_BEFORE, DescribeOutcome.CACHED)
                outcome = DescribeOutcome.KEPT if asked else DescribeOutcome.UNCHANGED
            _refresh_facts(job.path, existing, before.block, current)
        return DescribeResult(
            job.key, outcome, None, written.note, written.shortened, written.seconds
        )
    doc = new_doc(
        job.key,
        job.package,
        written.narrative,
        model=options.model,
        facts=job.basis.facts,
        facts_markdown=job.basis.block,
    )
    if existing is not None:
        doc.notes = existing.notes
        doc.extra_front_matter = existing.extra_front_matter
    extra = doc.extra_front_matter
    found = {
        UNVERIFIED_KEY: list(written.unverified),
        UNVERIFIED_FLOW_KEY: list(written.unverified_flow),
        GLOSSARY_KEY: job.basis.glossary.hash if job.basis.glossary.text else None,
        **job.front_matter,
    }
    for key, value in found.items():
        extra.pop(key, None)
        if value:
            extra[key] = value
    mark_written(
        extra,
        recipe,
        in_parts=False,
        generation=session.generation,
        rejection=session.rejections.read().get(job.key),
    )
    if not refused:
        session.rejections.drop(job.key)
    write_doc(job.path, doc)
    return DescribeResult(
        job.key, outcome, job.path, written.note, written.shortened, written.seconds
    )


def budget_chars(num_ctx: int, num_predict: int, overhead_chars: int) -> int:
    """Characters of facts that fit the context window next to the rest of the prompt."""
    tokens = num_ctx - num_predict - PROMPT_MARGIN_TOKENS
    return max(tokens * CHARS_PER_TOKEN - overhead_chars, 1000)


def _refresh_facts(path: Path, doc: ServiceDoc, block: str, current: str) -> None:
    doc.facts_markdown = block
    doc.current_facts_hash = current
    write_doc(path, doc)
