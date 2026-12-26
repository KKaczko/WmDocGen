from __future__ import annotations

from pathlib import Path

from wm_doc.graph_publish import GraphAsset
from wm_doc.ir import AnalysisResult
from wm_doc.render.flow_markdown import rules_markdown


def render_documentation_index(
    analysis: AnalysisResult,
    graph_assets: list[GraphAsset] | None = None,
    *,
    catalogue_path: str | None = None,
    packages_section: str | None = None,
    server_section: str | None = None,
    entries_section: str | None = None,
) -> str:
    graph_assets = graph_assets or []
    lines = [
        "# wm-doc Technical Documentation",
        "",
        (
            "This index is generated from static analysis. Process names and "
            "descriptions, when present, come from `processes.yml`."
        ),
        "",
        *([server_section] if server_section else []),
        *([entries_section] if entries_section else []),
        "## Generated Inventory",
        "",
        "| Area | Count |",
        "| --- | ---: |",
        f"| Packages analysed | {len(analysis.packages)} |",
        f"| Packages skipped | {len(analysis.excluded_packages)} |",
        f"| Services | {sum(len(package.services) for package in analysis.packages)} |",
        f"| Document Types | {len(analysis.document_types)} |",
        f"| Process definitions | {len(analysis.processes)} |",
        f"| Technical entrypoint candidates | {len(analysis.technical_entrypoint_candidates)} |",
        f"| Service dependency edges | {len(analysis.unique_dependencies)} |",
        f"| Document dependency edges | {len(analysis.document_dependencies)} |",
        "",
        *([packages_section] if packages_section else []),
        "## Links",
        "",
        "- [Analysis JSON](analysis.json)",
        "- [Graph catalog](graphs/index.md)",
        f"- Service dependency graph: {_graph_link(graph_assets, 'graphs/dependencies.dot')}",
        f"- Document dependency graph: {_graph_link(graph_assets, 'graphs/documents.dot')}",
        "- [Technical entrypoint candidates](entrypoints.md)",
        "- [Services](services/)",
        "- [Document Types](documents/)",
        "- [Other artifacts and skipped packages](artifacts.md)",
        "- [Platform services called (pub.*, wm.*)](platform-services.md)",
    ]
    if catalogue_path:
        lines.append(f"- [Service catalogue (descriptions and review status)]({catalogue_path})")
    if analysis.processes:
        lines.append("- [Process catalog](processes/index.md)")
        lines.append("- [Process graphs](graphs/processes/)")
    else:
        lines.append("- Process catalog: no process definitions were declared.")
    lines.extend(
        [
            "",
            "## Disclosure Policy",
            "",
            f"- Free text mode: {analysis.extraction_policy.free_text_mode}",
            f"- Literal mode: {analysis.extraction_policy.literal_mode}",
            "- Secret guard: enabled"
            if analysis.extraction_policy.secret_guard.enabled
            else "- Secret guard: disabled",
            f"- Secret guard strategy: {analysis.extraction_policy.secret_guard.strategy_version}",
            "",
            "## Limitations",
            "",
            (
                "Process membership is generated from declared entrypoints and static service "
                "dependency evidence. JDBC adapter services and connections and messaging "
                "triggers are read from their configuration only: nothing is executed and no "
                "database, broker or server is contacted. The tool does not infer business "
                "meaning, runtime order, scheduler behavior, or deep Java effects. See "
                "[LIMITATIONS.md](LIMITATIONS.md)."
            ),
            "",
        ]
    )
    return "\n".join(lines)


ANALYSIS_LIMITATIONS = """# Analysis Limitations

These limits apply to every generated page in this output. They were previously repeated
in full at the bottom of each service page.

wm-doc extracts observed FLOW, mapping, document-reference, Java Service source evidence,
opaque service common metadata, and user-declared process catalog evidence with literal and
free-text disclosure policies. It does not resolve mapped paths against document schemas,
evaluate branch conditions, simulate loops or runtime state, infer dynamic Java invocation
targets, promote nested Java executable bodies without a callback/control-flow model, execute
Java code, compile Java source, connect to Integration Server or a database, or parse
scheduler or BPM process-model semantics.

JDBC adapter services are read from their configuration. For `DynamicSQL` and `CustomSQL`
services that is the SQL statement, its parameters, substitutions and results; the SQL is read
as text, never executed or checked against a database, and what the tool did not understand is
marked "not read by wm-doc". Of the other templates (`Select`, `Insert`, `Update`, ...) only the
template, the connection and the configured tables are known. A configuration that uses a binary
form no sample has confirmed is marked as an unconfirmed reading. Of a connection, only the
database product, database name and transaction type are read, never the server, user or
password. Of a trigger, the kind, the destinations or document types it listens to and the
services it calls are read; filters, execution users and processing settings are not.

Entry points are the triggers, REST v1 handlers, services that a descriptor or another artifact
names, the process starts declared in `processes.yml`, and the services the documentation owner
declares under `entryPoints` in the configuration. That a descriptor names a service is a fact;
whether it exposes the service or calls out through it is not read. What starts a service that
the owner declared is not known. The page of an entry point follows calls three levels down and
lists the calls that matter, not every helper.

Service summaries are synthesised deterministically from the signature, the ordered call
occurrences and the platform effect catalog. They restate analysed facts and never infer
business meaning. Platform (`pub.*` / `wm.*`) services are labelled from a fixed catalog of
documented services; an uncatalogued platform service is left unlabelled rather than guessed.
"""


def write_analysis_limitations(output_dir: Path) -> Path:
    """Write the shared limitations page that service and document pages link to."""
    path = output_dir / "LIMITATIONS.md"
    path.write_text(ANALYSIS_LIMITATIONS + "\n" + rules_markdown(), encoding="utf-8")
    return path


def write_documentation_index(
    output_dir: Path,
    analysis: AnalysisResult,
    graph_assets: list[GraphAsset] | None = None,
    *,
    catalogue_path: str | None = None,
    packages_section: str | None = None,
    server_section: str | None = None,
    entries_section: str | None = None,
) -> Path:
    path = output_dir / "index.md"
    path.write_text(
        render_documentation_index(
            analysis,
            graph_assets,
            catalogue_path=catalogue_path,
            packages_section=packages_section,
            server_section=server_section,
            entries_section=entries_section,
        ),
        encoding="utf-8",
    )
    return path


def _graph_link(graph_assets: list[GraphAsset], dot_path: str) -> str:
    asset = next((item for item in graph_assets if item.dot_path == dot_path), None)
    if asset is None:
        return f"[DOT]({dot_path})"
    if "svg" in asset.rendered_paths:
        return f"[SVG]({asset.rendered_paths['svg']}) ([DOT]({asset.dot_path}))"
    if "png" in asset.rendered_paths:
        return f"[PNG]({asset.rendered_paths['png']}) ([DOT]({asset.dot_path}))"
    return f"[DOT]({asset.dot_path})"
