# wm-doc

`wm-doc` documents webMethods Integration Server packages (built against 10.15) by reading the
package files offline. It never connects to Integration Server, never runs package code and
never changes the packages.

It produces two things:

- **A technical documentation site** (`wm-doc analyze`): one Markdown page per package,
  service and document type, dependency graphs, an index, and for every service a summary, its
  signature, every call (FLOW steps, transformers and Java), who calls it, which entry points
  reach it, and which data objects and systems it touches. Each package page lists the
  package's entry points, services, data and systems, and the packages it calls.
- **One reviewed description file per service** (`wm-doc describe`): a short text drafted by a
  local language model from the facts above, saying what the service is for, who uses it, what
  it does to which data and where, its main steps and error handling, plus a plain-text comment
  ready to paste into the service's Comments field in Designer. You review, edit and approve
  these files; approved text is never overwritten.
- **One description per entry point** (`wm-doc entrypoints`): for each trigger and REST or SOAP
  endpoint, what comes in, what runs in which order, which decisions are taken, which systems
  are touched and what happens on an error. This is the place to start reading a server.
- **Package and server overviews** (`wm-doc overview`): the same kind of reviewed file for each
  package and for the whole server, drafted from the package facts and the services' Purpose
  lines.

The model only words facts the tool has already established. Every name in its answer must
appear in those facts, or the answer is rejected.

## Install

Python 3.12+ and [`uv`](https://docs.astral.sh/uv/):

```powershell
uv sync
uv run wm-doc --help
```

Graphviz (`dot`) is optional and only needed for `--render-graphs`. An Ollama server is needed
only for `describe`, `entrypoints` and `overview`.

## Short commands with `make`

The `Makefile` wraps the commands of this page, with your paths, model and options read from a
`.env` file, so they need not be typed each time. On Windows install GNU Make once and open a
new terminal:

```powershell
winget install ezwinports.make
```

Then create `.env`, fill in at least `PACKAGES` and `MODEL`, and list the commands:

```powershell
make env
make
```

```powershell
make stats
make describe PACKAGE=OrdersCore
make entrypoints PACKAGE=OrdersCore
make approve SERVICE=orders.api:createOrder
make explorer
```

`make docs PACKAGE=OrdersCore` (or `ALL=1`) runs `describe`, `entrypoints` and `overview` in one
go; see [Running it again](#running-it-again) for the other `docs` commands.

A value on the command line replaces the one in `.env` for that command, and `ARGS` adds any
other option: `make describe PACKAGE=OrdersCore DETAIL=thorough ARGS="--with-callees"`. Every
command is printed before it runs. `make approve` takes only names typed with it, never the
`PACKAGE` of `.env`. Git ignores `.env` and `service-docs/`; `.env.example` documents every
setting.

## Documenting a server, step by step

Point the commands at the server's `packages` directory, or a copy of it.

1. **See what is there.** `stats` prints counts and names (no code or values): packages, services
   by kind, disabled FLOW steps, artifact types, FLOW elements the parser does not interpret
   yet, every platform service missing from the catalog, calls leaving the analysed packages
   (and whether their targets exist in the folder as something other than a service), and the
   largest services.

   ```powershell
   wm-doc stats D:\IntegrationServer\instances\default\packages --output stats.md
   ```

   Product packages (`Wm*`), `Default` and packages marked `system_package=yes` are skipped by
   default; see `--include-package`, `--exclude-package`, `--all-packages` or a config file
   (`examples/wm-doc.yml`).

   The first run analyses every package, which takes minutes on a large server. Later runs of
   any command reuse that analysis while no package file has changed (about a second); see
   [Analysis cache](#analysis-cache).

2. **Declare what the code calls but does not contain.** Copy `examples/external-systems.yml`
   and map namespace patterns from the stats report to system names. Optionally list your
   business processes in `processes.yml` (see `docs/format-behavior.md`).

   Platform services (`pub.*`, `wm.*` from WmPublic, WmART, WmJDBCAdapter, ...) are described
   by a catalog shipped with the tool (`src/wm_doc/data/platform_services.yml`, about 660
   services: every service in the Integration Server 10.15 Built-In Services Reference, plus the
   WmJDBCAdapter, EDI and `wm.server.*` services seen in real packages). If `stats` lists some as missing, describe them in your own file (see
   `examples/platform-services.yml`) and pass it with `--platform-services` to `stats`,
   `analyze`, `describe`, `entrypoints`, `overview` and `status`. A changed description changes
   the facts: unapproved drafts are redrafted, and approved ones show as "approved, facts
   changed".

   **Explain your abbreviations.** The model cannot know what `KRS`, `polNo` or `SARA` mean in
   your names. Copy `examples/glossary.yml` to `glossary.yml` (Git ignores it), write one
   `TERM: meaning` per line, and pass it with `--glossary` to `describe`, `entrypoints` and
   `overview` (or set `GLOSSARY` in `.env`). Each prompt gets only the terms that occur in the
   names it is about, at most 40, so the file may be long; a prompt in which no term occurs is
   exactly the prompt without a glossary. A meaning explains a word, it is not a fact: approved
   descriptions never become outdated when the glossary changes, while unedited drafts whose
   terms changed are written again on the next run with `--glossary`.

3. **Check the model server.**

   ```powershell
   $env:OLLAMA_API_KEY = "<token>"   # only for a server behind an authenticating proxy
   wm-doc provider-probe --url https://server/ollama --api-key-env OLLAMA_API_KEY --allow-remote-provider --model qwen3.8:27b
   ```

   It reports whether the proxy forwards Ollama's native API or only the OpenAI-compatible
   `/v1` API, the model's context length, and the exact flags to use.

4. **Describe a pilot package.**

   ```powershell
   wm-doc describe D:\...\packages --package OrdersCore --with-callees --model qwen3.8:27b --docs-dir service-docs --external-systems external-systems.yml
   ```

   Besides a short list of main steps, each description has a detailed flow: every call in
   order, the system or table behind it, which inputs it gets and where they come from, and
   what it returns to later steps (from the outputs the called service declares). Naming the
   systems behind other namespaces in `external-systems.yml` makes this flow say which
   application each call goes to.

   For FLOW services the model sees the BRANCH decisions, their cases and the calls with ids
   (`D1`, `D1.c2`, `C3`), and returns each detailed-flow item with the ids it is about. These
   ids are only a language between the tool and the model: with them the tool can check the
   answer, and none of them is written to a description. The tool writes the condition in
   front of the item in words ("When `/request/status` is `ACTIVE`: ..."), so a condition is
   never paraphrased, and checks the items against the facts before the answer is accepted: every
   id exists, a case and a decision named together belong together (one may lie inside the other),
   each call sits in the case it runs in, and every call that matters is listed (all levels with a
   detailed flow). `thorough` and `deep` also
   reject values that are not in the facts, "always" for a call that runs only under a
   condition, a decision that chooses calls but has no item, an item that names a call which
   runs only in another case, and items out of the order the steps run (cases of one BRANCH
   and the transformers of one MAP may come in any order). A failed check shares the one
   corrective retry; a cached answer is checked again before it is reused.

   A large FLOW service (more than 20 calls that matter, or one whose steps would not fit the
   context window) is described in parts. The tool cuts the flow where the flow itself has a
   boundary, asks about one part at a time (each prompt also says what the earlier parts do
   and what their calls returned), and then asks once for the purpose, main steps and error
   handling of the whole, from the described parts. The file reads as one text: its detailed
   flow has a heading and a short summary per part. A part whose answer fails the checks is
   written by the tool from the FLOW and says so, so it does not cost the others. Such a
   service takes one request per part plus one; every accepted part is cached, so an
   interrupted run continues with the next part. `brief` has no detailed flow and never uses
   parts.

   Nothing a service calls is left out of its description:

   - The facts block lists every called service under "What it calls": when it is called, what
     it does (from its own description, else from the analysis), what is passed to it and which
     outputs it declares. The tool writes this list on every run, without the model.
   - A call or decision the model still leaves out after the retry is added to the detailed flow
     by the tool, where it runs, with its condition and what the called service does. The run
     reports how many answers were completed. Only an answer that says something wrong is refused.
   - `--length` says how much the model writes about the calls:

   | `--length` | Calls in the detailed flow | A part of a large service |
   | --- | --- | --- |
   | `auto` (a new text), `long` | what each called service does and what it is needed for; the model reads the Purpose and data effects of their descriptions, as far as the prompt has room | a paragraph |
   | `short` | which service is called and which data goes in and out | one or two sentences |

   Without the option an existing text keeps the length its file records. `brief` ignores it.
   Describe the called services too (`--with-callees`), or there is nothing to explain them with.

   Drafts written before this keep their text (old ids are removed from it without asking the
   model); `--update-drafts` writes them again, large services then in parts.

   How much is written, and how long it takes:

   | `--detail` | What you get | Time per service |
   | --- | --- | --- |
   | `brief` | purpose, usage, data, main steps, error handling | shortest (about half) |
   | `standard` (default) | the above plus the detailed flow | baseline |
   | `thorough` | standard, with all detailed-flow checks; when only the detailed flow is still wrong after the retry, the model is asked once more | 1-1.6x standard |
   | `deep` | the detailed flow, written after the model reasons about the facts | several times longer; thinking-capable models only; use `--num-ctx 32768` |

   The model's reasoning is never stored; only its final answer is checked and kept. Each
   draft records its level in the front matter (`detail:`). Switching levels does not rewrite
   unchanged drafts; add `--update-drafts`.

   `--instructions my-style.md` adds your own instructions to the prompt (at most 4,000
   characters), for example the audience, terms to use or what to emphasise. They never
   override the rules: the model still uses only the facts and copies names exactly.
   `overview` takes `--instructions` too.

   Each finished service shows how long the model took, and the summary gives the model time,
   the average per request, answer tokens per second and the pace in services per hour, so a
   pilot of a few services tells you how long a package or the server will take.

   Selection: `--service` (repeatable), `--namespace`, `--package` or `--all`. Services are
   described callees first; each caller's prompt includes the Purpose line of every service it
   calls, and more of their descriptions unless `--length short`. Each file is written as soon
   as it is validated, so an interrupted run continues where it stopped. Use `--parallel N` if the server runs several requests at once.

5. **Review and approve.** Edit the files under `service-docs/` as needed, then:

   ```powershell
   wm-doc approve --docs-dir service-docs --service orders.api:createOrder
   wm-doc approve --docs-dir service-docs --package OrdersCore
   wm-doc status D:\...\packages --docs-dir service-docs     # writes service-docs/STATUS.md
   ```

6. **Describe the entry points** once the services they start are described (the prompt uses
   their Purpose lines).

   ```powershell
   wm-doc entrypoints D:\...\packages --package OrdersCore --model qwen3.8:27b --docs-dir service-docs --external-systems external-systems.yml --glossary glossary.yml
   wm-doc approve --docs-dir service-docs --service entry:orders.triggers:onOrder
   ```

   An entry point is a trigger with a handler service, a legacy REST v1 handler, a service that a
   descriptor or another artifact names, or a service declared in `processes.yml`. Services that
   merely have no caller are not: nothing in the packages says how they are started.

   If you know which packages start your processing, say so with patterns in the `--config` file
   (`CONFIG` in `.env`; a file with this section alone changes no other setting):

   ```yaml
   entryPoints:
     packages: ["*Channel*", "*HUB*"]     # FLOW services in them that nothing else starts
     services: ["acme.batch.*:start*"]    # these services, also when something calls them
     exclude: ["*:test*"]                 # but never these
   ```

   Patterns are matched without case, and the ones with `*` need quotes. A package pattern
   leaves out the services that another analysed service calls or a trigger starts, so helpers
   of such a package get no page; name a called service under `services` to include it. `analyze`,
   `entrypoints`, `status` and `explorer build` print what each pattern matched, so a typo shows
   at once. The page says that the configuration declares the service, and that what starts it is
   not known.

   Choose what to describe with `--entry <full name>` (repeatable), `--package` or `--all`; the
   site lists all entry points in `entry-points.md`, with the same facts, also before any text is
   written.

   The tool follows the work through every service it passes: the calls in order with the
   conditions they run under, the BRANCH decisions that choose what runs, the data and systems
   touched, and TRY/CATCH and EXIT steps. The model words these facts. The tool writes which
   field a decision tests and the cases the model left out, and rejects values, names and
   decision numbers that are not in the facts.

   An entry point that runs more than 12 calls is described chapter by chapter, because one
   answer about all of them stays general. The tool follows the calls level by level, up to 144
   of them (what does not fit is counted in the text), and cuts them into chapters of up to 12;
   calls under one condition stay together. The model is asked about each chapter, with what the
   descriptions of its services say about data and main steps, and then once about the whole. So
   describe the services first. In the file, "What happens" has one line per chapter, and
   "Detailed flow" holds the chapters with the decisions taken in them. A call the model did not
   mention is added ("Also runs here: ..."), and a chapter whose answer fails the checks is
   written by the tool from the FLOW and says so.

   | `--length` | What you get | Requests per entry point |
   | --- | --- | --- |
   | `short` | one text: what happens in 3 to 25 steps, by the number of calls | 1 |
   | `auto` | chapters above 12 calls, else `short` | 1, or chapters + 1 |
   | `long` | always chapters | chapters + 1; about 17 to 19 at the limit of 144 calls |

   Without the option a new text gets `auto`, and an existing one keeps the length its file
   records. Drafts from before this stay short until their facts change or you ask for it, for
   example with `--update-drafts` or `make docs-update`. `--dry-run` counts requests, not files.
   With make, set `LENGTH`.

   Two limits: retries and error settings of a trigger are not read, and a web service
   descriptor may also name services for *outgoing* calls (a consumer), which the tool cannot
   tell from endpoints. Such a page says only which descriptor names the service.

7. **Write package and server overviews** once a package's services are described (the
   overview prompt uses their Purpose lines, approved text first; services without a
   description use their generated summary).

   ```powershell
   wm-doc overview D:\...\packages --package OrdersCore --model qwen3.8:27b --docs-dir service-docs --external-systems external-systems.yml
   wm-doc overview D:\...\packages --all --server --model qwen3.8:27b --docs-dir service-docs
   wm-doc approve --docs-dir service-docs --service package:OrdersCore
   wm-doc approve --docs-dir service-docs --service server
   ```

   `--package` is repeatable; `--all` takes every analysed package. `--server` writes the server
   overview after the package overviews, from their Purpose lines. Package facts that do not
   fit `--num-ctx` are shortened (the service list first) and reported.

8. **Publish.**

   ```powershell
   wm-doc analyze D:\...\packages --output site --docs-dir service-docs --external-systems external-systems.yml --render-graphs svg
   wm-doc export-comments --docs-dir service-docs --output designer-comments
   ```

   Service, entry-point and package pages show their description with its review status, and
   `index.md` shows the server overview, the entry points and a table of packages.
   `service-catalogue.md` lists every service's purpose. `designer-comments/<Package>.txt` holds
   the comment texts to paste into Designer. With `--render-graphs`, every service page also
   gets a call graph: the service, the services it calls (two levels; platform helpers folded
   into one node), the systems and data it touches, and the services and entry points that reach
   it.

9. **Keep it current.** After code changes, run the same commands again (`make docs`). Only what
   changed is asked again; see the next section.

## Running it again

`describe`, `entrypoints` and `overview` ask the model only where something is missing. A normal
run writes:

- what has no description yet, and unedited drafts whose facts changed;
- drafts that did not pass the checks, once there is a new question to ask (below);
- with `--glossary`, unedited drafts whose terms got another meaning.

Everything else keeps its text and gets a fresh facts block. Approved and edited texts are never
rewritten; `status` lists those whose facts changed. A new model, another detail level, new
instructions or an updated wm-doc do not start a rewrite by themselves: the run only says how
many drafts were written with something else.

| Goal | Option | With make (`PACKAGE=` or `ALL=1`) |
| --- | --- | --- |
| Only what is missing or changed | none | `make docs` |
| See how much would be written and why; the model is not asked, nothing is written | `--dry-run` | `make docs-preview` |
| Also drafts made with another model, detail level, prompts or instructions | `--update-drafts` | `make docs-update` |
| A clean generation: every unedited draft, with new answers instead of cached ones | `--regenerate` | `make docs-regenerate` |
| Only what the model failed at, for example with a stronger model | `--rejected --model <name>` | `make docs-rejected` (`STRONG_MODEL` in `.env`) |

- Every one of them can be interrupted: the same command continues where it stopped.
  `--regenerate` does nothing once every draft belongs to the generation; an updated wm-doc,
  another model, detail level, `--length` or other instructions make it a new one.
- `--dry-run` combines with the others: `make docs-regenerate ALL=1 ARGS=--dry-run`. Each command
  looks at the files as they are now, and an answer that fails the checks costs one more request
  than counted.
- `--refresh` asks the model again for what the run writes anyway, instead of using the cache.
  `--redo-drafts` rewrites every unedited draft and may use the cache. Neither remembers how far
  it got; `--regenerate` does.
- Rewording a service description does not mark its package overview as changed; use
  `overview --redo-drafts` to redraft unapproved overviews from new Purpose lines.

**When an answer does not pass the checks.** After one corrective retry the answer is refused.
The tool remembers that, never what the answer said, and does not ask the same question again. It
asks again when the question changes (the service, the Purpose line of a service it calls, the
model, detail level, glossary, instructions or prompts), after an update of wm-doc, or with
`--refresh`. `status` lists what is left without a good description, with the reason and the model,
and `--rejected` describes exactly those:

```powershell
make docs-rejected ALL=1                       # with STRONG_MODEL
make docs-rejected ALL=1 KEEP_UNVERIFIED=1     # and keep, marked, what still does not pass
```

A draft that passed the checks is never replaced by an answer that did not, with or without
`--keep-unverified`, as long as the service is unchanged. In a large service described in parts, a
refused part is written by the tool from the FLOW; a new text with more such parts than the
present one does not replace it either, and `status` and `--rejected` include these services. The
chapters of a long entry point follow the same rule, except that a long text may replace a short
one although the tool wrote some of its chapters. When the service did change and the new
answer is refused, the earlier text stays and says that it is older than its facts: in the file,
on the page, in the Explorer and in `status`.

## Description files

`service-docs/<Package>/<namespace folders>/<service>.md`:

```markdown
---
service: orders.api:createOrder
package: OrdersCore
status: draft            # draft | approved
model: qwen3.8:27b
facts_hash: 3f9c...      # facts the text was written from or approved against
text_hash: a81b...       # the text as generated; a different hash means you edited it
facts_basis: 2           # the hash also covers the FLOW's decisions and call conditions
---
# createOrder
## Purpose / ## Usage / ## What it does to data / ## Main steps
## Detailed flow        (every call in order: system, inputs and where they come from, outputs)
## Error handling
## Designer comment      (plain text, at most 600 characters)
## Notes                 (yours; the tool never writes here)
<!-- wm-doc:facts:start hash=... -->
## Facts                 (Used by, Inputs and outputs, What it calls, Data and systems touched,
                          How it runs; always refreshed)
<!-- wm-doc:facts:end -->
```

Entry points use the same format:
`service-docs/<Package>/_entrypoints/<namespace folders>/<name>.md` (`service: entry:<full name>`,
sections Purpose, What comes in, What happens, Decisions, Systems and data, When something
fails; a long one has Detailed flow, in parts, instead of Decisions). Their facts block holds the facts of the entry-point page; moving code without changing
what it does leaves an approved text approved.

A draft written with a glossary also has `glossary_hash` in its front matter: the hash of the
meanings its prompt carried. `written_with` is the hash of the prompts and instructions,
`length` is there when the text has another length than the tool's usual one (`long`, `short`),
`generation` names the `--regenerate` run a draft belongs to, and `kept_against` lists model and
prompt combinations whose answer was refused while this text stayed. `_rejected.json` lists the
descriptions whose last answer was refused, with the reason. Leave these to the tool.

Overviews use the same format: `service-docs/<Package>/_package.md` (`service: package:<Package>`,
sections Purpose, Main capabilities, Entry points, Systems and data) and `service-docs/_server.md`
(`service: server`, with Business areas instead of Main capabilities). Their facts block holds
the package or server facts the draft was written from.

- An answer that names something the facts do not contain, or whose detailed flow contradicts
  the facts, is rejected after one retry; calls and decisions it only leaves out are added by
  the tool. With `--keep-unverified` a rejected answer is written anyway, where there is no
  good description, as a draft marked with what is wrong (`unverified_names` and
  `unverified_flow` in the front matter and a notice at the top).
  Approving it removes the marks. Answers that fail the disclosure scan are never kept. See
  [Running it again](#running-it-again).
- Names are checked on the whole answer. Only then is each field cut to its cap from
  `describe.fieldLimits` in the `--config` file (Purpose and Usage 400 characters, What it
  does to data 900, Error handling 300, a step 200, a detailed-flow item and the Designer
  comment 600). A cut ends at a sentence or a word, never inside a name, and a detailed-flow
  item always names the services it is about, also when it was cut. Set a field to
  `null` to keep it whole, or `fieldLimits: off` to keep every field whole; see
  `examples/wm-doc.yml`. These settings never invalidate the cached analysis.
- Description files written before decision-aware describe have no `facts_basis` key: their
  hash covers the pseudo-code facts only, so they stay approved. After the next `describe`
  run their facts marker also carries the current hash (`next=...`); once you have checked
  that the text still fits the decisions, move them with
  `wm-doc approve --service <name> --upgrade-basis` (or `--package`, `--all-drafts`). An
  approved file whose facts changed after it was approved is not moved: set `status: draft`
  and review it first. Nothing is moved silently.
- A draft you edited, or an approved file, is never regenerated. To get a fresh draft, set
  `status: draft` and restore or delete the text, or delete the file.
- Files contain no timestamps; the same inputs give the same files.

## Where the facts come from

Everything below is read from package files. Each "data and systems" row says how it is known.

| Fact | Source |
| --- | --- |
| Calls | FLOW `INVOKE` and transformer (`MAPINVOKE`) steps; statically confirmed Java `Service.doInvoke` calls. Steps marked disabled in Designer are left out and counted |
| Signatures | `node.ndf`, or the specification named by `svc_spec` |
| Error handling | TRY/CATCH, try/catch sequences, REPEAT on failure, EXIT with failure, `pub.flow:getLastError` (FLOW only; Java and opaque services say "not analysed") |
| Platform service calls | the platform catalog (shipped, plus `--platform-services`): a one-line description and an effect family |
| Published documents, HTTP/REST/SOAP endpoints, LDAP entries, JMS destinations, files, FTP/SFTP, email, storage | the documented input field of the platform service, when the FLOW sets it as a literal or maps it from the pipeline |
| JDBC adapter services | operation template, tables and connection, decoded from the service's binary configuration; the connection's database product, database name and transaction type. For DynamicSQL and CustomSQL also the SQL template (free-text policy), bind parameters, text substitutions, result fields, settings, the tables the SQL reads and writes, and findings (see "JDBC adapter services" below). Server, port, user, password, URL and the credential override settings are never read |
| Other opaque services | name, signature, and connections their `node.ndf` names |
| Entry points | triggers (JMS or webMethods messaging, with their queues, topics, JMS alias and subscribed documents, and the JDBC adapter notification that publishes a subscribed document), REST/SOAP descriptors and other artifacts whose `node.ndf` contains a service's exact name; legacy REST v1 handlers (`_get`, `_post`, ... at `/rest/<namespace as path>`); `processes.yml`; callers that nothing calls |
| External systems | `external-systems.yml` namespace patterns |
| Developer comments | `<COMMENT>` text in `flow.xml` (used in prompts, subject to the free-text policy) |

Not interpreted: the SQL of JDBC templates other than DynamicSQL and CustomSQL, trigger
filters and message selectors, other adapter types' configuration, REST v2 resource paths, scheduler entries, and Java control flow.
`wm-doc probe-shapes` prints the key layout of such artifacts (key names and counts, no values)
so these can be added later from real shapes.

For adapter and other opaque services, `describe` lets the model word only the purpose, usage,
data effects and Designer comment; the tool writes the Main steps (the configured adapter
operation, or "Not analysed") and the error handling ("not analysed").

## Commands

| Command | Purpose |
| --- | --- |
| `stats` | Counts and names to plan the work |
| `analyze` | Technical documentation site (`--docs-dir` adds descriptions; `--verbose` adds mapping and FLOW detail; `--target-*` publishes a focused subset) |
| `describe` | Draft or refresh service description files with a model |
| `entrypoints` | Draft or refresh one description per trigger and exposed service with a model |
| `overview` | Draft or refresh package overviews and the server overview with a model |
| `approve` | Mark descriptions approved (`--service entry:<name>` for an entry point, `--service package:<P>` or `--service server` for overviews) |
| `status` | Report missing, draft, edited, approved and outdated descriptions, entry points and overviews, and answers that did not pass the checks |
| `export-comments` | Designer comment texts per package |
| `provider-probe` | Check how a model server can be reached |
| `probe-shapes` | Key layout of triggers, descriptors and adapter services (no values) |
| `scan` | Package and artifact inventory only |
| `explorer build` / `demo` / `serve` | Interactive explorer: search services, open one, follow its calls, see when each step runs (`docs/explorer.md`) |

## Explorer (preview)

A static web app to search the server, read packages and services, and move from a service to what
it calls and what calls it, with a bounded call graph around each service. Its entry point pages
show what happens when a message or request arrives. Try it on generated demo data (safe to show
anyone), then on your packages:

```bash
wm-doc explorer demo -o out/explorer-demo
wm-doc explorer serve out/explorer-demo
wm-doc explorer build C:/GIt/ESB -o out/explorer --docs-dir service-docs
```

Open `http://127.0.0.1:8765/`. An explorer built from your packages is internal data: the app
says so on every page. It shows approved descriptions only, unless you pass `--descriptions all`
(`DESCRIPTIONS=all` in `.env`), which adds the drafts, marked. Details: `docs/explorer.md`.

## Safety

- Package files are only read, with a hardened XML parser (no DTDs or entities, in any
  encoding). No command writes into the packages folder, and an output folder that contains it
  is refused, so `analyze -o` next to `packages` can never clean it away.
- Secret-like literals and comments are withheld in every output: by name (any part such as
  `password`, `pwd`, `apiKey`, `token`, `Authorization`) and by value (bearer tokens, Basic
  credentials, JSON Web Tokens, private keys, URLs with a password). `--config` can redact or
  omit all literals or free text.
- `explorer serve` listens on this computer only by default and then answers only requests
  addressed to `localhost`, `127.0.0.1` or `[::1]`.
- Prompts and raw model responses are never stored; only validated text is cached
  (`--cache-dir`, default under your user cache folder). Of a refused answer only the kind of
  problem is kept.
- A server token is read from an environment variable (`--api-key-env`), never from a flag, and
  is only sent over https or to a loopback address.

## JDBC adapter services

wm-doc decodes the binary configuration of JDBC adapter services (`IRTNODE_PROPERTY` in
`node.ndf`) itself, offline: no Integration Server, database, Java or webMethods library is
needed, and no SQL is ever run. The format and its limits are in
`docs/idata-binary-format.md`. For **DynamicSQL** and **CustomSQL** services (the templates
checked on real IS 10.15 samples) the service page shows, under Adapter Configuration:

- the SQL template exactly as configured (subject to the free-text policy; secret-looking SQL
  is withheld), the statement type and the tables and views it reads or writes;
- each bind parameter (`?`) with its input field, Java and JDBC type and the column it is
  compared with, named by its table (`ORDERS.STATUS`, not the alias `o.STATUS`); each
  DynamicSQL substitution (`${name}`) with its input and where it stands;
- the values written in the SQL itself (`CHANNEL = 'WEB'`), shown only where the SQL is;
- result fields, the technical `SQLStatement` output, maximum rows and query timeout;
- findings marked **fact**, **inferred**, **potential risk**, **unknown at run time** or **not
  read by wm-doc** (a limit of the tool, not of the service): text substitutions (a potential
  SQL injection exposure, never a confirmed one), bind-count mismatches, signature inputs the
  SQL does not use, pagination without ORDER BY, unbounded SELECTs, an e-mail address or a
  PESEL number written in the SQL, runtime connection and credential overrides, calls inside a
  LOOP (possible N+1), and what each direct caller's input map passes into substitutions and
  `$connectionName`. The most important ones also stand at the top of the page, under
  "Worth Checking".

The SQL reader is not a full SQL parser. It says what it could not follow, and then marks the
reading `partial` instead of guessing.

Callers list the adapter's tables under "Data and systems touched" with the call chain, and
the direct adapter calls under "JDBC adapter calls". `artifacts.md` lists every JDBC adapter
service with its tables and decoding status, and the tables written by more than one adapter
service, configured `Insert`, `Update`, `Delete` and batch templates included. `wm-doc stats`
counts the adapter services per template and how many were decoded. Other templates (Select,
Insert, ...) keep the operation, connection and configured tables. SQL templates of any length are read as Integration Server writes them (up to 255
characters with a one-byte length, longer ones with the long string tag `0x84`; confirmed on
IS exports). Array counts and reference indexes of 128 or more (a service with more than about
6 result columns can reach such an index) are read by hypothesis, accepted only when the readings of the bytes agree, and marked
`ADAPTER_LONG_ENCODING_UNCONFIRMED` with an "Unconfirmed reading" note so you can check them
against IS (`scripts/decode_adapter.py`, `docs/idata-binary-format.md`). A value the
decoder still cannot read keeps the identity fields and gets the finding
`ADAPTER_CONFIGURATION_PARTIALLY_DECODED`. `describe` gives the model the SQL, fitted to
`--num-ctx`, so it can explain the business rules it implements (the tool writes the steps);
the prompts of direct callers show the statement, which of their fields feeds each bind
parameter and substitution, and the SQL (once per adapter, shortened before the mappings of
the caller are); package overviews list one statement line per
adapter. The Explorer shows the SQL as plain text with its parameters and findings
(`explorer build --sql exclude` leaves the SQL text and the values written in it out), and
finds tables: search for `ORDERS` to see which adapter services write it and which read it.

## Output reference

**`analysis.v13`.** JDBC adapter services carry `adapter.decoding` (`decoded` or `partial`) and,
for decoded services, `adapter.jdbc`: the normalized configuration and the SQL reading. What
changes once after the upgrade: the analysis cache is rebuilt; the facts hash of decoded
DynamicSQL/CustomSQL services and of the FLOW services that call them (their data effects now
name the SQL tables) changes, so their approved descriptions show "approved, facts changed"
and their drafts are written again on the next `describe`. Other services are not affected.

**`analysis.v12`.** BRANCH case labels keep their kind (`$null`, blank, a `/pattern/`, other
text) and label expressions the fields they test, even when the free-text policy withholds the
label, so decisions read the same in every mode. EXIT `FROM` labels and failure messages now go
through the free-text policy and the secret guard; only `$flow`, `$parent`, `$loop` and
`$iteration` are kept as written. What changes once after the upgrade: in `redact` and `omit`
modes, the facts hash of FLOW services with withheld case labels, EXIT labels or failure
messages; in `include` mode, only that of services whose EXIT label or failure message looks
secret-like (now withheld). Their approved descriptions then show "approved, facts changed".

**Complete service descriptions.** Description files and service pages list what a service calls,
with its context and purpose. Existing files get the list on the next `describe` run, without the
model and without a change of the facts hash. `describe --length auto` now also explains the
calls, so existing drafts count as written with other prompts: a normal run leaves them as they
are, `--update-drafts` writes them again (`--dry-run` counts them first), and `--length short`
keeps the earlier prompts. Answers that were refused for a call they left out are asked again on
the next run.

**Longer entry point descriptions.** The facts block of a long text follows the calls deeper and
lists every effect, so its facts hash is another one; the hash of short texts is unchanged. What
changes once after the upgrade: entry points with more than 40 effects now say how many are left
out over all services, so their approved descriptions show "approved, facts changed".

**Facts are complete.** Data effects are kept however deep the call that causes them; a long call
chain is shortened only where it is shown. No called service is left out because its name looks
like a helper (`log*`, `convert*`, `*utils*`), whether it is in the analysed packages or not; only
the call graph images put such helpers into one box, with their number. The entry points that are
not listed are counted, and all references of a large descriptor are read. What changes once after
the upgrade: the facts of the services and entry points concerned, so their approved descriptions
show "approved, facts changed" and their unedited drafts are written again on the next run. A flow
with many helper calls may now be described in parts, because helpers count as calls too.

**Secret guard `secret-guard.v4`.** The SQL of an adapter service is judged by the values written
in it, no longer by the names it uses: `WHERE SESSION_ID = ?` or a table `PAYMENT_TOKENS` is shown,
`PASSWORD = 'x'` is withheld, and so is a text that cannot be assigned to a column in SQL that
names a secret. A description may quote a condition on a parameter (`SESSION_ID = ?`). What
changes once after the upgrade: the analysis cache is rebuilt, SQL that only named a secret
appears, and the facts of its adapter services and their direct callers change.

**Secret guard `secret-guard.v3`.** The guard now also knows the Polish `haslo` / `hasło` in
its forms and SQL `IDENTIFIED BY <password>`. Since v2 it knows `pwd`, `passwd`, `apikey`,
`accesskey`, `authorization` and `bearer` in any spelling, and checks literal values by their
shape. What changes once after the upgrade: literals and free text that now look secret-like
are withheld (also in `include` mode), the analysis cache is rebuilt, and the facts hash of
the services concerned changes ("approved, facts changed"). An `analysis.json` or analysis
cache written by an earlier version may still hold such values: run `analyze` again and
delete old copies.

`wm-doc analyze` writes `analysis.json` (schema `analysis.v13`; each fact is stored once, on the
service, package or document it belongs to), `index.md`, `LIMITATIONS.md`, `entry-points.md` with
one page per trigger and exposed service in `entry-points/`, `entrypoints.md` (services nothing
calls), `artifacts.md`, `platform-services.md` (platform services the code calls, with their
descriptions and callers), `packages/*.md`, `services/*.md`, `documents/*.md`, `graphs/*.dot` and
`graphs/index.md`, `processes/*.md` when processes are declared, `service-catalogue.md` with
`--docs-dir`, and with `--render-graphs` SVG/PNG graphs plus one call graph per service
(`graphs/services/`). Before writing it removes only these generated files and directories; other
files in the output directory are kept.

The page of a FLOW service with conditions, EXITs or TRY/CATCH has a "How It Runs" section: the
calls in order, under the conditions they depend on, in plain words, and where the tested
values may come from. Description files (in the facts block) and the Explorer show the same.

`--verbose` adds the full analysis behind it as a Decisions section, for someone who checks the
tool rather than reads the documentation. It uses ids (`D1`, `C3`) and cites the Integration
Server rules it rests on: when each call runs, scenarios along dependent decisions, and, for a
field the service takes from its caller, what each direct caller passes into it (a literal, a
copy, or nothing set before the call). Only when one literal reaches the call with nothing in
between that may change it does the page say which single case of a decision can run on that
call.

## Analysis cache

`stats`, `analyze`, `describe`, `entrypoints`, `overview`, `status` and `probe-shapes` start
from a full analysis of the packages directory. The result is cached (gzip-compressed, one entry per
packages directory and configuration) and reused while wm-doc's own code that reads packages, the
configuration, the `processes.yml` file and every package file (path, size, modification time) are
unchanged; any change triggers a fresh analysis, without the model. The cache lives under `%LOCALAPPDATA%\wm-doc\analysis-cache`
(or `~/.cache/wm-doc/analysis-cache`); set `WM_DOC_ANALYSIS_CACHE_DIR` to move it, or pass
`--no-analysis-cache` to analyse from scratch. It holds the same data as `analysis.json`, so keep
it where `analysis.json` may be kept.

Architecture and format details: `docs/architecture.md`, `docs/format-behavior.md`,
`docs/unsupported-constructs.md`.

## Development

```powershell
uv run pytest
uv run ruff check .
uv run mypy
```

The explorer app (`explorer-ui/`, Node.js 22+): see `docs/explorer.md`.
