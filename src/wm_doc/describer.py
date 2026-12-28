"""`wm-doc describe`: write or refresh per-service description files, callees first.

For each selected service, in call-graph order:

1. Build the deterministic facts: pseudo-code view, usage and data effects (see
   :mod:`wm_doc.effects`), declared external systems, developer step comments.
2. If the service already has a description that is approved or was edited by hand, only
   its facts block is refreshed. An unedited draft whose facts are unchanged is kept too,
   unless a wider run was asked for (see :mod:`wm_doc.refresh`).
3. Otherwise a local model drafts the narrative, using the Purpose lines of the services
   it calls (approved text first, then drafts) as context. Every name in the answer must
   appear in the facts, and the text must pass the disclosure scan; one corrective retry
   is allowed. The file is written as soon as the draft validates, so an interrupted run
   loses at most the service in progress, and the next run continues from the files.

Only validated drafts are cached (by a hash of the exact prompt and model). For an answer that
was refused only the kind of problem is remembered, so the same question is not asked on every
run. Raw prompts and responses are never stored.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
import time
from collections.abc import Callable, Collection, Iterable, Iterator, Mapping
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import suppress
from dataclasses import dataclass, field, replace
from enum import StrEnum
from pathlib import Path
from typing import Any, NamedTuple

from wm_doc.builtins import EFFECT_FAMILIES, builtin_effect, is_builtin_name
from wm_doc.callgraph import summary_order
from wm_doc.config import AppConfig, DescribeFieldLimits
from wm_doc.disclosure import unsafe_disclosure_label
from wm_doc.effects import ServiceFacts, compute_service_facts
from wm_doc.external_systems import EMPTY_CATALOG, ExternalSystemCatalog, system_label
from wm_doc.flow_answers import (
    ALL_RULES,
    STANDARD_RULES,
    FlowItem,
    FlowRule,
    check_items,
    complete_items,
    correction_prompt,
    coverage_call_ids,
    decisions_block,
    flow_item,
    item_texts,
    logic_json,
    name_ids,
    readable_problem,
    strip_ids,
    with_services,
)
from wm_doc.flow_lineage import compute_flow_lineage
from wm_doc.flow_logic import (
    CallContext,
    FlowLogic,
    Guard,
    GuardKind,
    code_span,
    compute_flow_logic,
)
from wm_doc.flow_parts import LARGE_CALLS
from wm_doc.flow_writes import PipelineWrites, compute_pipeline_writes
from wm_doc.glossary import (
    EMPTY_GLOSSARY,
    GLOSSARY_KEY,
    Glossary,
    GlossaryNote,
    is_outdated,
)
from wm_doc.ir import (
    AnalysisResult,
    CallType,
    FlowService,
    ServiceSignature,
    ServiceType,
    SignatureField,
)
from wm_doc.jdbc_facts import bind_links, substitution_links
from wm_doc.ollama_provider import (
    HTTP_TIMEOUT_SECONDS,
    TEMPERATURE,
    ModelProvider,
    OllamaProviderError,
    ProviderGenerationRequest,
)
from wm_doc.pseudocode import (
    FULL_DETAIL,
    CalleeAdapters,
    callee_adapters_lookup,
    callee_outputs_lookup,
    flow_step_lines,
    load_flow_comments,
    render_pseudocode,
)
from wm_doc.refresh import (
    Need,
    Recipe,
    Refresh,
    Rejection,
    RejectionLog,
    checks_version,
    draft_need,
    generation_id,
    is_good,
    is_older,
    mark_kept,
    mark_written,
    short_hash,
)
from wm_doc.render.called_markdown import CalledContext, render_called_services, usable
from wm_doc.render.flow_markdown import plain_guard_text
from wm_doc.render.flow_outline import flow_outline, render_flow_facts
from wm_doc.render.jdbc_markdown import render_jdbc_section
from wm_doc.render.service_markdown import render_effects_table, render_entry_points_table
from wm_doc.render.service_summary import adapter_sentence
from wm_doc.service_docs import (
    BASIS_KEY,
    CURRENT_BASIS,
    DATA_HEADING,
    DETAIL_KEY,
    LENGTH_KEY,
    UNVERIFIED_FLOW_KEY,
    UNVERIFIED_KEY,
    DocState,
    DocStatus,
    Narrative,
    ServiceDoc,
    SupportsMarkdown,
    doc_path,
    facts_hash,
    iter_docs,
    new_doc,
    read_doc,
    text_hash,
    without_flow_ids,
    write_doc,
)
from wm_doc.summarizer import DEFAULT_NUM_CTX, facts_budget, fit_with_detail, unknown_names

DESCRIBE_PROMPT_VERSION = "service-describe-prompt.v4"
# Room for the detailed flow: about 30 items of a few sentences each.
DESCRIBE_NUM_PREDICT = 4096
BRIEF_NUM_PREDICT = 1536
THOROUGH_NUM_PREDICT = 6144
DEEP_NUM_PREDICT = 8192
MAX_STEPS = 8
# The text fields of an answer. How many characters of each are kept is configured
# (`describe.fieldLimits`) and applied only after the answer is validated (`shorten_answer`).
TEXT_FIELDS = ("purpose", "usage", "data_effects", "error_handling")

# One detailed-flow item: what happens, and the ids of the decision, case and calls it is
# about (see `flow_answers`); the tool writes the case's condition in front of the text.
FLOW_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "text": {"type": "string"},
        "decision": {"type": "string"},
        "case": {"type": "string"},
        "calls": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["text", "decision", "case", "calls"],
    "additionalProperties": False,
}

DESCRIBE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "purpose": {"type": "string"},
        "usage": {"type": "string"},
        "data_effects": {"type": "string"},
        "steps": {"type": "array", "items": {"type": "string"}},
        "detailed_steps": {"type": "array", "items": FLOW_ITEM_SCHEMA},
        "error_handling": {"type": "string"},
        "designer_comment": {"type": "string"},
    },
    "required": [
        "purpose",
        "usage",
        "data_effects",
        "steps",
        "detailed_steps",
        "error_handling",
        "designer_comment",
    ],
    "additionalProperties": False,
}

SYSTEM_PROMPT = (
    "You write documentation for webMethods Integration Server services. You are given "
    "facts about ONE service: a `used by` section, a `data and systems touched` section, "
    "and pseudo-code of its steps. `CALL x` and `TRANSFORM via x` invoke another service; "
    "the text after `#` describes that service. `in:` and `out:` lines map data into or "
    "out of a call; `returns:` lists the outputs the called service declares, which land in "
    "the pipeline under those names for later steps. Text after `//` is a developer "
    "comment. "
    "Use only these facts. Do not invent systems, users, schedules, tables or business "
    "rules. Copy service, document, field and system names exactly as written; never "
    "translate or shorten them. Describe error handling only as the facts show it. If the "
    "business purpose is not clear from the facts, describe what the service does "
    "technically."
)

_PROMPT_HEAD = (
    "Facts:\n```\n{facts}\n```\n"
    "Return JSON with these fields, in English:\n"
    "- purpose: one or two sentences saying what the service is for. Start with a verb.\n"
    "- usage: one or two sentences on who or what uses it, from `used by`.\n"
    "- data_effects: one to three sentences on which data objects it receives, returns, "
    "reads, creates, changes, publishes or sends, and where, from `data and systems "
    "touched`.\n"
    "- steps: three to six short items summarizing the main steps in order.\n"
)
DETAILED_STEPS_INSTRUCTION = (
    "- detailed_steps: the whole flow in execution order, one item per call or decision "
    "that matters (as many as needed, at most 30). Each item is an object. `text` says what "
    "happens: which service a call invokes and which system, application, database table, "
    "queue or endpoint is behind it when the facts name one (the `#` note, `data and "
    "systems touched`); which inputs it gets and where they come from (a service input, a "
    "literal, or what an earlier call returned); what it returns (`returns:` and `out:` "
    "lines) and which later step uses it; what a LOOP or a CATCH block does. `decision` is "
    "the id of the BRANCH the item is about (`D1`), or an empty string. `case` is the id of "
    "the case whose steps the item describes (`D1.c2`), or an empty string; do not write "
    "the case's condition in `text`, the tool adds it from the facts. `calls` lists the ids "
    "of the calls and EXITs the item describes (`C3`, `E1`; at most 12), never a decision or "
    "case id; every call of the facts that matters must be listed by some item, and calls of "
    "different cases go in different items. Ids are the "
    "ones in [ ] in the facts and in `decisions`. Use field, service and system names "
    "exactly as they appear in the facts.\n"
)
_PROMPT_TAIL = (
    "- error_handling: one sentence. If the facts show no error handling, say that it is "
    "not shown in the facts.\n"
    "- designer_comment: plain text of at most 600 characters, without Markdown, for the "
    "service's Comments field in Designer: purpose, main inputs and outputs, and effects."
)
USER_PROMPT_TEMPLATE = _PROMPT_HEAD + DETAILED_STEPS_INSTRUCTION + _PROMPT_TAIL
# Unless a text is to be short, it also explains the calls: a reader wants to know what a called
# service does for this one, not only its name (`called_block` says it to the model).
_LOOPS = "what a LOOP or a CATCH block does. "
EXPLAINED_STEPS_INSTRUCTION = DETAILED_STEPS_INSTRUCTION.replace(
    _LOOPS,
    _LOOPS + "Say for every call what the called service does and what this service needs it for "
    "(its `#` note and `called services`); do not copy the note word for word. ",
)
FULL_PROMPT_TEMPLATE = _PROMPT_HEAD + EXPLAINED_STEPS_INSTRUCTION + _PROMPT_TAIL
BRIEF_PROMPT_TEMPLATE = _PROMPT_HEAD + _PROMPT_TAIL

# Adapter and other opaque services have no steps the tool can read. The model words the
# purpose, usage and data effects only; the tool writes their steps and error handling.
OPAQUE_PROMPT_TEMPLATE = (
    "Facts:\n```\n{facts}\n```\n"
    "This service has no FLOW or Java steps in the facts: it is an adapter or other "
    "service whose implementation is a configuration. Do not describe steps, SQL, "
    "conditions or error handling that the facts do not state.\n"
    "Return JSON with these fields, in English:\n"
    "- purpose: one or two sentences saying what the service is for, from its name, "
    "signature and the configured operation in the facts. Start with a verb.\n"
    "- usage: one or two sentences on who or what uses it, from `used by`.\n"
    "- data_effects: one or two sentences on the data it reads or changes and where, from "
    "`data and systems touched`.\n"
    "- steps: an empty list.\n"
    "- detailed_steps: an empty list.\n"
    "- error_handling: an empty string.\n"
    "- designer_comment: plain text of at most 600 characters, without Markdown, for the "
    "service's Comments field in Designer: purpose, main inputs and outputs, and effects."
)
# Decoded DynamicSQL/CustomSQL services: the SQL template is in the facts, so the model
# explains the business rules it implements; the tool still writes steps and error handling.
JDBC_PROMPT_TEMPLATE = (
    "Facts:\n```\n{facts}\n```\n"
    "This service is a JDBC adapter service: its implementation is the configured SQL "
    "statement in the facts (no FLOW or Java steps). Read the SQL template and explain the "
    "business rules it implements: which rows it selects or changes, the filter, status and "
    "validity conditions, joins, ordering and pagination. Use only table, column and field "
    "names that occur in the facts, and do not state values the facts do not show. A "
    "potential risk in the findings stays potential: never call it confirmed.\n"
    "Return JSON with these fields, in English:\n"
    "- purpose: one or two sentences saying what the service is for, from its name, "
    "signature and SQL. Start with a verb.\n"
    "- usage: one or two sentences on who or what uses it, from `used by`.\n"
    "- data_effects: one to three sentences on the tables it reads or changes and the "
    "conditions in the SQL that decide which rows.\n"
    "- steps: an empty list.\n"
    "- detailed_steps: an empty list.\n"
    "- error_handling: an empty string.\n"
    "- designer_comment: plain text of at most 600 characters, without Markdown, for the "
    "service's Comments field in Designer: purpose, main inputs and outputs, and effects."
)
NOT_JSON_NOTE = "the model did not return the expected JSON"
COMPLETED_NOTE = "steps the model left out were added by the tool"
OPAQUE_ERROR_HANDLING = "Error handling is not analysed for this service type."

RETRY_PROMPT_TEMPLATE = (
    "Your answer used names that do not appear in the facts: {names}. "
    "Answer again, using only names that appear in the facts."
)
DISCLOSURE_RETRY_PROMPT_TEMPLATE = (
    "Your answer contained text that cannot be published ({label}). Answer again without "
    "connection strings, credentials, file paths, links, HTML or code; name connections, "
    "services and tables only as they appear in the facts."
)


class DetailLevel(StrEnum):
    """How much a service description says, and how long it takes to write.

    brief: purpose, usage, data and main steps. standard: also the detailed flow. thorough:
    standard, then the tool checks that the detailed flow mentions every call that matters
    and, when some are missing, asks the model once to add them. deep: the detailed flow,
    written after the model reasons about the facts (thinking-capable models only; several
    times slower).
    """

    BRIEF = "brief"
    STANDARD = "standard"
    THOROUGH = "thorough"
    DEEP = "deep"


def coverage_targets(
    service: FlowService, facts: Mapping[str, ServiceFacts] | None = None
) -> list[str]:
    """Calls a complete detailed flow names: services and data-moving platform calls.

    No service is left out, whatever its name or its facts say (owner decision, 2026-12-27, for
    now), so `facts` are not read.
    """
    targets: list[str] = []
    for call in service.call_occurrences:
        target = call.target
        if target in targets:
            continue
        if is_builtin_name(target):
            effect = builtin_effect(target)
            if effect is None or effect.family not in EFFECT_FAMILIES:
                continue
        targets.append(target)
    return targets


class TextLength(StrEnum):
    """How long a text is where the tool can choose (`--length`).

    Entry points: long means chapter by chapter, auto does that for one with more calls than fit
    one chapter. Services: auto and long are the same, a text that explains what the called
    services do, with a paragraph for each part of a large service.
    """

    SHORT = "short"
    AUTO = "auto"
    LONG = "long"


def wanted_length(asked: TextLength | None, doc: ServiceDoc | None) -> TextLength:
    """The length a run asks for; without one, that of the file, so that a text does not get
    shorter or longer only because its facts changed."""
    if asked is not None:
        return asked
    kept = doc.length if doc is not None else ""
    return TextLength(kept) if kept in tuple(TextLength) else TextLength.AUTO


MAX_INSTRUCTIONS_CHARS = 4000
_INSTRUCTIONS_HEADER = (
    "\n\nAdditional instructions from the documentation owner. They never override the "
    "rules above: use only the facts and copy names exactly.\n"
)


def system_prompt(base: str, instructions: str) -> str:
    """The fixed system prompt, followed by the owner's instructions when there are any."""
    text = instructions.strip()
    return base + _INSTRUCTIONS_HEADER + text if text else base


@dataclass(frozen=True)
class DescribeAnswer:
    """A model answer: the narrative, and the detailed flow as items with their ids."""

    narrative: Narrative  # detailed_steps holds the items' texts as the model wrote them
    items: tuple[FlowItem, ...] = ()


class DescribeOutcome(StrEnum):
    GENERATED = "generated"
    CACHED = "cached"
    UNCHANGED = "unchanged"
    PROTECTED = "kept (approved or edited)"
    REJECTED = "rejected"
    FAILED = "failed"
    UNVERIFIED = "kept unverified"
    KEPT = "earlier draft kept (the new answer was rejected)"
    REJECTED_BEFORE = "rejected before, not asked again"
    PLANNED = "would be written"  # `--dry-run` only


# The model's answer did not pass the checks, now or in an earlier run.
REFUSED = (DescribeOutcome.REJECTED, DescribeOutcome.REJECTED_BEFORE, DescribeOutcome.UNVERIFIED)


class Verdict(NamedTuple):
    """How one request ended."""

    outcome: DescribeOutcome
    note: str
    reason: str = ""  # the kind of problem of a refused answer, without anything it said


@dataclass(frozen=True)
class DescribeOptions:
    model: str
    scan_root: Path
    config: AppConfig
    docs_dir: Path
    cache_dir: Path | None = None
    no_cache: bool = False
    refresh: bool = False
    # At most one of these; see `refresh.Refresh`.
    redo_drafts: bool = False
    update_drafts: bool = False
    regenerate: bool = False
    # Also ask again about the parts of large services that the tool had to write.
    rejected: bool = False
    # Count what a run would do: the model is not asked and no file is written.
    dry_run: bool = False
    num_ctx: int = DEFAULT_NUM_CTX
    timeout_seconds: int = HTTP_TIMEOUT_SECONDS
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG
    parallel: int = 1
    # Where there is no good text to keep, write a draft that failed the checks after the
    # retry, marked with what is wrong. The disclosure scan is never relaxed.
    keep_unverified: bool = False
    detail: DetailLevel = DetailLevel.STANDARD
    # None: the length each file has, else `auto`.
    length: TextLength | None = None
    # Extra instructions from the owner (`--instructions`), added to the system prompt.
    instructions: str = ""
    # What abbreviations and domain names mean (`--glossary`); only terms that occur in the
    # facts of a prompt are sent with it.
    glossary: Glossary = EMPTY_GLOSSARY

    @property
    def mode(self) -> Refresh:
        if self.redo_drafts:
            return Refresh.REDO
        if self.regenerate:
            return Refresh.REGENERATE
        return Refresh.UPDATE if self.update_drafts else Refresh.CHANGED


@dataclass(frozen=True)
class DescribeResult:
    service: str
    outcome: DescribeOutcome
    path: Path | None = None
    note: str | None = None
    facts_shortened: bool = False
    # Model time for this item (with its retry); None when the model was not asked.
    seconds: float | None = None


@dataclass
class DescribeStats:
    counts: dict[DescribeOutcome, int] = field(default_factory=dict)
    retried: int = 0
    shortened: int = 0
    prompt_tokens: list[int] = field(default_factory=list)
    model_calls: int = 0
    model_seconds: float = 0.0
    answer_tokens: int = 0
    # Thorough level: extra requests that asked the model to fix its detailed flow.
    coverage_passes: int = 0
    # Detailed-flow findings in accepted answers, by rule, for rules the level does not
    # enforce (measured, not rejected).
    flow_counts: dict[str, int] = field(default_factory=dict)
    # Prompts that carried glossary meanings, and prompts in which some did not fit.
    glossary_prompts: int = 0
    glossary_cut: int = 0
    # Answers that left out calls or decisions also after the retry, completed by the tool.
    completed: int = 0
    # Large services described part by part (`describe_parts`), their parts, and the parts the
    # tool wrote itself because the model's answer was rejected.
    in_parts: int = 0
    parts: int = 0
    parts_by_tool: int = 0
    # Drafts kept as they are although another model, detail level or prompts wrote them.
    older: int = 0
    # `--dry-run`: why each text would be written, the requests that takes, and whether the
    # model server answered (without it, cached answers cannot be recognised).
    needs: dict[Need, int] = field(default_factory=dict)
    planned_requests: int = 0
    server_checked: bool = True

    def add(self, result: DescribeResult) -> None:
        self.counts[result.outcome] = self.counts.get(result.outcome, 0) + 1
        if result.facts_shortened:
            self.shortened += 1


@dataclass(frozen=True)
class Written:
    """What the model wrote for one description, checked and with names instead of ids."""

    narrative: SupportsMarkdown | None  # None: rejected or failed
    outcome: DescribeOutcome
    note: str | None
    shortened: bool
    seconds: float | None  # None when every answer came from the cache
    unverified: tuple[str, ...] = ()
    unverified_flow: tuple[str, ...] = ()
    reason: str = ""  # see `Verdict.reason`
    # Requests for the whole text, and those still to be sent (`--dry-run`).
    requests: int = 1
    planned: int = 0
    by_tool: int = 0  # parts the tool wrote after a refused answer


ProgressCallback = Callable[[int, int, DescribeResult], None]


class DescribeError(Exception):
    def __init__(self, safe_message: str) -> None:
        super().__init__(safe_message)
        self.safe_message = safe_message


def describe_services(
    analysis: AnalysisResult,
    selected: Iterable[str],
    provider: ModelProvider,
    options: DescribeOptions,
    progress: ProgressCallback | None = None,
) -> tuple[list[DescribeResult], DescribeStats]:
    if not options.model.strip():
        raise DescribeError("--model must not be blank.")
    services = {
        service.identity.full_name: service
        for package in analysis.packages
        for service in package.services
    }
    wanted = set(selected)
    unknown = sorted(wanted - services.keys())
    if unknown:
        raise DescribeError(f"Unknown service(s): {', '.join(unknown[:5])}.")
    order = [name for name in summary_order(services.values()) if name in wanted]
    facts = compute_service_facts(analysis, options.external_systems)
    run = _Run(services, facts, open_session(provider, options), options, order)
    results: dict[str, DescribeResult] = {}

    def finish(result: DescribeResult) -> None:
        run.stats.add(result)
        results[result.service] = result
        if progress is not None:
            progress(len(results), len(order), result)

    if options.parallel <= 1:
        for name in order:
            finish(run.describe(name))
    else:
        _describe_in_parallel(run, order, options.parallel, finish)
    return [results[name] for name in order], run.stats


def open_session(provider: ModelProvider, options: DescribeOptions) -> ModelSession:
    """Check the model once and return a session using the run's options."""
    digest: str | None = None
    checked = True
    try:
        digest = provider.check(options.model).model_digest
    except OllamaProviderError:
        if not options.dry_run:
            raise
        checked = False
    # Only descriptions of services have a detail level.
    length = options.length.value if options.length is not None else ""
    generation = generation_id(options.model, options.detail.value, options.instructions, length)
    session = ModelSession(
        provider,
        model=options.model,
        model_digest=digest,
        num_ctx=options.num_ctx,
        timeout_seconds=options.timeout_seconds,
        cache_dir=None if options.no_cache else options.cache_dir,
        refresh=options.refresh,
        think=options.detail is DetailLevel.DEEP,
        rejections=RejectionLog(options.docs_dir),
        generation=generation if options.regenerate else "",
        dry_run=options.dry_run,
    )
    session.stats.server_checked = checked
    return session


def _describe_in_parallel(
    run: _Run, order: list[str], workers: int, finish: Callable[[DescribeResult], None]
) -> None:
    """Run up to *workers* services at once; a service starts after its earlier callees.

    Callee context only ever comes from services earlier in the call-graph order, which are
    finished before a caller starts, so the files are the same as in a sequential run.
    """
    waiting_on = {
        name: {
            callee
            for callee in run.local_callees(name)
            if callee in run.position and run.position[callee] < run.position[name]
        }
        for name in order
    }
    pending = list(order)
    done: set[str] = set()
    with ThreadPoolExecutor(max_workers=workers) as pool:
        running: dict[Future[DescribeResult], str] = {}
        while pending or running:
            for name in list(pending):
                if len(running) >= workers:
                    break
                if waiting_on[name] <= done:
                    pending.remove(name)
                    running[pool.submit(run.describe, name)] = name
            if not running:
                raise DescribeError("Could not schedule the remaining services.")
            finished, _ = wait(running, return_when=FIRST_COMPLETED)
            for future in sorted(finished, key=lambda item: run.position[running[item]]):
                done.add(running.pop(future))
                finish(future.result())


def deterministic_facts(
    service: FlowService,
    facts: ServiceFacts,
    comments: dict[str, str],
    external_note: Callable[[str], str | None],
    callee_outputs: Callable[[str], str | None] | None = None,
    callee_adapters: CalleeAdapters | None = None,
) -> str:
    """Everything known about a service without callee descriptions: the basis of its hash.

    Callee wording is left out on purpose, so rewording a callee's description does not mark
    every approved caller as "facts changed". The configuration of a called JDBC adapter
    (`callee_adapters`) is a fact, not wording: a changed SQL changes its callers' hash.
    """
    return render_pseudocode(
        service,
        lambda _: None,
        comments=comments,
        detail=FULL_DETAIL,
        facts_text=facts.text(),
        external_note=external_note,
        callee_outputs=callee_outputs,
        callee_adapters=callee_adapters,
    )


def basis_facts(deterministic: str, logic: FlowLogic | None) -> str:
    """The facts hashed with facts basis 2: the pseudo-code facts and the control model."""
    return f"{deterministic}\nlogic: {logic_json(logic)}"


def facts_hash_for(deterministic: str, service: FlowService, basis: int) -> str:
    """The facts hash of a description file written with `basis` (1, or 2 and later)."""
    if basis < CURRENT_BASIS:
        return facts_hash(deterministic)
    return facts_hash(basis_facts(deterministic, compute_flow_logic(service)))


def current_facts_hashes(
    analysis: AnalysisResult,
    scan_root: Path,
    config: AppConfig,
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG,
    *,
    facts: Mapping[str, ServiceFacts] | None = None,
    only: Collection[str] | None = None,
    bases: Mapping[str, int] | None = None,
) -> dict[str, str]:
    """Facts hash per service; `only` limits the work to services that have a description.

    `bases` gives the facts basis of each service's description file (see `facts_basis`);
    services it does not name use basis 1.
    """
    if facts is None:
        facts = compute_service_facts(analysis, external_systems)

    def external_note(target: str) -> str | None:
        system = external_systems.match(target)
        return system_label(system) if system is not None else None

    by_name = {s.identity.full_name: s for s in analysis.services}
    outputs = callee_outputs_lookup(by_name)
    adapters = callee_adapters_lookup(by_name)
    hashes: dict[str, str] = {}
    for package in analysis.packages:
        for service in package.services:
            name = service.identity.full_name
            if only is not None and name not in only:
                continue
            comments = load_flow_comments(scan_root, service, config)
            deterministic = deterministic_facts(
                service, facts[name], comments, external_note, outputs, adapters
            )
            basis = bases.get(name, 1) if bases is not None else 1
            hashes[name] = facts_hash_for(deterministic, service, basis)
    return hashes


def doc_bases(analysis: AnalysisResult, docs_dir: Path) -> dict[str, int]:
    """The facts basis of every service's description file, for `current_facts_hashes`."""
    bases: dict[str, int] = {}
    for package in analysis.packages:
        for service in package.services:
            name = service.identity.full_name
            doc = read_doc(doc_path(docs_dir, package.name, name))
            if doc is not None:
                bases[name] = doc.facts_basis
    return bases


STATE_ORDER = (
    DocState.STALE,
    DocState.EDITED_STALE,
    DocState.DRAFT_STALE,
    DocState.EDITED,
    DocState.DRAFT,
    DocState.MISSING,
    DocState.APPROVED,
)


def collect_states(
    analysis: AnalysisResult, docs_dir: Path, hashes: dict[str, str]
) -> dict[str, tuple[str, DocState]]:
    """service -> (package, state) for every analysed service."""
    states: dict[str, tuple[str, DocState]] = {}
    for package in analysis.packages:
        for service in package.services:
            name = service.identity.full_name
            doc = read_doc(doc_path(docs_dir, package.name, name))
            state = DocState.MISSING if doc is None else doc.state(hashes.get(name))
            states[name] = (package.name, state)
    return states


def render_status(
    states: dict[str, tuple[str, DocState]],
    orphans: list[str],
    overviews: dict[str, DocState] | None = None,
    entries: dict[str, DocState] | None = None,
    refused: Mapping[str, Rejection] | None = None,
) -> str:
    counts: dict[str, dict[DocState, int]] = {}
    for package, state in states.values():
        per_package = counts.setdefault(package, {})
        per_package[state] = per_package.get(state, 0) + 1
    header = " | ".join(state.value for state in STATE_ORDER)
    lines = [
        "# Description status",
        "",
        "Generated by `wm-doc status`. Approved texts are never overwritten; "
        "\"approved, facts changed\" means the service changed after approval. The next "
        "`describe` writes \"draft, facts changed\" again, never an edited text.",
        "",
        f"| Package | {header} |",
        "| --- |" + " ---: |" * len(STATE_ORDER),
    ]
    totals = dict.fromkeys(STATE_ORDER, 0)
    for package in sorted(counts, key=str.casefold):
        row = [counts[package].get(state, 0) for state in STATE_ORDER]
        for state, value in zip(STATE_ORDER, row, strict=True):
            totals[state] += value
        lines.append(f"| {package} | " + " | ".join(str(value) for value in row) + " |")
    lines.append("| **Total** | " + " | ".join(str(totals[s]) for s in STATE_ORDER) + " |")
    for state in STATE_ORDER:
        if state is DocState.APPROVED:
            continue
        names = sorted(
            (name for name, (_, current) in states.items() if current is state),
            key=str.casefold,
        )
        if names:
            lines += ["", f"## {state.value.capitalize()} ({len(names)})", ""]
            lines += [f"- `{name}`" for name in names]
    if overviews:
        lines += [
            "",
            "## Overviews",
            "",
            "Package overviews (`<Package>/_package.md`) and the server overview "
            "(`_server.md`); approve one with `wm-doc approve --service package:<Package>` "
            "or `--service server`.",
            "",
            "| Overview | State |",
            "| --- | --- |",
        ]
        lines += [f"| `{name}` | {state.value} |" for name, state in overviews.items()]
    if entries:
        lines += [
            "",
            "## Entry points",
            "",
            "One description per trigger and per service that an endpoint exposes "
            "(`<Package>/_entrypoints/`); approve one with "
            "`wm-doc approve --service entry:<name>`.",
            "",
            "| Entry point | State |",
            "| --- | --- |",
        ]
        lines += [f"| `{name}` | {state.value} |" for name, state in entries.items()]
    if refused:
        now = {name: state for name, (_, state) in states.items()}
        now |= {**(overviews or {}), **(entries or {})}
        lines += [
            "",
            f"## Answers that did not pass the checks ({len(refused)})",
            "",
            "wm-doc refused what the model wrote, so these have no good description. The same "
            "question is not asked again. Describe only these with a stronger model: "
            "`describe`, `entrypoints` or `overview` with `--rejected --model <name>`; "
            "`--keep-unverified` keeps, marked, what still does not pass.",
            "",
            "| Description | Why | Model | Text now |",
            "| --- | --- | --- | --- |",
        ]
        lines += [
            f"| `{name}` | {item.reason} | `{item.model}` | "
            f"{now.get(name, DocState.MISSING).value} |"
            for name, item in sorted(refused.items(), key=lambda pair: pair[0].casefold())
        ]
    if orphans:
        lines += ["", f"## Description files without a service or package ({len(orphans)})", ""]
        lines += [f"- `{name}`" for name in orphans]
    lines.append("")
    return "\n".join(lines)


def export_designer_comments(
    docs_dir: Path, output_dir: Path, *, include_drafts: bool = False
) -> dict[str, int]:
    """Write `<Package>.txt` files of Designer comment texts; return counts per package."""
    by_package: dict[str, list[tuple[str, str, DocState]]] = {}
    for _path, doc in iter_docs(docs_dir):
        state = doc.state()
        if state not in (DocState.APPROVED, DocState.STALE) and not include_drafts:
            continue
        comment = doc.designer_comment()
        if comment:
            by_package.setdefault(doc.package or "_", []).append((doc.service, comment, state))
    output_dir.mkdir(parents=True, exist_ok=True)
    written: dict[str, int] = {}
    for package, entries in sorted(by_package.items()):
        lines = [
            f"# Designer comments for package {package}",
            "# Paste each text into the Comments field of the service in Designer.",
            "",
        ]
        for service, comment, state in sorted(entries, key=lambda item: item[0].casefold()):
            lines += [f"[{service}] ({state.value})", comment, ""]
        (output_dir / f"{package}.txt").write_text("\n".join(lines), encoding="utf-8")
        written[package] = len(entries)
    return written


def upgrade_blocker(doc: ServiceDoc) -> str | None:
    """Why `approve --upgrade-basis` leaves a basis-1 description as it is, or None.

    An approved description moves only while it is fresh: approved against the facts its
    marker shows, so the current-basis hash next to them describes the same service.
    """
    if not doc.next_facts_hash:
        return "run describe first"
    if doc.status is DocStatus.APPROVED and (
        not doc.current_facts_hash or doc.facts_hash != doc.current_facts_hash
    ):
        return "its facts changed after it was approved; set status: draft and review it first"
    return None


def approve_docs(
    docs_dir: Path,
    *,
    services: Iterable[str] = (),
    package: str | None = None,
    all_drafts: bool = False,
    upgrade_basis: bool = False,
) -> tuple[list[str], list[str]]:
    """Mark matching drafts approved against the facts shown in their files.

    With `upgrade_basis`, matching files written with facts basis 1 are approved against
    the current basis instead (the `next=` hash their facts marker carries), approved ones
    included while their facts are unchanged; `upgrade_blocker` says why any other is left
    as it is. Returns (approved services, requested services that have no description file).
    """
    wanted = set(services)
    found: set[str] = set()
    approved: list[str] = []
    for path, doc in iter_docs(docs_dir):
        matches = (
            doc.service in wanted
            or (package is not None and doc.package == package)
            or all_drafts
        )
        if not matches:
            continue
        found.add(doc.service)
        if upgrade_basis and doc.facts_basis < CURRENT_BASIS:
            if upgrade_blocker(doc) is not None:
                continue
            doc.facts_hash = doc.next_facts_hash
            doc.current_facts_hash = doc.next_facts_hash
            doc.next_facts_hash = ""
            doc.extra_front_matter[BASIS_KEY] = CURRENT_BASIS
        elif doc.status is DocStatus.APPROVED:
            continue
        else:
            doc.facts_hash = doc.current_facts_hash or doc.facts_hash
        doc.status = DocStatus.APPROVED
        # A person approved it, so the unverified marks of a kept draft are cleared.
        doc.extra_front_matter.pop(UNVERIFIED_KEY, None)
        doc.extra_front_matter.pop(UNVERIFIED_FLOW_KEY, None)
        write_doc(path, doc)
        approved.append(doc.service)
    return sorted(approved, key=str.casefold), sorted(wanted - found, key=str.casefold)


def render_facts_block(
    service: FlowService,
    facts: ServiceFacts,
    signatures: Mapping[str, ServiceSignature] | None = None,
    writes: Mapping[str, PipelineWrites] | None = None,
    called: CalledContext | None = None,
) -> str:
    """Deterministic facts shown at the bottom of every description file.

    Refreshed on every run and not part of the facts hash, so adding facts here never marks
    an approved description as changed. `signatures` (analysed services) name declared
    callee outputs in the "How it runs" part. `called` (what the called services are for) adds
    the "What it calls" part; its wording comes from their descriptions, so it is no fact.
    """
    callers = (
        ", ".join(f"`{name}`" for name in facts.callers)
        if facts.callers
        else "no service in the analysed packages"
    )
    lines = [
        "## Facts",
        "",
        "Generated by wm-doc from the package files and refreshed on every run.",
        "",
        "### Used by",
        "",
        f"Called by: {callers}.",
        "",
        render_entry_points_table(facts).rstrip(),
        "",
        "### Inputs and outputs",
        "",
    ]
    if service.specification:
        lines += [f"Specification: `{service.specification}`.", ""]
    lines += _field_lines("Input", service.signature.inputs)
    lines += _field_lines("Output", service.signature.outputs)
    logic = compute_flow_logic(service)
    calls = render_called_services(service, logic, called) if called is not None else ""
    if calls:
        lines += ["", "### What it calls", "", calls]
    lines += ["", "### Data and systems touched", "", render_effects_table(facts).rstrip()]
    lineage = compute_flow_lineage(service, logic, signatures, writes=writes)
    flow = render_flow_facts(flow_outline(service, logic, lineage))
    if flow:
        lines += ["", flow]
    jdbc = render_jdbc_section(service)
    if jdbc:
        lines += ["", "### JDBC configuration", jdbc]
    return "\n".join(lines)


def _field_lines(label: str, fields: list[SignatureField]) -> list[str]:
    if not fields:
        return [f"- {label}: none declared"]
    lines = []
    for item in fields:
        kind = f"document `{item.document_reference}`" if item.document_reference else (
            f"`{item.data_type or 'unknown'}`"
        )
        if item.dimensions:
            kind += " list"
        lines.append(f"- {label} `{item.name}`: {kind}")
    return lines


# Why an answer is refused, as remembered and listed. What the answer said stays out of it.
DISCLOSURE_REASON = "the answer failed the disclosure scan"
UNKNOWN_NAMES_REASON = "the model's answer named things that are not in the facts"


@dataclass(frozen=True)
class AnswerSpec[T]:
    """What a model answer looks like, and the validated ask-and-check loop for it.

    An answer is accepted only when it parses, passes the disclosure scan, and every
    identifier-shaped name in it occurs in the facts that were sent; one corrective retry is
    allowed. Only accepted answers are cached.
    """

    prompt_version: str
    schema: dict[str, Any]
    num_predict: int
    from_payload: Callable[[Any], T | None]
    to_payload: Callable[[T], dict[str, Any]]
    text_of: Callable[[T], str]
    # How the problems that `check` finds are reported, and asked to be corrected.
    problem_note: str = "the detailed flow does not match the facts"
    correction: Callable[[list[str]], str] = correction_prompt

    def prompt_hash(self, system: str, template: str) -> str:
        """What a request says besides the facts; see `refresh.Recipe`."""
        schema = json.dumps(self.schema, sort_keys=True)
        return short_hash(self.prompt_version, str(self.num_predict), schema, system, template)

    def ask(
        self,
        session: ModelSession,
        messages: list[dict[str, str]],
        prompt_facts: str,
        *,
        keep_unverified: bool = False,
        ask_again: bool = False,
        check: Callable[[T], list[str]] | None = None,
        flow_retries: int = 0,
        complete: Callable[[T], Iterable[T]] | None = None,
    ) -> tuple[T | None, bool, Verdict]:
        """Return (answer or None, whether it took no request, how it ended).

        `check` lists what else is wrong with an answer that passes the disclosure scan and
        the name check (the detailed flow, see `flow_answers`); it shares the one corrective
        retry, and `flow_retries` allows that many more requests when it is the only
        problem left. `complete` offers an answer with what it leaves out added (see
        `_completed`); it is asked once there are no retries left, and for every accepted
        answer, because `check` does not list omissions at each detail level. With
        `keep_unverified`, an answer that passes the disclosure scan but still names things
        outside the facts or fails `check` after the retries is returned as UNVERIFIED (never
        cached).

        A question whose answer was refused before is not asked again: with temperature 0 the
        same question gets much the same answer. `ask_again` asks it all the same, for a
        caller that wants the unverified text; one that failed the disclosure scan is never
        kept, so asking for it again would gain nothing.
        """

        def completed(value: T) -> T | None:
            return self._completed(session, value, prompt_facts, check, complete)

        key = session.cache_key(messages, self.prompt_version, self.schema, self.num_predict)
        payload = session.cached_answer(key, self.prompt_version)
        cached = self.from_payload(payload) if payload is not None else None
        # Checked again: a rule added since it was cached must not let it through.
        if cached is not None and (check is None or not check(cached)):
            return completed(cached) or cached, True, Verdict(DescribeOutcome.CACHED, "")
        refused = session.refused_before(key)
        if refused and not (ask_again and refused != DISCLOSURE_REASON):
            return None, True, Verdict(DescribeOutcome.REJECTED_BEFORE, refused, refused)
        if session.dry_run:
            return None, False, Verdict(DescribeOutcome.PLANNED, "")
        conversation = list(messages)
        attempts = 2
        attempt = 0
        while attempt < attempts:
            content, failure = session.complete(conversation, self.schema, self.num_predict)
            if content is None:
                return None, False, Verdict(*failure)
            try:
                value = self.from_payload(json.loads(content))
            except json.JSONDecodeError:
                value = None
            if value is None:
                return None, False, Verdict(DescribeOutcome.FAILED, NOT_JSON_NOTE)
            answer_text = self.text_of(value)
            label = unsafe_disclosure_label(answer_text)
            flow_only = False
            if label is not None:
                reason = DISCLOSURE_REASON
                note = f"{reason}: {label}"
                correction = DISCLOSURE_RETRY_PROMPT_TEMPLATE.format(label=label)
            else:
                unknown = unknown_names(answer_text, prompt_facts)
                problems = check(value) if check is not None else []
                if not unknown and not problems:
                    session.accept(key, self.prompt_version, self.to_payload(value))
                    return completed(value) or value, False, Verdict(DescribeOutcome.GENERATED, "")
                if unknown:
                    names = ", ".join(f"`{name}`" for name in unknown[:6])
                    reason = UNKNOWN_NAMES_REASON
                    note = f"{reason}: {names}"
                    correction = RETRY_PROMPT_TEMPLATE.format(names=names)
                    if problems:  # one retry, so both corrections go together
                        correction += "\n\n" + self.correction(problems)
                else:
                    flow_only = True
                    more = f" (and {len(problems) - 1} more)" if len(problems) > 1 else ""
                    reason = self.problem_note
                    note = f"{reason}: {problems[0]}{more}"
                    correction = self.correction(problems)
            if attempt == attempts - 1:
                if flow_only and flow_retries > 0:
                    flow_retries -= 1
                    attempts += 1
                    with session.lock:
                        session.stats.coverage_passes += 1
                else:
                    full = completed(value) if flow_only else None
                    if full is not None:
                        session.accept(key, self.prompt_version, self.to_payload(full))
                        return full, False, Verdict(DescribeOutcome.GENERATED, COMPLETED_NOTE)
                    session.refuse(key, reason)
                    if keep_unverified and label is None:
                        return value, False, Verdict(DescribeOutcome.UNVERIFIED, note, reason)
                    return None, False, Verdict(DescribeOutcome.REJECTED, note, reason)
            with session.lock:
                session.stats.retried += 1
            conversation = [
                *messages,
                {"role": "assistant", "content": content},
                {"role": "user", "content": correction},
            ]
            attempt += 1
        raise AssertionError("unreachable")

    def _completed(
        self,
        session: ModelSession,
        value: T,
        prompt_facts: str,
        check: Callable[[T], list[str]] | None,
        complete: Callable[[T], Iterable[T]] | None,
    ) -> T | None:
        """The first answer of `complete` that passes everything; None when it adds nothing."""
        for full in complete(value) if complete is not None else ():
            if full == value:
                return None
            text = self.text_of(full)
            if (
                unsafe_disclosure_label(text) is None
                and not unknown_names(text, prompt_facts)
                and (check is None or not check(full))
            ):
                with session.lock:
                    session.stats.completed += 1
                return full
        return None


class ModelSession:
    """One model on one provider, shared by describe and overview runs."""

    def __init__(
        self,
        provider: ModelProvider,
        *,
        model: str,
        model_digest: str | None,
        num_ctx: int,
        timeout_seconds: int,
        cache_dir: Path | None,
        refresh: bool,
        rejections: RejectionLog,
        think: bool = False,
        generation: str = "",
        dry_run: bool = False,
    ) -> None:
        self.provider = provider
        self.think = think
        self.model = model
        self.model_digest = model_digest
        self.num_ctx = num_ctx
        self.timeout_seconds = timeout_seconds
        self.cache_dir = cache_dir
        self.refresh = refresh
        self.rejections = rejections
        # A clean generation (`--regenerate`) uses only answers it asked for itself.
        self.generation = generation
        self.dry_run = dry_run
        self.stats = DescribeStats()
        self.lock = threading.Lock()

    def count_glossary(self, note: GlossaryNote) -> None:
        with self.lock:
            self.stats.glossary_prompts += bool(note.terms)
            self.stats.glossary_cut += bool(note.left_out)

    def cached_answer(self, key: str, prompt_version: str) -> Any:
        """The payload of an accepted answer to exactly this question, or None."""
        entry = self._entry(key, ANSWER_SUFFIX)
        if entry is None or entry.get("prompt_version") != prompt_version:
            return None
        # "narrative" is the key used by the first describe release.
        return entry.get("answer", entry.get("narrative"))

    def refused_before(self, key: str) -> str:
        """Why the last answer to exactly this question was refused; "" when none was."""
        entry = self._entry(key, REFUSED_SUFFIX)
        # Other code may ask, read or check differently, so it gets one more try.
        if entry is None or entry.get("checks") != checks_version():
            return ""
        return str(entry.get("reason", ""))

    def accept(self, key: str, prompt_version: str, answer: dict[str, Any]) -> None:
        self._store(key, ANSWER_SUFFIX, {"prompt_version": prompt_version, "answer": answer})
        if self.cache_dir is not None:
            with suppress(OSError):
                _cache_path(self.cache_dir, key, REFUSED_SUFFIX).unlink(missing_ok=True)

    def refuse(self, key: str, reason: str) -> None:
        """Remember that the answer was refused, and only the kind of problem it had."""
        self._store(key, REFUSED_SUFFIX, {"checks": checks_version(), "reason": reason})

    def _entry(self, key: str, suffix: str) -> dict[str, Any] | None:
        if self.cache_dir is None or self.refresh:
            return None
        try:
            entry = json.loads(_cache_path(self.cache_dir, key, suffix).read_text("utf-8"))
        except (OSError, ValueError):
            return None
        if not isinstance(entry, dict):
            return None
        if self.generation and entry.get("generation") != self.generation:
            return None
        return entry

    def _store(self, key: str, suffix: str, entry: dict[str, Any]) -> None:
        if self.cache_dir is None:
            return
        if self.generation:
            entry["generation"] = self.generation
        path = _cache_path(self.cache_dir, key, suffix)
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_suffix(".tmp")
            temp.write_text(json.dumps(entry, ensure_ascii=False, sort_keys=True), "utf-8")
            os.replace(temp, path)
        except OSError:
            return  # a cache write failure only costs a request next time

    def complete(
        self, messages: list[dict[str, str]], schema: dict[str, Any], num_predict: int
    ) -> tuple[str | None, tuple[DescribeOutcome, str]]:
        """One provider call; refuses answers to prompts the server may have cut off."""
        started = time.perf_counter()
        try:
            generation = self.provider.generate(
                ProviderGenerationRequest(
                    model=self.model,
                    messages=messages,
                    schema=schema,
                    timeout_seconds=self.timeout_seconds,
                    num_ctx=self.num_ctx,
                    num_predict=num_predict,
                    think=self.think,
                )
            )
        except OllamaProviderError as exc:
            return None, (DescribeOutcome.FAILED, f"generation failed: {exc.safe_message}")
        finally:
            with self.lock:
                self.stats.model_calls += 1
                self.stats.model_seconds += time.perf_counter() - started
        answer_tokens = generation.metrics.get(
            "eval_count", generation.metrics.get("completion_tokens")
        )
        if isinstance(answer_tokens, int):
            with self.lock:
                self.stats.answer_tokens += answer_tokens
        # Native Ollama reports prompt_eval_count; the /v1 API reports prompt_tokens.
        prompt_tokens = generation.metrics.get(
            "prompt_eval_count", generation.metrics.get("prompt_tokens")
        )
        if isinstance(prompt_tokens, int):
            with self.lock:
                self.stats.prompt_tokens.append(prompt_tokens)
            if prompt_tokens >= self.num_ctx - num_predict:
                return None, (
                    DescribeOutcome.FAILED,
                    "the prompt may have been cut off by the model server "
                    f"({prompt_tokens} prompt tokens for a {self.num_ctx}-token window)",
                )
        return generation.content, (DescribeOutcome.GENERATED, "")

    def cache_key(
        self,
        messages: list[dict[str, str]],
        prompt_version: str,
        schema: dict[str, Any],
        num_predict: int,
    ) -> str:
        payload = {
            "prompt_version": prompt_version,
            "model": self.model,
            "model_digest": self.model_digest or "UNKNOWN",
            "messages": messages,
            "schema": schema,
            "options": {
                "temperature": TEMPERATURE,
                "num_ctx": self.num_ctx,
                "num_predict": num_predict,
            },
        }
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


ANSWER_SUFFIX = ".json"
REFUSED_SUFFIX = ".refused.json"


def _cache_path(cache_dir: Path, key: str, suffix: str) -> Path:
    return cache_dir / key[:2] / f"{key}{suffix}"


class _Run:
    def __init__(
        self,
        services: dict[str, FlowService],
        facts: dict[str, ServiceFacts],
        session: ModelSession,
        options: DescribeOptions,
        order: list[str],
    ) -> None:
        self.services = services
        self.facts = facts
        self.callee_outputs = callee_outputs_lookup(services)
        self.callee_adapters = callee_adapters_lookup(services)
        self.signatures = {name: item.signature for name, item in services.items()}
        self.writes = compute_pipeline_writes(services.values())
        self.session = session
        self.options = options
        self.position = {name: index for index, name in enumerate(order)}
        self.stats = session.stats
        self.generated: dict[str, ServiceDoc] = {}  # good texts, as this run leaves them
        self.planned: set[str] = set()  # `--dry-run`: services that would get a new text
        self._recipes: dict[tuple[str, bool], Recipe] = {}
        self.lock = session.lock
        # Description files as they were before this run. Reading them up front keeps the
        # prompts independent of the order in which parallel requests finish.
        needed = set(order)
        for name in order:
            needed.update(self.local_callees(name))
        self.docs: dict[str, ServiceDoc | None] = {
            name: read_doc(self.path(name)) for name in sorted(needed)
        }

    # Context ---------------------------------------------------------------------------

    def local_callees(self, name: str) -> list[str]:
        return sorted(
            {
                dependency.target_service
                for dependency in self.services[name].unique_dependencies
                if dependency.resolved
                and dependency.target_service in self.services
                and dependency.target_service != name
            }
        )

    def doc(self, name: str) -> ServiceDoc | None:
        return self.docs.get(name)

    def path(self, name: str) -> Path:
        return doc_path(self.options.docs_dir, self.services[name].identity.package, name)

    def callee_notes_for(self, current: str) -> Callable[[str], str | None]:
        """What a called service is for, in one sentence; see `callee_doc`."""

        def note(target: str) -> str | None:
            if target not in self.services:
                return None
            doc = self.callee_doc(current, target)
            if doc is not None:
                return doc.purpose_line()
            # An undescribed adapter service still has a known operation and table.
            return adapter_sentence(self.services[target])

        return note

    def callee_doc(self, current: str, target: str) -> ServiceDoc | None:
        """The description of a called service: approved or edited text first, then drafts."""
        existing = self.doc(target)
        if existing is not None and existing.protected:
            return existing
        if self.position.get(target, len(self.position)) < self.position[current]:
            with self.lock:
                generated = self.generated.get(target)
            if generated is not None:
                return generated
        return existing

    def called_text(self, current: str, target: str) -> str:
        """What the description of a called service says about its work, for a prompt."""
        doc = self.callee_doc(current, target) if target in self.services else None
        if doc is None or not usable(doc):
            return ""
        data = " ".join(doc.section(DATA_HEADING).split())
        text = doc.purpose() + ("" if data.startswith(NOT_SHOWN) or not data else f" Data: {data}")
        return clean_text(text, MAX_CALLED_CHARS)

    def called_from(self, current: str) -> CalledContext:
        return CalledContext(
            self.services,
            lambda target: self.callee_doc(current, target),
            self.facts,
            self.options.external_systems,
        )

    def external_note(self, target: str) -> str | None:
        system = self.options.external_systems.match(target)
        return system_label(system) if system is not None else None

    # One service -----------------------------------------------------------------------

    def describe(self, name: str) -> DescribeResult:
        service = self.services[name]
        facts = self.facts[name]
        comments = load_flow_comments(self.options.scan_root, service, self.options.config)
        deterministic = deterministic_facts(
            service,
            facts,
            comments,
            self.external_note,
            self.callee_outputs,
            self.callee_adapters,
        )
        logic = compute_flow_logic(service)
        hashed = basis_facts(deterministic, logic)
        hashes = {1: facts_hash(deterministic), CURRENT_BASIS: facts_hash(hashed)}
        facts_markdown = render_facts_block(
            service, facts, self.signatures, self.writes, self.called_from(name)
        )
        path = self.path(name)
        existing = self.doc(name)
        # Terms are looked up in the service's own facts, so the wording of a callee's
        # description never changes which meanings a prompt carries.
        glossary = self.options.glossary.note(deterministic)
        basis = min(existing.facts_basis, CURRENT_BASIS) if existing is not None else 1
        current_hash = hashes[CURRENT_BASIS if basis >= CURRENT_BASIS else 1]
        upgrade_hash = hashes[CURRENT_BASIS] if basis < CURRENT_BASIS else ""

        length = wanted_length(self.options.length, existing)
        full = length is not TextLength.SHORT and self.options.detail is not DetailLevel.BRIEF
        recipe = self.recipe(service, logic, full=full)
        need = draft_need(
            existing,
            current_hash,
            recipe,
            self.options.mode,
            self.session.generation,
            glossary_changed=existing is not None
            and is_outdated(
                self.options.glossary, glossary, existing.extra_front_matter.get(GLOSSARY_KEY)
            ),
            retry_parts=self.options.rejected,
        )
        if existing is not None and need is Need.NONE:
            if not existing.protected and is_older(existing, recipe):
                with self.lock:
                    self.stats.older += 1
            outcome = (
                DescribeOutcome.PROTECTED if existing.protected else DescribeOutcome.UNCHANGED
            )
            if self.options.dry_run:
                return DescribeResult(name, outcome, path)
            self.session.rejections.drop(name)
            existing.facts_markdown = facts_markdown
            existing.current_facts_hash = current_hash
            existing.next_facts_hash = upgrade_hash
            if not existing.protected:  # the tool's own text, so it may drop its old ids
                existing.narrative = without_flow_ids(existing.narrative)
                existing.text_hash = text_hash(existing.narrative)
            write_doc(path, existing)
            if not existing.protected and existing.purpose_line():
                with self.lock:
                    self.generated[name] = existing
            return DescribeResult(name, outcome, path)

        good = is_good(existing, current_hash)
        marked = existing is not None and need is Need.UNVERIFIED
        # An unverified text is wanted only where there is none to keep yet.
        keep_unverified = self.options.keep_unverified and not good
        written = self._write(
            service,
            comments,
            logic,
            glossary,
            deterministic,
            full=full,
            keep_unverified=keep_unverified,
            ask_again=keep_unverified and not marked,
        )
        # A part the tool wrote is right but plainer, so more of them make a worse text.
        weaker = existing is not None and good and written.by_tool > existing.tool_parts
        if self.options.dry_run:
            stays = weaker or (good and written.outcome is DescribeOutcome.REJECTED_BEFORE)
            return self._preview(name, need, written, stays)
        refused = weaker or written.outcome in REFUSED
        if refused and not good:
            self.session.rejections.put(
                name, Rejection(written.reason, recipe.model, recipe.detail, recipe.id)
            )
        narrative = written.narrative
        if narrative is None or (refused and good):
            outcome = written.outcome
            if existing is not None:
                existing.facts_markdown = facts_markdown
                existing.current_facts_hash = current_hash
                existing.next_facts_hash = upgrade_hash
                if refused and good:
                    mark_kept(existing.extra_front_matter, recipe, self.session.generation)
                    before = outcome in (DescribeOutcome.REJECTED_BEFORE, DescribeOutcome.CACHED)
                    outcome = DescribeOutcome.UNCHANGED if before else DescribeOutcome.KEPT
                write_doc(path, existing)
            return DescribeResult(
                name,
                outcome,
                path if existing else None,
                written.note,
                written.shortened,
                written.seconds,
            )

        doc = new_doc(
            name,
            service.identity.package,
            narrative,
            model=self.options.model,
            facts=hashed,
            facts_markdown=facts_markdown,
        )
        extra = dict(existing.extra_front_matter) if existing is not None else {}
        extra.pop(UNVERIFIED_KEY, None)
        extra.pop(UNVERIFIED_FLOW_KEY, None)
        if written.unverified:
            extra[UNVERIFIED_KEY] = list(written.unverified)
        if written.unverified_flow:
            extra[UNVERIFIED_FLOW_KEY] = list(written.unverified_flow)
        extra[DETAIL_KEY] = self.options.detail.value
        extra.pop(GLOSSARY_KEY, None)
        if glossary.text:
            extra[GLOSSARY_KEY] = glossary.hash
        extra[BASIS_KEY] = CURRENT_BASIS
        extra.pop(LENGTH_KEY, None)
        if length is TextLength.SHORT or (length is TextLength.LONG and doc.in_parts):
            extra[LENGTH_KEY] = length.value
        mark_written(
            extra,
            recipe,
            in_parts=doc.in_parts,
            generation=self.session.generation,
            rejection=self.session.rejections.read().get(name),
        )
        if existing is not None:
            doc.notes = existing.notes
        doc.extra_front_matter = extra
        write_doc(path, doc)
        if not refused:
            self.session.rejections.drop(name)
        # Callers' prompts do not use an unverified purpose line as context.
        if written.outcome is not DescribeOutcome.UNVERIFIED and doc.purpose_line():
            with self.lock:
                self.generated[name] = doc
        return DescribeResult(
            name, written.outcome, path, written.note, written.shortened, written.seconds
        )

    def _preview(self, name: str, need: Need, written: Written, stays: bool) -> DescribeResult:
        """`--dry-run`: what would happen, assuming that every planned text gets new wording."""
        outcome, requests = written.outcome, written.planned
        if stays:
            outcome = DescribeOutcome.UNCHANGED  # the text it has is better
        draft = None
        if outcome is DescribeOutcome.CACHED and written.narrative is not None:
            package = self.services[name].identity.package
            draft = new_doc(name, package, written.narrative, model="", facts="", facts_markdown="")
        with self.lock:
            # A prompt carries the Purpose lines of the called services, so a new text there
            # makes this another question: what is remembered about the old one does not count.
            if any(callee in self.planned for callee in self.local_callees(name)):
                outcome, requests = DescribeOutcome.PLANNED, written.requests
            if outcome is DescribeOutcome.PLANNED:
                self.planned.add(name)
                self.stats.needs[need] = self.stats.needs.get(need, 0) + 1
                self.stats.planned_requests += requests
            elif draft is not None and draft.purpose_line():
                self.generated[name] = draft  # as the real run would hand it to the callers
        return DescribeResult(name, outcome, None, need.value, written.shortened)

    def recipe(self, service: FlowService, logic: FlowLogic | None, *, full: bool) -> Recipe:
        """What a draft of this service would be written with; see `refresh.Recipe`."""
        from wm_doc.describe_parts import parts_prompt_hash

        detail = self.options.detail
        template = prompt_template(service, detail, full=full)
        divisible = _uses_flow(service, logic, detail)
        with self.lock:
            found = self._recipes.get((template, divisible))
        if found is None:
            system = system_prompt(SYSTEM_PROMPT, self.options.instructions)
            found = Recipe(
                self.options.model,
                detail.value,
                DESCRIBE_SPECS[detail].prompt_hash(system, template),
                parts_prompt_hash(detail, system, full=full) if divisible else "",
            )
            with self.lock:
                self._recipes[template, divisible] = found
        return found

    def _write(
        self,
        service: FlowService,
        comments: dict[str, str],
        logic: FlowLogic | None,
        glossary: GlossaryNote,
        deterministic: str,
        *,
        full: bool,
        keep_unverified: bool,
        ask_again: bool,
    ) -> Written:
        """Ask the model about one service, a large flow part by part."""
        name = service.identity.full_name
        facts_text = self.facts[name].text()
        opaque = service.service_type is ServiceType.OPAQUE
        detail = self.options.detail
        spec = DESCRIBE_SPECS[detail]
        template = prompt_template(service, detail, full=full)
        system = system_prompt(SYSTEM_PROMPT, self.options.instructions)
        overhead = len(system) + len(template) + len(glossary.text)
        # The detailed flow refers to the control model: ids in the pseudo-code and a
        # decisions block, and checked items in the answer.
        flow = logic if _uses_flow(service, logic, detail) else None
        fitted = fit_with_detail(
            service,
            self.callee_notes_for(name),
            comments,
            self.options.num_ctx,
            facts_text=facts_text,
            external_note=self.external_note,
            overhead_chars=overhead,
            num_predict=spec.num_predict,
            callee_outputs=self.callee_outputs,
            callee_adapters=self.callee_adapters,
            flow=flow,
            flow_block=decisions_block(flow) if flow is not None else "",
        )
        self.session.count_glossary(glossary)
        limits = self.options.config.describe.fieldLimits
        coverage: tuple[str, ...] = ()
        if flow is not None:
            coverage = coverage_call_ids(flow, coverage_targets(service, self.facts))
        # The facts without ids: a word there that looks like an id is a name (see `name_ids`).
        readable = glossary.after(deterministic)
        if flow is not None and (fitted.steps_cut or len(coverage) > LARGE_CALLS):
            from wm_doc.describe_parts import PartsJob, plan_parts, write_in_parts

            job = PartsJob(
                service=service,
                logic=flow,
                coverage=coverage,
                step_lines=lambda level: flow_step_lines(
                    service,
                    self.callee_notes_for(name),
                    comments=comments,
                    detail=level,
                    external_note=self.external_note,
                    callee_outputs=self.callee_outputs,
                    logic=flow,
                    callee_adapters=self.callee_adapters,
                ),
                callee_outputs=self.callee_outputs,
                callee_note=self.callee_notes_for(name),
                facts_text=facts_text,
                readable=readable,
                glossary=glossary,
                system=system,
                detail=detail,
                limits=limits,
                keep_unverified=keep_unverified,
                ask_again=ask_again,
                called=(lambda target: self.called_text(name, target)) if full else None,
            )
            plan = plan_parts(job, self.options.num_ctx)
            if plan is not None:
                return write_in_parts(job, plan, self.session)

        known = fitted.text
        if full:  # only what the facts leave room for, so that no step is cut for it
            room = facts_budget(self.options.num_ctx, spec.num_predict, overhead) - len(known)
            targets = [call.target for call in service.call_occurrences]
            block = called_block(targets, lambda target: self.called_text(name, target), room)
            known = "\n".join([known, *([block] if block else [])])
        prompt_facts = glossary.after(known)
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": template.format(facts=prompt_facts)},
        ]
        enforced = STANDARD_RULES if detail is DetailLevel.STANDARD else ALL_RULES

        def flow_problems(answer: DescribeAnswer, rules: Collection[FlowRule]) -> list[str]:
            if flow is None:
                return []
            found = check_items(answer.items, flow, coverage, prompt_facts)
            return [item.message for item in found if item.rule in rules]

        def completed(answer: DescribeAnswer) -> Iterator[DescribeAnswer]:
            assert flow is not None
            for say in call_wordings(flow, self.callee_notes_for(name)):
                yield replace(
                    answer,
                    items=complete_items(answer.items, flow, coverage, prompt_facts, say=say),
                )

        started = time.perf_counter()
        answer, from_cache, (outcome, note, reason) = spec.ask(
            self.session,
            messages,
            prompt_facts,
            keep_unverified=keep_unverified,
            ask_again=ask_again,
            check=lambda answer: flow_problems(answer, enforced),
            flow_retries=1 if detail is DetailLevel.THOROUGH else 0,
            complete=None if flow is None else completed,
        )
        seconds = None if from_cache else time.perf_counter() - started
        note = name_ids(note, flow, readable)
        if answer is None:
            planned = 1 if outcome is DescribeOutcome.PLANNED else 0
            return Written(
                None, outcome, note, fitted.shortened, seconds, reason=reason, planned=planned
            )
        unverified: tuple[str, ...] = ()
        unverified_flow: tuple[str, ...] = ()
        if outcome is DescribeOutcome.UNVERIFIED:
            unverified = tuple(unknown_names(narrative_text(answer.narrative), prompt_facts))
            unverified_flow = tuple(
                readable_problem(problem, flow, readable)
                for problem in flow_problems(answer, enforced)[:8]
            )
        if flow is not None:
            for item in check_items(answer.items, flow, coverage, prompt_facts):
                if item.rule not in enforced:
                    with self.lock:
                        counts = self.stats.flow_counts
                        counts[item.rule.value] = counts.get(item.rule.value, 0) + 1
        # Validated on the whole answer; only now do the ids become names, and is each field
        # cut to its cap.
        answer = with_names(answer, lambda text: name_ids(text, flow, readable))
        answer = shorten_answer(answer, limits)
        items = [with_services(item, flow) if flow is not None else item for item in answer.items]
        narrative = replace(
            answer.narrative, detailed_steps=item_texts(items, flow, join=not unverified_flow)
        )
        if detail is DetailLevel.BRIEF and narrative.detailed_steps:
            narrative = replace(narrative, detailed_steps=())
        if opaque:
            narrative = replace(
                narrative,
                steps=opaque_steps(service),
                detailed_steps=(),
                error_handling=OPAQUE_ERROR_HANDLING,
            )
        return Written(
            narrative,
            outcome,
            note or None,
            fitted.shortened,
            seconds,
            unverified,
            unverified_flow,
            reason,
        )


def call_wordings(
    logic: FlowLogic, note: Callable[[str], str | None]
) -> tuple[Callable[[CallContext], str], ...]:
    """How the tool words a call the model left out: with what it does, or by name only.

    The first may name something the prompt did not show, and is then not accepted.
    """

    def plain(call: CallContext) -> str:
        verb = "Maps data with" if call.call_type is CallType.MAPINVOKE else "Calls"
        around = Guard(tuple(t for t in call.guard.terms if t.kind is not GuardKind.IN_CASE))
        when = plain_guard_text(logic, around)
        return f"{verb} {code_span(call.target)}{f', {when}' if when else ''}."

    def full(call: CallContext) -> str:
        purpose = note(call.target)
        return f"{plain(call)[:-1]}: {purpose}" if purpose else plain(call)

    return full, plain


MAX_CALLED_CHARS = 700  # of one called service in a prompt
MAX_CALLED_BLOCK_CHARS = 8_000
NOT_SHOWN = "Not shown in the facts"


def called_block(
    targets: Iterable[str], text_of: Callable[[str], str], room: int
) -> str:
    """What the called services are for, as many as fit in `room` characters, in order.

    The pseudo-code carries only the first sentence of a description after each call. This is
    context: where it does not fit, that sentence is what the model knows.
    """
    room = min(room, MAX_CALLED_BLOCK_CHARS)
    texts = [(target, text) for target in dict.fromkeys(targets) if (text := text_of(target))]
    head = "called services, from their own descriptions (context, not steps of this service):"
    lines = [head]
    for number, (target, text) in enumerate(texts):
        line = f"  {target}: {text}"
        left = len(texts) - number
        more = f"  ... and {left} more, described only after `#` above"
        reserve = len(more) + 1 if left > 1 else 0
        if sum(len(item) + 1 for item in lines) + len(line) + 1 + reserve > room:
            return "\n".join([*lines, more]) if number else ""
        lines.append(line)
    return "\n".join(lines) if texts else ""


def prompt_template(service: FlowService, detail: DetailLevel, *, full: bool) -> str:
    """The user message for one request about the whole service."""
    if service.service_type is ServiceType.OPAQUE:
        jdbc = service.adapter.jdbc if service.adapter is not None else None
        if jdbc is not None and jdbc.supported:
            return JDBC_PROMPT_TEMPLATE
        return OPAQUE_PROMPT_TEMPLATE
    if detail is DetailLevel.BRIEF:
        return BRIEF_PROMPT_TEMPLATE
    return FULL_PROMPT_TEMPLATE if full else USER_PROMPT_TEMPLATE


def _uses_flow(service: FlowService, logic: FlowLogic | None, detail: DetailLevel) -> bool:
    """Whether the detailed flow is asked for, with the ids of the control model."""
    return (
        logic is not None
        and service.service_type is not ServiceType.OPAQUE
        and detail is not DetailLevel.BRIEF
    )


def opaque_steps(service: FlowService) -> tuple[str, ...]:
    """The steps of an adapter or other opaque service, written by the tool from its facts."""
    if service.adapter is None:
        source_type = service.source_service_type or "opaque"
        return (f"Not analysed: the implementation of this `{source_type}` service is not read.",)
    # "JDBC adapter service (template `Select`): selects rows from ..." -> "Selects rows from ..."
    operation = (adapter_sentence(service) or "").split(": ", 1)[-1]
    steps = [operation[:1].upper() + operation[1:]]
    config = service.adapter.jdbc
    if config is None or not config.supported:
        return tuple(steps)
    for item in substitution_links(config):
        stands = f" ({item.stands})" if item.stands else ""
        steps.append(
            f"Replaces `${{{item.name}}}` in the SQL text with the text of "
            f"`{item.field or item.name}`{stands}."
        )
    bound = []
    for link in bind_links(config):
        meets = f" ({link.meets})" if link.meets else ""
        bound.append(f"`{link.field or '?'}` to `?` {link.position}{meets}")
    if bound:
        steps.append("Binds " + ", ".join(bound) + ".")
    results = [f"`{output.result_field}`" for output in config.outputs if output.result_field]
    if results:
        steps.append("Returns the rows in " + ", ".join(results) + ".")
    if config.sql_output_field:
        steps.append(f"Returns the statement as run in `{config.sql_output_field}`.")
    return tuple(steps)


def parse_narrative(content: str) -> Narrative | None:
    try:
        payload = json.loads(content)
    except json.JSONDecodeError:
        return None
    return narrative_from_payload(payload)


def narrative_from_payload(payload: Any) -> Narrative | None:
    answer = answer_from_payload(payload)
    return answer.narrative if answer is not None else None


def read_flow_items(value: Any) -> tuple[FlowItem, ...]:
    """Detailed-flow items from an answer, all of them: objects with ids, or plain strings."""
    items: list[FlowItem] = []
    for raw in value if isinstance(value, list) else []:
        if isinstance(raw, str):
            item = FlowItem(raw)
        elif isinstance(raw, dict) and isinstance(raw.get("text"), str):
            calls = raw.get("calls")
            item = flow_item(
                raw["text"],
                raw.get("decision"),
                raw.get("case"),
                calls if isinstance(calls, list) else [],
            )
        else:
            continue
        text = clean_text(strip_ids(item.text), None)
        if sum(char.isalpha() for char in text) >= 3:  # punctuation-only items are dropped
            items.append(replace(item, text=text))
    return tuple(items)


def answer_from_payload(payload: Any) -> DescribeAnswer | None:
    if not isinstance(payload, dict):
        return None
    texts: dict[str, str] = {}
    for name in TEXT_FIELDS:
        value = payload.get(name)
        if not isinstance(value, str):
            return None
        texts[name] = clean_text(value, None)
    steps_value = payload.get("steps")
    comment = payload.get("designer_comment")
    if not isinstance(steps_value, list) or not isinstance(comment, str):
        return None
    steps = tuple(
        clean_text(step, None)
        for step in steps_value[:MAX_STEPS]
        if isinstance(step, str)
    )
    # Small models sometimes emit punctuation-only items such as ",".
    steps = tuple(step for step in steps if sum(char.isalpha() for char in step) >= 3)
    items = read_flow_items(payload.get("detailed_steps"))
    if not texts["purpose"]:
        return None
    narrative = Narrative(
        purpose=texts["purpose"],
        usage=texts["usage"],
        data_effects=texts["data_effects"],
        steps=steps,
        error_handling=texts["error_handling"],
        designer_comment=clean_text(comment.replace("`", ""), None),
        detailed_steps=tuple(item.text for item in items),
    )
    return DescribeAnswer(narrative, items)


def narrative_text(narrative: Narrative) -> str:
    return "\n".join(
        [
            narrative.purpose,
            narrative.usage,
            narrative.data_effects,
            *narrative.steps,
            *narrative.detailed_steps,
            narrative.error_handling,
            narrative.designer_comment,
        ]
    )


def narrative_payload(narrative: Narrative) -> dict[str, Any]:
    return {
        "purpose": narrative.purpose,
        "usage": narrative.usage,
        "data_effects": narrative.data_effects,
        "steps": list(narrative.steps),
        "detailed_steps": list(narrative.detailed_steps),
        "error_handling": narrative.error_handling,
        "designer_comment": narrative.designer_comment,
    }


def answer_payload(answer: DescribeAnswer) -> dict[str, Any]:
    payload = narrative_payload(answer.narrative)
    payload["detailed_steps"] = [
        {
            "text": item.text,
            "decision": item.decision,
            "case": item.case,
            "calls": [*item.calls, *item.exits],
        }
        for item in answer.items
    ]
    return payload


DESCRIBE_SPEC: AnswerSpec[DescribeAnswer] = AnswerSpec(
    prompt_version=DESCRIBE_PROMPT_VERSION,
    schema=DESCRIBE_SCHEMA,
    num_predict=DESCRIBE_NUM_PREDICT,
    from_payload=lambda payload: answer_from_payload(payload),
    to_payload=lambda answer: answer_payload(answer),
    text_of=lambda answer: narrative_text(answer.narrative),
)
BRIEF_SCHEMA: dict[str, Any] = {
    **DESCRIBE_SCHEMA,
    "properties": {
        key: value
        for key, value in DESCRIBE_SCHEMA["properties"].items()
        if key != "detailed_steps"
    },
    "required": [key for key in DESCRIBE_SCHEMA["required"] if key != "detailed_steps"],
}
DESCRIBE_SPECS: dict[DetailLevel, AnswerSpec[DescribeAnswer]] = {
    DetailLevel.BRIEF: replace(
        DESCRIBE_SPEC,
        prompt_version=f"{DESCRIBE_PROMPT_VERSION}-brief",
        schema=BRIEF_SCHEMA,
        num_predict=BRIEF_NUM_PREDICT,
    ),
    DetailLevel.STANDARD: DESCRIBE_SPEC,
    DetailLevel.THOROUGH: replace(
        DESCRIBE_SPEC,
        prompt_version=f"{DESCRIBE_PROMPT_VERSION}-thorough",
        num_predict=THOROUGH_NUM_PREDICT,
    ),
    # Reasoning tokens count against the answer budget, so deep needs far more room.
    DetailLevel.DEEP: replace(
        DESCRIBE_SPEC,
        prompt_version=f"{DESCRIBE_PROMPT_VERSION}-deep",
        num_predict=DEEP_NUM_PREDICT,
    ),
}


def with_names(answer: DescribeAnswer, name: Callable[[str], str]) -> DescribeAnswer:
    """The answer with `name` applied to every text a reader sees (see `name_ids`)."""
    narrative = answer.narrative
    items = tuple(replace(item, text=name(item.text)) for item in answer.items)
    named = replace(
        narrative,
        purpose=name(narrative.purpose),
        usage=name(narrative.usage),
        data_effects=name(narrative.data_effects),
        error_handling=name(narrative.error_handling),
        steps=tuple(name(text) for text in narrative.steps),
        detailed_steps=tuple(item.text for item in items),
        # Pasted into Designer as plain text.
        designer_comment=name(narrative.designer_comment).replace("`", ""),
    )
    return DescribeAnswer(named, items)


def shorten_answer(answer: DescribeAnswer, limits: DescribeFieldLimits) -> DescribeAnswer:
    """The answer as it is stored: each field cut to its `describe.fieldLimits` cap.

    Runs after the answer passed its checks, so a cut can never make a name look invented.
    """
    narrative = answer.narrative
    step = limits.limit("step")
    detailed = limits.limit("detailedStep")
    shortened = replace(
        narrative,
        purpose=clean_text(narrative.purpose, limits.limit("purpose")),
        usage=clean_text(narrative.usage, limits.limit("usage")),
        data_effects=clean_text(narrative.data_effects, limits.limit("dataEffects")),
        error_handling=clean_text(narrative.error_handling, limits.limit("errorHandling")),
        steps=tuple(clean_text(text, step) for text in narrative.steps),
        detailed_steps=tuple(clean_text(text, detailed) for text in narrative.detailed_steps),
        designer_comment=clean_text(
            narrative.designer_comment, limits.limit("designerComment")
        ),
    )
    items = tuple(replace(item, text=clean_text(item.text, detailed)) for item in answer.items)
    return DescribeAnswer(shortened, items)


def clean_text(text: str, limit: int | None) -> str:
    """One line of text, at most `limit` characters (None: the whole text).

    A long text ends at the last sentence end in its second half, else at the last space
    before the limit and "...": a cut never splits a word, so never a name.
    """
    flat = " ".join(text.split())
    if flat[:1] in {"#", ">", "-", "*", "+", "|"}:
        flat = "\\" + flat
    if limit is None or len(flat) <= limit:
        return flat
    cut = flat[:limit]
    sentence_end = cut.rfind(". ")
    if sentence_end > limit // 2:
        return cut[: sentence_end + 1]
    if flat[limit] != " ":  # the limit falls inside a word: end before it
        space = cut.rfind(" ")
        if space > 0:
            cut = cut[:space]
    return cut.rstrip() + "..."
