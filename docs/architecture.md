# Architecture

wm-doc (M12) implements package/artifact inventory plus FLOW Service, Document Type, Java Service,
opaque service, and user-maintained process static-analysis slices focused on traceable calls,
unique dependencies, observed control-flow structure, observed mapping evidence, ordered document
field trees, exact document-reference resolution, source-first Java Service evidence, opaque
service identity, optional `processes.yml` catalogs, policy-safe disclosure, and optional derived
graph publishing for Markdown-oriented repository viewers. It adds focused publication scopes,
deterministic usage and data-effect facts per service, and per-service description files drafted
by a local Ollama model and reviewed by people (`wm-doc describe`). The earlier M8b/M8c
business-context and business-enrichment path was removed in M12.

Subsystems:

- Discovery locates package roots, namespace folders, and artifact file combinations.
- Secure XML parsing lives in `wm_doc.xmlsafe` and rejects DTD/entity declarations.
  XML parser diagnostics are sanitized at this boundary so canonical findings keep relative
  `SourceReference.path` as the authoritative location without repeating absolute local paths in
  messages.
- `Values` parsing extracts safe metadata from `manifest.v3`, `node.idf`, and `node.ndf`.
- Service analysis in `wm_doc.analysis` parses observed FLOW Service signatures, `flow.xml`
  structures, Java Service metadata, and common opaque service metadata without executing package
  code.
- Java Service analysis in `wm_doc.java_analysis` associates services with generated source under
  `code/source`, selects only the matched service method, compares it with `java.frag` using
  normalized Java tokens, and extracts method-scoped Java evidence.
- Opaque Service analysis retains parseable service-like `node.ndf` artifacts with explicit
  unsupported trimmed `svc_type` values as service identities, but interprets only common metadata:
  identity, source service type, safe `node_comment`, signatures, source evidence, and findings.
  Missing, empty, whitespace-only, malformed, or non-scalar service-type metadata is not promoted to
  an opaque service.
- Process catalog analysis in `wm_doc.process_catalog` and `wm_doc.process_analysis` parses an
  optional safe `processes.yml`, validates exact canonical entrypoints, traverses resolved local
  service dependencies with deterministic BFS, retains unresolved calls from member services, derives
  process/document relationships, and emits technical entrypoint candidates for services with zero
  incoming resolved local dependencies.
- Graph publishing in `wm_doc.graph_publish` discovers the DOT paths produced by the renderers and,
  only when requested, invokes Graphviz `dot` with argument-list subprocess calls to create derived
  SVG/PNG files. Render failures do not change canonical analysis or DOT output.
- Focused publication in `wm_doc.scope_analysis` consumes the complete `AnalysisResult`, resolves
  exactly one CLI selector, traverses resolved `UniqueDependency` records with deterministic BFS,
  records bounded provenance, extracts scope boundaries from resolved depth limits, unresolved
  static dependencies, dynamic invocation evidence, and unsupported call-like findings, computes
  document closure from canonical service/document relationships, and writes `scope.v1` separately
  from canonical analysis.
- Usage and data facts in `wm_doc.effects` (with `wm_doc.references`, `wm_doc.builtins` and
  `wm_doc.external_systems`) derive per service the direct callers, entry points, and data objects
  and systems touched, each with how it is known. Artifact references are exact full-name matches
  of string values in non-service `node.ndf` files.
- Per-service descriptions: `wm_doc.pseudocode` renders the facts as compact pseudo-code,
  `wm_doc.callgraph` orders services callees first, `wm_doc.summarizer` fits prompts to the
  context window and checks name grounding, `wm_doc.service_docs` reads and writes description
  files, `wm_doc.describer` runs describe/approve/status/export, and `wm_doc.disclosure` scans
  model text before it is cached or written.
- Entry points: `wm_doc.entrypoints` finds the triggers, the exposed services and those the owner
  declares with patterns (`entryPoints` in the configuration, not part of the analysis or its
  cache key). Per entry point, and across every service the work passes through, it reads what
  comes in, the calls in order with their conditions, the decisions, the effects and the failure
  handling; nothing is stored in `analysis.json`. `wm_doc.entrypoint_docs` drafts one description file for each,
  `wm_doc.render.entry_markdown` writes the site pages, and the explorer exports the same facts.
- `wm_doc.drafting` is the shared path of entry-point and overview files (keep, redraft or
  refresh; fit the facts to the context window; one validated `Question`, or the chapters of a
  long entry point).
- `wm_doc.refresh` decides for all three kinds of description files when one is written again
  (`draft_need`), what a draft was written with (`Recipe`, front matter `written_with`), which
  clean generation it belongs to (`generation_id`), and lists refused answers
  (`RejectionLog`, `_rejected.json`). A refused question is remembered next to the answer cache as
  `<key>.refused.json` with the kind of problem and the version of the checks, never the answer.
- `wm_doc.code_version` hashes the source of named modules and of every wm_doc module they
  import. The analysis cache key uses it for the code that reads packages, `refresh` for the code
  that builds prompts and checks answers.
- `wm_doc.glossary` reads the owner's `TERM: meaning` file and picks, per prompt, the terms that
  occur in the word parts of the names in the facts. Meanings are appended after the facts; they
  are part of the prompt and its cache key, never of a facts hash.
- `wm_doc.ollama_provider` talks to Ollama `/api/chat` with `stream:false`, JSON schema
  `format`, `temperature=0`, per-request `num_ctx`, safe URL validation, disabled
  redirects/proxies, bounded diagnostics, loopback-only defaults, and an optional base path and
  bearer token for a proxied server. `wm_doc.openai_compatible_provider` reaches the `/v1` API of
  the same kind of server; `wm_doc.provider_probe` reports which one works.
- Classification in `wm_doc.config` applies deterministic, case-insensitive glob rules. `neverImportant`
  rules take precedence over important service rules. They quieten views and never remove a fact:
  `describer.coverage_targets` leaves no service out by its name, and the call graph counts the
  helpers it leaves out.
- Dependency resolution is exact-name only. It resolves static `INVOKE`, `MAPINVOKE`, and
  statically confirmed Java invocation targets to discovered FLOW, Java, or opaque Service metadata
  and keeps unresolved targets explicit in the IR.
- Document Type analysis parses observed `record/node_type=record` metadata into ordered field
  trees. It resolves `rec_ref` values only by exact local `namespace:name` match and keeps unresolved
  targets explicit.
- IR models in `wm_doc.ir` preserve source references, confidence basis, finding statuses,
  classifications, call occurrences, unique dependencies, an ordered FLOW tree, flow maps, typed
  mapping operations, transformer bindings, document types, document-reference occurrences,
  document dependencies, service-document dependencies, Java source sets, Java imports, Java type
  references, Java pipeline accesses, Java invocation occurrences, service support statuses,
  process definitions, process entrypoint validation, process memberships, process dependency edges,
  process unresolved calls, process document relationships, technical entrypoint candidates,
  extraction policies, and typed findings.
- Renderers produce deterministic inventory JSON/Markdown and deterministic analysis JSON,
  top-level index Markdown, entrypoint candidate Markdown, per-service Markdown, per-document
  Markdown, process Markdown, graph catalog Markdown, artifact inventory, service catalogue,
  Graphviz DOT, and optional derived SVG/PNG graph assets.
- The explorer (`wm_doc.explorer`, M13 PoC) projects the analysis and facts into the
  `wm-doc-explorer.v1` data contract (manifest, search index, one file per service) and copies
  the prebuilt React app (`explorer-ui/` source) next to it; see `docs/explorer.md`.
- The CLI exposes `wm-doc scan`, `stats`, `analyze`, `describe`, `entrypoints`, `overview`,
  `approve`, `status`, `export-comments`, `provider-probe`, `probe-shapes` and `explorer build|demo|serve`.

## Analysis Schema

`analysis.v1` used `edges` for concrete call sites. M2a migrated to `analysis.v2`:

- `call_occurrences` stores each concrete static `INVOKE` or `MAPINVOKE` site with source evidence,
  structural path, parent FLOW path, call type, dependency kind, and resolved status.
- `unique_dependencies` aggregates repeated calls by `(caller, target, dependency kind)` and retains
  occurrence counts plus deterministic occurrence IDs.
- `INVOKE` maps to dependency kind `INVOKES`.
- `MAPINVOKE` maps to dependency kind `USES_TRANSFORMER`.
- `flow_tree` stores ordered FLOW nodes for `FLOW`, `SEQUENCE`, `BRANCH`, derived `BRANCH_CASE`,
  `LOOP`, structural `MAP`, `INVOKE`, `MAPINVOKE`, and `EXIT`.
- `EXIT` nodes preserve observed `FROM`, `SIGNAL`, and `FAILURE-MESSAGE` attributes. Unknown EXIT
  shapes are still parsed and also produce findings. (Since `analysis.v12`, `FROM` labels and
  `FAILURE-MESSAGE` go through the free-text policy; see below.)

M2b migrates to `analysis.v3`:

- `flow_maps` stores observed `MAP` containers with stable IDs, structural paths, `MODE`, parent
  call references, raw attributes, source evidence, and attached `MAPSOURCE`/`MAPTARGET` metadata
  summaries.
- `mapping_operations` stores typed `COPY`, `SET`, and `DELETE` operations derived from observed
  `MAPCOPY`, `MAPSET`, and `MAPDELETE` elements.
- `transformer_bindings` stores evidence-only bindings for `MAPINVOKE` child maps with
  `MODE="INVOKEINPUT"` or `MODE="INVOKEOUTPUT"`.
- `extraction_policy` records the active literal and free-text disclosure modes that shaped the
  output.
- Call occurrence IDs, flow map IDs, mapping operation IDs, and binding IDs use deterministic
  SHA-derived prefixes.

M2b remediation migrates to `analysis.v4`:

- Policy-controlled text is stored as structured text metadata instead of raw strings.
- Free-text policy applies before canonical serialization to service descriptions, FLOW labels,
  free-text `NAME` attributes, display labels, and mapping operation names.
- Structural and technical values remain raw when needed for static analysis, including service
  targets, pipeline paths, branch switches, loop arrays, exit attributes, and mapping endpoints.
- Raw attribute collections are filtered to technical values only. Free-text attributes are stored
  as policy-safe text metadata, and unknown attributes preserve name/source/presence without raw
  values unless explicitly classified as technical.
- The extraction policy snapshot records the active modes and the deterministic secret guard
  strategy.
- Mapping operations keep service-local discovery order and additionally expose per-map direct-child
  order plus document traversal order. These are evidence orderings, not runtime execution order.

M3 migrates to `analysis.v5`:

- `document_types` stores local Document Type artifacts with package/name identity, source
  references, policy-safe descriptions, and ordered `DocumentField` trees.
- `DocumentField` preserves raw field type, canonical field type, raw dimension, interpreted
  dimension, source order, structural path, display field path, technical metadata, policy-safe text
  metadata, unknown metadata, and ordered children.
- `document_reference_occurrences` stores every observed document reference from Document Type fields
  and service signatures, preserving the declared target and exact local resolution status.
- `document_dependencies` aggregates document-to-document `REFERENCES_DOCUMENT` occurrences.
- `service_document_dependencies` aggregates service signature document usage with `INPUT`,
  `OUTPUT`, or `INPUT_OUTPUT` roles.
- `graphs/documents.dot` renders unique document-to-document edges and unresolved target nodes. The
  service-call graph remains separate in `graphs/dependencies.dot`.

M3 hardening keeps `analysis.v5` and adds two traceability improvements:

- Document Markdown receives the active `extraction_policy` snapshot from canonical analysis IR and
  renders free-text mode, literal mode, secret-guard enabled state, and secret-guard strategy on
  every document page.
- `MALFORMED_NESTED_RECORD` is emitted with `WARNING` severity when nested document record metadata
  is demonstrably malformed but the field can still be represented safely. Current conditions are a
  non-array `rec_fields` metadata container or non-record child elements inside a `rec_fields` array.
- `UNSUPPORTED_DOCUMENT_METADATA` is emitted with `INFO` severity when structurally valid document
  or field metadata is preserved as policy-controlled evidence but not interpreted by the current
  canonical model. Values remain filtered by the disclosure policy.
- Repeated unsupported metadata findings aggregate deterministically by metadata name, owner type,
  file, and disclosure status, with bounded source samples preserving field paths.

M4a migrates to `analysis.v6`:

- Java Services are emitted as services with `service_type=JAVA` and companion
  `java_service_analyses` records at package and top level.
- `JavaSourceSet` records `node.ndf`, optional complete source, optional `java.frag`,
  related helper source inventory, matched class/method, method range, parser mode, token-match
  state, and one of these statuses: `SOURCE_AND_FRAGMENT_MATCH`, `SOURCE_ONLY`, `FRAGMENT_ONLY`,
  `SOURCE_FRAGMENT_MISMATCH`, `SOURCE_METHOD_NOT_FOUND`, `SOURCE_METHOD_AMBIGUOUS`, or
  `SOURCE_IDENTITY_MISMATCH`, plus `SOURCE_PARTIAL_PARSE` for malformed complete-source structure.
- Complete source is the preferred parsing surface only when identity and method matching are
  reliable. A compatible generated Java Service method must be a direct method of the verified
  generated class, have the exact service name, be `static`, return `void`, and accept exactly one
  `IData` parameter (`IData` or `com.wm.data.IData`, with harmless annotations allowed). `java.frag`
  is corroborating evidence for matches and the fallback parsing surface when source is missing,
  mismatched, ambiguous, malformed, identity-inconsistent, or contains only unsupported same-name
  method signatures.
- The Java scanner removes comments and treats string, character, and text-block literals as
  literals, so fake API calls inside comments or arbitrary strings do not create pipeline accesses
  or invocation occurrences.
- Java evidence is promoted only from the direct service-method executable body. Normal control
  blocks remain in scope, but lambda bodies, anonymous-class methods, and local-class bodies are
  skipped with bounded `JAVA_NESTED_EXECUTABLE_BODY_SKIPPED` findings because M4a does not model
  callback/control-flow execution for nested executable code.
- Malformed complete-source class or method structure emits `JAVA_SOURCE_PARTIAL_PARSE`; the
  analyzer does not use method-not-found as the only diagnosis for structurally unsafe source.
- Observed Java pipeline accesses record `READ`, `WRITE`, or `REMOVE`, literal field keys when
  statically present, dynamic-key findings otherwise, and cursor scope as `ROOT_PIPELINE`,
  `NESTED_IDATA`, or `UNKNOWN_CURSOR`. Declared service signatures are separate evidence and do not
  suppress observed Java behavior.
- Java imports and referenced types are evidence, not service dependencies. Import provenance can be
  complete source, `node.idf`, or both; mismatches are explicit findings. M4a referenced-type
  extraction covers imported types observed in the direct service method and intentionally does not
  claim coverage for non-imported fully qualified type expressions.
- Only narrowly supported static `Service.doInvoke` targets become `JAVA_INVOKE` call occurrences,
  unique dependencies, and `graphs/dependencies.dot` edges. Dynamic and partially static targets
  remain Java invocation evidence/findings and do not create guessed dependency nodes.
- Java disclosure excludes complete Java bodies, decoded `java.frag` bodies, raw token streams,
  arbitrary Java literals, absolute local paths, and wrapper-only source coordinates.

M5-lite migrates to `analysis.v7`:

- Services carry `source_service_type`, `analysis_status`, and `description_status`.
- `service_type=OPAQUE` represents parseable service artifacts whose top-level `svc_type` is
  explicit after whitespace trimming but not a supported FLOW, Java, or Specification type.
- Opaque services are normal services for exact incoming call resolution and
  `graphs/dependencies.dot` nodes, but no implementation-derived outgoing calls or external
  resources are inferred from them.
- `ServiceSummary`, call occurrences, and unique dependencies preserve target analysis support
  status so callers can distinguish fully analyzed, partial, and opaque targets.
- Service Markdown renders an `Analysis Support` section for all services and a deterministic
  `Called By` section from resolved static FLOW/Java dependency evidence.
- Metrics include service kind counts, support-status counts, description-status counts, opaque
  service counts, and resolved target-type counts.
- M5-lite does not add JDBC, SQL, database-resource, connection-alias, UM/JMS, trigger, scheduler,
  process, or M4b Java effect models. Those remain fixture-gated future milestones.

M6 migrates to `analysis.v8`:

- `processes.yml` version 1 is optional. When omitted, `<scan-root>/processes.yml` is auto-detected;
  default absence is normal and not a finding. An explicit missing path emits
  `PROCESS_CONFIG_MISSING` but analysis continues.
- Process catalog parsing uses PyYAML safe loading with duplicate-key, alias/anchor, custom-tag,
  multi-document, size, process-count, and entrypoint-count guards. Raw YAML and unknown property
  values are never serialized.
- Process definitions are top-level records because a process can span packages. User IDs use the
  safe regex `[a-z0-9][a-z0-9._-]{0,127}` and become `processes/<id>.md` and
  `graphs/processes/<id>.dot` filenames without rewriting.
- Declared entrypoints are exact canonical service full names. Statuses are `RESOLVED`, `NOT_FOUND`,
  `DUPLICATE`, and `AMBIGUOUS`; no short-name, fuzzy, package-prefix, or similarly named fallback is
  attempted. Process Markdown keeps the user-authored `Declared Entrypoints` table separate from
  `Entrypoint Validation`, which shows the static resolution status and links only resolved service
  pages.
- Process membership is deterministic BFS over resolved `UniqueDependency` records with
  `INVOKES` and `USES_TRANSFORMER` kinds. Memberships retain minimum depth, entrypoint flags,
  reached-from entrypoint IDs, and shortest representative dependency-ID paths.
- Process edges reference existing unique service dependencies. Unresolved dependencies from member
  services become process unresolved call facts rather than inferred services or external systems.
- Process document relationships are derived from existing service/document and document/document
  dependency evidence using neutral roles such as `SERVICE_INPUT`, `ENTRYPOINT_OUTPUT`, and
  `DOCUMENT_DEPENDENCY`. Process Markdown links a relationship only when it is resolved and the
  canonical document page exists in the generated output; unresolved or inconsistent targets remain
  visible as unlinked technical identifiers.
- Technical entrypoint candidates are generated for analyzed services with zero incoming resolved
  local unique service dependencies. They are labeled as technical candidates only and never create
  business process definitions.
- M6 adds a top-level documentation index, process catalog/page Markdown, service/document process
  cross-links, `entrypoints.md`, and per-process DOT graphs. Generated Markdown link integrity is
  covered by regression tests. It does not add process-to-process overview semantics.

M7 keeps `analysis.v8`:

- DOT files remain canonical graph outputs: `graphs/dependencies.dot`, `graphs/documents.dot`, and
  `graphs/processes/<process-id>.dot` for declared processes.
- `wm-doc analyze --render-graphs none|svg|png|both` controls optional derived graph publishing.
  The default is `none`, so Graphviz is not required for normal analysis.
- The CLI resolves Graphviz `dot` from `PATH` or `--graphviz-dot`, probes it with bounded
  execution, renders each graph/format through `shell=False` subprocess calls, rejects empty output,
  validates image structure, cleans temporary files, atomically replaces completed assets, and
  reports path-scrubbed, secret-redacted diagnostics.
- Temporary-file cleanup failures are surfaced as graph-render failures or secondary failure
  details; they are not silently discarded. Cleanup diagnostics use the same path and secret
  redaction as Graphviz process diagnostics.
- SVG publishing parses Graphviz output as XML, removes the known external SVG 1.1 DTD declaration
  and comments, and rejects malformed roots, XML entities, unsafe elements, event-handler
  attributes, unsafe URI references, and absolute local paths. PNG publishing validates PNG
  signature/chunks, IHDR dimensions, IDAT presence, IEND termination, and CRCs.
- `graphs/index.md` lists every generated graph with its DOT link and only the SVG/PNG links that
  were successfully rendered. The top-level index links the graph catalog, and process pages preview
  SVG when available or PNG otherwise.
- Before publishing, the CLI removes only managed generated locations under the output root:
  `analysis.json`, `index.md`, `entrypoints.md`, `scope.json`, `scope.md`, `services`,
  `documents`, `processes`, and `graphs`. File/directory shape conflicts at those exact paths are
  replaced, unrelated files are preserved, and symlinks at managed paths are unlinked rather than
  followed.
- Rendered image files are publishing artifacts only. Their determinism depends on using the same
  Graphviz executable/version; they do not affect IR, metrics, dependency resolution, or schema.

M8a keeps `analysis.v8` and adds `scope.v1` for focused publication:

- Scope selection happens after full package discovery, parsing, dependency resolution, process
  analysis, classification, and global metrics are complete. Focused publication reduces generated
  documentation and graph scope; it does not reduce initial parsing or analysis cost.
- The full canonical `analysis.json` remains unchanged and describes the complete discovered
  snapshot. `scope.json` describes the selected publication subset. Markdown and focused graphs
  describe the selected publication subset.
- M8a v1 accepts exactly one selector occurrence per run: `--target-service`, `--target-namespace`,
  `--target-package`, or `--target-process`. `--target-namespace` uses case-sensitive namespace
  segment-boundary prefix matching, not filesystem paths.
- Root resolution uses multimaps and rejects ambiguous duplicate canonical service names, duplicate
  selected package identities, and duplicate selected process IDs instead of selecting by discovery
  order.
- Traversal follows resolved unique service dependencies only, preserving existing dependency kinds
  such as `INVOKES` and `USES_TRANSFORMER`. Dynamic, unresolved, unsupported, and depth-limited
  calls become scope boundaries.
- Scoped document pages are seeded from canonical `service_document_dependencies` for included
  services and, for process scopes, selected `process_document_relationships`, then expanded through
  deterministic document dependency closure.
- Focused output uses focused graph names such as `graphs/scope.dot` and
  `graphs/scope-documents.dot`. It does not write global `graphs/dependencies.dot` or
  `graphs/documents.dot` in scoped mode. No-selector mode remains the accepted M7 publication path.

M8b (`build-business-context`, `business-context.v*`) and M8c (`enrich-business`, `ollama-test`,
`business-result.v*`) were removed in M12; per-service description files replaced them.

M12 migrates to `analysis.v9`:

- Services record `specification` (`svc_spec`) and `signature_origin`; a service without its own
  signature takes its specification's signature and document references.
- FLOW trees model Designer's REPEAT step (`<RETRY>`) as `REPEAT` with COUNT, BACK-OFF and LOOP-ON.
- Each package's `service_index` lists only its own services (it used to list every service in
  every package).
- `excluded_packages`, `namespace_artifacts` (with declared `node_type`) and
  `artifact_references` (exact full-name references from non-service `node.ndf` files, with the
  key path) are recorded.

M12 then migrates to `analysis.v10`: each fact is stored once. The top-level `call_occurrences`,
`unique_dependencies`, `flow_maps`, `mapping_operations`, `transformer_bindings`,
`document_types`, `java_service_analyses`, `java_imports`, `java_type_references`,
`java_pipeline_accesses` and `java_invocation_occurrences` lists, and each package's
`java_service_analyses`, were sorted copies of data held by services and packages. They are no
longer serialized; `AnalysisResult` and `AnalyzedPackage` expose them as derived properties with
the same ordering, so in-memory readers are unchanged. `document_reference_occurrences`,
`document_dependencies` and `service_document_dependencies` stay at top level.

M12 then migrates to `analysis.v11` for the approved readers:

- FLOW steps and mapping lines with `DISABLED="true"` are left out of the tree, calls, mappings
  and effects; each service records how many in `disabled_steps`.
- JDBC adapter services carry `adapter` (operation template, tables, connection) and
  `namespace_artifacts` entries carry `adapter` for JDBC connections (datasource class and
  product, database name, transaction type) and notifications (type, tables, connection,
  published document), decoded from the binary `IRTNODE_PROPERTY` by `adapters.py`. Only these
  allow-listed keys are read, and each value must match the shape of a name.
- Trigger entries carry `trigger` (`triggers.py`): trigger type, JMS alias, destinations with
  queue or topic, and per condition or routing rule the subscribed document and handler.
- Entry points also come from legacy REST v1 handlers (`_get`, `_post`, ... at
  `/rest/<namespace as path>`).

M15 (owner-approved) migrates to `analysis.v13` for JDBC DynamicSQL and CustomSQL adapter
services:

- `idata_binary.py` decodes the binary IData value of `IRTNODE_PROPERTY` completely (only the
  layout confirmed on real IS 10.15 samples; see `docs/idata-binary-format.md`). It knows
  nothing about adapters and returns `BinaryDocument` / `BinaryArray` / strings / Integers, or an
  `IDataBinaryError` with a code and a byte offset.
- `adapters.py` interprets the decoded document: identity for every JDBC template, and for
  DynamicSQL and CustomSQL the normalized `AdapterDetails.jdbc` (`JdbcServiceConfig`: SQL as a
  policy `TextValue`, variables, parallel input/output arrays by position, settings, property
  names not interpreted, structure issues). `AdapterDetails.decoding` is `decoded` or
  `partial` (the M12 token reader was used because the structure is not supported).
- `sql_analysis.py` reads the SQL template at analysis time into `SqlAnalysis` (statement,
  tables with access, binds, substitutions, clauses, notes); only identifiers are stored.
  `fixed_conditions` reads the comparisons with a value written in the SQL on demand, only
  where the SQL text itself is shown; they are never stored. `SQL_ANALYSIS_VERSION` and
  `adapters.ADAPTER_READING_VERSION` are part of the analysis cache key, like the hash of the
  reading code itself (`code_version`). `tests/unit/test_sql_against_sqlglot.py` compares the reading with
  `sqlglot`, a development dependency only.
- `jdbc_facts.py` derives findings and caller uses on demand (never stored). It is the one
  place that joins the parallel arrays with the SQL reading (`bind_links`,
  `substitution_links`) and says which tables a service uses (`table_uses`); `effects.py`
  turns the SQL tables into data effects that callers inherit, and `ServiceFacts.database_calls`
  carries the direct adapter calls into prompts and the facts hash;
  `render/jdbc_markdown.py` renders the adapter page section and the description facts block.

```
node.ndf -> IRTNODE_PROPERTY (base64) -> idata_binary (generic document)
         -> adapters (JdbcServiceConfig) -> sql_analysis (SqlAnalysis)   [stored in analysis.json]
         -> effects / jdbc_facts (effects, findings, caller uses)       [derived on demand]
         -> pages, prompts, description facts, Explorer tables
```

M14 stage 5 (owner-approved) migrates to `analysis.v12` for disclosure hardening of FLOW
labels:

- `BRANCH_CASE` nodes carry `case_kind` (`default`, `null`, `blank`, `pattern`, `text`) and, under
  a BRANCH with label expressions, `condition_refs` (the `%field%` references as paths), both
  read from the raw label before the free-text policy. `flow_logic` reads a withheld label from
  them (`CaseCondition.withheld`): `$null` is shown in every mode as a keyword, other text stays
  withheld, and a withheld label is never compared with another or with a literal.
- `EXIT` nodes keep only `SIGNAL` in `attributes`. `exit_from` holds a reserved scope (`$flow`,
  `$parent`, `$loop`, `$iteration`); a step label is `exit_label` and `FAILURE-MESSAGE` is
  `failure_message`, both `TextValue`s under the free-text policy with the secret guard first.
  The parser resolves a label EXIT to `exit_target_id` from the raw labels, so the control model
  finds the step it leaves in every mode.
- In `include` mode pages, prompts and facts hashes are byte-identical (golden test) except for
  secret-like EXIT labels and messages, which are now withheld; in `redact` and `omit` modes they
  change for FLOW services with withheld labels or EXIT texts.

M13 (owner-approved PoC) adds the explorer and keeps `analysis.v11`:

- `wm-doc explorer build|demo|serve` writes a static web app next to the data contract
  `wm-doc-explorer.v1` (`docs/contracts/explorer.v1.schema.json`): a manifest, a search
  index, a call graph table, a server overview, and one file per service and per package.
  It is a projection of the analysis and existing facts; `analysis.json` is not read by the
  app and is unchanged.
- `wm_doc.call_targets` holds the classification of call targets shared by focused
  publication and the explorer; `scope.json` output is byte-identical.
- The app (`explorer-ui/`, prebuilt into `src/wm_doc/explorer/app/`) renders all text as
  text, sends no external requests and walks only emitted edges. Decision record:
  `docs/adr/0001-explorer.md`; guide: `docs/explorer.md`.

The M2b FLOW parser remains feature-based. It interprets only observed structures needed for this
milestone and records other observed uppercase FLOW or mapping elements as findings instead of
treating them as silently supported. Mapping paths preserve the raw declared webMethods path as
authoritative; derived `PipelinePath` fields are lightweight flags, not schema resolution.

M3 document parsing is also feature-based. It maps only observed field types (`string`, `object`,
`record`, `recref`) and observed dimensions (`0`, `1`). It does not validate mapping paths against
document schemas, recursively expand referenced documents, interpret field names as business
semantics, or model Specification artifacts as Document Types.

Later milestones may add broad Java external-effect classification, fuller FLOW semantics, semantic
parsers for JDBC adapter services, triggers and REST/SOAP descriptors (from real `probe-shapes`
output), scheduler entries, native BPM process-model parsing, package dependency graphs and snapshot
diffing. Those require a separate approval.

## Conditional FLOW logic (M14)

`flow_logic.py` derives, on demand and without storing anything in `analysis.json`, when each
step of a FLOW service runs: decisions (BRANCH steps) with their case conditions as written,
the guard of every call (cases it sits in, earlier cases that always leave, TRY/CATCH and
EXIT-ON SUCCESS alternatives, loops, repeats), where each EXIT goes and which steps never run.
It models a normal run (no step fails on its own) plus the failure paths that TRY/CATCH and
EXIT-ON SUCCESS or DONE make explicit; an EXIT whose target cannot be determined never proves
anything. Every conclusion cites the Integration Server rules in `flow_semantics.py`
(`docs/flow-semantics.md`); rules not yet confirmed on IS 10.15 are shown as assumptions, and
every citation is produced from the registry, so a status change reaches every page. A TRY is
read together with its CATCH and FINALLY blocks, in the sibling form and in the older EXIT-ON
SUCCESS form: a CATCH runs only when something in the TRY may fail, and FINALLY runs unless
every way out of the TRY and its CATCHes is EXIT `$flow` with FAILURE. A transformer whose
outputs are not linked never runs, and EXIT `$iteration` ends only the current iteration.
`render/flow_outline.py` turns the control model into the one view readers get: the steps in
order, in plain words, without ids, rules or certainty ("How It Runs" on service pages between
Calls and Data and Systems Touched, `### How it runs` in the facts block of description files,
and the Explorer). `render/flow_markdown.py` writes the technical "Decisions" section of
`--verbose` pages, with all of those, and the rule table in `LIMITATIONS.md`. Case labels and
step labels appear only when the free-text policy includes them, always inside code spans.

`flow_lineage.py` adds, for every field a decision tests, where it may come from. It follows
MAPCOPY sources back a bounded number of steps (demand-driven, at most 200 fields per service),
then walks the FLOW once and keeps, per field, the definitions that may reach each point:
mapping lines of MAP steps and INVOKE maps (one MAP reads before it writes, S19), transformer
outputs (S18), a called service's declared outputs and the fields its own output map reads
(possible only), `clearPipeline` and `restorePipeline*`, the service's declared inputs, or the
caller's pipeline. BRANCH cases, EXITs, failure paths (CATCH, EXIT-ON SUCCESS and DONE,
REPEAT) and LOOP iterations are joined; after a failed EXIT-ON SUCCESS or DONE child, or a
failed attempt of a REPEAT on FAILURE, first-level fields roll back while nested ones keep both
values as possible (S36). Linking a whole document shares it (S38): a line that changes a field
inside one of two linked documents adds a possible origin to the same field of the other.
Links made by the caller or by a service called earlier are not known (S39), so a line that
changes a field inside any document also adds a possible origin to the field with the same
path below every other followed document, and a call whose summary writes such a field stays
"in between". An INVOKE without a SERVICE may change any field (an unknown origin). Any
called service may change any field (S16), so the
calls between the last certain definition and the decision are listed as a caveat. Steps with
a scope and loops nested too deeply are not followed; the fields they may change get an
unknown origin. A `--verbose` page shows "Where `/x` comes from" under each decision; the
plain view has one line per field ("Where the values it decides on may come from").

`flow_scenarios.py` combines decisions into scenarios, but only along data dependencies: a
decision depends on an earlier one when an origin of a field it tests (or of a field copied into
it) runs only in some cases of the earlier decision, or when the field may carry what a call in
such a case returns. Each chain (at most 4 decisions, at most 32 scenarios per table) is
enumerated depth-first; for every outcome chosen so far the lineage is walked again with those
outcomes fixed and only the chain's fields followed, so later decisions see exactly the origins
of those paths (cases of enclosing decisions that a chosen outcome implies are fixed too).
A decision that some paths may skip (its guard has conditions the chosen outcomes do not settle,
or an earlier LOOP or BRANCH may fail on a missing value) also gets "not reached". Outcomes
leaving the same origins further on are grouped; an outcome is ruled out only when the field
holds one observed, included literal on every path and a value label differs from it. Each
scenario lists its calls, how it ends (an EXIT, a missing switch failing the BRANCH, a LOOP that
may fail on a missing array), the calls whose responses it depends on, a feasibility (possible,
conditional, unresolved) and the assumed rules it rests on. Decisions inside loops and
independent decisions are never combined. A `--verbose` page shows the tables under
`### Scenarios` in the Decisions section; they are not computed otherwise.

Stage 7 adds conservative facts across services. `flow_writes.py` summarizes, callees first,
the pipeline fields each fully analysed FLOW or Java service may write or drop; any platform
call, call outside the packages, dynamic call, cycle or unreadable Java access makes the
summary "unknown". Lineage uses a summary only to drop a call from "calls in between" when it
cannot change the field. `flow_callers.py` lists the decision inputs of a service (fields its
decisions test that it does not set first) and, for each direct caller (at most 50), what the
caller's FLOW holds in that field just before the call (a separate lineage walk with a probe
at the call, after its input map). Only a single observed literal with no call in between can
narrow a switch-mode decision outside a loop to the matching case, `$default` or none. The
service page shows this as "What its callers pass" under the field.

`flow_answers.py` (stage 4) ties model answers to the control model. For FLOW services the
describe prompt shows the pseudo-code with decision, case, call and EXIT ids and a block that
lists each decision's cases with the calls in them. Each detailed-flow item comes back as text
plus the ids it is about; the tool writes the case's condition in front of the text and checks
the items (R1-R8: ids exist and a case belongs to the decision named with it or one lies
inside the other, a call or EXIT sits in the case it runs in, every call that
matters and that the prompt shows is listed, decisions that choose calls have an item, values
come from the facts, no "always" for a call that runs only under a condition, no item names a
call of another case, items in the order the steps run) as part of the answer's single
corrective retry; a cached answer is checked again before it is reused. Drafts
record `facts_basis: 2`: their hash covers the pseudo-code facts and the control model as
canonical JSON without rule ids or statuses. The ids never reach a reader: conditions are
written in words (`item_texts`), and an id the model copied into its text becomes the name it
stands for (`name_ids`).

What an answer leaves out never costs a service its description. When only R3 (a call) or R4 (a
decision) is still violated after the retries, or `standard` accepted an answer without asking
about R4, `complete_items` adds an item for each missing
step after the last item with a step that runs before it, alternatives left aside, in the
innermost case of the step; a step between two that one item is about joins that item.
`describer.call_wordings` words it with the purpose of the called service, or by name when that
sentence does not pass the checks. The completed answer goes through the same checks, name
grounding and disclosure scan as any other, and only then is accepted and cached
(`AnswerSpec.ask(complete=)`). `with_services` writes the names of the services an item is about
when its stored text does not.

`render/called_markdown.py` lists what a service calls for the facts block and the service page:
condition, purpose of the called service (its description unless that failed the checks, else
the generated summary), passed inputs and declared outputs. It is context like the Purpose
lines, so it is not part of the facts hash.

Unless `--length short`, `describer.FULL_PROMPT_TEMPLATE` asks for what each called service does
for this one, and `called_block` appends the Purpose and data effects of their descriptions to
the facts, at most 8,000 characters and only in the room `facts_budget` leaves after the
pseudo-code, which stays as it is; it says how many did not fit.

`flow_parts.py` and `describe_parts.py` describe a large FLOW service in parts (more than
`LARGE_CALLS` = 20 calls that matter, or steps that would be cut to fit the prompt). The
pseudo-code lines of the service (`pseudocode.flow_step_lines`) are split at step boundaries,
outer ones first and never right after a heading, into parts of at most 12 calls and 24,000
characters (at most 20 parts; beyond that parts grow). A part that starts inside a block
repeats the headings around it. Each part is one request with its own checks (only its own ids
count), the summaries of earlier parts and what earlier calls returned. The last request
writes the purpose, main steps and error handling from the described parts. A rejected part is
written by the tool (`tool_steps`); a provider failure stops the service, and the accepted
parts stay in the cache. Prompts and facts hashes of other services are unchanged. Unless
`--length short` the summary of a part is a paragraph (later prompts still get its short form),
and each part gets the descriptions of the services called in it.

`entry_tree.py` and `describe_chapters.py` do the same for entry points that run more than
`CHAPTER_CALLS` = 12 calls. `read_tree` follows the calls breadth first up to `CALL_BUDGET` = 144
and counts the services whose steps did not fit, then cuts the tree into chapters of at most 12
calls: calls under one condition stay together, and a subtree that is too large is cut inside,
with the lines around it repeated as context. One request per chapter carries its calls,
decisions, effects and failure handling, the summaries of earlier chapters, and Purpose, "What it
does to data" and "Main steps" of the called services' descriptions (not of unverified ones);
these quotes are shortened first when the prompt is too long. One last request writes purpose,
what comes in, systems and failures. The tool adds calls the text does not name (`unmentioned`)
and writes a refused chapter itself (`tool_chapter`). `entrypoint_docs._job` chooses between
this and one question; `facts_behind` gives the facts a file is about, deeper for `length: long`,
so that the page, the explorer, `status` and the facts hash agree.
