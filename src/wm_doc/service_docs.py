"""Per-service description files: one reviewed Markdown file per service.

Layout of `<docs-dir>/<Package>/<namespace folders>/<service>.md`::

    ---
    service: orders.api:createOrder
    package: Orders
    status: draft            # draft | approved
    model: qwen3.8:27b
    facts_hash: 3f9c...      # facts the narrative was written from or approved against
    text_hash: a81b...       # narrative as generated; a different hash means it was edited
    ---
    # createOrder
    ## Purpose ... ## Designer comment     <- narrative: AI draft, yours once edited/approved
    ## Notes                               <- yours only; never written by the tool
    <!-- wm-doc:facts:start hash=... -->   <- refreshed on every run, even when approved
    ...
    <!-- wm-doc:facts:end -->

Rules: a narrative that is approved, or that differs from what was generated, is never
overwritten. The facts block always shows the current facts; its marker carries their
hash, which `approve` copies into `facts_hash` so later changes are reported as
"approved, facts changed". Files contain no timestamps, so unchanged inputs give
byte-identical files.

Facts basis: `facts_basis: 2` (drafts written since the conditional-flow stage 4) hashes the
pseudo-code facts together with the control model of the FLOW; files without the key keep
basis 1 (the pseudo-code facts alone), so descriptions approved earlier stay approved. For a
basis-1 file the marker also carries `next=`, the basis-2 hash, which
`approve --upgrade-basis` copies; nothing moves a file to basis 2 silently.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

import yaml

if TYPE_CHECKING:
    from wm_doc.ir import FlowService

FACTS_START_RE = re.compile(
    r"<!-- wm-doc:facts:start(?: hash=([0-9a-f]+))?(?: next=([0-9a-f]+))? -->"
)
FACTS_END = "<!-- wm-doc:facts:end -->"
NOTES_HEADING = "## Notes"
NOTES_PLACEHOLDER = "<!-- Your notes. wm-doc never changes this section. -->"
COMMENT_HEADING = "## Designer comment"
PURPOSE_HEADING = "## Purpose"
DATA_HEADING = "## What it does to data"
# Overview files use the same format; their `service` front-matter value is one of these.
PACKAGE_OVERVIEW_PREFIX = "package:"
SERVER_OVERVIEW = "server"
# Entry-point files (one per trigger or exposed service): `entry:<full name>`.
ENTRY_PREFIX = "entry:"
ENTRY_FOLDER = "_entrypoints"
MAX_DESIGNER_COMMENT_CHARS = 600
HASH_LENGTH = 16
# Front-matter key of a draft kept with `describe --keep-unverified`: the names the model
# used that the facts do not contain. Approving the file removes it.
UNVERIFIED_KEY = "unverified_names"
# Front-matter key recording the `describe --detail` level a draft was written with.
DETAIL_KEY = "detail"
# Front-matter key recording how long a text is, when that was not left to the tool or the text
# is in chapters: "short" or "long". A later run keeps it.
LENGTH_KEY = "length"
LONG = "long"
# Front-matter key of the facts basis a file's hash uses; absent means basis 1.
BASIS_KEY = "facts_basis"
CURRENT_BASIS = 2
# Front-matter key of a draft kept with `describe --keep-unverified` whose detailed flow still
# disagrees with the facts after the retry: what disagrees. Approving the file removes it.
UNVERIFIED_FLOW_KEY = "unverified_flow"


class DocStatus(StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"


class DocState(StrEnum):
    """What the status report and `describe` see for one service."""

    MISSING = "missing"
    DRAFT = "draft"
    DRAFT_STALE = "draft, facts changed"  # the next `describe` writes it again
    EDITED = "edited"  # a draft whose narrative was changed by hand
    EDITED_STALE = "edited, facts changed"
    APPROVED = "approved"
    STALE = "approved, facts changed"


@dataclass(frozen=True)
class NarrativePart:
    """One part of the detailed flow of a large service (see `describe_parts`)."""

    heading: str
    summary: str
    steps: tuple[str, ...]


@dataclass(frozen=True)
class Narrative:
    """The parts of a description the model drafts and a person owns afterwards."""

    purpose: str
    usage: str
    data_effects: str
    steps: tuple[str, ...]
    error_handling: str
    designer_comment: str
    # The whole flow in order: each call, its system, its inputs and their origin, and
    # what it returns to later steps. Empty for adapter and other opaque services.
    detailed_steps: tuple[str, ...] = ()
    # Instead of `detailed_steps`: the flow of a large service, in parts.
    parts: tuple[NarrativePart, ...] = ()

    def markdown(self) -> str:
        steps = _numbered(self.steps)
        detailed = _numbered(self.detailed_steps)
        if self.parts:
            blocks: list[str] = []
            for number, part in enumerate(self.parts, 1):
                heading = f": {part.heading}" if part.heading else ""
                blocks += [f"### Part {number}{heading}", part.summary, _numbered(part.steps)]
            detailed = "\n\n".join(block for block in blocks if block)
        return (
            f"{PURPOSE_HEADING}\n\n{self.purpose}\n\n"
            f"## Usage\n\n{self.usage}\n\n"
            f"{DATA_HEADING}\n\n{self.data_effects}\n\n"
            f"## Main steps\n\n{steps or '-'}\n\n"
            + (f"## Detailed flow\n\n{detailed}\n\n" if detailed else "")
            + f"## Error handling\n\n{self.error_handling}\n\n"
            f"{COMMENT_HEADING}\n\n```text\n{self.designer_comment}\n```\n"
        )


def _numbered(items: Iterable[str]) -> str:
    return "\n".join(f"{index}. {item}" for index, item in enumerate(items, 1))


@dataclass
class ServiceDoc:
    service: str
    package: str
    status: DocStatus
    model: str
    facts_hash: str
    text_hash: str
    narrative: str  # Markdown from "## Purpose" up to "## Notes"
    notes: str = NOTES_PLACEHOLDER
    facts_markdown: str = ""
    current_facts_hash: str = ""
    extra_front_matter: dict[str, Any] = field(default_factory=dict)
    # For a basis-1 file: the facts hash under the current basis (see `approve --upgrade-basis`).
    next_facts_hash: str = ""

    @property
    def edited(self) -> bool:
        return text_hash(self.narrative) != self.text_hash

    @property
    def unverified_names(self) -> list[str]:
        value = self.extra_front_matter.get(UNVERIFIED_KEY)
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if str(item).strip()]

    @property
    def unverified_flow(self) -> list[str]:
        value = self.extra_front_matter.get(UNVERIFIED_FLOW_KEY)
        if not isinstance(value, list):
            return []
        return [str(item) for item in value if str(item).strip()]

    @property
    def facts_basis(self) -> int:
        value = self.extra_front_matter.get(BASIS_KEY, 1)
        return value if isinstance(value, int) and not isinstance(value, bool) else 1

    @property
    def protected(self) -> bool:
        """True when the narrative belongs to a person and must not be regenerated."""
        return self.status is DocStatus.APPROVED or self.edited

    @property
    def length(self) -> str:
        """ "short", "long", or "" when the tool chose a short text."""
        return str(self.extra_front_matter.get(LENGTH_KEY, ""))

    @property
    def in_parts(self) -> bool:
        """True for the description of a large service, whose detailed flow is in parts."""
        return "\n### Part 1" in self.narrative

    @property
    def tool_parts(self) -> int:
        """Parts of a large service the tool wrote, because the model's answer was refused."""
        return self.narrative.count(TOOL_SUMMARY)

    def state(self, facts_hash: str | None = None) -> DocState:
        current = facts_hash or self.current_facts_hash
        changed = bool(current) and current != self.facts_hash
        if self.status is DocStatus.APPROVED:
            return DocState.STALE if changed else DocState.APPROVED
        changed = changed and bool(self.facts_hash)  # a file written by hand may have none
        if self.edited:
            return DocState.EDITED_STALE if changed else DocState.EDITED
        return DocState.DRAFT_STALE if changed else DocState.DRAFT

    def section(self, heading: str) -> str:
        """The text under a `## ` heading of the narrative; "" when there is none."""
        return _section(self.narrative, heading)

    def purpose(self) -> str:
        """The Purpose section on one line; "" when there is none."""
        return " ".join(_section(self.narrative, PURPOSE_HEADING).split())

    def purpose_line(self) -> str | None:
        """First sentence of the Purpose section, used as context for callers' prompts."""
        flat = self.purpose()
        if not flat:
            return None
        end = flat.find(". ")
        return flat[: end + 1] if end > 0 else flat

    def designer_comment(self) -> str:
        section = _section(self.narrative, COMMENT_HEADING)
        fenced = re.search(r"```(?:text)?\n(.*?)\n```", section, re.DOTALL)
        text = fenced.group(1) if fenced else section
        return " ".join(text.split())

    def render(self) -> str:
        front = {
            "service": self.service,
            "package": self.package,
            "status": self.status.value,
            "model": self.model,
            "facts_hash": self.facts_hash,
            "text_hash": self.text_hash,
            **self.extra_front_matter,
        }
        header = yaml.safe_dump(front, sort_keys=False, allow_unicode=True).strip()
        if self.service.startswith(PACKAGE_OVERVIEW_PREFIX):
            title = f"Package {self.service.removeprefix(PACKAGE_OVERVIEW_PREFIX)}"
        elif self.service == SERVER_OVERVIEW:
            title = "Server overview"
        elif self.service.startswith(ENTRY_PREFIX):
            title = f"Entry point {self.service.removeprefix(ENTRY_PREFIX)}"
        else:
            title = self.service.rsplit(":", 1)[-1]
        upgrade = f" next={self.next_facts_hash}" if self.next_facts_hash else ""
        start = f"<!-- wm-doc:facts:start hash={self.current_facts_hash}{upgrade} -->"
        unverified = self.unverified_names
        notice = (
            "> **Unverified draft:** the model used names that are not in the facts: "
            + ", ".join(f"`{name}`" for name in unverified)
            + ". Check them before approving.\n\n"
            if unverified
            else ""
        )
        flow = self.unverified_flow
        if flow:
            subject = (
                "**Unverified text:** the text"
                if self.service.startswith(ENTRY_PREFIX)
                else "**Unverified flow:** the detailed flow"
            )
            notice += (
                f"> {subject} does not match the facts: "
                + "; ".join(flow)
                + ". Check it before approving.\n\n"
            )
        if self.state() in (DocState.DRAFT_STALE, DocState.EDITED_STALE):
            notice += (
                "> **Older than the facts:** the facts below changed after this text was "
                "written. Where they differ, the facts are right.\n\n"
            )
        return (
            f"---\n{header}\n---\n# {title}\n\n`{self.service}`\n\n"
            f"{notice}"
            f"{self.narrative.strip()}\n\n"
            f"{NOTES_HEADING}\n\n{self.notes.strip() or NOTES_PLACEHOLDER}\n\n"
            f"{start}\n{self.facts_markdown.strip()}\n{FACTS_END}\n"
        )


# How drafts written before the ids were left out name the BRANCH of a detailed-flow item:
# `3. When `/status` is `NEW` (D1): ...`. The tool wrote that part, never the model.
_FLOW_ID_RE = re.compile(
    r"^(\d+\. (?:When|At the BRANCH) .*?) \(D\d+\): ", re.MULTILINE
)


def without_flow_ids(narrative: str) -> str:
    """The narrative without the decision ids an earlier version wrote into the detailed flow."""
    return _FLOW_ID_RE.sub(r"\1: ", narrative)


def text_hash(narrative: str) -> str:
    normalized = "\n".join(line.rstrip() for line in narrative.strip().splitlines())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def facts_hash(facts: str) -> str:
    return hashlib.sha256(facts.encode("utf-8")).hexdigest()[:HASH_LENGTH]


def doc_path(docs_dir: Path, package: str, service: str) -> Path:
    namespace, _, name = service.rpartition(":")
    parts = [_safe(part) for part in namespace.split(".") if part]
    return docs_dir / _safe(package) / Path(*parts) / f"{_safe(name or service)}.md"


def overview_doc_path(docs_dir: Path, package: str | None) -> Path:
    """`<Package>/_package.md` for a package overview, `_server.md` for the server."""
    if package is None:
        return docs_dir / "_server.md"
    return docs_dir / _safe(package) / "_package.md"


def entry_doc_path(docs_dir: Path, package: str, name: str) -> Path:
    """`<Package>/_entrypoints/<namespace folders>/<name>.md` for an entry point."""
    folder = docs_dir / _safe(package) / ENTRY_FOLDER
    return folder / doc_path(docs_dir, package, name).relative_to(docs_dir / _safe(package))


def is_overview(service: str) -> bool:
    return service == SERVER_OVERVIEW or service.startswith(PACKAGE_OVERVIEW_PREFIX)


class SupportsMarkdown(Protocol):
    def markdown(self) -> str: ...


def new_doc(
    service: str,
    package: str,
    narrative: SupportsMarkdown,
    *,
    model: str,
    facts: str,
    facts_markdown: str,
) -> ServiceDoc:
    markdown = narrative.markdown()
    current = facts_hash(facts)
    return ServiceDoc(
        service=service,
        package=package,
        status=DocStatus.DRAFT,
        model=model,
        facts_hash=current,
        text_hash=text_hash(markdown),
        narrative=markdown,
        facts_markdown=facts_markdown,
        current_facts_hash=current,
    )


def read_doc(path: Path) -> ServiceDoc | None:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    return parse_doc(text)


def parse_doc(text: str) -> ServiceDoc | None:
    text = text.replace("\r\n", "\n")
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    try:
        front = yaml.safe_load(text[4:end]) or {}
    except yaml.YAMLError:
        return None
    if not isinstance(front, dict) or "service" not in front:
        return None
    body = text[end + len("\n---\n") :]
    facts_markdown = ""
    current = ""
    upgrade = ""
    start = FACTS_START_RE.search(body)
    if start is not None:
        current = start.group(1) or ""
        upgrade = start.group(2) or ""
        stop = body.find(FACTS_END, start.end())
        facts_markdown = body[start.end() : stop if stop >= 0 else len(body)].strip()
        body = body[: start.start()]
    notes = NOTES_PLACEHOLDER
    notes_at = body.find(f"\n{NOTES_HEADING}\n")
    if notes_at >= 0:
        notes = body[notes_at + len(NOTES_HEADING) + 2 :].strip()
        body = body[:notes_at]
    purpose_at = body.find(PURPOSE_HEADING)
    narrative = body[purpose_at:].strip() if purpose_at >= 0 else ""
    known = {"service", "package", "status", "model", "facts_hash", "text_hash"}
    try:
        status = DocStatus(str(front.get("status", "draft")).strip().lower())
    except ValueError:
        status = DocStatus.DRAFT
    return ServiceDoc(
        service=str(front["service"]),
        package=str(front.get("package", "")),
        status=status,
        model=str(front.get("model", "")),
        facts_hash=str(front.get("facts_hash", "")),
        text_hash=str(front.get("text_hash", "")),
        narrative=narrative,
        notes=notes,
        facts_markdown=facts_markdown,
        current_facts_hash=current,
        extra_front_matter={k: v for k, v in front.items() if k not in known},
        next_facts_hash=upgrade,
    )


def write_doc(path: Path, doc: ServiceDoc) -> bool:
    """Write the file only when its content changes; return whether it was written."""
    content = doc.render()
    try:
        if path.read_text(encoding="utf-8").replace("\r\n", "\n") == content:
            return False
    except OSError:
        pass
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(".md.tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)
    return True


def load_service_docs(docs_dir: Path, services: Iterable[FlowService]) -> dict[str, ServiceDoc]:
    """Service full name -> its description file, for the services that have one."""
    docs: dict[str, ServiceDoc] = {}
    for service in services:
        name = service.identity.full_name
        doc = read_doc(doc_path(docs_dir, service.identity.package, name))
        if doc is not None:
            docs[name] = doc
    return docs


# The summary of a part of a large flow that the tool wrote itself.
TOOL_SUMMARY = (
    "Written by wm-doc from the FLOW, because the model's text for this part did not pass the "
    "checks."
)


def compare_with_facts(docs: Mapping[str, ServiceDoc], hashes: Mapping[str, str]) -> None:
    """Let `state()` of loaded files see facts that changed since the files were written."""
    for name, doc in docs.items():
        doc.current_facts_hash = hashes.get(name, doc.current_facts_hash)


def iter_docs(docs_dir: Path) -> list[tuple[Path, ServiceDoc]]:
    found: list[tuple[Path, ServiceDoc]] = []
    if not docs_dir.is_dir():
        return found
    for path in sorted(docs_dir.rglob("*.md"), key=lambda item: item.as_posix().casefold()):
        doc = read_doc(path)
        if doc is not None:
            found.append((path, doc))
    return found


def _section(markdown: str, heading: str) -> str:
    start = markdown.find(heading)
    if start < 0:
        return ""
    start += len(heading)
    following = markdown.find("\n## ", start)
    return markdown[start : following if following >= 0 else len(markdown)].strip()


def _safe(part: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.$-]+", "_", part) or "_"
