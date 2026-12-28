# WmDocGen Explorer (M13 PoC)

The explorer is a static web app over the analysis: search every service, package and database
table (who writes `ORDERS`?), open a service to see what it does (its reviewed description),
its signature, calls, callers, entry points, the data and systems it touches and its adapter
configuration, and follow calls from service to service. Each call shows what the called service
is for, from its description, and how far that text was reviewed. Every section says where its content comes from: static analysis, the
adapter configuration, or an AI description and its review state. Python builds the data;
the prebuilt app ships inside the Python package, so users need no Node.js. There is no
backend, database or connection to Integration Server.

Each service page also has a **call graph**: the service with its callers on the left and
callees on the right.

- Depth 1 to 4 means what `analyze --dependency-depth` means. You can show callers, callees or
  both, and switch built-in services on or off.
- The graph never shows the whole server. A node limit (50, 150 or 300) applies, and at most
  25 new neighbours are shown per service; the rest become one "+N more" node (also a button
  under the graph), which opens the full list. The `+` button on a service opens its next
  level; `−` closes it.
- "Show as list" gives the same neighbourhood as nested lists of links, for keyboard and
  screen-reader use.
- The settings live in the URL (`depth`, `dir`, `builtins`, `limit`, `view`), so Back restores
  them and a link can be shared.

**Entry points** (`#/e`) are where to start reading: every trigger, REST or SOAP endpoint,
declared process start and service that `entryPoints` in the configuration declares, with what it listens to or how it is exposed. Each has a page
(`#/e/<name>`) with its description and the facts behind it: what comes in, what runs in which
order and under which conditions, the decisions, the data and systems touched, and what happens
on an error. Search finds them by name, queue, topic or path.

The home page shows the server overview (when an approved one exists), counts, a link to the
entry points, how much was analysed and described, every package, and the packages left out of
the analysis.
A package page shows its overview, its services (filter by name or type), its triggers and
endpoints, the services reached from outside (services that work reaches from outside the package, and from where), the packages it
calls into and is called from, and the data and systems its own services touch.

## Using it

```bash
# Safe demo on generated (synthetic) packages and descriptions in every review state:
# nothing from your server is used.
wm-doc explorer demo -o out/explorer-demo
wm-doc explorer serve out/explorer-demo          # then open http://127.0.0.1:8765/

# Your own packages (internal: the app shows "do not share").
wm-doc explorer build C:/GIt/ESB -o out/explorer --docs-dir service-docs
wm-doc explorer serve out/explorer
```

- `build` takes the same package-selection, `--config`, `--processes-file`,
  `--external-systems` and `--platform-services` options as `analyze`, and reuses the analysis
  cache.
- `--descriptions approved` (default) shows reviewed descriptions, warning when the facts
  changed since approval; `all` also shows unreviewed drafts; `none` shows none. Designer
  comments and Notes are never shown.
- `--condition-values include` (default) shows branch condition values (case labels, under the
  free-text policy) in the conditional flow, as the service pages do; `exclude` shows every
  condition as withheld (the facts stay the same) and drops case labels from step names. It
  covers the facts of entry-point pages too. Description text is not changed by it: a
  description may name case values, so also choose what `--descriptions` shows.
- The output folder must be outside the packages folder; analysed packages are never written.
- Browsers do not load the app from `file://`, so serve the folder: `wm-doc explorer serve`
  (loopback only by default) or any static web server. On a loopback address `serve` answers
  only requests addressed to `localhost`, `127.0.0.1` or `[::1]` (other Host headers get 421),
  so another web site cannot read the data through DNS rebinding; hidden files are refused
  also when the path is URL-encoded (`%2E`).

## Data contract `wm-doc-explorer.v1`

The app reads only these files, never `analysis.json`:

| File | Content |
| --- | --- |
| `data/manifest.json` | contract version, generator, dataset kind and label, disclosure settings, counts, content digest |
| `data/search.json` | every service (ID, name, package, kind, analysis level, description state, purpose line), package, entry point (name, kind, what it listens to, description state, purpose line), and database table with the JDBC adapter services that read or write it |
| `data/graph.json` | every call as `[from, to, relation, count]` between services (indexes into `services`, in `search.json` order) and other targets (built-in, outside, unresolved, dynamic); loaded on the first graph view |
| `data/overview.json` | the server overview description and the packages left out of the analysis |
| `data/packages/<id>.json` | one package: services, entry points, calls into and from other packages, own data effects, overview |
| `data/entries/<id>.json` | one trigger or exposed service: its description (a long one has `detailedFlow` with a part per chapter, folded away in the app) and the facts of its entry-point page as sections of lines with a depth (`wm_doc.entrypoints`) |
| `data/services/<id>.json` | one service: identity, analysis coverage and findings, source path, signature, calls with status and evidence, callers, entry points, data effects (with how each is known), document types used, adapter configuration, description, and `flow` (counts) when a conditional flow exists |
| `data/flows/<id>.json` | how a FLOW service with decisions, EXITs or TRY/CATCH runs: nested steps in plain words, in order, and where the values it decides on may come from; no ids of the analysis; loaded when the reader opens the section |

- Models: `src/wm_doc/explorer/contract.py`. JSON Schema:
  `docs/contracts/explorer.v1.schema.json` (`uv run python -m wm_doc.explorer.contract`).
  TypeScript types are generated from the schema (`npm run gen:contract`).
- IDs are 16 hex characters of a sha256 of the package and name: names differing only in
  case would collide as Windows file names. The app looks names up in `search.json` and only
  ever fetches by ID.
- Analysis levels: `full`, `partial`, `configuration` (a JDBC adapter service whose
  configuration and SQL were decoded; it has no steps), `configuration-part` (a JDBC adapter
  service of which only the template, connection and tables are known: another template, or a
  value read in part) and `opaque` (any other service type: not analysed).
- Tables (`search.json`, route `#/t/<TABLE>`): names in upper case, with the schema when the
  SQL writes one, so `ORDERS` and `SALES.ORDERS` are two entries. Only what JDBC adapter
  services use directly is listed; a table whose schema is a `${name}` substitution is not,
  and neither are tables used by Java code or `pub.db` services. The page says so.
- Call status: `resolved` (an analysed service), `platform` (`pub.*`/`wm.*`), `outside` (a
  service name not among the analysed packages), `unresolved`, `dynamic` (target computed at
  run time) and `unsupported`. The classification is shared with focused publication
  (`wm_doc/call_targets.py`).
- Output is deterministic: sorted keys, compact JSON, no timestamps or absolute paths.
- The graph walk in the app uses only edges from `graph.json`; it never matches names. A
  test checks it reaches exactly the services focused publication reaches for the same
  service and depth (`explorer-ui/src/domain/graph-fixture.json`, generated by
  `tests/fixtures/test_explorer_graph.py`; regenerate with
  `WM_DOC_UPDATE_FIXTURES=1 uv run pytest tests/fixtures/test_explorer_graph.py`).
  Dynamic and unsupported calls get one target node per calling service, so they never
  look like a hub.
- Excluded: literal values, designer comments, Notes, the facts block, headings people added
  to a description, connection properties, absolute paths, EXIT failure messages, and SQL
  other than the template of a decoded JDBC adapter service (below). A data
  effect known from a literal (for example the URL of an HTTP call) shows `(literal, not
  exported)` in place of the value; mapped pipeline paths are kept. In the conditional flow a
  field set by a MAPSET reads "set to a literal (literal, not exported)" and a scenario ruled
  out by a literal never names it. Branch condition values are the one exception to the
  literal rule (owner decision): shown unless `--condition-values exclude`.
- JDBC adapter services (owner decision, M15 extension): `adapter.decoding` and
  `adapter.jdbc` (`JdbcInfo`) of a decoded DynamicSQL or CustomSQL service carry the SQL
  template (`sql`, with `sqlState` included, withheld, excluded or absent), the statement,
  tables with read or write access, bind parameters with the column each meets, `${name}`
  substitutions, result fields, maximum rows and query timeout, how completely the SQL was read
  (`readStatus`, `notes`), and the findings, each marked fact, inferred, potential risk,
  unknown at run time or not read by wm-doc (`jdbc_facts`, including what direct callers pass;
  a literal a caller sets shows `(literal, not exported)`). `keyFindings` are the risks and
  unread parts, one per kind, shown under the description. `conditions` are the values written
  in the SQL and are exported only together with it. The SQL is exported only when the analysis kept it under the free-text
  policy (the secret guard first) and it passes the disclosure scan (`TextGuard.sql`, line
  breaks kept, at most 100,000 characters); otherwise it is withheld and counted.
  `wm-doc explorer build --sql exclude` leaves every SQL text out (`Disclosure.sql`) and keeps
  the tables, parameters and findings. The app shows the SQL as plain text in a `<pre>`; other
  templates show "decoded, not interpreted". `hypotheses` names unconfirmed binary readings.
- "How it runs" (`src/wm_doc/explorer/flow.py`) is the view of the "How It Runs" section of a
  service page (`render/flow_outline.py`, from `flow_logic` and `flow_lineage`), computed and
  worded in Python; the app only shows it. Fixed values a service sets are never named.
  Limits: 1,500 steps and 120,000 bytes of steps, then "and N more"; a slow test keeps a flow
  file under 200 KB. Decisions with ids, rules, certainty and scenarios are on `--verbose`
  service pages only.
- The detailed flow of a large service has parts (`DescriptionSection.parts`), each with a
  heading, a summary and its steps.
- Text is a list of plain segments (`text`, or `code` with the ID of the analysed service it
  names exactly); it is never HTML or Markdown. Model and human text (descriptions, finding
  messages, purpose lines) passes the disclosure scan; text that fails it is withheld and
  counted in `manifest.disclosure.withheldStrings`.
- Description states match `wm-doc status`: approved, stale (approved, facts changed),
  draft, edited. Only the Purpose, Usage, What it does to data, Main steps, Detailed flow and
  Error handling sections are exported, and the sections the tool writes for overviews and entry
  points. `factsMismatch` marks a draft kept although it does not match the facts, `factsChanged` a
  text older than its facts.
- Optional fields and vocabulary values may be added within v1; removing or renaming anything
  is v2. The app shows an
  error page for another contract version.

## Scale

Measured on synthetic packages of about 7,300 services and 9,600 document types (the size
of the production server), after analysis. The budgets are checks for developers (`uv run
pytest -m slow`), never limits on an export: the size budget is an average per service, so a
larger server is not over it, and every synthetic service has a TRY/CATCH, so each gets a flow
file (a near worst case). A single flow file stays under 200 KB.

| What | Measured | Budget |
| --- | --- | --- |
| Export (facts, build, write, conditional flows) | about 22 s | 30 s |
| Memory for the export | about 290 MB | 300 MB |
| All data files | 42 MB, 5.7 KB per service (flow files about 17 MB of it) | 8 KB per service on average |
| `search.json` / `graph.json` | 1.1 MB / 0.7 MB | 2 MB each |
| JavaScript (compressed) | 110 KB, plus 77 KB for the graph on service pages | 250 KB |

In the browser at that size (`npm run e2e:scale`, Chromium, served by `wm-doc explorer serve`
without compression):

| What | Measured | Budget |
| --- | --- | --- |
| Data and code loaded at start | 1.5 MB | 3 MB |
| Search usable after opening the page | about 1.1 s | 1.5 s |
| Search per keystroke, input to painted frame (95th percentile) | about 30 ms | 100 ms |
| Opening a service from search | about 150 ms | 300 ms |
| Call graph of a service with 7,300 callers | under 1 s, 28 nodes | 2 s |

Analysis itself is not part of these numbers: it takes minutes on a fresh run and is cached
afterwards.

## Security

- Every string is rendered as text by React; there is no HTML or Markdown rendering path, and
  lint rules forbid `dangerouslySetInnerHTML`, `innerHTML`, `eval` and script URLs.
- `index.html` carries a Content Security Policy (`script-src 'self'`, `connect-src 'self'`,
  no inline scripts); `explorer serve` also sends it as a header with `nosniff`.
- The app loads nothing from the internet (checked by tests).

## Developing the app

The app lives in `explorer-ui/` (React, TypeScript, Vite). Node.js 22 or later is needed only
here.

```bash
cd explorer-ui
npm ci --ignore-scripts
npm run check        # contract types, formatting, type check, lint, unit tests
npm run build        # writes src/wm_doc/explorer/app (committed)
npx playwright install chromium
npm run e2e          # builds a demo with wm-doc and runs the browser tests (incl. axe)
npm run e2e:scale    # browser budgets on ~7,300 synthetic services (first run: minutes)
```

For live development, build demo data once (`uv run wm-doc explorer demo -o
out/explorer-dev`) and run `npm run dev`.

After changing `explorer-ui/src`, run `npm run build` and commit the regenerated
`src/wm_doc/explorer/app` with the change; the build is reproducible, so an unchanged source
gives an unchanged bundle.
