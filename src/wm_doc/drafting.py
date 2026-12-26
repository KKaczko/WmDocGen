"""One model-written description file from prepared facts: the part overviews and entry points
share.

The caller prepares a :class:`DraftJob` (facts, prompt, answer format); :func:`write_draft`
applies the rules of description files: approved and edited texts are never overwritten, their
facts block is always refreshed, an unchanged draft is kept (see :mod:`wm_doc.refresh`), and only
a checked answer is written.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from wm_doc.describer import (
    REFUSED,
    AnswerSpec,
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    ModelSession,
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
class DraftJob[T]:
    key: str  # the `service` front-matter value
    package: str
    path: Path
    facts: str  # what the facts hash covers
    prompt_facts: str  # the facts as sent, with context, fitted to the window
    block: str  # Markdown of the facts block
    system: str
    template: str  # the user message, with `{facts}`
    spec: AnswerSpec[T]
    finish: Callable[[T], SupportsMarkdown]
    shortened: bool = False
    glossary: GlossaryNote = NO_NOTE
    # What else is wrong with an answer, given the facts that were sent.
    check: Callable[[T, str], list[str]] | None = None


def write_draft[T](
    job: DraftJob[T],
    session: ModelSession,
    options: DescribeOptions,
    *,
    context_planned: bool = False,
) -> DescribeResult:
    """Ask the model and write the draft, or refresh the facts of a text that is kept.

    `context_planned`: in a dry run, texts this prompt quotes would be written first.
    """
    existing = read_doc(job.path)
    current = facts_hash(job.facts)
    recipe = Recipe(options.model, "", job.spec.prompt_hash(job.system, job.template))
    need = draft_need(
        existing,
        current,
        recipe,
        options.mode,
        session.generation,
        glossary_changed=existing is not None
        and is_outdated(
            options.glossary, job.glossary, existing.extra_front_matter.get(GLOSSARY_KEY)
        ),
    )
    if existing is not None and need is Need.NONE:
        if not existing.protected and is_older(existing, recipe):
            with session.lock:
                session.stats.older += 1
        if not options.dry_run:
            session.rejections.drop(job.key)
            _refresh_facts(job.path, existing, job.block, current)
        outcome = DescribeOutcome.PROTECTED if existing.protected else DescribeOutcome.UNCHANGED
        return DescribeResult(job.key, outcome, job.path)
    good = is_good(existing, current)
    marked = existing is not None and need is Need.UNVERIFIED
    prompt_facts = job.glossary.after(job.prompt_facts)
    messages = [
        {"role": "system", "content": job.system},
        {"role": "user", "content": job.template.format(facts=prompt_facts)},
    ]
    session.count_glossary(job.glossary)

    def problems(answer: T) -> list[str]:
        return job.check(answer, prompt_facts) if job.check is not None else []

    started = time.perf_counter()
    answer, from_cache, (outcome, note, reason) = job.spec.ask(
        session,
        messages,
        prompt_facts,
        keep_unverified=options.keep_unverified,
        # An unverified text is wanted only where there is none to keep yet.
        ask_again=options.keep_unverified and not good and not marked,
        check=problems,
    )
    if options.dry_run:
        if context_planned:
            outcome = DescribeOutcome.PLANNED
        elif good and outcome is DescribeOutcome.REJECTED_BEFORE:
            outcome = DescribeOutcome.UNCHANGED  # the text it has stays
        if outcome is DescribeOutcome.PLANNED:
            with session.lock:
                session.stats.needs[need] = session.stats.needs.get(need, 0) + 1
                session.stats.planned_requests += 1
        return DescribeResult(job.key, outcome, None, need.value, job.shortened)
    seconds = None if from_cache else time.perf_counter() - started
    refused = outcome in REFUSED
    if refused and not good:
        session.rejections.put(job.key, Rejection(reason, recipe.model, "", recipe.id))
    if answer is None or (refused and good):
        if existing is not None:
            if refused and good:
                mark_kept(existing.extra_front_matter, recipe, session.generation)
                before = outcome is DescribeOutcome.REJECTED_BEFORE
                outcome = DescribeOutcome.UNCHANGED if before else DescribeOutcome.KEPT
            _refresh_facts(job.path, existing, job.block, current)
        return DescribeResult(job.key, outcome, None, note, job.shortened, seconds)
    doc = new_doc(
        job.key,
        job.package,
        job.finish(answer),
        model=options.model,
        facts=job.facts,
        facts_markdown=job.block,
    )
    if existing is not None:
        doc.notes = existing.notes
        doc.extra_front_matter = existing.extra_front_matter
    extra = doc.extra_front_matter
    for key in (UNVERIFIED_KEY, UNVERIFIED_FLOW_KEY, GLOSSARY_KEY):
        extra.pop(key, None)
    if job.glossary.text:
        extra[GLOSSARY_KEY] = job.glossary.hash
    mark_written(
        extra,
        recipe,
        in_parts=False,
        generation=session.generation,
        rejection=session.rejections.read().get(job.key),
    )
    if not refused:
        session.rejections.drop(job.key)
        outcome = DescribeOutcome.CACHED if from_cache else DescribeOutcome.GENERATED
        write_doc(job.path, doc)
        return DescribeResult(job.key, outcome, job.path, None, job.shortened, seconds)
    if names := unknown_names(job.spec.text_of(answer), prompt_facts):
        extra[UNVERIFIED_KEY] = names
    if wrong := problems(answer):
        extra[UNVERIFIED_FLOW_KEY] = wrong[:MAX_UNVERIFIED_SHOWN]
    write_doc(job.path, doc)
    return DescribeResult(job.key, outcome, job.path, note, job.shortened, seconds)


def budget_chars(num_ctx: int, num_predict: int, overhead_chars: int) -> int:
    """Characters of facts that fit the context window next to the rest of the prompt."""
    tokens = num_ctx - num_predict - PROMPT_MARGIN_TOKENS
    return max(tokens * CHARS_PER_TOKEN - overhead_chars, 1000)


def _refresh_facts(path: Path, doc: ServiceDoc, block: str, current: str) -> None:
    doc.facts_markdown = block
    doc.current_facts_hash = current
    write_doc(path, doc)
