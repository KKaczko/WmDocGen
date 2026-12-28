# Repository Guidance

This project builds an offline tool that documents webMethods Integration Server packages
(built against 10.15): a deterministic technical documentation site, and one reviewed
description file per service drafted by a local Ollama model from facts the tool established.
The target production server has about 200 packages and 7,300 services (6,000 FLOW, 1,100
adapter services) and 9,600 document types.

Current milestone: M12 (approved by the repository owner). The earlier business-context /
business-enrichment path (`build-business-context`, `enrich-business`, `ollama-test`,
`business-context.v*`, `business-result.v*`) was removed in M12; do not reintroduce it.
M13 (owner approval): the interactive explorer PoC; see "Explorer" below.
M14 (owner approval): conditional FLOW logic and decision lineage; see "Conditional FLOW logic".
M15 (owner approval, 2026-11-25): JDBC DynamicSQL and CustomSQL adapter services decoded from
the real IS 10.15 samples; see "JDBC adapter services (M15)". M15 extension (owner decision,
2026-11-25): unconfirmed long-encoding readings, SQL in the Explorer and in callers' prompts.
Review of the JDBC branch (owner request, 2026-12-22): its corrections are part of M15 below.
Owner decisions after M15: a glossary and entry-point descriptions (2026-12-22), entry points
declared with patterns (2026-12-23), see "Glossary and entry points"; FLOW text without ids for
readers and large services described in parts (2026-12-23), see "FLOW text for readers"; when
descriptions are written again and what happens to refused answers (2026-12-23), see "Writing
descriptions again"; large entry points described chapter by chapter and `--length` (2026-12-28),
see "Length of descriptions"; nothing a service calls is left out of its description
(2026-12-28), see "Complete service descriptions".

## Pipeline and modules

- Discovery (`discovery.py`): finds package roots without descending into a package once found,
  applies package selection (`config.PackageSelectionConfig`: include/exclude globs; `Wm*`,
  `Default` and `system_package=yes` skipped by default) and records excluded packages with a
  reason. Non-service namespace nodes keep their declared `node_type`.
- Analysis (`analysis.py`, `java_analysis.py`, `values.py`, `xmlsafe.py`): FLOW services (ordered
  FLOW tree incl. TRY/CATCH via `SEQUENCE FORM`, REPEAT via `<RETRY>`, maps, transformers;
  `DISABLED="true"` steps and mapping lines are left out and counted in `disabled_steps`),
  Java services (source-first, checked against `java.frag`; only statically confirmed
  `Service.doInvoke` calls become dependencies), opaque services (explicit unsupported `svc_type`:
  identity, signature and description; JDBC adapter services also their decoded
  configuration), document types, and specification signatures through `svc_spec`.
- Readers (`idata_binary.py`, `adapters.py`, `triggers.py`): the binary IData decoder (generic,
  no adapter logic), the approved JDBC adapter interpreter and trigger reader
  (see "Approved readers"); their results sit on `FlowService.adapter` and
  `NamespaceArtifact.adapter` / `.trigger`.
- Platform catalog (`builtins.py`, `data/platform_services.yml`): one-line description, effect
  family and optional data-effect inputs per `pub.*` / `wm.*` service, written for wm-doc (never
  copied documentation); `--platform-services` adds or overrides entries for one command.
- Facts (`effects.py`, `references.py`, `builtins.py`, `external_systems.py`): per service, the
  direct callers, entry points (artifacts whose node.ndf contains a service's exact name,
  `processes.yml`, uncalled callers), and data and systems touched (signature documents; platform
  calls with object and location read from the literal or mapped documented input field; JDBC
  adapter services with operation, tables and connection; other opaque callees with the
  connections their node.ndf names; calls leaving the analysed packages, named by
  `external-systems.yml`). Effects of local callees are included with the call chain. Entry
  points also include trigger details and legacy REST v1 handlers.
- JDBC adapter facts (`sql_analysis.py`, `jdbc_facts.py`, `render/jdbc_markdown.py`): the
  structural reading of an SQL template, findings and caller uses, and their Markdown; see
  "JDBC adapter services (M15)".
- Prompts (`pseudocode.py`, `callgraph.py`, `summarizer.py`): a per-service pseudo-code view,
  callee-first ordering (Tarjan SCC), context fitting and the name-grounding check.
- Descriptions (`service_docs.py`, `describer.py`, `disclosure.py`): description files, the
  describe/approve/status/export workflow, the shared validated model call (`AnswerSpec`,
  `ModelSession`), and the disclosure scan for model text. Large FLOW services are split and
  described in parts (`flow_parts.py`, `describe_parts.py`).
- Glossary (`glossary.py`) and entry points (`entrypoints.py`, `entrypoint_docs.py`,
  `render/entry_markdown.py`; `drafting.py` holds what overviews and entry points share): see
  "Glossary and entry points". Large entry points: `entry_tree.py` (calls and chapters) and
  `describe_chapters.py` (questions and text), see "Length of descriptions".
- Overviews (`overviews.py`, `render/package_markdown.py`): deterministic package facts
  (entry points, services, own data effects, calls between packages), package pages, and the
  package and server overview files written by `overview`.
- Analysis cache (`analysis_cache.py`): reuses the last `AnalysisResult` of a packages
  directory while the code that reads packages (`code_version.py`: the source of
  `analysis.py` and every module it imports, so no version has to be raised by hand),
  configuration, `processes.yml` and every file's path, size and mtime are unchanged. Per-service call graphs (`render/service_graph.py`) are
  written only when `--render-graphs` asks for images.
- Providers (`ollama_provider.py`, `openai_compatible_provider.py`, `provider_probe.py`).
- Rendering (`render/`), `stats.py`, `shapes.py`, `scope_analysis.py` (focused publication).
  `call_targets.py` classifies how a call ends (resolved, platform, outside, unresolved,
  dynamic, unsupported) for scope boundaries and the explorer; `output_cleanup.py` removes
  managed output paths for `analyze` and `explorer build`.
- Explorer (`explorer/`, app source in `explorer-ui/`): see "Explorer".
- Conditional FLOW logic (`flow_semantics.py`, `flow_paths.py`, `flow_logic.py`,
  `flow_lineage.py`, `flow_scenarios.py`, `flow_writes.py`, `flow_callers.py`): see
  "Conditional FLOW logic". `render/flow_outline.py` words it for readers,
  `render/flow_markdown.py` writes the technical view of `--verbose` pages. Tests build FLOW
  services with `tests/support/flowxml.py` (test-only; `samples/` stays read-only).

## Contracts

- `analysis.json` is schema `analysis.v13`: each fact is stored once, on the service, package or
  document it belongs to. Server-wide lists (`AnalysisResult.call_occurrences`,
  `unique_dependencies`, `mapping_operations`, Java lists, `document_types`, ...) are derived
  properties, not serialized. Each package's `service_index` lists only its own services.
- Focused publication (`analyze --target-service|--target-namespace|--target-package|
  --target-process`, one selector, optional `--dependency-depth`) writes `scope.json` (`scope.v1`)
  and focused graphs; `analysis.json` stays complete.
- Service page headings `## Input Signature`, `## Called By` and `## Processes` are load-bearing
  for scoped publication string surgery and must exist in default and `--verbose` modes.
- Description files: `service-docs/<Package>/<namespace folders>/<service>.md` with front matter
  (`status` draft|approved, `model`, `facts_hash`, `text_hash`), a narrative, a Notes section the
  tool never writes, and a facts block between `wm-doc:facts` markers that is always refreshed.
  An approved narrative, or one whose text differs from `text_hash`, is never overwritten. No
  timestamps. Package and server overviews use the same format at `<Package>/_package.md`
  (`service: package:<Package>`) and `_server.md` (`service: server`); their facts hash covers
  the package or server facts without the Purpose lines sent as context. Entry points use it at
  `<Package>/_entrypoints/<namespace folders>/<name>.md` (`service: entry:<full name>`).
- Model use is limited to `describe`, `entrypoints` and `overview`: one service (or one part of
  a large one), entry point, package or the server per prompt, sized to `--num-ctx`; every
  identifier-shaped name in the answer must occur in the facts sent; the disclosure scan must pass;
  one corrective retry; otherwise the answer is rejected, except that the tool adds calls and
  decisions a detailed flow only leaves out ("Complete service descriptions"). Only validated drafts are cached; of a
  refused answer only the kind of problem is kept.
  Owner decision (M12): with `describe --keep-unverified`, an answer that passes the disclosure
  scan but still names things outside the facts after the retry is written as a draft marked
  `unverified_names` (front matter and a notice); it is never cached, is not used as callee
  context, and approving it clears the mark. Changed by the owner (2026-12-23): the option is
  there for `entrypoints` and `overview` too, takes effect only where no good text exists, and
  such a draft is no longer asked again on every run; see "Writing descriptions again".
  Owner decision (M12): `describe --detail brief|standard|thorough|deep` sets how much is
  written (thorough adds one request when the detailed flow leaves out calls that matter)
  and deep lets the model think first (only the final answer is read, the reasoning is never
  kept); `--instructions FILE` (describe and overview, at most 4,000 characters) appends
  the owner's own instructions to the fixed system prompt; they never override its rules.
  Timings are printed to the console only, never written to files.
  For adapter and other opaque services the tool, not the model, writes Main steps and Error
  handling.
- Facts are complete: only a view shortens, and it always says how much it leaves out
  (`hidden_effects`, `hidden_entry_points`, `via_text`). No fact is dropped by a depth, a count or
  a name pattern. Owner decision (2026-12-27, for now): no called service is left out of what a
  description must name or of "What runs, in order", not even a local helper that touches nothing;
  `neverImportant` only groups helpers in the call graph images.
- Facts are never inferred from names. Every data-effect row states how it is known. Artifact
  references are exact full-name matches only; no other value from those files is kept.
- Defaults: literal and free-text disclosure `include`, with the secret guard evaluated first in
  every mode; description language English.

## Approved readers (owner approval, M12, after checking real public 10.x packages)

- JDBC adapter decoder (`adapters.py`): decodes the binary `IRTNODE_PROPERTY` value of
  `AdapterService` services, `ConnectionData` connections and adapter notifications and keeps
  only an allow-list of fields: operation template, connection name, tables, adapter type, and
  for connections the datasource class (database product), database name and transaction type;
  for notifications the notification type, connection, table and published document. Server,
  host, port, user, password, URL and any other connection property are never read or kept.
  M15 widens the allow-list for DynamicSQL and CustomSQL services (see below); connections and
  notifications are still read by the M12 token reader.
- Trigger reader: `trigger_type` (JMS or webMethods messaging), JMS connection alias,
  destinations (name and queue/topic), subscribed document types and handler services.
- Legacy REST handlers: services named `_get`, `_post`, `_put`, `_patch`, `_delete` or
  `_default` are IS REST v1 endpoints at `/rest/<namespace as path>`.

## JDBC adapter services (M15, owner approval 2026-11-25)

- Owner decision: for `com.wm.adapter.wmjdbc.services.DynamicSQL` and `CustomSQL` services the
  tool keeps the SQL template (exactly as configured, under the free-text policy with the
  secret guard first: `JdbcServiceConfig.sql` is a `TextValue`; the guard judges the values in the
  SQL, not the names, with `sql_analysis.sql_secret_label`), the DynamicSQL variables
  (`sqlVariables`, `sqlInputFields`, `sqlInputFieldTypes`), the parallel input and output arrays
  (`inputField`/`inputFieldType`/`inputJDBCType`, `outputField`/`outputFieldType`/
  `outputJDBCType`/`resultField`/`resultFieldType`) by position, `sqlFieldType`,
  `sqlOutputField`, `maxRow`, `queryTimeOut`, `resultRowField(Type)`, the metadata and node
  versions, the record names, and the names (never values) of other template properties. The
  user/password override settings (`userid`, `password`, their `*Type` and `input*Sign`) and
  any secret-like key are never read or named. Connection credentials and properties stay
  out of scope.
- Decoding (`idata_binary.py`, documented in `docs/idata-binary-format.md`): only the layout
  confirmed on `samples/jdbcadapter/` is read (tags 0x00/0x02/0x04/0x05/0x0a/0x0b; array
  counts and reference indexes below 128 in one byte; string lengths up to 255 in one
  unsigned byte after 0x04 and from 256 on after the long string tag 0x84 in four big-endian
  bytes, confirmed 2026-11-26 by `jdbcadapter2/` and `jdbcadapter3/`); anything else is an
  `IDataBinaryError` with a code and a byte offset, never a guess. On such an error the
  service keeps the M12 identity fields,
  `decoding: partial` and the INFO finding `ADAPTER_CONFIGURATION_PARTIALLY_DECODED`. The decoder
  never loads classes, executes or looks anything up. Golden tests compare every sample folder
  with the document IS exported (`tests/unit/test_idata_binary.py`; a new folder at any depth
  under `samples/jdbcadapter/` with a node.ndf and the JSON is picked up without code changes;
  `scripts/add_sample_checksums.py` adds it to the checksum manifest).
- M15 extension, owner decision 2026-11-25 (a hypothesis the owner checks against IS output):
  where the confirmed rules stop (an array count or reference index of 128 or more, or a reference past
  a nested document's end), `decode_idata_hypotheses` tries every combination of
  `LENGTH_SCHEMES` (leb128, vlq, one unsigned byte, u15) and `END_NUMBERINGS`, rejects
  non-minimal encodings, and accepts the value only when at least one reading parses it to
  the end and all that do give the same document; otherwise it stays `partial`. The readings
  used are kept in `AdapterDetails.decode_hypotheses`, the service gets the INFO finding
  `ADAPTER_LONG_ENCODING_UNCONFIRMED` and its page an "Unconfirmed reading" note.
  `scripts/decode_adapter.py` prints a node's document in the `documentToJSONString` shape or
  compares it with an exported JSON. Hypotheses are tested only by synthetic round trips through
  `encode_idata`; the golden tests of the seven real samples need no hypothesis. An
  unknown tag (`unsupported_tag`) is never lifted by a hypothesis.
- Other templates (Select, Insert, ... ) are decoded but not interpreted (`supported: false`):
  identity, configured tables and property names only, until real samples are checked.
- SQL reading (`sql_analysis.py`, no new dependency): tokens first (literals, quoted
  identifiers, comments, `?` and `${name}` are tokens), then statement type, tables with read or
  write access, joins, WHERE/ORDER BY/pagination (Oracle OFFSET/FETCH, ROWNUM), binds with the
  column they meet, substitutions with where they stand. Never executed; anything not
  understood is a note and makes the status `partial` (also when no table is recognised after
  FROM or JOIN): never state a guess as a fact. It runs on the raw SQL at analysis time, so a
  withheld SQL text still yields its identifiers. Columns are named by their table, not the
  alias, only when the alias stands for exactly one table once. Literal values are never
  stored; the one exception that leaves the module is `fixed_conditions` (`CHANNEL = 'WEB'`),
  read on demand from the kept SQL and shown only where the SQL text itself is shown.
  `tests/unit/test_sql_against_sqlglot.py` compares the reading with `sqlglot`, which is a
  development dependency and must never be imported by `src/`.
- Facts (`jdbc_facts.py`, derived on demand, never stored): every finding is `fact`,
  `inferred`, `risk`, `unknown` (at run time) or `not-read` (a limit of the tool, never worded
  as one of the service). `bind_links` and `substitution_links` are the one place that joins
  the parallel arrays with the SQL reading; pages, prompts, overviews and the Explorer use
  them. `key_findings` picks what stands at the top of a page ("Worth Checking"). An e-mail
  address or valid PESEL number in the SQL is a `personal-data` risk that names the kind,
  never the value; the SQL is not withheld for it. A DynamicSQL substitution is a potential SQL injection
  exposure, never a confirmed vulnerability. Callers are read from each call's own input map
  (literal, copied from a path, or not set) and the LOOP/REPEAT steps around the call; a call
  inside a LOOP is a potential N+1 risk. `$connectionName` and `overrideCredentials` in the
  signature are runtime overrides (facts); a caller that sets `$connectionName` is a fact.
- Effects: decoded services name each SQL table (`known from` `adapter SQL template`), so
  callers inherit them with the call chain; `ServiceFacts.database_calls` lists the direct
  calls of decoded adapters (loops, substitutions, connection override). Both are part of the
  facts text, so a changed adapter changes its callers' facts hash.
- Prompts: decoded services use `JDBC_PROMPT_TEMPLATE` (the model explains the business rules
  in the SQL; the tool writes Main steps and Error handling). M15 extension: the SQL is fitted
  to `--num-ctx` by the detail ladder (`PseudocodeDetail.sql_chars`: whole, 8,000, 2,000
  characters, then the fallback line cut), never by a fixed cut. SQL is shortened before the
  caller's own mappings are, and an adapter's SQL stands only under its first call. Under each call of a decoded
  adapter, a FLOW caller's prompt shows the statement, the tables, each bind parameter and
  substitution with the column it meets and the caller field that feeds it (`callee_adapters`,
  `pseudocode.adapter_call_lines`), and the adapter's SQL (`callee_sql_chars`: whole, 2,000,
  then left out). These lines are facts: they are in the caller's facts hash, so a changed SQL
  marks its direct callers. Package overview facts list one statement line per adapter
  (`overviews.adapter_statement`). SQL identifiers are in the facts sent, so the name-grounding
  check accepts them. Services that call no decoded adapter keep their pseudo-code unchanged
  (frozen by `tests/unit/test_flow_facts_golden.py`).
- Explorer (M15 extension, owner decision 2026-11-25): `AdapterInfo.jdbc` (`JdbcInfo`) carries
  the SQL text, the tables, binds, substitutions, results, settings and the findings with their
  kind. The SQL is exported only when the analysis kept it (free-text policy, secret guard
  first) and passes `TextGuard.sql` (`unsafe_sql_label`: the disclosure scan with the guard's rules
  for SQL, line breaks kept); otherwise it is
  withheld and counted. `explorer build --sql exclude` (`Disclosure.sql`) leaves the SQL text
  out, with the values written in it, and keeps the rest. The app renders it as plain text in
  a `<pre>` (no HTML). A decoded adapter service has the analysis level `configuration`, one
  known only by template, connection and tables `configuration-part`; `opaque` ("not
  analysed") is for other service types. Values callers set by MAPSET are never exported in
  findings. `search.json` lists each table with the adapter services that read or write it
  (`jdbc_facts.table_uses`), shown on `#/t/<TABLE>`.

## Explorer (owner approval, M13 PoC)

- `wm-doc explorer build|demo|serve`. `wm_doc.explorer` projects the in-memory analysis and
  existing facts into the `wm-doc-explorer.v1` contract (`explorer/contract.py`, schema in
  `docs/contracts/explorer.v1.schema.json`); the app never reads `analysis.json`. Core modules
  never import `wm_doc.explorer` (tested).
- Python owns all resolution and classification; the app only displays and walks emitted
  facts. All text is rendered as text (no HTML or Markdown rendering, no
  `dangerouslySetInnerHTML`); a strict CSP; no external requests. Literal values, designer
  comments, Notes, SQL and connection properties are never exported (a data effect known from
  a literal shows `(literal, not exported)`; branch condition values are one exception, see
  "Conditional FLOW logic", and the SQL template of decoded JDBC adapter services the other,
  see "JDBC adapter services (M15)"); free text passes the disclosure scan or is withheld and
  counted.
- The output folder must not overlap the packages folder. Files are named by hashed IDs.
  `explorer serve` checks hidden paths after URL decoding and, on a loopback address,
  answers only Host headers naming this computer (no DNS rebinding).
- The call graph (`graph.json`, `explorer-ui/src/domain/graph.ts`) walks only emitted
  edges and must reach exactly what focused publication reaches for the same service and
  depth (cross-language fixture test). It is bounded: depth 1-4, node limit 50/150/300,
  25 new neighbours per node ("+N more").
- `explorer-ui/` (React, TypeScript, Vite; exact dependency versions, `npm ci
  --ignore-scripts`) is a developer-only toolchain. Its build output
  `src/wm_doc/explorer/app/` is committed and must be rebuilt with every app change; the
  build is reproducible. Demos use `explorer demo` (synthetic packages) only.
- PoC plan: PR 1 search and service pages; PR 2 descriptions, effects and trust labels;
  PR 3 bounded dependency graph (React Flow, caps on depth, nodes and neighbours per node);
  PR 4 package explorer and scale checks.

## Conditional FLOW logic (owner approval, M14)

- Goal: explain which calls run under which BRANCH conditions, which paths are alternatives,
  where decision variables come from and how earlier responses feed later decisions. Static
  only: no runtime simulation, no evaluation of expressions or regular expressions.
- The logic is derived core facts computed on demand (like `effects.py`), never stored in
  `analysis.json`. Every derived fact carries a certainty (observed, derived, possible,
  unknown), a basis, and the id of the IS rule it rests on (`flow_semantics.py`, documented in
  `docs/flow-semantics.md`); `--verbose` pages show conclusions resting on an assumed rule as
  assumptions, the reader's view leaves rules and certainty out.
- Rule statuses follow the owner's audit of the IBM 10.15 documentation (2026-10-27):
  documented rules are cited by id, assumed ones as "assumption S#"; no rule is verified until
  the owner runs the checklist. Pages never write a status by hand: every citation comes from
  `rule_label` / `assumption_label` (tested), and rule ids are never renumbered. A TRY is read
  with its CATCH and FINALLY blocks as one step: a CATCH runs only when the TRY may fail,
  FINALLY unless every way out is EXIT `$flow` FAILURE (S33); a missing switch without `$null`
  or `$default` may fail the BRANCH (S31), so "no case matched" is never shown as only falling
  through; first-level fields roll back after a failed EXIT-ON SUCCESS/DONE child or REPEAT on
  FAILURE attempt (S36), but not for a CATCH (S15); linking a whole document shares it, so a
  change inside one of two linked documents is a possible origin for the other (S38); links
  made by the caller or an earlier called service are not known, so a change inside any
  document is a possible origin for the field with the same path below any other document
  (S39, `flow_writes.may_share`; never for a first-level field). An INVOKE without a SERVICE
  may change anything (an unknown origin, an unknown write summary).
- Owner decisions (2026-10-25): branch condition values are shown in pages, prompts and the
  Explorer, subject to the free-text policy and the secret guard (`explorer build
  --condition-values exclude` opts out; MAPSET literals stay unexported in the Explorer); a
  called service's declared outputs are possible sources only, and calls between a definition
  and a decision are listed as a caveat; the owner checks the assumed rules on IS 10.15; AI
  descriptions return structured items that reference decision, case and call ids, the tool
  writes condition text, and answers are checked against the facts.
- A step after a BRANCH never inherits that BRANCH's conditions. "Comes from" wording requires
  exactly one observed origin on every path and no call in between; nothing is concluded from
  similar field names. A definition replaces earlier ones only when it certainly writes the
  field (`flow_lineage.py`); copies from a possibly absent field or one list element,
  transformer outputs, overwrite-off sets, declared callee outputs, `clearPipeline` (its
  `preserve` list may come from the pipeline) and lines with uninterpreted attributes keep the
  earlier ones possible.
- Scenarios (`flow_scenarios.py`, the `### Scenarios` part of the Decisions section, computed
  for `--verbose` pages only) combine
  decisions only along data dependencies (an origin of a later decision's field runs only in
  some cases of an earlier one, or it carries a response of a call there), one table per chain
  of at most 4 decisions and at most 32 scenarios, then a "cut short" marker; independent
  decisions and decisions inside loops are never combined. Each scenario re-walks the lineage
  with its outcomes fixed (`compute_flow_lineage(..., only=, choices=)`), groups cases that
  leave the same origins further on, and includes a missing switch failing the BRANCH (S31),
  LOOPs failing on a missing array (S29) and EXIT `$flow` FAILURE (S33); a decision some paths
  may skip also gets "not reached". An outcome is ruled out only when a unique observed included
  literal (no surrounding blanks) differs from a value label; never by a match (labels are
  trimmed when parsed), patterns, expressions, withheld labels or hidden literals.
- Description files show how the flow runs under `### How it runs` in the facts block
  (refreshed on every run, not part of the facts hash); see "FLOW text for readers".
- Stage 7 (`flow_writes.py`, `flow_callers.py`), conservative facts across services:
  - Write summaries (`compute_pipeline_writes`, bottom-up over `callgraph.summary_order`): the
    pipeline fields a fully analysed FLOW or Java service may write or drop, with its invoked
    callees' (transformers are isolated, S18, and not callees). A platform call (its outputs
    are not catalogued), a service outside the packages, a dynamic call, a cycle, a computed
    or nested Java access, an opaque or partly analysed service or a duplicate name makes it
    "unknown". Lineage (`writes=`) only drops a call from "calls in between" when its summary
    proves it cannot change the field, also through a shared document (S39); it never adds
    an origin. Pages, scenarios, description
    facts and the Explorer use the same summaries.
  - Decision inputs: fields a decision tests that the service does not set before it on some
    path. For each direct caller (at most 50, FLOW only), a separate lineage walk with
    `probes=` reads the field just before each call, after its input map: one literal, set or
    copied otherwise, or passed through. The one conclusion: a single observed literal (no
    surrounding blanks) reaching the call on every path, no call in between that may change
    it, and a switch-mode decision outside a loop that compares the field as it arrives with
    value, empty, `$null` or `$default` cases only, leaves only the matching case, `$default`
    or none (S1, S2, S6, S7). Never from patterns, expressions, withheld labels or loops; no
    transitive composition. `--verbose` service pages show "What its callers pass" and the
    decision inputs; nothing is stored.
- Stage 6 (Explorer, `explorer/flow.py`): a FLOW service with decisions, EXITs or TRY/CATCH
  gets `ServiceDetail.flow` (counts) and a lazy `flows/<id>.json` (`FlowView`): the steps in
  plain words (at most 1,500 steps and 120,000 bytes, then "and N more") and where the tested
  fields may come from. Since 2026-12-23 it holds no ids, certainty, decision tables or
  scenarios. Python computes and words everything through `render.flow_outline`
  (`literals=False`: MAPSET literals are never exported); every text passes `TextGuard` as prose.
  `explorer build --condition-values exclude` (`Disclosure.conditionValues`) shows every case
  label as withheld from the same facts and strips case labels from step names. The app
  (`ConditionalFlowSection`) renders nested lists and `<details>`, never links inside a
  `<summary>`, and fetches the file only when opened.
- Stage 5 (`analysis.v12`): BRANCH cases carry `case_kind` (default, null, blank, pattern,
  text) and label expressions `condition_refs`, both read from the raw label before the
  free-text policy, so `$null`, blank and withheld labels stay distinct in every mode (a
  withheld label is `CaseCondition.withheld`, never compared, never read as blank or `$null`,
  never used to rule out an outcome). `condition_refs` are field paths, kept in every mode
  like SWITCH paths and mapping endpoints (the secret guard covers values, not field names).
  EXIT `FROM` labels (`exit_label`) and `FAILURE-MESSAGE` (`failure_message`) go through the
  policy with the secret guard first and are never kept raw (not in `attributes` either);
  only `$flow`, `$parent`, `$loop` and `$iteration` stay raw in `exit_from`. The parser
  resolves a label EXIT to `exit_target_id` from the raw labels. Include-mode output is
  unchanged except for secret-like EXIT labels and messages, which are now withheld.
- Stage 4 (`flow_answers.py`, describe prompt v4): for FLOW services the prompt carries ids in
  the pseudo-code (`render_pseudocode(..., logic=)`: `[D1]`, `[D1.c2]`, `[C3]`, `[E1]`) and a
  decisions block; detailed-flow items are `{text, decision, case, calls}` (`calls` holds call
  and EXIT ids; `flow_item` reads ids by shape, R2 also places EXITs); the tool writes the
  case condition in front of the text (stored as plain strings) and checks R1-R8 (`standard`
  R1-R3, `thorough`/`deep` all; the rest only counted; R1 accepts a decision and a case of
  another one when one lies inside the other, owner decision 2026-12-28; R8 is the order of the
  steps, using `CallContext.order`; cached answers are checked again) within the one corrective retry
  (`thorough` adds one request when only the flow is still wrong); `--keep-unverified` marks
  `unverified_flow`. New drafts use `facts_basis: 2` (pseudo-code facts plus `logic_json`,
  behaviour only, never a rule status); files without the key stay on basis 1 and carry
  `next=` in their facts marker for `approve --upgrade-basis`, which never moves an approved
  file whose facts changed (`upgrade_blocker`); nothing moves silently. Model-written ids are
  normalised and echoed in corrections or `unverified_flow` only in the shape of an id.
- The pseudo-code the model sees (every detail level, with notes and comments) and the facts
  hash of description files are frozen for the samples and a builder-made service by
  `tests/unit/test_flow_facts_golden.py`; change them only on purpose.
- Plan: stage 0 foundations; 1 call conditions and a Decisions section; 2 decision-variable
  lineage; 3 scenarios; 4 AI prompt and structured validation; 5 disclosure hardening
  (`analysis.v12`); 6 Explorer conditional flow; 7 conservative cross-service facts.

## FLOW text for readers (owner decision, 2026-12-23)

- The ids of the control model (`D1`, `D1.c2`, `C3`, `E1`) are a language between the tool and
  the model. They stand in the `describe` prompt, in the model's answer and in the checks, and
  never in what a reader sees: description files, default service pages, the Explorer. Do not
  bring them back there. The one exception is the technical `## Decisions` section of
  `--verbose` pages, which also cites rules and certainty.
- `render/flow_outline.py` is the one reader's view: the steps in the order they run, in plain
  words, with their conditions as written, then where the tested values may come from. Service
  pages (`## How It Runs`, default and verbose), the facts block and the Explorer all use it,
  so they say the same.
- In a description the tool writes conditions in words (`flow_answers.item_texts`) and replaces
  an id the model copied into its text by the name it stands for (`name_ids`).
  `service_docs.without_flow_ids` drops the `(D1)` older drafts carry: in unedited drafts on
  the next `describe`, without the model; elsewhere only when they are shown.
- Large services: a FLOW service with more than 20 calls that matter (`flow_parts.LARGE_CALLS`),
  or whose steps would be cut to fit the prompt, is described in parts, except with `brief`.
  `flow_parts.split_steps` cuts between steps, never right after a heading; `describe_parts`
  asks once per part and once for the whole, and the file has `### Part N` headings under
  `## Detailed flow`. Each part passes the same checks, limited to its own ids. A rejected part
  is written by the tool and says so; a provider failure stops the service, and the accepted
  parts stay in the cache.
- Being described in parts changes nothing for other services: their prompts, cache keys and
  facts hashes do not depend on it.
- A UML-like diagram of a flow is a later add-on, only when the owner asks for it: drawn from
  the facts, not by the model.

## Glossary and entry points (owner decisions, 2026-12-22 and 2026-12-23)

- Glossary (`--glossary FILE` for `describe`, `entrypoints`, `overview`; example in
  `examples/glossary.yml`): the owner's meanings of abbreviations and domain names. A prompt
  gets only the terms that occur in its facts (at most 40); without one it is unchanged.
  Meanings are context for wording, never facts, and not part of any facts hash. A draft
  records `glossary_hash`; a run with a glossary writes unedited drafts again when it differs.
- Entry points (`wm-doc entrypoints`): one description per trigger and per service that
  something exposes (a legacy REST v1 handler, a REST or SOAP descriptor or another artifact
  naming it, `processes.yml`) or that the owner declares. It says what comes in, what happens in
  order across every service the work passes through, the decisions, the systems touched and
  what happens on a failure. A service that merely has no caller is not an entry point.
- Declared entry points (`entryPoints` in the configuration): `packages`, `services` and
  `exclude` patterns with `*`, matched without case. A package pattern takes the FLOW services
  of those packages that no analysed service calls and no trigger starts; a service pattern
  takes any FLOW or Java service it matches. This is the owner's statement, not a fact read
  from a name, and pages say so. It is not part of the analysis or its cache key.
- The facts are computed on demand (`entrypoints.EntryPointReader`), never stored in
  `analysis.json`. The site (`entry-points.md`, `entry-points/`) and the Explorer
  (`data/entries/`) show them with or without a model-written text.

## Length of descriptions (owner decision, 2026-12-28)

- One prompt and one answer of fixed length made the descriptions of large entry points general,
  so `entrypoints --length short|auto|long` exists. The tool, not the model, decides in `auto`:
  above `entry_tree.CHAPTER_CALLS` (12) calls the text is written in chapters.
- The call tree is read breadth first up to `CALL_BUDGET` (144) calls. What does not fit is
  counted in the facts and said in the text, never dropped silently. The same holds for the steps
  of a short text (`step_range`, "... and N more step(s)").
- A long text: Purpose and What comes in are short; What happens has one line per chapter, put
  together by the tool; Detailed flow has `### Part N` chapters with the decisions taken there;
  no `## Decisions` section. The first sentence of Purpose must stand on its own
  (`purpose_line`).
- The model gets one question per chapter and one for the whole. A call its text does not name is
  added by the tool; a short name counts only when it is the only one in the chapter. A refused
  chapter is written from the facts and says so; when all are refused, nothing is written.
- The file records `length: long` (or `short` when asked for). A run without the option keeps the
  length of the file; an existing draft changes its length only when it is written again. Then
  chapters written by the tool do not count against the new text: a short one has none to compare.
  `entrypoint_docs.facts_behind` is the one place that says which facts a file is about: the hash
  of a long text covers the deeper facts, that of a short text is unchanged.
- `describe --length`: `auto` (the default for a text without a recorded length) and `long` are
  the same, see "Complete service descriptions"; `short` keeps the earlier prompts, frozen in
  `tests/fixtures/test_describe_parts.py`.
- The checks cover names, values and decision numbers, not the meaning of a sentence.

## Complete service descriptions (owner decision, 2026-12-28)

- What a service calls, in which context, and what that service does are part of its
  documentation; nothing is left out of it. `render/called_markdown.py` writes the list "What it
  calls" into the facts block (without the model, on every run) and under `## Calls` of a service
  page. The wording comes from the called services' descriptions, so it is not part of the facts
  hash; a description that failed the checks is never repeated there or in a prompt (`usable`).
- A detailed flow that only leaves out calls (R3) or decisions (R4) after the retries is completed
  by the tool (`flow_answers.complete_items`), never refused for it. The completed answer must
  pass every check a model's answer passes. An answer that says something wrong stays refused.
- The number of detailed-flow items is not capped when an answer is read, and an item always
  names the services it is about (`with_services`, after the cut to `describe.fieldLimits`).
- With `auto` and `long` the prompt asks what each called service does for this one and carries
  the Purpose and data effects of their descriptions (`called_block`) in the room the facts
  leave. No step or mapping is ever cut for them, and the block says how many did not fit.

## Writing descriptions again (owner decision, 2026-12-23)

- Most descriptions stay drafts, because nobody reviews them. So the automatic checks are what
  protects a text, and the same rules hold for services, entry points and overviews.
  `refresh.py` is the one place that decides (`draft_need`); `describer.py` and `drafting.py`
  only follow it.
- A normal run asks the model only for a missing description, changed facts, a draft that did
  not pass the checks, or other glossary meanings. Another model, detail level, prompt,
  instructions or wm-doc version never start a rewrite by themselves; the run reports how many
  drafts are older (`is_older`: `model`, `detail` and `written_with` in the front matter).
- Wider runs, at most one at a time: `--update-drafts` (only older drafts, cached answers
  count), `--regenerate` (a clean generation: every unedited draft with new answers, once per
  `generation_id`, so the same command continues an interrupted run, also between the parts of a
  large service) and `--redo-drafts` (all unedited drafts, cache allowed). Approved and edited
  texts are never rewritten by any of them.
- A refused question is remembered next to the answer cache (`<key>.refused.json`) and not asked
  again until the prompt, model, detail level or `checks_version` changes, or `--refresh` is
  given. `--keep-unverified` asks again once when there is no draft that passed. Never store what
  the refused answer said, not even its invented names.
- A draft that passed the checks is never replaced by an answer that did not while its facts are
  unchanged, whatever the options (`is_good`; outcome `KEPT`, `kept_against` in the front matter
  so that this recipe does not make it "older" again). Nor is the text of a large service by one
  with more parts written by the tool (`ServiceDoc.tool_parts`).
- A text older than its facts says so: `DocState.DRAFT_STALE` and `EDITED_STALE` in `status` and
  the catalogue, a notice in the file and on the page, `factsChanged` in the Explorer.
- `_rejected.json` in the descriptions folder lists what is left without a good text because its
  answer was refused: reason, model, detail and recipe. `status` shows it, and `--rejected`
  selects exactly these, the marked drafts and large services with parts written by the tool,
  for a run with a stronger model.
- `--dry-run` counts what would be written and why, never asks the model and writes no file; it
  works without the model server, then without recognising cached answers.
- `make docs`, `docs-preview`, `docs-update`, `docs-regenerate` and `docs-rejected` run the three
  commands in their order for `PACKAGE=` or `ALL=1`.

## Out of scope without explicit owner approval

Semantic parsers for REST/SOAP descriptor details beyond service references, other adapter
types' configuration (and JDBC templates other than DynamicSQL/CustomSQL beyond their identity), native BPM process models, runtime simulation, Java execution,
compilation or class loading, broad Java external-effect classification, non-Ollama or cloud model
providers, RAG or arbitrary external documents, a prompt editing UI (beyond the approved
`--instructions` file), fine-tuning, snapshot diffing,
Mermaid, JavaScript graph viewers or static-site frameworks other than the explorer, ZIP
publishing, a backend or database for the explorer.

## Important constraints

- Never execute code from analyzed packages.
- Never modify analyzed packages. Designer comment text is exported to files only.
- Parse XML with the secure parser in `wm_doc.xmlsafe` (no DTD in any encoding: checked on
  the bytes and again on the parsed document).
- Keep XML parser diagnostics disclosure-safe: findings use relative `SourceReference.path` for
  location and must not repeat absolute local paths in messages.
- Treat unknown, malformed, unsupported, or backup files as explicit findings or inventory entries.
- Keep JSON, Markdown, DOT and description-file outputs deterministic.
- Keep SVG/PNG as derived publishing artifacts; do not make them inputs to analysis. Normalize
  Graphviz SVG output, reject malformed or unsafe SVG/PNG output, and never serialize absolute
  Graphviz executable paths or raw Graphviz diagnostics containing secret-like values.
- Managed output cleanup is limited to generated root files and generated directories; unrelated
  output-root files must be preserved and symlinks unlinked rather than traversed.
- Every command that writes files checks each path it writes to with
  `output_cleanup.check_outside_packages` before any work: a path that is, lies inside, or
  contains the analysed packages folder is refused (`OUTPUT_INSIDE_PACKAGES`,
  `PACKAGES_INSIDE_OUTPUT`), compared after resolving links and without case on Windows.
- Keep cleanup, provider and Graphviz diagnostics bounded, relative/path-scrubbed, and redacted for
  key names such as `password`, `passwd`, `token`, `access_token`, `api-key`, and bearer values.
- Do not expose secret values from package files. `secret_guard.py` is the one rule set for
  this: names (any part containing a secret term, e.g. `pwd`, `apiKey`, `Authorization`,
  `haslo` / `hasło`, or a short part such as `pw`), SQL `IDENTIFIED BY`, free text (secret terms, not short words), diagnostic keys (the
  key must hold the secret: `tokenValue` yes, `passwordPolicy` no) and value shapes (secret
  `key=value`, Authorization/bearer, Basic credentials, JWT, private keys, URL user info),
  all in linear time. A pair whose value is only a parameter (`?`, `:name`, `${name}`) is no
  secret. The analysis, the disclosure scan and the diagnostics all use it;
  changing it bumps `SECRET_GUARD_STRATEGY_VERSION`, which also invalidates the analysis cache.
- Never persist raw prompts, raw model responses, provider URLs, auth material, chain-of-thought,
  or invalid model output (except the marked unverified drafts above, kept on request). A
  server token is read from the environment variable named by
  `--api-key-env`, never from a flag, and is only sent over https or to loopback.
- Developer `<COMMENT>` text from `flow.xml` is used in prompts only, through the free-text policy,
  and is not added to `analysis.json`.
- Do not serialize complete Java bodies, decoded `java.frag` bodies, raw token streams, arbitrary
  Java string literals, absolute local paths, or wrapper-only source coordinates.
