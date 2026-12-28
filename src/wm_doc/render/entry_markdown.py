"""Entry-point pages (`entry-points/<name>.md`) and the list that links to them.

One page per trigger and per exposed service: the description file when one exists, then the
facts of :mod:`wm_doc.entrypoints` with links to the service pages. `entry-points.md` lists all
of them; `entrypoints.md` is the older list of services that nothing calls.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path

from wm_doc.entrypoint_docs import facts_behind, hashed_facts
from wm_doc.entrypoints import EntryPointFacts, EntryPointReader, EntryPointSource
from wm_doc.render.package_markdown import package_page_filenames
from wm_doc.render.service_markdown import doc_badge, doc_body
from wm_doc.service_docs import ServiceDoc, facts_hash

ENTRY_POINTS_DIR = "entry-points"
ENTRY_POINTS_PAGE = "entry-points.md"

_SPAN_RE = re.compile(r"(?<!\[)`([^`\n]+)`")


def entry_page_filenames(sources: Mapping[str, EntryPointSource]) -> dict[str, str]:
    return package_page_filenames(list(sources))


def render_entry_page(
    facts: EntryPointFacts,
    *,
    doc: ServiceDoc | None,
    docs_enabled: bool,
    service_filenames: Mapping[str, str],
    package_filename: str | None,
) -> str:
    source = facts.source
    package = f"`{source.package}`"
    if package_filename:
        package = f"[{source.package}](../packages/{package_filename})"
    lines = [f"# Entry point {source.name}", "", f"{source.kind}, {source.label}", ""]
    lines += [f"Package: {package}. [All entry points](../{ENTRY_POINTS_PAGE})", ""]
    if doc is not None:
        lines += [doc_badge(doc), "", doc_body(doc), ""]
    elif docs_enabled:
        lines += [
            "No description yet. Draft one with "
            f"`wm-doc entrypoints <packages> --entry {source.name} --model <model>`.",
            "",
        ]
    lines += [
        "## Facts",
        "",
        "From the package files. Conditions are shown as written and never evaluated; the "
        "service pages give the reasons and the assumptions behind them.",
        "",
        _linked(facts.markdown(), service_filenames),
        "",
    ]
    return "\n".join(lines)


def _linked(markdown: str, service_filenames: Mapping[str, str]) -> str:
    """Service names in backticks become links to their pages."""

    def link(match: re.Match[str]) -> str:
        filename = service_filenames.get(match.group(1))
        return f"[{match.group(0)}](../services/{filename})" if filename else match.group(0)

    return _SPAN_RE.sub(link, markdown)


def render_entry_list(
    sources: Mapping[str, EntryPointSource],
    docs: Mapping[str, ServiceDoc],
    *,
    docs_enabled: bool,
) -> str:
    """`entry-points.md`: every entry point by package, with its purpose line."""
    filenames = entry_page_filenames(sources)
    lines = [
        "# Entry Points",
        "",
        "Where work reaches the analysed packages: triggers, REST and SOAP endpoints and other "
        "artifacts that name a service, process starts declared in `processes.yml`, and services "
        "the documentation owner declares under `entryPoints` in the configuration. A "
        "descriptor may also name services for outgoing calls; the page then says only what "
        "names the service. Services that merely have no caller are in "
        "[entrypoints.md](entrypoints.md).",
        "",
    ]
    if not sources:
        return "\n".join([*lines, "No entry point was found.", ""])
    header, rule = "| Entry point | Kind | Listens to or exposed as |", "| --- | --- | --- |"
    if docs_enabled:
        header, rule = f"{header} Description |", f"{rule} --- |"
    for package in sorted({item.package for item in sources.values()}, key=str.casefold):
        lines += [f"## {package}", "", header, rule]
        for name, source in sources.items():
            if source.package != package:
                continue
            row = (
                f"| [`{name}`]({ENTRY_POINTS_DIR}/{filenames[name]}) | {_cell(source.kind)} "
                f"| {_cell(source.label)} |"
            )
            if docs_enabled:
                doc = docs.get(name)
                purpose = doc.purpose_line() or "" if doc is not None else "not written"
                row += f" {_cell(purpose)} |"
            lines.append(row)
        lines.append("")
    return "\n".join(lines)


def package_entry_links(sources: Mapping[str, EntryPointSource]) -> dict[str, list[str]]:
    """Package -> links to its entry-point pages, for the package pages."""
    filenames = entry_page_filenames(sources)
    links: dict[str, list[str]] = {}
    for name, source in sources.items():
        link = f"[`{name}`](../{ENTRY_POINTS_DIR}/{filenames[name]})"
        links.setdefault(source.package, []).append(f"{link}: {source.kind}, {source.label}")
    return links


def render_entry_index_section(sources: Mapping[str, EntryPointSource]) -> str:
    """The "Entry Points" part of index.md: where to start reading."""
    kinds = Counter(source.kind for source in sources.values())
    counted = ", ".join(f"{kind}: {kinds[kind]}" for kind in sorted(kinds, key=str.casefold))
    text = f" ({counted})" if counted else ""
    return "\n".join(
        [
            "## Entry Points",
            "",
            f"Start here: [what happens when work arrives]({ENTRY_POINTS_PAGE}), one page per "
            f"trigger and endpoint. Found: {len(sources)}{text}.",
            "",
        ]
    )


def write_entry_point_markdown(
    output_dir: Path,
    reader: EntryPointReader,
    docs: Mapping[str, ServiceDoc],
    *,
    docs_enabled: bool,
    service_filenames: Mapping[str, str],
) -> dict[str, Path]:
    """Write the list and one page per entry point; return the pages."""
    sources = reader.sources
    paths: dict[str, Path] = {}
    filenames = entry_page_filenames(sources)
    packages = package_page_filenames(sorted({item.package for item in sources.values()}))
    directory = output_dir / ENTRY_POINTS_DIR
    if sources:
        directory.mkdir(parents=True, exist_ok=True)
    for name, source in sources.items():
        doc = docs.get(name)
        facts = facts_behind(reader, source, doc)
        if doc is not None:  # say at once when the packages changed since the file was written
            doc = replace(doc, current_facts_hash=facts_hash(hashed_facts(facts)))
        paths[name] = directory / filenames[name]
        paths[name].write_text(
            render_entry_page(
                facts,
                doc=doc,
                docs_enabled=docs_enabled,
                service_filenames=service_filenames,
                package_filename=packages.get(source.package),
            ),
            encoding="utf-8",
        )
    (output_dir / ENTRY_POINTS_PAGE).write_text(
        render_entry_list(sources, docs, docs_enabled=docs_enabled), encoding="utf-8"
    )
    return paths


def _cell(value: str) -> str:
    return " ".join(value.split()).replace("|", "\\|")
