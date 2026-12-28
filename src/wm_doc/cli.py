from __future__ import annotations

import tempfile
import time
from collections.abc import Mapping
from pathlib import Path
from typing import Annotated

import typer

from wm_doc.analysis_cache import analyze_cached, default_analysis_cache_dir
from wm_doc.builtins import PlatformServicesError, use_platform_catalog
from wm_doc.config import AppConfig, ConfigError, load_config
from wm_doc.describer import (
    MAX_INSTRUCTIONS_CHARS,
    REFUSED,
    STATE_ORDER,
    DescribeError,
    DescribeOptions,
    DescribeOutcome,
    DescribeResult,
    DescribeStats,
    DetailLevel,
    TextLength,
    approve_docs,
    collect_states,
    current_facts_hashes,
    describe_services,
    doc_bases,
    export_designer_comments,
    render_status,
    upgrade_blocker,
)
from wm_doc.discovery import scan_path
from wm_doc.effects import compute_service_facts
from wm_doc.entry_tree import CALL_BUDGET, CHAPTER_CALLS
from wm_doc.entrypoint_docs import describe_entry_points, entry_states, load_entry_docs
from wm_doc.entrypoints import (
    EntryPointReader,
    declared_summary,
    find_entry_points,
)
from wm_doc.explorer.build import ExplorerOptions, build_bundle
from wm_doc.explorer.contract import ConditionValues, DescriptionsShown, SqlShown
from wm_doc.explorer.ids import IdCollisionError
from wm_doc.explorer.inputs import explorer_inputs
from wm_doc.explorer.serve import is_loopback, make_server
from wm_doc.explorer.synthetic import (
    write_demo_descriptions,
    write_demo_entries,
    write_demo_overviews,
    write_demo_packages,
)
from wm_doc.explorer.write import ExplorerOutputError, check_output_location, write_explorer
from wm_doc.external_systems import (
    EMPTY_CATALOG,
    ExternalSystemCatalog,
    ExternalSystemsError,
    load_external_systems,
)
from wm_doc.glossary import MAX_TERMS_PER_PROMPT, Glossary, GlossaryError, load_glossary
from wm_doc.graph_publish import (
    GRAPH_RENDER_TIMEOUT_SECONDS,
    GraphAsset,
    GraphRenderFormat,
    GraphRenderMode,
    GraphRenderResult,
    GraphvizRunner,
    build_graph_assets,
    graph_render_failures,
    render_graphs,
    rendered_count,
    run_subprocess,
)
from wm_doc.ir import AnalysisResult
from wm_doc.ollama_provider import (
    HTTP_CONNECT_TIMEOUT_SECONDS,
    HTTP_TIMEOUT_SECONDS,
    ModelProvider,
    OllamaProvider,
    OllamaProviderError,
)
from wm_doc.openai_compatible_provider import (
    OpenAICompatibleProvider,
    resolve_api_key,
)
from wm_doc.output_cleanup import (
    OutputCleanupError,
    OutputLocationError,
    check_outside_packages,
)
from wm_doc.output_cleanup import remove_managed_path as _remove_managed_path
from wm_doc.overviews import (
    describe_overviews,
    overview_states,
    package_facts_hash,
    package_overview_docs,
    progress_label,
    server_facts_hash,
    service_purposes,
    summarize_packages,
)
from wm_doc.provider_probe import probe_provider
from wm_doc.refresh import (
    Need,
    Rejection,
    RejectionLog,
    failure_in_text,
    without_good_text,
)
from wm_doc.render.analysis_json import write_analysis_json
from wm_doc.render.artifact_markdown import write_artifact_inventory
from wm_doc.render.catalogue_markdown import SERVICE_CATALOGUE, write_service_catalogue
from wm_doc.render.document_markdown import write_document_markdown
from wm_doc.render.dot import (
    write_dependency_dot,
    write_document_dot,
    write_process_dots,
    write_scope_document_dot,
    write_scope_dot,
    write_scoped_process_dot,
)
from wm_doc.render.entry_markdown import (
    ENTRY_POINTS_DIR,
    ENTRY_POINTS_PAGE,
    package_entry_links,
    render_entry_index_section,
    write_entry_point_markdown,
)
from wm_doc.render.graph_markdown import write_graph_index
from wm_doc.render.index_markdown import (
    write_analysis_limitations,
    write_documentation_index,
)
from wm_doc.render.json import render_inventory_json
from wm_doc.render.markdown import render_inventory_markdown
from wm_doc.render.package_markdown import (
    render_packages_index_section,
    render_server_overview_section,
    write_package_markdown,
)
from wm_doc.render.platform_markdown import write_platform_services
from wm_doc.render.process_markdown import (
    write_entrypoint_candidates_markdown,
    write_process_markdown,
)
from wm_doc.render.scope_markdown import (
    write_scope_json,
    write_scope_markdown,
    write_scoped_document_markdown,
    write_scoped_entrypoints_markdown,
    write_scoped_index_markdown,
    write_scoped_process_markdown,
    write_scoped_service_markdown,
)
from wm_doc.render.service_graph import ServiceGraphContext, write_service_graphs
from wm_doc.render.service_markdown import service_markdown_filenames, write_service_markdown
from wm_doc.scope_analysis import (
    ScopeRequest,
    ScopeResult,
    ScopeSelectorType,
    build_focused_scope,
    services_for_scope,
    validate_scope_request,
)
from wm_doc.service_docs import (
    ENTRY_PREFIX,
    PACKAGE_OVERVIEW_PREFIX,
    SERVER_OVERVIEW,
    DocState,
    compare_with_facts,
    doc_path,
    entry_doc_path,
    iter_docs,
    load_service_docs,
    overview_doc_path,
    read_doc,
)
from wm_doc.shapes import render_shapes
from wm_doc.stats import render_stats
from wm_doc.summarizer import DEFAULT_NUM_CTX
from wm_doc.summarizer import default_cache_dir as default_describe_cache_dir

app = typer.Typer(
    help="Offline deterministic static inventory for webMethods Integration Server packages."
)

IncludePackageOption = Annotated[
    list[str] | None,
    typer.Option(
        "--include-package",
        help="Only analyse packages whose directory name matches this glob (repeatable).",
    ),
]
ExcludePackageOption = Annotated[
    list[str] | None,
    typer.Option(
        "--exclude-package",
        help="Also skip packages whose directory name matches this glob (repeatable).",
    ),
]
AllPackagesOption = Annotated[
    bool,
    typer.Option(
        "--all-packages",
        help="Do not skip Wm*, Default or system packages by default.",
    ),
]


ExternalSystemsOption = Annotated[
    Path | None,
    typer.Option(
        "--external-systems",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="YAML catalog naming the systems behind namespaces outside the analysed packages.",
    ),
]


def _load_external_systems_or_exit(path: Path | None) -> ExternalSystemCatalog:
    try:
        return load_external_systems(path)
    except ExternalSystemsError as exc:
        typer.echo(f"EXTERNAL_SYSTEMS_INVALID: {exc}", err=True)
        raise typer.Exit(code=2) from exc


GlossaryOption = Annotated[
    Path | None,
    typer.Option(
        "--glossary",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="YAML file with one `TERM: meaning` per line; the model gets the meanings of the "
        "terms that occur in the facts it is asked about.",
    ),
]


def _load_glossary_or_exit(path: Path | None) -> Glossary:
    try:
        return load_glossary(path)
    except GlossaryError as exc:
        typer.echo(f"GLOSSARY_INVALID: {exc}", err=True)
        raise typer.Exit(code=2) from exc


PlatformServicesOption = Annotated[
    Path | None,
    typer.Option(
        "--platform-services",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help="YAML file adding or overriding descriptions of platform (pub.*, wm.*) services.",
    ),
]


def _use_platform_services_or_exit(path: Path | None) -> None:
    """Start every command from the shipped platform catalog plus the user's file."""
    try:
        use_platform_catalog(path)
    except PlatformServicesError as exc:
        typer.echo(f"PLATFORM_SERVICES_INVALID: {exc}", err=True)
        raise typer.Exit(code=2) from exc


NoAnalysisCacheOption = Annotated[
    bool,
    typer.Option(
        "--no-analysis-cache",
        help="Analyse from scratch instead of reusing the last analysis of unchanged packages.",
    ),
]


def _analyze(
    packages_path: Path,
    config: AppConfig,
    processes_file: Path | None = None,
    *,
    no_cache: bool = False,
) -> AnalysisResult:
    analysis, reused = analyze_cached(
        packages_path,
        config,
        processes_file,
        processes_file_explicit=processes_file is not None,
        cache_dir=None if no_cache else default_analysis_cache_dir(),
    )
    if reused:
        typer.echo(
            "Reused the cached analysis: no package file changed since the last run.", err=True
        )
    return analysis


def _load_config_or_exit(path: Path | None) -> AppConfig:
    try:
        return load_config(path)
    except ConfigError as exc:
        typer.echo(f"CONFIG_INVALID: {exc}", err=True)
        raise typer.Exit(code=2) from exc


def _echo_entry_patterns(analysis: AnalysisResult, config: AppConfig) -> None:
    """What the `entryPoints` patterns matched, when the configuration has any."""
    patterns = config.entryPoints
    if patterns.packages or patterns.services:
        typer.echo("Entry points declared in the configuration:")
        sources = find_entry_points(analysis, patterns)
        for line in declared_summary(analysis, patterns, sources):
            typer.echo(f"- {line}")


def _with_package_selection(
    config: AppConfig,
    include: list[str] | None,
    exclude: list[str] | None,
    all_packages: bool,
) -> AppConfig:
    selection = config.packages
    if all_packages:
        selection = selection.model_copy(update={"exclude": [], "skipSystemPackages": False})
    if include:
        selection = selection.model_copy(update={"include": list(include)})
    if exclude:
        selection = selection.model_copy(update={"exclude": [*selection.exclude, *exclude]})
    return config.model_copy(update={"packages": selection})


GRAPHVIZ_RUNNER: GraphvizRunner = run_subprocess
MANAGED_ROOT_FILES = (
    "analysis.json",
    "index.md",
    "entrypoints.md",
    "scope.json",
    "scope.md",
    "LIMITATIONS.md",
    # Outputs of the summarize prototype; still cleaned so old directories do not keep them.
    "ai-summaries.json",
    "ai-summaries.md",
    "artifacts.md",
    "platform-services.md",
    "service-catalogue.md",
    ENTRY_POINTS_PAGE,
)
MANAGED_ROOT_DIRS = (
    "services",
    "documents",
    "processes",
    "graphs",
    "packages",
    ENTRY_POINTS_DIR,
)


def _default_provider_factory(
    ollama_url: str,
    *,
    allow_remote_provider: bool,
    connect_timeout_seconds: int,
    timeout_seconds: int,
    provider_kind: str = "ollama",
    api_key_env: str | None = None,
) -> ModelProvider:
    if provider_kind == "openai-compatible":
        # Shared Ollama servers sit behind a proxy that terminates TLS and checks a
        # bearer token; the token is read from the environment, never from a flag.
        return OpenAICompatibleProvider(
            ollama_url,
            api_key=resolve_api_key(api_key_env),
            allow_remote_provider=allow_remote_provider,
            connect_timeout_seconds=connect_timeout_seconds,
            timeout_seconds=timeout_seconds,
        )
    return OllamaProvider(
        ollama_url,
        allow_remote_provider=allow_remote_provider,
        connect_timeout_seconds=connect_timeout_seconds,
        timeout_seconds=timeout_seconds,
        # The native API can sit behind the same authenticating proxy; the token still
        # comes only from the environment variable.
        api_key=resolve_api_key(api_key_env) if api_key_env else None,
    )


DESCRIBE_PROVIDER_FACTORY = _default_provider_factory


@app.callback()
def main() -> None:
    """Offline deterministic static inventory for webMethods packages."""


@app.command()
def scan(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    output: Annotated[
        Path, typer.Option("--output", "-o", help="Directory for inventory outputs.")
    ],
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
    ] = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
) -> None:
    """Discover packages and artifact candidates without executing analyzed code."""
    _check_outside_packages_or_exit(packages_path, (output, "output folder"))
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    inventory = scan_path(packages_path, app_config.packages)
    output.mkdir(parents=True, exist_ok=True)
    (output / "inventory.json").write_text(render_inventory_json(inventory), encoding="utf-8")
    (output / "fixture-inventory.md").write_text(
        render_inventory_markdown(inventory), encoding="utf-8"
    )
    typer.echo(
        f"Scanned {len(inventory.packages)} package(s); wrote {output / 'inventory.json'} "
        f"and {output / 'fixture-inventory.md'}."
    )


@app.command()
def stats(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Also write the report to this Markdown file."),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
    ] = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    platform_services_file: PlatformServicesOption = None,
) -> None:
    """Print counts and names (no code or values) to plan documentation of a server."""
    _check_outside_packages_or_exit(packages_path, (output, "report file"))
    _use_platform_services_or_exit(platform_services_file)
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    report = render_stats(_analyze(packages_path, app_config, no_cache=no_analysis_cache))
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf-8")
    typer.echo(report)


@app.command("probe-shapes")
def probe_shapes(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Also write the report to this Markdown file."),
    ] = None,
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
    ] = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
) -> None:
    """Print node.ndf key paths of triggers, descriptors and adapters (no values)."""
    _check_outside_packages_or_exit(packages_path, (output, "report file"))
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    analysis = _analyze(packages_path, app_config, no_cache=no_analysis_cache)
    report = render_shapes(analysis, packages_path)
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(report, encoding="utf-8")
    typer.echo(report)


@app.command("provider-probe")
def provider_probe_command(
    url: Annotated[
        str,
        typer.Option("--url", help="Server URL, e.g. https://server/ollama or .../ollama/v1."),
    ],
    model: Annotated[
        str | None, typer.Option("--model", help="Also check that this model is installed.")
    ] = None,
    api_key_env: Annotated[
        str | None,
        typer.Option(
            "--api-key-env",
            help="Environment variable holding the bearer token (never passed as a flag).",
        ),
    ] = None,
    allow_remote_provider: Annotated[
        bool,
        typer.Option("--allow-remote-provider", help="Allow non-loopback server URLs."),
    ] = False,
    timeout_seconds: Annotated[
        int, typer.Option("--timeout-seconds", help="Timeout per request in seconds.")
    ] = 10,
) -> None:
    """Report whether a server answers on the native or the OpenAI-compatible API."""
    api_key = resolve_api_key(api_key_env) if api_key_env else None
    if api_key_env and not api_key:
        typer.echo(f"Environment variable {api_key_env} is not set or empty.", err=True)
        raise typer.Exit(code=2)
    report = probe_provider(
        url,
        api_key=api_key,
        model=model,
        allow_remote_provider=allow_remote_provider,
        timeout_seconds=timeout_seconds,
    )
    for line in report.lines:
        typer.echo(line)
    if not (report.native_ok or report.openai_ok):
        raise typer.Exit(code=1)


@app.command()
def analyze(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    output: Annotated[
        Path, typer.Option("--output", "-o", help="Directory for analysis outputs.")
    ],
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
    ] = None,
    processes_file: Annotated[
        Path | None,
        typer.Option(
            "--processes-file",
            help="Optional processes.yml catalog for user-authored process entrypoints.",
        ),
    ] = None,
    render_graphs_mode: Annotated[
        GraphRenderMode,
        typer.Option(
            "--render-graphs",
            help="Render generated DOT graphs with Graphviz.",
        ),
    ] = GraphRenderMode.NONE,
    graphviz_dot: Annotated[
        Path | None,
        typer.Option(
            "--graphviz-dot",
            help="Optional path to the Graphviz dot executable.",
        ),
    ] = None,
    target_service: Annotated[
        list[str] | None,
        typer.Option(
            "--target-service",
            help="Publish a focused scope rooted at one exact canonical service name.",
        ),
    ] = None,
    target_namespace: Annotated[
        list[str] | None,
        typer.Option(
            "--target-namespace",
            help="Publish a focused scope rooted at a namespace prefix and descendants.",
        ),
    ] = None,
    target_package: Annotated[
        list[str] | None,
        typer.Option(
            "--target-package",
            help="Publish a focused scope rooted at one exact package identity.",
        ),
    ] = None,
    target_process: Annotated[
        list[str] | None,
        typer.Option(
            "--target-process",
            help="Publish a focused scope rooted at one exact processes.yml process id.",
        ),
    ] = None,
    dependency_depth: Annotated[
        str,
        typer.Option(
            "--dependency-depth",
            help="Focused publication dependency depth: 0, 1, N, or all.",
        ),
    ] = "all",
    verbose: Annotated[
        bool,
        typer.Option(
            "--verbose",
            help="Include full mapping, FLOW outline, call and source-evidence detail.",
        ),
    ] = False,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
    docs_dir: Annotated[
        Path | None,
        typer.Option(
            "--docs-dir",
            help="Show the per-service descriptions from this directory on service pages and "
            "write service-catalogue.md.",
        ),
    ] = None,
) -> None:
    """Analyze supported services and emit deterministic technical outputs."""
    _check_outside_packages_or_exit(packages_path, (output, "analysis output folder"))
    try:
        scope_request = _scope_request_from_cli(
            target_service=target_service,
            target_namespace=target_namespace,
            target_package=target_package,
            target_process=target_process,
            dependency_depth=dependency_depth,
        )
    except ScopeCliError as exc:
        typer.echo(f"{exc.code}: {exc.safe_message}", err=True)
        raise typer.Exit(code=2) from exc
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    analysis = _analyze(
        packages_path, app_config, processes_file, no_cache=no_analysis_cache
    )
    if scope_request is not None:
        process_catalog_available = _process_catalog_available(packages_path, processes_file)
        scope_output = build_focused_scope(
            analysis,
            scope_request,
            process_catalog_available=process_catalog_available,
        )
        if not scope_output.should_publish or scope_output.scope is None:
            code_suffix = f" [{scope_output.code}]" if scope_output.code is not None else ""
            typer.echo(
                f"Focused publication scope failed{code_suffix}:\n"
                f"{scope_output.message or 'scope could not be resolved'}",
                err=True,
            )
            raise typer.Exit(code=scope_output.exit_code or 1)
        graph_failures = _write_scoped_outputs(
            output,
            analysis,
            scope_output.scope,
            render_graphs_mode,
            graphviz_dot,
            verbose=verbose,
        )
        if graph_failures:
            _echo_graph_failures(graph_failures)
            raise typer.Exit(code=1)
        if scope_output.exit_code:
            typer.echo(
                "Focused publication completed with scope findings that require attention.",
                err=True,
            )
            raise typer.Exit(code=scope_output.exit_code)
        return
    report, graph_failures = _write_full_outputs(
        output,
        analysis,
        render_graphs_mode,
        graphviz_dot,
        verbose=verbose,
        docs_dir=docs_dir,
        external_systems=external_catalog,
        packages_root=packages_path,
        config=app_config,
    )
    typer.echo(report)
    _echo_entry_patterns(analysis, app_config)
    if graph_failures:
        _echo_graph_failures(graph_failures)
        raise typer.Exit(code=1)


DocsDirOption = Annotated[
    Path,
    typer.Option("--docs-dir", help="Directory of per-service description files."),
]


ModelOption = Annotated[str, typer.Option("--model", help="Installed Ollama model to use.")]
ConfigOption = Annotated[
    Path | None,
    typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
]
ProcessesFileOption = Annotated[
    Path | None,
    typer.Option("--processes-file", help="Optional processes.yml catalog."),
]
DetailOption = Annotated[
    DetailLevel,
    typer.Option(
        "--detail",
        case_sensitive=False,
        help=(
            "How much each description says: brief (main steps only, fastest), standard "
            "(adds the detailed flow), thorough (standard, then a check that the detailed "
            "flow names every call that matters, with one more request to add missing ones) "
            "or deep (the detailed flow, written after the model reasons about the facts; "
            "thinking-capable models only, several times slower; use --num-ctx 32768)."
        ),
    ),
]
InstructionsOption = Annotated[
    Path | None,
    typer.Option(
        "--instructions",
        exists=True,
        file_okay=True,
        dir_okay=False,
        readable=True,
        help=(
            "Text file with your own extra instructions for the model (style, audience, "
            f"terms to use), at most {MAX_INSTRUCTIONS_CHARS} characters. They never "
            "override the rules: only the facts, names copied exactly."
        ),
    ),
]


def _read_instructions_or_exit(path: Path | None) -> str:
    if path is None:
        return ""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeDecodeError) as exc:
        typer.echo("INSTRUCTIONS_INVALID: the file could not be read as UTF-8 text.", err=True)
        raise typer.Exit(code=2) from exc
    if not text:
        typer.echo("INSTRUCTIONS_INVALID: the file is empty.", err=True)
        raise typer.Exit(code=2)
    if len(text) > MAX_INSTRUCTIONS_CHARS:
        typer.echo(
            f"INSTRUCTIONS_INVALID: the file has {len(text)} characters; the limit is "
            f"{MAX_INSTRUCTIONS_CHARS}.",
            err=True,
        )
        raise typer.Exit(code=2)
    return text


def _check_run_or_exit(command: str, redo: bool, update: bool, regenerate: bool) -> None:
    if redo + update + regenerate > 1:
        typer.echo(
            f"{command}_INPUT_INVALID: choose at most one of --update-drafts, --regenerate and "
            "--redo-drafts.",
            err=True,
        )
        raise typer.Exit(code=2)


def _only_rejected(docs_dir: Path, paths: Mapping[str, Path]) -> list[str]:
    """The keys in `paths` (description files) that `--rejected` selects."""
    docs = {key: doc for key, path in paths.items() if (doc := read_doc(path)) is not None}
    return without_good_text(paths, RejectionLog(docs_dir).read(), docs)


def _duration(seconds: float) -> str:
    """42 s, 3 min 05 s, 2 h 07 min."""
    whole = int(round(seconds))
    if whole < 60:
        return f"{whole} s"
    if whole < 3600:
        return f"{whole // 60} min {whole % 60:02d} s"
    return f"{whole // 3600} h {whole % 3600 // 60:02d} min"


def _progress_line(position: int, total: int, label: str, result: DescribeResult) -> str:
    note = f" ({result.note})" if result.note else ""
    took = f" [{_duration(result.seconds)}]" if result.seconds is not None else ""
    return f"[{position}/{total}] {label}: {result.outcome.value}{note}{took}"


KeepUnverifiedOption = Annotated[
    bool,
    typer.Option(
        "--keep-unverified",
        help=(
            "Where there is no good description, still write a draft whose answer names "
            "things the facts do not contain, or whose detailed flow does not match the facts "
            "(after the retry), marked with what is wrong. A draft that passed the checks is "
            "never replaced by one that did not, and answers that fail the disclosure scan "
            "are never kept."
        ),
    ),
]
RedoDraftsOption = Annotated[
    bool,
    typer.Option(
        "--redo-drafts",
        help="Write every unedited draft again, from the cache where the question is the "
        "same. --regenerate asks the model anew and can be continued.",
    ),
]
UpdateDraftsOption = Annotated[
    bool,
    typer.Option(
        "--update-drafts",
        help="Also write the unedited drafts again that were made with another model, detail "
        "level, prompts or instructions than this run uses. Run it again to continue.",
    ),
]
RegenerateOption = Annotated[
    bool,
    typer.Option(
        "--regenerate",
        help="A clean generation: write every unedited draft again with new answers, not from "
        "the cache. The same command continues an interrupted run and stops when all are done; "
        "an updated wm-doc, another model or another detail level start over.",
    ),
]
RejectedOption = Annotated[
    bool,
    typer.Option(
        "--rejected",
        help="Of the selection, only what has no good description because the model's answer "
        "did not pass the checks (listed by `wm-doc status`). Use it with a stronger --model.",
    ),
]
DryRunOption = Annotated[
    bool,
    typer.Option(
        "--dry-run",
        help="Only count what would be written and why. The model is not asked and no "
        "description is changed.",
    ),
]
OllamaUrlOption = Annotated[str, typer.Option("--ollama-url", help="Ollama provider URL.")]
TimeoutOption = Annotated[
    int, typer.Option("--timeout-seconds", help="Per-request timeout in seconds.")
]
AllowRemoteProviderOption = Annotated[
    bool,
    typer.Option("--allow-remote-provider", help="Allow non-loopback Ollama provider URLs."),
]
NumCtxOption = Annotated[
    int,
    typer.Option(
        "--num-ctx",
        min=4096,
        help="Model context window in tokens. Larger fits bigger services but uses more "
        "memory on the Ollama host.",
    ),
]
NoCacheOption = Annotated[bool, typer.Option("--no-cache", help="Disable cache reads and writes.")]
RefreshOption = Annotated[
    bool,
    typer.Option(
        "--refresh",
        help="For what this run writes, ask the model again instead of using cached answers "
        "and remembered rejections. It does not widen the run: see --regenerate.",
    ),
]
CacheDirOption = Annotated[
    Path | None, typer.Option("--cache-dir", help="Cache directory for validated drafts.")
]
ProviderKindOption = Annotated[
    str,
    typer.Option(
        "--provider",
        help="'ollama' (native API, also through a proxy path) or 'openai-compatible' "
        "(the /v1 API; set --num-ctx to the server's configured context length).",
    ),
]
ApiKeyEnvOption = Annotated[
    str | None,
    typer.Option(
        "--api-key-env",
        help="Environment variable holding a bearer token for a proxied server. The token "
        "is never read from a flag.",
    ),
]
ParallelOption = Annotated[
    int,
    typer.Option(
        "--parallel",
        min=1,
        max=16,
        help="Requests in flight at once; useful only if the server runs several in "
        "parallel (OLLAMA_NUM_PARALLEL).",
    ),
]


@app.command()
def describe(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    model: ModelOption,
    docs_dir: DocsDirOption = Path("service-docs"),
    service: Annotated[
        list[str] | None,
        typer.Option("--service", help="Describe this service (repeatable)."),
    ] = None,
    namespace: Annotated[
        str | None,
        typer.Option("--namespace", help="Describe every service under this namespace."),
    ] = None,
    package: Annotated[
        str | None, typer.Option("--package", help="Describe every service in this package.")
    ] = None,
    all_services: Annotated[
        bool, typer.Option("--all", help="Describe every analysed service.")
    ] = False,
    with_callees: Annotated[
        bool,
        typer.Option(
            "--with-callees",
            help="Also describe the services the selection calls (callees are done first).",
        ),
    ] = False,
    redo_drafts: RedoDraftsOption = False,
    update_drafts: UpdateDraftsOption = False,
    regenerate: RegenerateOption = False,
    rejected: RejectedOption = False,
    dry_run: DryRunOption = False,
    keep_unverified: KeepUnverifiedOption = False,
    detail: DetailOption = DetailLevel.STANDARD,
    length: Annotated[
        TextLength | None,
        typer.Option(
            "--length",
            help="auto and long: the text explains what each called service does and what it is "
            "needed for, from the descriptions of those services, and a large service, which is "
            "described in parts, gets a paragraph per part. short: calls without that "
            "explanation, one or two sentences per part. Without this option an existing text "
            "keeps the length its file records, and any other gets auto.",
        ),
    ] = None,
    instructions_file: InstructionsOption = None,
    glossary_file: GlossaryOption = None,
    config: ConfigOption = None,
    processes_file: ProcessesFileOption = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
    ollama_url: OllamaUrlOption = "http://localhost:11434",
    timeout_seconds: TimeoutOption = HTTP_TIMEOUT_SECONDS,
    allow_remote_provider: AllowRemoteProviderOption = False,
    num_ctx: NumCtxOption = DEFAULT_NUM_CTX,
    no_cache: NoCacheOption = False,
    refresh: RefreshOption = False,
    cache_dir: CacheDirOption = None,
    provider_kind: ProviderKindOption = "ollama",
    api_key_env: ApiKeyEnvOption = None,
    parallel: ParallelOption = 1,
) -> None:
    """Write or refresh per-service description files with a local model, callees first."""
    _check_outside_packages_or_exit(
        packages_path, (docs_dir, "descriptions folder"), (cache_dir, "draft cache folder")
    )
    if not model.strip():
        typer.echo("DESCRIBE_INPUT_INVALID: --model must not be blank.", err=True)
        raise typer.Exit(code=2)
    _check_run_or_exit("DESCRIBE", redo_drafts, update_drafts, regenerate)
    if length is TextLength.LONG and detail is DetailLevel.BRIEF:
        typer.echo(
            "DESCRIBE_INPUT_INVALID: --length long needs a detailed flow, which --detail brief "
            "leaves out.",
            err=True,
        )
        raise typer.Exit(code=2)
    selectors = sum(
        1 for chosen in (bool(service), namespace is not None, package is not None, all_services)
        if chosen
    )
    if selectors != 1:
        typer.echo(
            "DESCRIBE_INPUT_INVALID: choose exactly one of --service, --namespace, --package "
            "or --all.",
            err=True,
        )
        raise typer.Exit(code=2)
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    analysis = _analyze(
        packages_path, app_config, processes_file, no_cache=no_analysis_cache
    )
    selected = _describe_selection(
        analysis,
        packages_path,
        processes_file,
        services=service or [],
        namespace=namespace,
        package=package,
        all_services=all_services,
        with_callees=with_callees,
    )
    if rejected:
        packages = {s.identity.full_name: s.identity.package for s in analysis.services}
        selected = _only_rejected(
            docs_dir, {name: doc_path(docs_dir, packages[name], name) for name in selected}
        )
        if not selected:
            typer.echo(NONE_REJECTED)
            return

    instructions = _read_instructions_or_exit(instructions_file)
    glossary = _load_glossary_or_exit(glossary_file)

    def report_progress(position: int, total: int, result: DescribeResult) -> None:
        typer.echo(_progress_line(position, total, result.service, result))

    started = time.perf_counter()

    try:
        provider = _model_provider(
            ollama_url, allow_remote_provider, timeout_seconds, provider_kind, api_key_env
        )
        results, describe_stats = describe_services(
            analysis,
            selected,
            provider,
            DescribeOptions(
                model=model.strip(),
                scan_root=packages_path,
                config=app_config,
                docs_dir=docs_dir,
                cache_dir=None if no_cache else (cache_dir or default_describe_cache_dir()),
                no_cache=no_cache,
                refresh=refresh,
                redo_drafts=redo_drafts,
                update_drafts=update_drafts,
                regenerate=regenerate,
                dry_run=dry_run,
                rejected=rejected,
                keep_unverified=keep_unverified,
                length=length,
                detail=detail,
                instructions=instructions,
                glossary=glossary,
                num_ctx=num_ctx,
                timeout_seconds=timeout_seconds,
                external_systems=external_catalog,
                parallel=parallel,
            ),
            progress=None if dry_run else report_progress,
        )
    except OllamaProviderError as exc:
        typer.echo(f"{exc.code.value}: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    except DescribeError as exc:
        typer.echo(f"DESCRIBE_FAILED: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    if dry_run:
        _echo_preview("service(s)", results, describe_stats)
        return
    _echo_generation_summary(
        f"Described {len(selected)} service(s) into {docs_dir} (detail: {detail.value}):",
        describe_stats,
        num_ctx,
        "Next: review the drafts, approve them with `wm-doc approve`, and publish with "
        "`wm-doc analyze ... --docs-dir`.",
        run_seconds=time.perf_counter() - started,
        noun="services",
    )
    if any("timed out" in (result.note or "") for result in results):
        typer.echo(
            "Hint: some requests timed out. Long answers (and --detail deep, where the model "
            "thinks first) need more time: raise --timeout-seconds (for example 1800) or use "
            "a lower --detail."
        )


def _model_provider(
    ollama_url: str,
    allow_remote_provider: bool,
    timeout_seconds: int,
    provider_kind: str,
    api_key_env: str | None,
) -> ModelProvider:
    return DESCRIBE_PROVIDER_FACTORY(
        ollama_url,
        allow_remote_provider=allow_remote_provider,
        connect_timeout_seconds=HTTP_CONNECT_TIMEOUT_SECONDS,
        timeout_seconds=timeout_seconds,
        provider_kind=provider_kind.strip(),
        api_key_env=(api_key_env or "").strip() or None,
    )


def _echo_generation_summary(
    header: str,
    stats: DescribeStats,
    num_ctx: int,
    next_step: str,
    *,
    run_seconds: float | None = None,
    noun: str = "items",
) -> None:
    counts = stats.counts
    tokens = stats.prompt_tokens
    timing = ""
    if stats.model_calls:
        average = stats.model_seconds / stats.model_calls
        speed = (
            f", {stats.answer_tokens / stats.model_seconds:.0f} answer tokens/s"
            if stats.answer_tokens and stats.model_seconds
            else ""
        )
        timing = (
            f"- model time: {_duration(stats.model_seconds)} for {stats.model_calls} "
            f"request(s), {_duration(average)} each on average{speed}\n"
        )
        asked = sum(
            counts.get(outcome, 0)
            for outcome in (
                DescribeOutcome.GENERATED,
                DescribeOutcome.UNVERIFIED,
                DescribeOutcome.KEPT,
                DescribeOutcome.REJECTED,
                DescribeOutcome.FAILED,
            )
        )
        if run_seconds and asked:
            per_hour = asked / run_seconds * 3600
            timing += (
                f"- run time: {_duration(run_seconds)}; at this pace about "
                f"{per_hour:.0f} {noun} per hour\n"
            )
    typer.echo(
        f"{header}\n"
        f"- new drafts: {counts.get(DescribeOutcome.GENERATED, 0)} generated, "
        f"{counts.get(DescribeOutcome.CACHED, 0)} from cache\n"
        f"- drafts kept (facts unchanged): {counts.get(DescribeOutcome.UNCHANGED, 0)}\n"
        + (f"{_older_line(stats)}\n" if stats.older else "")
        + f"- approved or edited, kept: {counts.get(DescribeOutcome.PROTECTED, 0)}\n"
        f"- rejected by validation: {counts.get(DescribeOutcome.REJECTED, 0)}\n"
        + (
            f"- rejected before, not asked again: {before}\n"
            if (before := counts.get(DescribeOutcome.REJECTED_BEFORE, 0))
            else ""
        )
        + (
            f"- earlier drafts kept, because the new answer was rejected: {kept}\n"
            if (kept := counts.get(DescribeOutcome.KEPT, 0))
            else ""
        )
        + f"- kept unverified (names or detailed flow): "
        f"{counts.get(DescribeOutcome.UNVERIFIED, 0)}\n"
        f"- generation failed: {counts.get(DescribeOutcome.FAILED, 0)}\n"
        f"- corrective retries: {stats.retried}\n"
        + (
            f"- answers completed by the tool (the model left out steps): {stats.completed}\n"
            if stats.completed
            else ""
        )
        + (
            f"- detailed-flow passes (thorough): {stats.coverage_passes}\n"
            if stats.coverage_passes
            else ""
        )
        + (
            f"- {'large services' if noun == 'services' else noun} described in parts: "
            f"{stats.in_parts} ({stats.parts} parts"
            + (f", {stats.parts_by_tool} written by the tool" if stats.parts_by_tool else "")
            + ")\n"
            if stats.in_parts
            else ""
        )
        + (
            "- detailed-flow findings counted, not enforced at this level: "
            + ", ".join(f"{rule} {count}" for rule, count in sorted(stats.flow_counts.items()))
            + "\n"
            if stats.flow_counts
            else ""
        )
        + f"- facts shortened to fit: {stats.shortened}\n"
        + (
            f"- prompts with glossary terms: {stats.glossary_prompts}\n"
            if stats.glossary_prompts
            else ""
        )
        + (
            f"- prompts with more than {MAX_TERMS_PER_PROMPT} glossary terms (the first ones "
            f"were sent): {stats.glossary_cut}\n"
            if stats.glossary_cut
            else ""
        )
        + f"- largest prompt: {max(tokens) if tokens else 'n/a'} tokens of {num_ctx}\n"
        f"{timing}"
        f"{next_step}"
    )
    if any(counts.get(outcome) for outcome in REFUSED):
        typer.echo(
            "Some answers did not pass the checks. `wm-doc status` lists them; add --rejected "
            "and a stronger --model to describe only these again, and --keep-unverified to "
            "keep, marked, what still does not pass."
        )


NONE_REJECTED = "Nothing to do: no description in the selection was rejected."
MAX_PREVIEW_NAMES = 40


def _older_line(stats: DescribeStats) -> str:
    return (
        "  of these written with another model, detail level, prompts or instructions: "
        f"{stats.older} (--update-drafts writes them again)"
    )


def _echo_preview(noun: str, results: list[DescribeResult], stats: DescribeStats) -> None:
    """What `--dry-run` found: how much would be written, and why."""
    counts = stats.counts
    planned = [item for item in results if item.outcome is DescribeOutcome.PLANNED]
    lines = [
        f"Dry run for {len(results)} {noun}: the model was not asked and nothing was written.",
        f"- would be written: {len(planned)}"
        + (
            f", in about {stats.planned_requests} request(s) (an answer that fails the checks "
            "adds one)"
            if planned
            else ""
        ),
        *(f"  {need.value}: {stats.needs[need]}" for need in Need if stats.needs.get(need)),
        f"- from the cache, without a request: {counts.get(DescribeOutcome.CACHED, 0)}",
        f"- kept (facts unchanged): {counts.get(DescribeOutcome.UNCHANGED, 0)}",
        *([_older_line(stats)] if stats.older else []),
        f"- approved or edited, kept: {counts.get(DescribeOutcome.PROTECTED, 0)}",
        f"- rejected before, not asked again: {counts.get(DescribeOutcome.REJECTED_BEFORE, 0)}",
    ]
    if not stats.server_checked:
        lines.append(
            "- the model server did not answer, so answers in the cache could not be recognised"
        )
    if planned:
        lines += ["", "Would be written:"]
        lines += [f"- {item.service}: {item.note}" for item in planned[:MAX_PREVIEW_NAMES]]
        if len(planned) > MAX_PREVIEW_NAMES:
            lines.append(f"- and {len(planned) - MAX_PREVIEW_NAMES} more")
    typer.echo("\n".join(lines))


@app.command()
def overview(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    model: ModelOption,
    docs_dir: DocsDirOption = Path("service-docs"),
    package: Annotated[
        list[str] | None,
        typer.Option("--package", help="Write the overview of this package (repeatable)."),
    ] = None,
    all_overviews: Annotated[
        bool, typer.Option("--all", help="Write the overview of every analysed package.")
    ] = False,
    server: Annotated[
        bool,
        typer.Option(
            "--server",
            help="Also write the server overview, from the package overviews (run it after "
            "the package overviews it should use).",
        ),
    ] = False,
    redo_drafts: RedoDraftsOption = False,
    update_drafts: UpdateDraftsOption = False,
    regenerate: RegenerateOption = False,
    rejected: RejectedOption = False,
    dry_run: DryRunOption = False,
    keep_unverified: KeepUnverifiedOption = False,
    instructions_file: InstructionsOption = None,
    glossary_file: GlossaryOption = None,
    config: ConfigOption = None,
    processes_file: ProcessesFileOption = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
    ollama_url: OllamaUrlOption = "http://localhost:11434",
    timeout_seconds: TimeoutOption = HTTP_TIMEOUT_SECONDS,
    allow_remote_provider: AllowRemoteProviderOption = False,
    num_ctx: NumCtxOption = DEFAULT_NUM_CTX,
    no_cache: NoCacheOption = False,
    refresh: RefreshOption = False,
    cache_dir: CacheDirOption = None,
    provider_kind: ProviderKindOption = "ollama",
    api_key_env: ApiKeyEnvOption = None,
    parallel: ParallelOption = 1,
) -> None:
    """Write or refresh package overviews, and optionally the server overview."""
    _check_outside_packages_or_exit(
        packages_path, (docs_dir, "descriptions folder"), (cache_dir, "draft cache folder")
    )
    if not model.strip():
        typer.echo("OVERVIEW_INPUT_INVALID: --model must not be blank.", err=True)
        raise typer.Exit(code=2)
    _check_run_or_exit("OVERVIEW", redo_drafts, update_drafts, regenerate)
    if (package and all_overviews) or not (package or all_overviews or server):
        typer.echo(
            "OVERVIEW_INPUT_INVALID: choose --package (repeatable) or --all, and/or --server.",
            err=True,
        )
        raise typer.Exit(code=2)
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    analysis = _analyze(packages_path, app_config, processes_file, no_cache=no_analysis_cache)
    known = {p.name for p in analysis.packages}
    selected = sorted(known, key=str.casefold) if all_overviews else list(package or [])
    missing = [name for name in selected if name not in known]
    if missing:
        typer.echo(
            f"OVERVIEW_INPUT_INVALID: unknown package(s): {', '.join(missing)}", err=True
        )
        raise typer.Exit(code=2)
    if rejected:
        paths = {
            f"{PACKAGE_OVERVIEW_PREFIX}{name}": overview_doc_path(docs_dir, name)
            for name in selected
        }
        if server:
            paths[SERVER_OVERVIEW] = overview_doc_path(docs_dir, None)
        found = _only_rejected(docs_dir, paths)
        server = SERVER_OVERVIEW in found
        selected = [name for name in selected if f"{PACKAGE_OVERVIEW_PREFIX}{name}" in found]
        if not found:
            typer.echo(NONE_REJECTED)
            return

    instructions = _read_instructions_or_exit(instructions_file)
    glossary = _load_glossary_or_exit(glossary_file)

    def report_progress(position: int, total: int, result: DescribeResult) -> None:
        typer.echo(_progress_line(position, total, progress_label(result), result))

    started = time.perf_counter()

    try:
        provider = _model_provider(
            ollama_url, allow_remote_provider, timeout_seconds, provider_kind, api_key_env
        )
        results, overview_stats = describe_overviews(
            analysis,
            selected,
            provider,
            DescribeOptions(
                model=model.strip(),
                scan_root=packages_path,
                config=app_config,
                docs_dir=docs_dir,
                cache_dir=None if no_cache else (cache_dir or default_describe_cache_dir()),
                no_cache=no_cache,
                refresh=refresh,
                redo_drafts=redo_drafts,
                update_drafts=update_drafts,
                regenerate=regenerate,
                dry_run=dry_run,
                keep_unverified=keep_unverified,
                instructions=instructions,
                glossary=glossary,
                num_ctx=num_ctx,
                timeout_seconds=timeout_seconds,
                external_systems=external_catalog,
                parallel=parallel,
            ),
            server=server,
            progress=None if dry_run else report_progress,
        )
    except OllamaProviderError as exc:
        typer.echo(f"{exc.code.value}: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    except DescribeError as exc:
        typer.echo(f"OVERVIEW_FAILED: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    if dry_run:
        _echo_preview("overview(s)", results, overview_stats)
        return
    _echo_generation_summary(
        f"Wrote {len(results)} overview(s) into {docs_dir}:",
        overview_stats,
        num_ctx,
        "Next: review the drafts, approve them with `wm-doc approve --service package:<Package>` "
        "or `--service server`, and publish with `wm-doc analyze ... --docs-dir`.",
        run_seconds=time.perf_counter() - started,
        noun="overviews",
    )


@app.command()
def entrypoints(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    model: ModelOption,
    docs_dir: DocsDirOption = Path("service-docs"),
    entry: Annotated[
        list[str] | None,
        typer.Option(
            "--entry", help="Describe this trigger or exposed service, by full name (repeatable)."
        ),
    ] = None,
    package: Annotated[
        list[str] | None,
        typer.Option("--package", help="Describe the entry points of this package (repeatable)."),
    ] = None,
    all_entries: Annotated[
        bool, typer.Option("--all", help="Describe every entry point.")
    ] = False,
    redo_drafts: RedoDraftsOption = False,
    update_drafts: UpdateDraftsOption = False,
    regenerate: RegenerateOption = False,
    rejected: RejectedOption = False,
    dry_run: DryRunOption = False,
    keep_unverified: KeepUnverifiedOption = False,
    length: Annotated[
        TextLength | None,
        typer.Option(
            "--length",
            help="How much to write. short: one request per entry point. long: chapter by "
            f"chapter, for up to {CALL_BUDGET} calls. auto: long for an entry point that runs more "
            f"than {CHAPTER_CALLS} calls. Without this option an existing text keeps its "
            "length, and a new one gets auto.",
        ),
    ] = None,
    instructions_file: InstructionsOption = None,
    glossary_file: GlossaryOption = None,
    config: ConfigOption = None,
    processes_file: ProcessesFileOption = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
    ollama_url: OllamaUrlOption = "http://localhost:11434",
    timeout_seconds: TimeoutOption = HTTP_TIMEOUT_SECONDS,
    allow_remote_provider: AllowRemoteProviderOption = False,
    num_ctx: NumCtxOption = DEFAULT_NUM_CTX,
    no_cache: NoCacheOption = False,
    refresh: RefreshOption = False,
    cache_dir: CacheDirOption = None,
    provider_kind: ProviderKindOption = "ollama",
    api_key_env: ApiKeyEnvOption = None,
    parallel: ParallelOption = 1,
) -> None:
    """Describe what happens when work arrives: one file per trigger and exposed service.

    Run it after `describe`: the descriptions of the called services are used as context.
    """
    _check_outside_packages_or_exit(
        packages_path, (docs_dir, "descriptions folder"), (cache_dir, "draft cache folder")
    )
    if not model.strip():
        typer.echo("ENTRYPOINTS_INPUT_INVALID: --model must not be blank.", err=True)
        raise typer.Exit(code=2)
    _check_run_or_exit("ENTRYPOINTS", redo_drafts, update_drafts, regenerate)
    if sum(1 for chosen in (bool(entry), bool(package), all_entries) if chosen) != 1:
        typer.echo(
            "ENTRYPOINTS_INPUT_INVALID: choose exactly one of --entry, --package or --all.",
            err=True,
        )
        raise typer.Exit(code=2)
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    instructions = _read_instructions_or_exit(instructions_file)
    glossary = _load_glossary_or_exit(glossary_file)
    analysis = _analyze(packages_path, app_config, processes_file, no_cache=no_analysis_cache)
    sources = find_entry_points(analysis, app_config.entryPoints)
    _echo_entry_patterns(analysis, app_config)
    known = {p.name for p in analysis.packages}
    missing = [name for name in entry or [] if name not in sources]
    missing += [name for name in package or [] if name not in known]
    if missing:
        typer.echo(
            f"ENTRYPOINTS_INPUT_INVALID: not an entry point or package: {', '.join(missing)} "
            "(the site page entry-points.md lists the entry points)",
            err=True,
        )
        raise typer.Exit(code=2)
    selected = entry or [
        name for name, source in sources.items() if all_entries or source.package in (package or [])
    ]
    if not selected:
        typer.echo(
            "No entry point was found in the selected packages. Name the packages or services "
            "that start processing under `entryPoints` in the --config file "
            "(see examples/wm-doc.yml)."
        )
        return
    if rejected:
        found = _only_rejected(
            docs_dir,
            {
                f"{ENTRY_PREFIX}{name}": entry_doc_path(docs_dir, sources[name].package, name)
                for name in selected
            },
        )
        selected = [key.removeprefix(ENTRY_PREFIX) for key in found]
        if not selected:
            typer.echo(NONE_REJECTED)
            return

    def report_progress(position: int, total: int, result: DescribeResult) -> None:
        label = result.service.removeprefix(ENTRY_PREFIX)
        typer.echo(_progress_line(position, total, label, result))

    started = time.perf_counter()
    try:
        provider = _model_provider(
            ollama_url, allow_remote_provider, timeout_seconds, provider_kind, api_key_env
        )
        results, entry_stats = describe_entry_points(
            analysis,
            selected,
            provider,
            DescribeOptions(
                model=model.strip(),
                scan_root=packages_path,
                config=app_config,
                docs_dir=docs_dir,
                cache_dir=None if no_cache else (cache_dir or default_describe_cache_dir()),
                no_cache=no_cache,
                refresh=refresh,
                redo_drafts=redo_drafts,
                update_drafts=update_drafts,
                regenerate=regenerate,
                dry_run=dry_run,
                keep_unverified=keep_unverified,
                length=length,
                rejected=rejected,
                instructions=instructions,
                glossary=glossary,
                num_ctx=num_ctx,
                timeout_seconds=timeout_seconds,
                external_systems=external_catalog,
                parallel=parallel,
            ),
            progress=None if dry_run else report_progress,
        )
    except OllamaProviderError as exc:
        typer.echo(f"{exc.code.value}: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    except DescribeError as exc:
        typer.echo(f"ENTRYPOINTS_FAILED: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    if dry_run:
        _echo_preview("entry point(s)", results, entry_stats)
        return
    _echo_generation_summary(
        f"Described {len(results)} entry point(s) into {docs_dir}:",
        entry_stats,
        num_ctx,
        "Next: review the drafts, approve them with `wm-doc approve --service entry:<name>`, "
        "and publish with `wm-doc analyze ... --docs-dir`.",
        run_seconds=time.perf_counter() - started,
        noun="entry points",
    )


def _describe_selection(
    analysis: AnalysisResult,
    packages_path: Path,
    processes_file: Path | None,
    *,
    services: list[str],
    namespace: str | None,
    package: str | None,
    all_services: bool,
    with_callees: bool,
) -> list[str]:
    known = {s.identity.full_name for p in analysis.packages for s in p.services}
    if all_services:
        return sorted(known, key=str.casefold)
    requests: list[ScopeRequest] = []
    depth = None if with_callees else 0
    if services:
        missing = [name for name in services if name not in known]
        if missing:
            typer.echo(
                f"DESCRIBE_INPUT_INVALID: unknown service(s): {', '.join(missing)}", err=True
            )
            raise typer.Exit(code=2)
        if not with_callees:
            return services
        requests = [ScopeRequest(ScopeSelectorType.SERVICE, name, depth) for name in services]
    elif namespace is not None:
        requests = [ScopeRequest(ScopeSelectorType.NAMESPACE, namespace, depth)]
    elif package is not None:
        requests = [ScopeRequest(ScopeSelectorType.PACKAGE, package, depth)]
    selected: set[str] = set()
    catalog_available = _process_catalog_available(packages_path, processes_file)
    for request in requests:
        output = build_focused_scope(
            analysis, request, process_catalog_available=catalog_available
        )
        if output.scope is None:
            typer.echo(
                f"DESCRIBE_INPUT_INVALID: {output.message or 'selection could not be resolved'}",
                err=True,
            )
            raise typer.Exit(code=2)
        selected.update(
            service.identity.full_name for service in services_for_scope(analysis, output.scope)
        )
    return sorted(selected, key=str.casefold)


@app.command()
def approve(
    docs_dir: DocsDirOption = Path("service-docs"),
    service: Annotated[
        list[str] | None,
        typer.Option(
            "--service",
            help="Approve this service, `package:<Package>`, `server` or `entry:<name>` "
            "(repeatable).",
        ),
    ] = None,
    package: Annotated[
        str | None, typer.Option("--package", help="Approve every draft in this package.")
    ] = None,
    all_drafts: Annotated[
        bool, typer.Option("--all-drafts", help="Approve every draft in the directory.")
    ] = False,
    upgrade_basis: Annotated[
        bool,
        typer.Option(
            "--upgrade-basis",
            help=(
                "Approve the chosen descriptions written before the decision-aware facts "
                "(facts basis 1) against the current facts, approved ones included, after "
                "checking that they still fit. Run describe first so the files carry the "
                "current facts hash."
            ),
        ),
    ] = False,
) -> None:
    """Mark reviewed descriptions as approved; they are never overwritten afterwards."""
    if sum(1 for chosen in (bool(service), package is not None, all_drafts) if chosen) != 1:
        typer.echo(
            "APPROVE_INPUT_INVALID: choose exactly one of --service, --package or --all-drafts.",
            err=True,
        )
        raise typer.Exit(code=2)
    approved, missing = approve_docs(
        docs_dir,
        services=service or [],
        package=package,
        all_drafts=all_drafts,
        upgrade_basis=upgrade_basis,
    )
    for name in approved:
        typer.echo(f"approved: {name}")
    if upgrade_basis:
        wanted = set(service or [])
        for _path, doc in iter_docs(docs_dir):
            chosen = doc.service in wanted or doc.package == package or all_drafts
            reason = upgrade_blocker(doc) if doc.facts_basis < 2 else None
            if chosen and reason is not None and doc.service not in approved:
                typer.echo(f"not upgraded ({reason}): {doc.service}", err=True)
    for name in missing:
        typer.echo(f"no description file: {name}", err=True)
    typer.echo(f"Approved {len(approved)} description(s) in {docs_dir}.")
    if missing:
        raise typer.Exit(code=1)


@app.command()
def status(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    docs_dir: DocsDirOption = Path("service-docs"),
    config: Annotated[
        Path | None,
        typer.Option("--config", "-c", exists=True, file_okay=True, dir_okay=False, readable=True),
    ] = None,
    processes_file: ProcessesFileOption = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
) -> None:
    """Report which services have no, draft, edited, approved or outdated descriptions."""
    _check_outside_packages_or_exit(packages_path, (docs_dir, "descriptions folder"))
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    analysis = _analyze(packages_path, app_config, processes_file, no_cache=no_analysis_cache)
    facts = compute_service_facts(analysis, external_catalog)
    # Only services with a description file need their facts hashed; the rest are "missing".
    described = {
        service.identity.full_name
        for service in analysis.services
        if doc_path(docs_dir, service.identity.package, service.identity.full_name).is_file()
    }
    hashes = current_facts_hashes(
        analysis,
        packages_path,
        app_config,
        external_catalog,
        facts=facts,
        only=described,
        bases=doc_bases(analysis, docs_dir),
    )
    states = collect_states(analysis, docs_dir, hashes)
    overviews = overview_states(analysis, docs_dir, facts)
    entries = entry_states(analysis, docs_dir, facts, external_catalog, app_config.entryPoints)
    _echo_entry_patterns(analysis, app_config)
    written = [doc for _path, doc in iter_docs(docs_dir)]
    refused = {
        doc.service: Rejection(reason, doc.model, "", "")
        for doc in written
        if (reason := failure_in_text(doc))
    }
    refused |= RejectionLog(docs_dir).read()
    known = {**{name: state for name, (_, state) in states.items()}, **overviews, **entries}
    refused = {name: item for name, item in refused.items() if name in known}
    orphans = sorted(
        (
            doc.service
            for doc in written
            if doc.service not in states
            and doc.service not in overviews
            and doc.service not in entries
        ),
        key=str.casefold,
    )
    docs_dir.mkdir(parents=True, exist_ok=True)
    (docs_dir / "STATUS.md").write_text(
        render_status(states, orphans, overviews, entries, refused), encoding="utf-8"
    )
    totals: dict[DocState, int] = {}
    for _package, state in states.values():
        totals[state] = totals.get(state, 0) + 1
    typer.echo(f"Services: {len(states)}")
    for state in STATE_ORDER:
        typer.echo(f"- {state.value}: {totals.get(state, 0)}")
    for title, found in (("Overviews (packages and server)", overviews), ("Entry points", entries)):
        typer.echo(f"{title}: {len(found)}")
        for state in STATE_ORDER:
            typer.echo(f"- {state.value}: {sum(1 for item in found.values() if item is state)}")
    if refused:
        typer.echo(
            f"Answers that did not pass the checks: {len(refused)} (try a stronger --model with "
            "--rejected)"
        )
    if orphans:
        typer.echo(f"- description files without a service or package: {len(orphans)}")
    typer.echo(f"Wrote {docs_dir / 'STATUS.md'}.")


@app.command("export-comments")
def export_comments(
    docs_dir: DocsDirOption = Path("service-docs"),
    output: Annotated[
        Path, typer.Option("--output", "-o", help="Directory for <Package>.txt files.")
    ] = Path("designer-comments"),
    include_drafts: Annotated[
        bool, typer.Option("--include-drafts", help="Also export unapproved drafts.")
    ] = False,
) -> None:
    """Write Designer comment texts per package; packages themselves are never edited."""
    written = export_designer_comments(docs_dir, output, include_drafts=include_drafts)
    for package, count in written.items():
        typer.echo(f"{output / (package + '.txt')}: {count} comment(s)")
    typer.echo(f"Exported comments for {sum(written.values())} service(s).")


explorer_app = typer.Typer(
    help="Build and serve the interactive explorer: a static web app over the analysis.",
    no_args_is_help=True,
)
app.add_typer(explorer_app, name="explorer")

ExplorerOutputOption = Annotated[
    Path,
    typer.Option(
        "--output",
        "-o",
        help="Folder for the explorer (app and data). Must be outside the packages folder.",
    ),
]


DescriptionsOption = Annotated[
    str,
    typer.Option(
        "--descriptions",
        help="Which descriptions to show: approved (reviewed ones, also when the facts "
        "changed since), all (also unreviewed drafts) or none.",
    ),
]


ConditionValuesOption = Annotated[
    str,
    typer.Option(
        "--condition-values",
        help="include (default) shows branch condition values (case labels, under the "
        "free-text policy) in the conditional flow; exclude shows them as withheld.",
    ),
]


SqlOption = Annotated[
    str,
    typer.Option(
        "--sql",
        help="include (default) shows the SQL template of decoded JDBC adapter services "
        "(under the free-text policy); exclude shows it as withheld. Tables, parameters and "
        "findings are shown either way.",
    ),
]


def _sql_or_exit(value: str) -> SqlShown:
    if value == "include":
        return "included"
    if value == "exclude":
        return "excluded"
    typer.echo("EXPLORER_INPUT_INVALID: --sql must be include or exclude.", err=True)
    raise typer.Exit(code=2)


def _condition_values_or_exit(value: str) -> ConditionValues:
    if value == "include":
        return "included"
    if value == "exclude":
        return "excluded"
    typer.echo("EXPLORER_INPUT_INVALID: --condition-values must be include or exclude.", err=True)
    raise typer.Exit(code=2)


def _descriptions_or_exit(value: str) -> DescriptionsShown:
    if value == "approved":
        return "approved"
    if value == "all":
        return "all"
    if value == "none":
        return "none"
    typer.echo("EXPLORER_INPUT_INVALID: --descriptions must be approved, all or none.", err=True)
    raise typer.Exit(code=2)


@explorer_app.command("build")
def explorer_build(
    packages_path: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    output: ExplorerOutputOption,
    docs_dir: Annotated[
        Path | None,
        typer.Option("--docs-dir", help="Description files to show (see --descriptions)."),
    ] = None,
    descriptions: DescriptionsOption = "approved",
    condition_values: ConditionValuesOption = "include",
    sql: SqlOption = "include",
    dataset_kind: Annotated[
        str,
        typer.Option(
            "--dataset-kind",
            help="private (default; the app warns not to share it) or synthetic (demo data).",
        ),
    ] = "private",
    dataset_label: Annotated[
        str | None, typer.Option("--dataset-label", help="Short label shown in the app.")
    ] = None,
    config: ConfigOption = None,
    processes_file: ProcessesFileOption = None,
    include_package: IncludePackageOption = None,
    exclude_package: ExcludePackageOption = None,
    all_packages: AllPackagesOption = False,
    no_analysis_cache: NoAnalysisCacheOption = False,
    external_systems_file: ExternalSystemsOption = None,
    platform_services_file: PlatformServicesOption = None,
) -> None:
    """Write the explorer for a packages folder: the prebuilt app plus its data files."""
    shown = _descriptions_or_exit(descriptions)
    values = _condition_values_or_exit(condition_values)
    sql_shown = _sql_or_exit(sql)
    if dataset_kind not in ("private", "synthetic"):
        typer.echo("EXPLORER_INPUT_INVALID: --dataset-kind must be private or synthetic.", err=True)
        raise typer.Exit(code=2)
    _check_explorer_output_or_exit(output, packages_path)
    app_config = _with_package_selection(
        _load_config_or_exit(config), include_package, exclude_package, all_packages
    )
    external_catalog = _load_external_systems_or_exit(external_systems_file)
    _use_platform_services_or_exit(platform_services_file)
    analysis = _analyze(packages_path, app_config, processes_file, no_cache=no_analysis_cache)
    options = ExplorerOptions(
        dataset_kind="synthetic" if dataset_kind == "synthetic" else "private",
        dataset_label=dataset_label,
        descriptions=shown,
        condition_values=values,
        sql=sql_shown,
    )
    _echo_entry_patterns(analysis, app_config)
    _write_explorer_or_exit(
        output, packages_path, analysis, app_config, external_catalog, docs_dir, options
    )


@explorer_app.command("demo")
def explorer_demo(
    output: ExplorerOutputOption,
    services: Annotated[
        int,
        typer.Option(
            "--services",
            min=0,
            max=20_000,
            help="Extra generated services on top of the small order-handling server.",
        ),
    ] = 40,
    documents: Annotated[
        int,
        typer.Option(
            "--documents",
            min=0,
            max=50_000,
            help="Generated document types, used as inputs by the generated services.",
        ),
    ] = 0,
    packages_dir: Annotated[
        Path | None,
        typer.Option(
            "--packages-dir",
            help="Keep the generated synthetic packages in this (new) folder.",
        ),
    ] = None,
    descriptions: DescriptionsOption = "all",
) -> None:
    """Build the explorer from generated synthetic packages: safe to show and share."""
    if packages_dir is not None and packages_dir.exists() and any(packages_dir.iterdir()):
        typer.echo(
            "EXPLORER_INPUT_INVALID: --packages-dir must be a new or empty folder.", err=True
        )
        raise typer.Exit(code=2)
    shown = _descriptions_or_exit(descriptions)
    with tempfile.TemporaryDirectory(prefix="wm-doc-demo-") as temporary:
        root = packages_dir or Path(temporary) / "packages"
        root.mkdir(parents=True, exist_ok=True)
        _check_explorer_output_or_exit(output, root)
        count = write_demo_packages(root, services, documents)
        typer.echo(f"Generated {count} synthetic services.")
        app_config = load_config(None)
        _use_platform_services_or_exit(None)
        # Kept packages (--packages-dir) can be analysed again later, so cache them.
        analysis = _analyze(root, app_config, None, no_cache=packages_dir is None)
        docs_dir = Path(temporary) / "service-docs"
        described = write_demo_descriptions(docs_dir, analysis, root, app_config)
        overviews = write_demo_overviews(docs_dir, analysis)
        entries = write_demo_entries(docs_dir, analysis)
        typer.echo(
            f"Wrote {described} synthetic description files (every review state), "
            f"{overviews} overviews and {entries} entry-point descriptions."
        )
        options = ExplorerOptions(dataset_kind="synthetic", descriptions=shown)
        _write_explorer_or_exit(
            output, root, analysis, app_config, EMPTY_CATALOG, docs_dir, options
        )


@explorer_app.command("serve")
def explorer_serve(
    folder: Annotated[
        Path, typer.Argument(exists=True, file_okay=False, dir_okay=True, readable=True)
    ],
    port: Annotated[int, typer.Option("--port", min=1, max=65_535)] = 8765,
    host: Annotated[
        str,
        typer.Option("--host", help="Address to listen on; the default is this computer only."),
    ] = "127.0.0.1",
) -> None:
    """Serve a built explorer folder over HTTP (browsers do not load it from file://)."""
    if not (folder / "index.html").is_file() or not (folder / "data" / "manifest.json").is_file():
        typer.echo(
            "EXPLORER_FOLDER_INVALID: not an explorer folder; run `wm-doc explorer build` first.",
            err=True,
        )
        raise typer.Exit(code=2)
    if not is_loopback(host):
        typer.echo(
            "Warning: listening on a non-loopback address shares the explorer with your network.",
            err=True,
        )
    try:
        server = make_server(folder, host, port)
    except OSError as exc:
        typer.echo(f"EXPLORER_SERVE_FAILED: could not listen on {host}:{port}.", err=True)
        raise typer.Exit(code=1) from exc
    shown = f"[{host}]" if ":" in host else host
    typer.echo(f"Explorer at http://{shown}:{port}/ (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


def _check_outside_packages_or_exit(
    packages_path: Path, *written: tuple[Path | None, str]
) -> None:
    """Exit before any work when a path to write to overlaps the packages folder."""
    for path, what in written:
        if path is None:
            continue
        try:
            check_outside_packages(path, packages_path, what)
        except OutputLocationError as exc:
            typer.echo(f"{exc.code}: {exc.safe_message}", err=True)
            raise typer.Exit(code=2) from exc


def _check_explorer_output_or_exit(output: Path, packages_root: Path) -> None:
    try:
        check_output_location(output, packages_root)
    except ExplorerOutputError as exc:
        typer.echo(f"{exc.code}: {exc.safe_message}", err=True)
        raise typer.Exit(code=2) from exc


def _write_explorer_or_exit(
    output: Path,
    packages_path: Path,
    analysis: AnalysisResult,
    app_config: AppConfig,
    external_catalog: ExternalSystemCatalog,
    docs_dir: Path | None,
    options: ExplorerOptions,
) -> None:
    started = time.monotonic()
    inputs = explorer_inputs(analysis, packages_path, app_config, external_catalog, docs_dir)
    try:
        bundle = build_bundle(inputs, options)
        report = write_explorer(output, bundle, packages_path)
    except (ExplorerOutputError, OutputCleanupError, IdCollisionError) as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(code=1) from exc
    counts = bundle.manifest.counts
    typer.echo(
        f"Explorer data: {counts.services} services in {counts.packages} packages, "
        f"{report.data_files} files, {report.data_bytes / 1_000_000:.1f} MB "
        f"[{_duration(time.monotonic() - started)}]"
    )
    withheld = bundle.manifest.disclosure.withheld_strings
    if withheld:
        typer.echo(f"Withheld {withheld} text(s) that looked like secrets, paths or markup.")
    if not report.app_included:
        typer.echo(
            "Warning: this installation has no prebuilt explorer app; only data was written.",
            err=True,
        )
    typer.echo(f"Open it with: wm-doc explorer serve {output}")


def _service_graph_links(
    output: Path, graph_paths: dict[str, Path], assets: list[GraphAsset]
) -> dict[str, tuple[str, str]]:
    """service -> (image path, DOT path), relative to a service page, for rendered graphs."""
    by_dot = {asset.dot_path: asset for asset in assets}
    links: dict[str, tuple[str, str]] = {}
    for name, path in graph_paths.items():
        relative = path.resolve().relative_to(output.resolve()).as_posix()
        asset = by_dot.get(relative)
        if asset is None:
            continue
        image = asset.rendered_paths.get("svg") or asset.rendered_paths.get("png")
        if image:
            links[name] = (f"../{image}", f"../{relative}")
    return links


def _write_full_outputs(
    output: Path,
    analysis: AnalysisResult,
    render_graphs_mode: GraphRenderMode,
    graphviz_dot: Path | None,
    *,
    verbose: bool,
    docs_dir: Path | None = None,
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG,
    packages_root: Path,
    config: AppConfig,
) -> tuple[str, list[GraphRenderResult]]:
    """Write the complete (unscoped) documentation set; return the report and failures."""
    output.mkdir(parents=True, exist_ok=True)
    try:
        _clean_generated_output(output)
    except OutputCleanupError as exc:
        typer.echo(f"Output cleanup failed: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc
    write_analysis_json(output / "analysis.json", analysis)
    services = [service for package in analysis.packages for service in package.services]
    documents = [document for package in analysis.packages for document in package.document_types]
    service_docs = load_service_docs(docs_dir, services) if docs_dir is not None else {}
    service_facts = compute_service_facts(analysis, external_systems)
    if docs_dir is not None:
        hashes = current_facts_hashes(
            analysis,
            packages_root,
            config,
            external_systems,
            facts=service_facts,
            only=set(service_docs),
            bases={name: doc.facts_basis for name, doc in service_docs.items()},
        )
        compare_with_facts(service_docs, hashes)
    page_filenames = service_markdown_filenames(services)
    catalogue_path: str | None = None
    if docs_dir is not None:
        write_service_catalogue(
            output, services, service_docs, service_markdown_filenames(services)
        )
        catalogue_path = SERVICE_CATALOGUE
    document_paths = write_document_markdown(
        output,
        documents,
        analysis.document_reference_occurrences,
        analysis.document_dependencies,
        analysis.service_document_dependencies,
        analysis.extraction_policy,
        analysis.process_document_relationships,
        analysis.processes,
    )
    entrypoint_path = write_entrypoint_candidates_markdown(output, analysis)
    dot_path = write_dependency_dot(output, analysis)
    document_dot_path = write_document_dot(output, analysis)
    process_dot_paths = write_process_dots(output, analysis)
    # Per-service call graphs are only useful as images, so they are written when rendering
    # is requested; the default output stays DOT-only and unchanged.
    service_graph_paths: dict[str, Path] = {}
    if render_graphs_mode is not GraphRenderMode.NONE:
        service_graph_paths = write_service_graphs(
            output,
            services,
            service_facts,
            ServiceGraphContext(analysis, external_systems),
            page_filenames,
        )
    dot_paths = [dot_path, document_dot_path, *process_dot_paths, *service_graph_paths.values()]
    graph_assets = build_graph_assets(output, dot_paths)
    graph_results = render_graphs(
        output,
        graph_assets,
        render_graphs_mode,
        graphviz_dot=graphviz_dot,
        runner=GRAPHVIZ_RUNNER,
        timeout=GRAPH_RENDER_TIMEOUT_SECONDS,
    )
    graph_failures = graph_render_failures(graph_results)
    service_paths = write_service_markdown(
        output,
        services,
        analysis.process_service_memberships,
        analysis.processes,
        verbose=verbose,
        service_docs=service_docs,
        service_facts=service_facts,
        service_graphs=_service_graph_links(output, service_graph_paths, graph_assets),
        external_systems=external_systems,
    )
    graph_index_path = write_graph_index(output, graph_assets)
    write_analysis_limitations(output)
    write_artifact_inventory(output, analysis)
    write_platform_services(output, analysis)
    package_summaries = summarize_packages(analysis, service_facts)
    package_overviews = (
        package_overview_docs(docs_dir, package_summaries) if docs_dir is not None else {}
    )
    compare_with_facts(
        package_overviews,
        {name: package_facts_hash(package_summaries[name]) for name in package_overviews},
    )
    entry_reader = EntryPointReader(
        analysis, service_facts, external_systems, config.entryPoints
    )
    entry_paths = write_entry_point_markdown(
        output,
        entry_reader,
        load_entry_docs(docs_dir, entry_reader.sources) if docs_dir is not None else {},
        docs_enabled=docs_dir is not None,
        service_filenames=page_filenames,
    )
    package_paths = write_package_markdown(
        output,
        package_summaries,
        overviews=package_overviews,
        docs_enabled=docs_dir is not None,
        purposes=service_purposes(analysis, service_docs),
        service_filenames=page_filenames,
        entry_links=package_entry_links(entry_reader.sources),
    )
    server_doc = read_doc(overview_doc_path(docs_dir, None)) if docs_dir is not None else None
    if server_doc is not None:
        server_doc.current_facts_hash = server_facts_hash(package_summaries)
    index_path = write_documentation_index(
        output,
        analysis,
        graph_assets,
        catalogue_path=catalogue_path,
        packages_section=render_packages_index_section(
            package_summaries, package_overviews, docs_enabled=docs_dir is not None
        ),
        server_section=render_server_overview_section(server_doc) if server_doc else None,
        entries_section=render_entry_index_section(entry_reader.sources),
    )
    process_paths = write_process_markdown(output, analysis, graph_assets)
    flow_count = sum(1 for service in services if service.service_type.value == "FLOW")
    java_count = sum(1 for service in services if service.service_type.value == "JAVA")
    opaque_count = sum(1 for service in services if service.service_type.value == "OPAQUE")
    metrics = analysis.metrics
    report = (
        f"Packages: {len(analysis.packages)} analysed, "
        f"{len(analysis.excluded_packages)} skipped (listed in artifacts.md)\n"
        "Analyzed services:\n"
        f"- FLOW: {flow_count}\n"
        f"- Java: {java_count}\n"
        f"- Opaque: {opaque_count}\n"
        f"- total: {len(services)}\n"
        "Analysis support status:\n"
        f"- full: {metrics.service_analysis_status_counts.get('FULL', 0)}\n"
        f"- partial: {metrics.service_analysis_status_counts.get('PARTIAL', 0)}\n"
        f"- opaque: {metrics.service_analysis_status_counts.get('OPAQUE', 0)}\n"
        "Opaque service descriptions:\n"
        f"- with source descriptions: {metrics.opaque_service_with_description_count}\n"
        f"- without source descriptions: {metrics.opaque_service_without_description_count}\n"
        "Service call occurrences:\n"
        f"- FLOW: {metrics.flow_call_occurrence_count}\n"
        f"- Java static: {metrics.java_static_call_occurrence_count}\n"
        f"- Java dynamic/partial: {metrics.java_dynamic_call_occurrence_count}\n"
        f"- total promoted calls: {metrics.total_call_occurrence_count}\n"
        "Resolved call targets by type:\n"
        f"- Opaque: {metrics.resolved_call_occurrence_target_type_counts.get('OPAQUE', 0)}\n"
        "Unique service dependencies:\n"
        f"- FLOW-derived: {metrics.flow_unique_dependency_count}\n"
        f"- Java-derived: {metrics.java_unique_dependency_count}\n"
        f"- total: {metrics.total_unique_dependency_count}\n"
        "Resolved unique dependency targets by type:\n"
        f"- Opaque: {metrics.resolved_unique_dependency_target_type_counts.get('OPAQUE', 0)}\n"
        "Processes:\n"
        f"- definitions: {metrics.process_definition_count}\n"
        f"- resolved entrypoints: {metrics.resolved_entrypoint_count}\n"
        f"- unresolved entrypoints: {metrics.unresolved_entrypoint_count}\n"
        f"- technical entrypoint candidates: {metrics.technical_entrypoint_candidate_count}\n"
        f"- service memberships: {metrics.process_service_membership_count}\n"
        f"- dependency edges: {metrics.process_dependency_edge_count}\n"
        f"- unresolved process calls: {metrics.process_unresolved_call_count}\n"
        f"- Processes with findings: {metrics.processes_with_findings_count}\n"
        "Wrote analysis.json, "
        f"{index_path.name}, "
        f"{len(service_paths)} service markdown file(s), "
        f"{len(package_paths)} package markdown file(s), "
        f"{len(entry_paths)} entry point markdown file(s), "
        f"{len(document_paths)} document markdown file(s), "
        f"{len(process_paths)} process markdown file(s), "
        f"{entrypoint_path.name}, "
        f"{dot_path.parent.name}/{dot_path.name}, "
        f"{document_dot_path.parent.name}/{document_dot_path.name}, and "
        f"{len(process_dot_paths)} process DOT file(s).\n"
        "Graph publishing:\n"
        f"- DOT graphs generated: {len(dot_paths)}\n"
        f"- SVG graphs rendered: {rendered_count(graph_assets, GraphRenderFormat.SVG)}\n"
        f"- PNG graphs rendered: {rendered_count(graph_assets, GraphRenderFormat.PNG)}\n"
        f"- Graph render failures: {len(graph_failures)}\n"
        f"- Graph index generated: {'yes' if graph_index_path.exists() else 'no'}"
    )
    return report, graph_failures


def _write_scoped_outputs(
    output: Path,
    analysis: AnalysisResult,
    scope: ScopeResult,
    render_graphs_mode: GraphRenderMode,
    graphviz_dot: Path | None,
    *,
    verbose: bool = False,
) -> list[GraphRenderResult]:
    output.mkdir(parents=True, exist_ok=True)
    try:
        _clean_generated_output(output)
    except OutputCleanupError as exc:
        typer.echo(f"Output cleanup failed: {exc.safe_message}", err=True)
        raise typer.Exit(code=1) from exc

    write_analysis_json(output / "analysis.json", analysis)
    write_analysis_limitations(output)
    write_scope_json(output, scope)
    write_scope_markdown(output, scope)
    services = services_for_scope(analysis, scope)
    service_paths = write_scoped_service_markdown(
        output, analysis, scope, services, verbose=verbose
    )
    document_paths = write_scoped_document_markdown(output, analysis, scope)
    entrypoint_path = write_scoped_entrypoints_markdown(output, scope, analysis)
    dot_paths = [write_scope_dot(output, scope)]
    document_dot_path = write_scope_document_dot(output, scope)
    if document_dot_path is not None:
        dot_paths.append(document_dot_path)
    process_dot_path = write_scoped_process_dot(output, scope)
    if process_dot_path is not None:
        dot_paths.append(process_dot_path)
    graph_assets = build_graph_assets(output, dot_paths)
    graph_results = render_graphs(
        output,
        graph_assets,
        render_graphs_mode,
        graphviz_dot=graphviz_dot,
        runner=GRAPHVIZ_RUNNER,
        timeout=GRAPH_RENDER_TIMEOUT_SECONDS,
    )
    graph_failures = graph_render_failures(graph_results)
    graph_index_path = write_graph_index(output, graph_assets)
    index_path = write_scoped_index_markdown(output, scope, analysis, graph_assets)
    process_paths = write_scoped_process_markdown(output, scope, analysis, graph_assets)
    metrics = scope.metrics
    typer.echo(
        "Full snapshot technical metrics:\n"
        f"- services: {sum(len(package.services) for package in analysis.packages)}\n"
        f"- unique service dependencies: {analysis.metrics.total_unique_dependency_count}\n"
        f"- document types: {analysis.metrics.document_type_count}\n"
        f"- technical entrypoint candidates: "
        f"{analysis.metrics.technical_entrypoint_candidate_count}\n"
        "Focused publication metrics:\n"
        f"- selector type: {metrics.selector_type.value}\n"
        f"- selector value: {_safe_cli_value(metrics.selector_value)}\n"
        f"- dependency depth: {metrics.dependency_depth}\n"
        f"- roots resolved: {metrics.roots_resolved}\n"
        f"- services included: {metrics.services_included}\n"
        f"- root services included: {metrics.root_services_included}\n"
        f"- included resolved dependencies: {metrics.included_resolved_dependencies}\n"
        f"- boundary dependencies: {metrics.boundary_dependencies}\n"
        f"- depth-limit boundaries: "
        f"{metrics.boundary_counts_by_status.get('DEPTH_LIMIT', 0)}\n"
        f"- unresolved static boundaries: "
        f"{metrics.boundary_counts_by_status.get('UNRESOLVED', 0)}\n"
        f"- dynamic boundaries: {metrics.boundary_counts_by_status.get('DYNAMIC', 0)}\n"
        f"- external built-in boundaries: "
        f"{metrics.boundary_counts_by_status.get('EXTERNAL_BUILTIN', 0)}\n"
        f"- documents included: {metrics.documents_included}\n"
        f"- direct documents included: {metrics.direct_documents_included}\n"
        f"- transitive documents included: {metrics.transitive_documents_included}\n"
        f"- processes published: {metrics.processes_published}\n"
        f"- maximum reached depth: {metrics.maximum_reached_depth}\n"
        "Wrote full analysis.json plus focused publication files: "
        f"scope.json, scope.md, {index_path.name}, "
        f"{len(service_paths)} service markdown file(s), "
        f"{len(document_paths)} document markdown file(s), "
        f"{len(process_paths)} process markdown file(s), "
        f"{entrypoint_path.name}.\n"
        "Graph publishing:\n"
        f"- DOT graphs generated: {len(dot_paths)}\n"
        f"- SVG graphs rendered: {rendered_count(graph_assets, GraphRenderFormat.SVG)}\n"
        f"- PNG graphs rendered: {rendered_count(graph_assets, GraphRenderFormat.PNG)}\n"
        f"- Graph render failures: {len(graph_failures)}\n"
        f"- Graph index generated: {'yes' if graph_index_path.exists() else 'no'}"
    )
    return graph_failures


MAX_LISTED_GRAPH_FAILURES = 20


def _echo_graph_failures(graph_failures: list[GraphRenderResult]) -> None:
    typer.echo("Graph rendering failed:", err=True)
    # With per-service graphs a missing Graphviz fails thousands of renders; list a few.
    for failure in graph_failures[:MAX_LISTED_GRAPH_FAILURES]:
        typer.echo(
            "- "
            f"{failure.dot_path} {failure.requested_format.value}: "
            f"{failure.failure_reason or 'render failed'}",
            err=True,
        )
    hidden = len(graph_failures) - min(len(graph_failures), MAX_LISTED_GRAPH_FAILURES)
    if hidden:
        typer.echo(f"- ... and {hidden} more failed render(s)", err=True)


def _scope_request_from_cli(
    *,
    target_service: list[str] | None,
    target_namespace: list[str] | None,
    target_package: list[str] | None,
    target_process: list[str] | None,
    dependency_depth: str,
) -> ScopeRequest | None:
    selectors: list[tuple[ScopeSelectorType, str]] = []
    for selector_type, values, option_name in (
        (ScopeSelectorType.SERVICE, target_service, "--target-service"),
        (ScopeSelectorType.NAMESPACE, target_namespace, "--target-namespace"),
        (ScopeSelectorType.PACKAGE, target_package, "--target-package"),
        (ScopeSelectorType.PROCESS, target_process, "--target-process"),
    ):
        values = values or []
        if len(values) > 1:
            raise ScopeCliError(
                "SCOPE_SELECTOR_CONFLICT",
                f"{option_name} may be provided at most once in M8a v1.",
            )
        if values:
            selectors.append((selector_type, values[0].strip()))

    depth = _parse_dependency_depth(dependency_depth)
    if len(selectors) > 1:
        raise ScopeCliError(
            "SCOPE_SELECTOR_CONFLICT",
            "M8a v1 accepts exactly one focused publication selector per run.",
        )
    if not selectors:
        if depth is not None:
            raise ScopeCliError(
                "SCOPE_SELECTOR_CONFLICT",
                "--dependency-depth requires a focused publication selector.",
            )
        return None

    selector_type, selector_value = selectors[0]
    request = ScopeRequest(selector_type, selector_value, depth)
    malformed = validate_scope_request(request)
    if malformed is not None:
        raise ScopeCliError(malformed.code, malformed.message)
    return request


def _parse_dependency_depth(value: str) -> int | None:
    normalized = value.strip().casefold()
    if normalized == "all":
        return None
    try:
        parsed = int(normalized, 10)
    except ValueError as exc:
        raise ScopeCliError(
            "SCOPE_TARGET_MALFORMED",
            "--dependency-depth must be 0, a positive integer, or all.",
        ) from exc
    if parsed < 0:
        raise ScopeCliError(
            "SCOPE_TARGET_MALFORMED",
            "--dependency-depth must be 0, a positive integer, or all.",
        )
    return parsed


def _process_catalog_available(packages_path: Path, processes_file: Path | None) -> bool:
    if processes_file is not None:
        return processes_file.exists()
    return (packages_path / "processes.yml").exists()


def _safe_cli_value(value: str) -> str:
    cleaned = "".join(" " if ord(char) < 32 or ord(char) == 127 else char for char in value)
    cleaned = " ".join(cleaned.split())
    if len(cleaned) > 120:
        return cleaned[:120] + "..."
    return cleaned


class ScopeCliError(Exception):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(f"{code}: {safe_message}")
        self.code = code
        self.safe_message = safe_message


class BusinessContextCliError(Exception):
    def __init__(self, code: str, safe_message: str) -> None:
        super().__init__(f"{code}: {safe_message}")
        self.code = code
        self.safe_message = safe_message


def _clean_generated_output(output: Path) -> None:
    for filename in MANAGED_ROOT_FILES:
        _remove_managed_path(output, Path(filename))
    for directory in MANAGED_ROOT_DIRS:
        _remove_managed_path(output, Path(directory))
