"""Project an analysis and its facts into the explorer data contract.

Pure: no file access. One pass over the services. Everything the app shows comes from facts
the tool already established; nothing here resolves names or infers anything new.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Literal

from wm_doc import __version__
from wm_doc.adapters import SERVICE_TYPE as ADAPTER_SERVICE_TYPE
from wm_doc.adapters import statement_label
from wm_doc.builtins import builtin_effect
from wm_doc.call_targets import (
    JAVA_TARGET_FINDING_CODES,
    TargetStatus,
    classify_finding,
    classify_java_invocation,
    classify_target,
    placeholder_target,
)
from wm_doc.config import EntryPointConfig
from wm_doc.effects import (
    LITERAL_PLACEHOLDER,
    DataEffect,
    ServiceFacts,
    call_inputs,
    without_literals,
)
from wm_doc.effects import EntryPoint as ServiceEntryPoint
from wm_doc.entrypoint_docs import facts_behind
from wm_doc.entrypoints import EntryPointReader, EntryPointSource
from wm_doc.explorer.contract import (
    AdapterInfo,
    AnalysisInfo,
    AnalysisLevel,
    Call,
    ConditionValues,
    Counts,
    Dataset,
    DatasetKind,
    Description,
    DescriptionPart,
    DescriptionSection,
    DescriptionsShown,
    DescriptionState,
    Disclosure,
    DocumentRef,
    DocumentUse,
    Effect,
    EntryDetail,
    EntryLine,
    EntryPoint,
    EntrySection,
    Finding,
    Generator,
    GraphData,
    GraphEdge,
    GraphTarget,
    JdbcBind,
    JdbcFinding,
    JdbcFindingKind,
    JdbcInfo,
    JdbcResult,
    JdbcSubstitution,
    JdbcTable,
    Manifest,
    PackageDetail,
    PackageEffect,
    PackageEntryPoint,
    PackageLink,
    PackageRef,
    PackageService,
    PathStep,
    Relation,
    SearchEntry,
    SearchIndex,
    SearchPackage,
    SearchService,
    SearchTable,
    SectionKey,
    Segment,
    ServerOverview,
    ServiceDetail,
    ServiceKind,
    ServiceLink,
    Severity,
    Signature,
    SignatureField,
    SkippedPackage,
    SourceRef,
    SqlShown,
    SqlTextState,
    TableAccess,
    TableUse,
    TextSegment,
    dump_json,
)
from wm_doc.explorer.flow import flow_view, without_condition_values
from wm_doc.explorer.ids import IdRegistry, entry_id, package_id, service_id
from wm_doc.explorer.text import (
    ENTRY_SECTION_KEYS,
    OVERVIEW_SECTION_KEYS,
    SECTION_KEYS,
    TextGuard,
    narrative_blocks,
)
from wm_doc.external_systems import EMPTY_CATALOG, ExternalSystemCatalog, system_label
from wm_doc.flow_logic import FlowLogic, compute_flow_logic
from wm_doc.flow_writes import compute_pipeline_writes
from wm_doc.ir import (
    AdapterDetails,
    AdapterRole,
    AnalysisFinding,
    AnalysisResult,
    DependencyKind,
    FindingSeverity,
    FindingStatus,
    FlowService,
    ServiceAnalysisStatus,
    ServiceDocumentUsageRole,
    ServiceType,
    SignatureOrigin,
    SourceReference,
    TextDisclosure,
)
from wm_doc.ir import SignatureField as IrSignatureField
from wm_doc.jdbc_facts import JdbcFinding as JdbcFact
from wm_doc.jdbc_facts import (
    adapter_findings,
    adapter_uses,
    bind_links,
    key_findings,
    shown_conditions,
    statement_shape,
    substitution_links,
    table_key,
    table_uses,
    use_findings,
)
from wm_doc.overviews import PackageSummary, summarize_packages
from wm_doc.service_docs import (
    DETAIL_KEY,
    ENTRY_PREFIX,
    SERVER_OVERVIEW,
    DocState,
    ServiceDoc,
    without_flow_ids,
)

MAX_LIST_ITEMS = 500
MAX_FINDINGS = 100
MAX_EVIDENCE = 3
MAX_SIGNATURE_FIELDS = 300
MAX_SIGNATURE_DEPTH = 6
MAX_UNVERIFIED_NAMES = 50
MAX_PACKAGE_SERVICES = 5_000
MAX_EFFECT_SERVICES = 20
_ROLE: dict[ServiceDocumentUsageRole, Literal["input", "output", "input-output"]] = {
    ServiceDocumentUsageRole.INPUT: "input",
    ServiceDocumentUsageRole.OUTPUT: "output",
    ServiceDocumentUsageRole.INPUT_OUTPUT: "input-output",
}
ShownState = Literal["approved", "stale", "draft", "edited"]

_ANALYSIS: dict[ServiceAnalysisStatus, AnalysisLevel] = {
    ServiceAnalysisStatus.FULL: "full",
    ServiceAnalysisStatus.PARTIAL: "partial",
    ServiceAnalysisStatus.OPAQUE: "opaque",
}
_RELATION: dict[DependencyKind, Relation] = {
    DependencyKind.INVOKES: "invokes",
    DependencyKind.USES_TRANSFORMER: "transformer",
}
_STATE: dict[DocState, DescriptionState] = {
    DocState.APPROVED: "approved",
    DocState.STALE: "stale",
    DocState.DRAFT: "draft",
    DocState.DRAFT_STALE: "draft",
    DocState.EDITED: "edited",
    DocState.EDITED_STALE: "edited",
    DocState.MISSING: "none",
}
_FACTS_CHANGED = (DocState.STALE, DocState.DRAFT_STALE, DocState.EDITED_STALE)
_SHOWN: dict[DescriptionsShown, frozenset[DescriptionState]] = {
    "approved": frozenset({"approved", "stale"}),
    "all": frozenset({"approved", "stale", "draft", "edited"}),
    "none": frozenset(),
}


@dataclass(frozen=True)
class ExplorerOptions:
    dataset_kind: DatasetKind = "private"
    dataset_label: str | None = None
    descriptions: DescriptionsShown = "approved"
    # Branch condition values in flows/ (owner decision, M14); "excluded" withholds them.
    condition_values: ConditionValues = "included"
    # JDBC adapter SQL templates (owner decision, M15 extension); "excluded" withholds them.
    sql: SqlShown = "included"


@dataclass(frozen=True)
class ExplorerInputs:
    """What `build_bundle` reads; the CLI computes the description states like `status`."""

    analysis: AnalysisResult
    facts: Mapping[str, ServiceFacts]
    service_docs: Mapping[str, ServiceDoc] = field(default_factory=dict)
    service_states: Mapping[str, DocState] = field(default_factory=dict)
    overview_docs: Mapping[str, ServiceDoc] = field(default_factory=dict)
    overview_states: Mapping[str, DocState] = field(default_factory=dict)
    server_doc: ServiceDoc | None = None
    # Entry-point full name -> its description file and state (see entrypoint_docs).
    entry_docs: Mapping[str, ServiceDoc] = field(default_factory=dict)
    entry_states: Mapping[str, DocState] = field(default_factory=dict)
    external_systems: ExternalSystemCatalog = EMPTY_CATALOG
    # The owner's patterns for services that start processing (`entryPoints`).
    entry_patterns: EntryPointConfig = field(default_factory=EntryPointConfig)


@dataclass(frozen=True)
class ExplorerBundle:
    manifest: Manifest  # digest is filled in by the writer
    search: SearchIndex
    services: dict[str, ServiceDetail]
    graph: GraphData
    packages: dict[str, PackageDetail]
    overview: ServerOverview
    # flows/<id>.json, already serialized: thousands of FlowView trees would not fit the
    # memory budget of a production-size export.
    flows: dict[str, bytes] = field(default_factory=dict)
    entries: dict[str, bytes] = field(default_factory=dict)  # entries/<id>.json, serialized


def service_kind(service: FlowService) -> ServiceKind:
    if service.service_type is ServiceType.FLOW:
        return "flow"
    if service.service_type is ServiceType.JAVA:
        return "java"
    if service.adapter is not None or service.source_service_type == ADAPTER_SERVICE_TYPE:
        return "adapter"
    return "opaque"


def analysis_level(service: FlowService) -> AnalysisLevel:
    """How much of a service is known; an adapter service has a configuration, not steps."""
    details = service.adapter
    if service.analysis_status is ServiceAnalysisStatus.OPAQUE and details is not None:
        read = details.jdbc is not None and details.jdbc.supported
        return "configuration" if read else "configuration-part"
    return _ANALYSIS[service.analysis_status]


def _search_tables(services: Iterable[FlowService], guard: TextGuard) -> list[SearchTable]:
    """Every table with the adapter services that use it directly, for "who writes ORDERS?"."""
    tables: dict[str, list[TableUse]] = defaultdict(list)
    for service in services:
        if service.adapter is None:
            continue
        identifier = service_id(service.identity.package, service.identity.full_name)
        for table, access in table_uses(service.adapter).items():
            tables[table].append(TableUse(service_id=identifier, access=_TABLE_ACCESS[access]))
    return [SearchTable(name=guard.name(name), uses=tables[name]) for name in sorted(tables)]


def build_bundle(inputs: ExplorerInputs, options: ExplorerOptions) -> ExplorerBundle:
    analysis = inputs.analysis
    guard = TextGuard()
    registry = IdRegistry()
    services = [service for package in analysis.packages for service in package.services]
    ids: dict[str, list[tuple[str, FlowService]]] = defaultdict(list)
    for service in services:
        name = service.identity.full_name
        identifier = registry.claim(
            service_id(service.identity.package, name), f"{service.identity.package}:{name}"
        )
        ids[name].append((identifier, service))
    package_ids = {
        package.name: registry.claim(package_id(package.name), f"package {package.name}")
        for package in analysis.packages
    }
    document_names = {
        document.identity.full_name
        for package in analysis.packages
        for document in package.document_types
    }
    shown = _SHOWN[options.descriptions]
    # Only a name that belongs to exactly one analysed service is linked.
    refs = {name: entries[0][0] for name, entries in ids.items() if len(entries) == 1}
    connections = {
        artifact.full_name: artifact.adapter
        for artifact in analysis.namespace_artifacts
        if artifact.adapter is not None and artifact.adapter.role is AdapterRole.CONNECTION
    }

    def description_state(name: str) -> DescriptionState:
        state = _STATE[inputs.service_states.get(name, DocState.MISSING)]
        return state if state in shown else "none"

    reader = EntryPointReader(
        analysis,
        inputs.facts,
        inputs.external_systems,
        inputs.entry_patterns,
        logic=_shown_logic(options.condition_values),
        show_values=False,
    )
    entry_ids = {
        name: registry.claim(entry_id(source.package, name), f"entry {source.package}:{name}")
        for name, source in reader.sources.items()
    }
    details: dict[str, ServiceDetail] = {}
    flows: dict[str, bytes] = {}
    signatures = {item.identity.full_name: item.signature for item in services}
    by_name = {item.identity.full_name: item for item in services}
    writes = compute_pipeline_writes(services)
    search_services: list[SearchService] = []
    call_count = 0
    ordered = sorted(services, key=_service_key)
    graph = _GraphTable(
        [service_id(item.identity.package, item.identity.full_name) for item in ordered]
    )
    for service in ordered:
        name = service.identity.full_name
        identifier = service_id(service.identity.package, name)
        state = description_state(name)
        doc = inputs.service_docs.get(name)
        purpose = None
        if doc is not None and state != "none":
            purpose = guard.free_text((doc.purpose_line() or "").replace("`", ""), 400)
        search_services.append(
            SearchService(
                id=identifier,
                name=guard.name(name),
                package=guard.name(service.identity.package),
                kind=service_kind(service),
                analysis=analysis_level(service),
                description=state,
                purpose=purpose,
            )
        )
        calls = _calls(service, ids, inputs.external_systems, guard)
        call_count += len(calls)
        graph.add_calls(identifier, calls)
        facts = inputs.facts.get(name)
        callers = sorted(
            (
                ServiceLink(id=caller_id, name=guard.name(caller))
                for caller in (facts.callers if facts is not None else ())
                for caller_id, _ in ids.get(caller, [])
            ),
            key=lambda link: (link.name.casefold(), link.name, link.id),
        )
        signature_budget = _Budget(MAX_SIGNATURE_FIELDS)
        entry_points = list(facts.entry_points) if facts is not None else []
        hidden_entry_points = facts.hidden_entry_points if facts is not None else 0
        effects = list(facts.effects) if facts is not None else []
        hidden_effects = facts.hidden_effects if facts is not None else 0
        flow = (
            flow_view(
                service,
                identifier,
                refs,
                guard,
                signatures,
                condition_values=options.condition_values,
                writes=writes,
            )
            if service.service_type is ServiceType.FLOW
            else None
        )
        if flow is not None:
            flows[identifier] = dump_json(flow[1])
        details[identifier] = ServiceDetail(
            id=identifier,
            name=guard.name(name),
            namespace=guard.name(service.identity.namespace),
            short_name=guard.name(service.identity.name),
            package=PackageRef(
                id=package_ids[service.identity.package],
                name=guard.name(service.identity.package),
            ),
            kind=service_kind(service),
            analysis=AnalysisInfo(
                status=analysis_level(service),
                disabled_steps=service.disabled_steps,
                findings=[_finding(item, guard) for item in _sorted_findings(service.findings)][
                    :MAX_FINDINGS
                ],
                findings_total=len(service.findings),
            ),
            source=_source(service.source, guard),
            signature=Signature(
                origin=(
                    "specification"
                    if service.signature_origin is SignatureOrigin.SPECIFICATION
                    else "service"
                ),
                specification=(
                    guard.name(service.specification) if service.specification else None
                ),
                inputs=_fields(service.signature.inputs, document_names, guard, signature_budget),
                outputs=_fields(service.signature.outputs, document_names, guard, signature_budget),
                truncated=signature_budget.exhausted,
            ),
            calls=calls[:MAX_LIST_ITEMS],
            calls_total=len(calls),
            callers=callers[:MAX_LIST_ITEMS],
            callers_total=len(callers),
            entry_points=[
                EntryPoint(
                    kind=guard.name(entry.kind),
                    name=guard.segments(entry.name, refs, prose=False, limit=600),
                    path=_path(entry.path, refs, guard),
                    entry=_entry_named(entry, reader.sources),
                )
                for entry in entry_points[:MAX_LIST_ITEMS]
            ],
            entry_points_total=len(entry_points) + hidden_entry_points,
            effects=[_effect(item, refs, guard) for item in effects[:MAX_LIST_ITEMS]],
            effects_hidden=hidden_effects + max(0, len(effects) - MAX_LIST_ITEMS),
            documents=_documents(service, guard),
            adapter=_adapter(
                service,
                connections,
                guard,
                refs,
                options.sql,
                [by_name[name] for name in (facts.callers if facts else ()) if name in by_name],
            ),
            description=(
                _description(doc, state, inputs.service_states.get(name), refs, guard)
                if doc is not None and state != "none"
                else None
            ),
            flow=flow[0] if flow is not None else None,
        )

    search_packages = []
    summaries = summarize_packages(analysis, inputs.facts)
    package_details: dict[str, PackageDetail] = {}
    services_by_package = defaultdict(list)
    for item in search_services:
        services_by_package[item.package].append(item)
    for package in sorted(analysis.packages, key=lambda item: (item.name.casefold(), item.name)):
        file_state = inputs.overview_states.get(f"package:{package.name}", DocState.MISSING)
        overview_state = _STATE[file_state]
        overview_state = overview_state if overview_state in shown else "none"
        overview = inputs.overview_docs.get(package.name)
        package_details[package_ids[package.name]] = _package_detail(
            package.name,
            package_ids,
            summaries[package.name],
            services_by_package[guard.name(package.name)],
            [service for service in package.services],
            inputs.facts,
            refs,
            guard,
            _description(
                overview, overview_state, file_state, refs, guard, OVERVIEW_SECTION_KEYS
            )
            if overview is not None and overview_state != "none"
            else None,
        )
        search_packages.append(
            SearchPackage(
                id=package_ids[package.name],
                name=guard.name(package.name),
                services=len(package.services),
                overview=overview_state,
                purpose=(
                    guard.free_text(overview.purpose_line(), 400)
                    if overview is not None and overview_state != "none"
                    else None
                ),
            )
        )

    search_entries: list[SearchEntry] = []
    entries: dict[str, bytes] = {}
    for name, source in reader.sources.items():
        entry_state = inputs.entry_states.get(f"{ENTRY_PREFIX}{name}", DocState.MISSING)
        state = _STATE[entry_state]
        state = state if state in shown else "none"
        doc = inputs.entry_docs.get(name)
        described = doc if state != "none" else None
        search_entries.append(
            SearchEntry(
                id=entry_ids[name],
                name=guard.name(name),
                package=guard.name(source.package),
                kind=guard.name(source.kind),
                label=guard.name(source.label.replace("`", "")),
                description=state,
                purpose=(
                    guard.free_text((described.purpose_line() or "").replace("`", ""), 400)
                    if described is not None
                    else None
                ),
            )
        )
        entries[entry_ids[name]] = dump_json(
            EntryDetail(
                id=entry_ids[name],
                name=guard.name(name),
                kind=guard.name(source.kind),
                label=guard.segments(source.label, refs, prose=False, limit=600),
                package=PackageRef(id=package_ids[source.package], name=guard.name(source.package)),
                description=(
                    _description(
                        described, state, entry_state, refs, guard, ENTRY_SECTION_KEYS
                    )
                    if described is not None and state != "none"
                    else None
                ),
                sections=[
                    EntrySection(
                        key=section.key,
                        heading=section.title,
                        lines=[
                            EntryLine(
                                depth=line.depth,
                                # Conditions are designer text: disclosure-scanned like prose.
                                text=guard.segments(line.text, refs, prose=True, limit=1_000),
                            )
                            for line in section.lines
                        ],
                    )
                    for section in facts_behind(reader, source, described).sections
                ],
            )
        )

    file_state = inputs.overview_states.get(SERVER_OVERVIEW, DocState.MISSING)
    server_state = _STATE[file_state]
    server_state = server_state if server_state in shown else "none"
    server = ServerOverview(
        description=(
            _description(
                inputs.server_doc, server_state, file_state, refs, guard, OVERVIEW_SECTION_KEYS
            )
            if inputs.server_doc is not None and server_state != "none"
            else None
        ),
        skipped_packages=[
            SkippedPackage(name=guard.name(item.name), reason=guard.name(item.reason))
            for item in sorted(
                analysis.excluded_packages, key=lambda item: (item.name.casefold(), item.name)
            )
        ],
    )

    approved = sum(1 for item in search_services if item.description == "approved")
    manifest = Manifest(
        generator=Generator(
            tool="wm-doc", version=__version__, analysis_schema=analysis.schema_version
        ),
        dataset=Dataset(
            kind=options.dataset_kind,
            label=guard.free_text(options.dataset_label, 120)
            or ("Synthetic demo data" if options.dataset_kind == "synthetic" else "Internal data"),
        ),
        disclosure=Disclosure(
            descriptions=options.descriptions,
            withheld_strings=0,
            condition_values=options.condition_values,
            sql=options.sql,
        ),
        counts=Counts(
            packages=len(analysis.packages),
            services=len(services),
            document_types=len(document_names),
            calls=call_count,
            approved_descriptions=approved,
        ),
    )
    manifest = manifest.model_copy(
        update={
            "disclosure": manifest.disclosure.model_copy(
                update={"withheld_strings": guard.withheld}
            )
        }
    )
    return ExplorerBundle(
        manifest=manifest,
        search=SearchIndex(
            services=search_services,
            packages=search_packages,
            tables=_search_tables(ordered, guard),
            entries=search_entries,
        ),
        services=details,
        graph=graph.data(),
        packages=package_details,
        overview=server,
        flows=flows,
        entries=entries,
    )


def _shown_logic(
    condition_values: ConditionValues,
) -> Callable[[FlowService], FlowLogic | None]:
    """The control model entry points are read from, without case labels when they are excluded."""

    def logic_of(service: FlowService) -> FlowLogic | None:
        logic = compute_flow_logic(service)
        if logic is None or condition_values == "included":
            return logic
        return without_condition_values(logic, service)

    return logic_of


def _entry_named(
    entry: ServiceEntryPoint, sources: Mapping[str, EntryPointSource]
) -> str | None:
    """The entry point with a page of its own that this row of a service page is about."""
    named = [match.group(1) for match in re.finditer(r"`([^`]+)`", entry.name)]
    candidates = [*named[:1], *entry.path[:1]]
    return next((name for name in candidates if name in sources), None)


class _GraphTable:
    """Every call as an edge between node indexes (services first, then other targets).

    Platform, outside and unresolved targets are shared by name. A placeholder target (a
    dynamic or unsupported call) gets its own node per calling service, so it never looks like
    a hub that links unrelated services.
    """

    def __init__(self, service_ids: list[str]) -> None:
        self.service_ids = service_ids
        self.node_of = {identifier: index for index, identifier in enumerate(service_ids)}
        self.targets: list[GraphTarget] = []
        self.shared: dict[tuple[str, str, int], int] = {}
        self.edges: list[GraphEdge] = []

    def add_calls(self, source_id: str, calls: Iterable[Call]) -> None:
        source = self.node_of[source_id]
        for call in calls:
            self.edges.append((source, self._target(source, call), call.relation, call.count))

    def _target(self, source: int, call: Call) -> int:
        if call.status == "resolved" and call.target_id is not None:
            return self.node_of[call.target_id]
        owner = source if call.target.startswith("<") else -1
        key = (call.target, call.status, owner)
        index = self.shared.get(key)
        if index is None:
            index = len(self.service_ids) + len(self.targets)
            self.targets.append(GraphTarget(name=call.target, status=call.status, note=call.note))
            self.shared[key] = index
        return index

    def data(self) -> GraphData:
        return GraphData(services=self.service_ids, targets=self.targets, edges=self.edges)


@lru_cache(maxsize=65_536)
def _step(name: str, identifier: str | None) -> PathStep:
    """One object per service: on a large server the same steps stand in very many chains."""
    return PathStep(name=name, id=identifier)


def _path(names: Iterable[str], refs: Mapping[str, str], guard: TextGuard) -> list[PathStep]:
    return [_step(guard.name(name), refs.get(name)) for name in names]


def _effect(effect: DataEffect, refs: Mapping[str, str], guard: TextGuard) -> Effect:
    target, where = without_literals(effect)
    return Effect(
        action=guard.name(effect.action.replace("`", "")),
        object=guard.segments(target, refs, prose=False, limit=600),
        where=guard.segments(where, refs, prose=False, limit=600),
        known_from=guard.name(effect.known_from),
        via=_path(effect.via, refs, guard),
    )


def _documents(service: FlowService, guard: TextGuard) -> list[DocumentUse]:
    seen: dict[tuple[str, str], DocumentUse] = {}
    for dependency in service.service_document_dependencies:
        role = _ROLE[dependency.usage_role]
        name = guard.name(dependency.target_document)
        seen.setdefault(
            (name, role), DocumentUse(name=name, role=role, resolved=dependency.resolved)
        )
    order = {"input": 0, "input-output": 1, "output": 2}
    return sorted(
        seen.values(), key=lambda item: (order[item.role], item.name.casefold(), item.name)
    )[:MAX_LIST_ITEMS]


def _adapter(
    service: FlowService,
    connections: Mapping[str, AdapterDetails],
    guard: TextGuard,
    refs: Mapping[str, str],
    sql_shown: SqlShown,
    callers: list[FlowService],
) -> AdapterInfo | None:
    details = service.adapter
    if details is None:
        return None
    connection = connections.get(details.connection or "")

    def clean(value: str | None) -> str | None:
        return guard.name(value) if value else None

    return AdapterInfo(
        adapter_type=clean(details.adapter_type),
        operation=clean(details.operation),
        template=clean(details.template),
        connection=clean(details.connection),
        tables=[guard.name(table) for table in _adapter_tables(details)][:MAX_LIST_ITEMS],
        database_product=clean(connection.database_product) if connection else None,
        database_name=clean(connection.database_name) if connection else None,
        transaction_type=clean(connection.transaction_type) if connection else None,
        decoding=details.decoding.value if details.decoding is not None else None,
        jdbc=_jdbc(service, guard, refs, sql_shown, callers),
    )


def _jdbc(
    service: FlowService,
    guard: TextGuard,
    refs: Mapping[str, str],
    sql_shown: SqlShown,
    callers: list[FlowService],
) -> JdbcInfo | None:
    """The decoded JDBC configuration; the SQL as the analysis kept it, through TextGuard."""
    details = service.adapter
    config = details.jdbc if details is not None else None
    if details is None or config is None:
        return None

    def clean(value: str | None) -> str | None:
        return guard.name(value) if value else None

    hypotheses = [guard.name(item) for item in details.decode_hypotheses]
    if not config.supported:
        return JdbcInfo(
            template_kind=guard.name(config.template_kind), supported=False, hypotheses=hypotheses
        )
    sql_state: SqlTextState = "absent"
    sql_text: str | None = None
    sql = config.sql
    if sql is not None:
        if sql.disclosure is not TextDisclosure.INCLUDED or sql.value is None:
            sql_state = "withheld"
            guard.withheld += 1
        elif sql_shown == "excluded":
            sql_state = "excluded"
        else:
            shown = guard.sql(sql.value)
            if shown.startswith("[withheld:"):
                sql_state = "withheld"
            else:
                sql_state, sql_text = "included", shown
    analysis = config.sql_analysis
    uses, _ = adapter_uses(service, callers, _call_inputs_without_literals)
    findings = adapter_findings(service) + use_findings(uses)
    binds = [
        JdbcBind(
            position=link.position,
            field=clean(link.field),
            java_type=clean(link.field_type),
            jdbc_type=clean(link.jdbc_type),
            column=clean(link.column),
            operator=clean(link.operator),
            role=link.role,
        )
        for link in bind_links(config)
    ]
    substitutions = [
        JdbcSubstitution(
            name=guard.name(link.name),
            field=clean(link.field),
            java_type=clean(link.field_type),
            contexts=list(link.contexts) or ["not in the SQL"],
            column=clean(link.column),
        )
        for link in substitution_links(config)
    ]

    def shown_findings(items: Iterable[JdbcFact]) -> list[JdbcFinding]:
        return [
            JdbcFinding(
                kind=_FINDING_KINDS[item.kind],
                code=item.code,
                text=guard.segments(item.text, refs, prose=False, limit=800),
                basis=item.basis,
            )
            for item in items
        ][:MAX_LIST_ITEMS]

    return JdbcInfo(
        template_kind=guard.name(config.template_kind),
        supported=True,
        hypotheses=hypotheses,
        sql=sql_text,
        sql_state=sql_state,
        sql_length=sql.length if sql is not None else None,
        statement=statement_label(analysis.statement) if analysis is not None else None,
        read_status=analysis.status if analysis is not None else None,
        tables=[
            JdbcTable(
                name=guard.name(item.name),
                schema_name=clean(item.schema_name),
                access=_ACCESS[item.access],
                clauses=[guard.name(clause) for clause in item.clauses],
                entry=clean(table_key(item.name, item.schema_name)),
            )
            for item in (analysis.objects if analysis is not None else [])
        ][:MAX_LIST_ITEMS],
        procedure=clean(analysis.procedure) if analysis is not None else None,
        shape=[guard.name(item) for item in statement_shape(analysis)] if analysis else [],
        conditions=[
            text
            for item in (shown_conditions(config) if sql_text is not None else [])
            if (text := guard.free_text(item, 400))
        ],
        binds=binds[:MAX_LIST_ITEMS],
        substitutions=substitutions[:MAX_LIST_ITEMS],
        results=[
            JdbcResult(
                position=item.position,
                field=clean(item.field),
                jdbc_type=clean(item.jdbc_type),
                result_field=clean(item.result_field),
                result_type=clean(item.result_type),
            )
            for item in config.outputs
        ][:MAX_LIST_ITEMS],
        statement_output=clean(config.sql_output_field),
        max_rows=config.max_rows,
        query_timeout=config.query_timeout,
        key_findings=shown_findings(key_findings(findings)),
        findings=shown_findings(findings),
        notes=[
            note
            for item in (analysis.notes if analysis is not None else [])
            if (note := guard.free_text(item, 400))
        ],
    )


_TABLE_ACCESS: dict[str, TableAccess] = {
    "read": "read",
    "write": "write",
    "read-write": "read-write",
    "unknown": "unknown",
}
_ACCESS: dict[str, Literal["read", "write", "read-write"]] = {
    "read": "read",
    "write": "write",
    "read-write": "read-write",
}
_FINDING_KINDS: dict[str, JdbcFindingKind] = {
    "fact": "fact",
    "inferred": "inferred",
    "risk": "risk",
    "unknown": "unknown",
    "not-read": "not-read",
}


def _call_inputs_without_literals(
    service: FlowService, call_id: str
) -> dict[str, tuple[str, str]]:
    """`call_inputs`, with the values MAPSET steps write left out (never exported)."""
    return {
        path: (LITERAL_PLACEHOLDER if how == "literal" else display, how)
        for path, (display, how) in call_inputs(service, call_id).items()
    }


def _adapter_tables(details: AdapterDetails) -> list[str]:
    """Configured tables, or the tables a decoded SQL template names (never the SQL text)."""
    if details.tables:
        return list(details.tables)
    analysis = details.jdbc.sql_analysis if details.jdbc is not None else None
    if analysis is None:
        return []
    return [
        f"{item.schema_name}.{item.name}" if item.schema_name else item.name
        for item in analysis.objects
    ]


def _package_detail(
    name: str,
    package_ids: Mapping[str, str],
    summary: PackageSummary,
    entries: list[SearchService],
    services: list[FlowService],
    facts: Mapping[str, ServiceFacts],
    refs: Mapping[str, str],
    guard: TextGuard,
    overview: Description | None,
) -> PackageDetail:
    """One package: its services, how work reaches it, its own data effects, its neighbours."""
    rows: dict[tuple[str, str, str], tuple[Effect, set[str], set[str]]] = {}
    for service in services:
        service_name = service.identity.full_name
        for effect in facts[service_name].effects if service_name in facts else ():
            # Own effects only, as in the package overview facts: callees' effects belong to
            # the callee's package, and signature documents describe one service.
            if effect.via or not effect.propagates:
                continue
            shown = _effect(effect, refs, guard)
            key = (shown.action, _plain(shown.object), _plain(shown.where))
            row = rows.setdefault(key, (shown, set(), set()))
            row[1].add(service_name)
            row[2].add(shown.known_from)
    effects = [
        PackageEffect(
            action=shown.action,
            object=shown.object,
            where=shown.where,
            known_from=sorted(known),
            services=_path(sorted(users, key=lambda item: (item.casefold(), item)), refs, guard)[
                :MAX_EFFECT_SERVICES
            ],
            services_total=len(users),
        )
        for shown, users, known in sorted(
            rows.values(),
            key=lambda row: (-len(row[1]), row[0].action, _plain(row[0].object)),
        )
    ]
    links = [
        (summary.calls_into, "calls_into"),
        (summary.called_from, "called_from"),
    ]
    neighbours = {
        field: [
            PackageLink(name=guard.name(other), id=package_ids.get(other), calls=count)
            for other, count in counts
        ]
        for counts, field in links
    }
    entry_points = [
        PackageEntryPoint(
            service=PathStep(name=guard.name(entry.service), id=refs.get(entry.service)),
            reached_from=[
                guard.segments(text, refs, prose=False, limit=600) for text in entry.reached_from
            ],
        )
        for entry in summary.entries
    ]
    return PackageDetail(
        id=package_ids[name],
        name=guard.name(name),
        document_types=summary.document_count,
        services=[
            PackageService(
                id=item.id,
                name=item.name,
                kind=item.kind,
                analysis=item.analysis,
                description=item.description,
            )
            for item in entries[:MAX_PACKAGE_SERVICES]
        ],
        services_total=len(entries),
        entry_points=entry_points[:MAX_LIST_ITEMS],
        entry_points_total=len(entry_points),
        effects=effects[:MAX_LIST_ITEMS],
        effects_total=len(effects),
        calls_into=neighbours["calls_into"][:MAX_LIST_ITEMS],
        called_from=neighbours["called_from"][:MAX_LIST_ITEMS],
        overview=overview,
    )


def _plain(segments: Iterable[Segment]) -> str:
    return "".join(
        segment.text if isinstance(segment, TextSegment) else f"`{segment.code}`"
        for segment in segments
    )


def _description(
    doc: ServiceDoc,
    state: ShownState,
    file_state: DocState | None,
    refs: Mapping[str, str],
    guard: TextGuard,
    keys: Mapping[str, SectionKey] = SECTION_KEYS,
) -> Description:
    detail = doc.extra_front_matter.get(DETAIL_KEY)

    def texts(items: Iterable[str]) -> list[list[Segment]]:
        return [guard.segments(text, refs, prose=True) for text in items]

    return Description(
        state=state,
        model=guard.name(doc.model)[:120],
        detail=guard.name(detail)[:40] if isinstance(detail, str) else None,
        unverified_names=[guard.name(name) for name in doc.unverified_names][:MAX_UNVERIFIED_NAMES],
        facts_mismatch=bool(doc.unverified_flow),
        facts_changed=file_state in _FACTS_CHANGED,
        sections=[
            DescriptionSection(
                key=section.key,
                paragraphs=texts(section.body.paragraphs),
                items=texts(section.body.items),
                parts=[
                    DescriptionPart(
                        heading=guard.segments(part.heading, refs, prose=True),
                        paragraphs=texts(part.paragraphs),
                        items=texts(part.items),
                    )
                    for part in section.parts
                ],
            )
            for section in narrative_blocks(without_flow_ids(doc.narrative), keys)
        ],
    )


def _calls(
    service: FlowService,
    ids: Mapping[str, list[tuple[str, FlowService]]],
    external_systems: ExternalSystemCatalog,
    guard: TextGuard,
) -> list[Call]:
    first_order = {occurrence.id: occurrence.order for occurrence in service.call_occurrences}
    calls: list[Call] = []
    for dependency in service.unique_dependencies:
        target = dependency.target_service
        status = classify_target(target, dependency.resolved)
        targets = ids.get(target, []) if status is TargetStatus.RESOLVED else []
        target_service = targets[0][1] if len(targets) == 1 else None
        orders = [first_order[item] for item in dependency.occurrence_ids if item in first_order]
        calls.append(
            Call(
                target=guard.name(target),
                target_id=targets[0][0] if len(targets) == 1 else None,
                status=status.value,
                target_kind=service_kind(target_service) if target_service else None,
                target_analysis=analysis_level(target_service) if target_service else None,
                relation=_RELATION[dependency.dependency_kind],
                count=dependency.occurrence_count,
                first_order=min(orders) if orders else None,
                note=_note(target, status, external_systems, guard),
                evidence=[_source(item, guard) for item in dependency.source_samples][
                    :MAX_EVIDENCE
                ],
            )
        )
    java_invocations = service.java_analysis is not None
    for finding in service.findings:
        boundary = classify_finding(finding)
        if boundary is None or (java_invocations and finding.code in JAVA_TARGET_FINDING_CODES):
            continue
        calls.append(
            Call(
                target=placeholder_target(boundary),
                status=boundary.value,
                relation="call-like",
                count=finding.occurrence_count,
                note=guard.free_text(finding.code, 120),
                evidence=[
                    _source(item, guard)
                    for item in [finding.source, *finding.sample_source_references]
                ][:MAX_EVIDENCE],
            )
        )
    if service.java_analysis is not None:
        for invocation in service.java_analysis.invocation_occurrences:
            boundary = classify_java_invocation(invocation)
            if boundary is None:
                continue
            calls.append(
                Call(
                    target=placeholder_target(boundary),
                    status=boundary.value,
                    relation="java-invoke",
                    count=1,
                    note=guard.free_text(invocation.api_form, 120),
                    evidence=[_source(invocation.source.primary, guard)],
                )
            )
    calls.sort(
        key=lambda call: (
            call.first_order is None,
            call.first_order or 0,
            call.target.casefold(),
            call.target,
            call.relation,
            call.status,
        )
    )
    return calls


def _note(
    target: str,
    status: TargetStatus,
    external_systems: ExternalSystemCatalog,
    guard: TextGuard,
) -> str | None:
    if status is TargetStatus.PLATFORM:
        effect = builtin_effect(target)
        return guard.free_text(effect.label, 200) if effect is not None else None
    if status is TargetStatus.OUTSIDE:
        system = external_systems.match(target)
        return guard.free_text(system_label(system), 200) if system is not None else None
    return None


class _Budget:
    def __init__(self, limit: int) -> None:
        self.left = limit
        self.exhausted = False

    def take(self) -> bool:
        if self.left <= 0:
            self.exhausted = True
            return False
        self.left -= 1
        return True


def _fields(
    fields: Iterable[IrSignatureField],
    documents: set[str],
    guard: TextGuard,
    budget: _Budget,
    depth: int = 0,
) -> list[SignatureField]:
    result: list[SignatureField] = []
    for item in fields:
        if not budget.take():
            break
        children: list[SignatureField] = []
        if item.children:
            if depth + 1 < MAX_SIGNATURE_DEPTH:
                children = _fields(item.children, documents, guard, budget, depth + 1)
            else:
                budget.exhausted = True
        result.append(
            SignatureField(
                name=guard.name(item.name),
                type=guard.name(item.data_type) if item.data_type else None,
                dimension=item.dimensions or 0,
                optional=item.optional,
                document=(
                    DocumentRef(
                        name=guard.name(item.document_reference),
                        resolved=item.document_reference in documents,
                    )
                    if item.document_reference
                    else None
                ),
                children=children,
            )
        )
    return result


def _finding(finding: AnalysisFinding, guard: TextGuard) -> Finding:
    return Finding(
        code=guard.name(finding.code),
        severity=_severity(finding),
        count=finding.occurrence_count,
        message=guard.free_text(finding.message, 600) or "",
        source=_source(finding.source, guard),
    )


def _severity(finding: AnalysisFinding) -> Severity:
    if finding.severity is FindingSeverity.ERROR:
        return "error"
    if finding.severity is FindingSeverity.WARNING:
        return "warning"
    if finding.severity is FindingSeverity.INFO:
        return "info"
    unsure = finding.status in (FindingStatus.MALFORMED, FindingStatus.UNRESOLVED)
    return "warning" if unsure else "info"


def _sorted_findings(findings: Iterable[AnalysisFinding]) -> list[AnalysisFinding]:
    rank = {"error": 0, "warning": 1, "info": 2}
    return sorted(
        findings,
        key=lambda item: (rank[_severity(item)], item.code, item.source.path),
    )


def _source(source: SourceReference, guard: TextGuard) -> SourceRef:
    return SourceRef(
        path=guard.path(source.path),
        xml_path=guard.name(source.xml_path) if source.xml_path else None,
    )


def _service_key(service: FlowService) -> tuple[str, str, str]:
    name = service.identity.full_name
    return (name.casefold(), name, service.identity.package)
