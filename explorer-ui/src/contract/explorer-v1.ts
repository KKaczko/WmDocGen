/* Generated from docs/contracts/explorer.v1.schema.json by scripts/gen-contract.mjs.
 * Do not edit: change wm_doc/explorer/contract.py, then regenerate both. */

export interface ExplorerContractFiles {
  manifest: Manifest;
  search: SearchIndex;
  service: ServiceDetail;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Manifest".
 */
export interface Manifest {
  contract: "wm-doc-explorer.v1";
  counts: Counts;
  dataset: Dataset;
  digest: string;
  disclosure: Disclosure;
  generator: Generator;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Counts".
 */
export interface Counts {
  approvedDescriptions: number;
  calls: number;
  documentTypes: number;
  packages: number;
  services: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Dataset".
 */
export interface Dataset {
  kind: "synthetic" | "private";
  label: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Disclosure".
 */
export interface Disclosure {
  conditionValues: "included" | "excluded";
  descriptions: "approved" | "all" | "none";
  designerComments: "excluded";
  literals: "excluded";
  notes: "excluded";
  sql: "included" | "excluded";
  withheldStrings: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Generator".
 */
export interface Generator {
  analysisSchema: string;
  tool: string;
  version: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SearchIndex".
 */
export interface SearchIndex {
  contract: "wm-doc-explorer.v1";
  entries: SearchEntry[];
  packages: SearchPackage[];
  services: SearchService[];
  tables: SearchTable[];
}
/**
 * A trigger or exposed service, with what it listens to or how it is exposed.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SearchEntry".
 */
export interface SearchEntry {
  description: "approved" | "stale" | "draft" | "edited" | "none";
  id: string;
  kind: string;
  label: string;
  name: string;
  package: string;
  purpose: string | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SearchPackage".
 */
export interface SearchPackage {
  id: string;
  name: string;
  overview: "approved" | "stale" | "draft" | "edited" | "none";
  purpose: string | null;
  services: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SearchService".
 */
export interface SearchService {
  analysis: "full" | "partial" | "configuration" | "configuration-part" | "opaque";
  description: "approved" | "stale" | "draft" | "edited" | "none";
  id: string;
  kind: "flow" | "java" | "adapter" | "opaque";
  name: string;
  package: string;
  purpose: string | null;
}
/**
 * A database table and the JDBC adapter services that use it directly.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SearchTable".
 */
export interface SearchTable {
  name: string;
  uses: TableUse[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "TableUse".
 */
export interface TableUse {
  access: "read" | "write" | "read-write" | "unknown";
  serviceId: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "ServiceDetail".
 */
export interface ServiceDetail {
  adapter: AdapterInfo | null;
  analysis: AnalysisInfo;
  callers: ServiceLink[];
  callersTotal: number;
  calls: Call[];
  callsTotal: number;
  contract: "wm-doc-explorer.v1";
  description: Description | null;
  documents: DocumentUse[];
  effects: Effect[];
  effectsHidden: number;
  entryPoints: EntryPoint[];
  entryPointsTotal: number;
  flow: FlowRef | null;
  id: string;
  kind: "flow" | "java" | "adapter" | "opaque";
  name: string;
  namespace: string;
  package: PackageRef;
  shortName: string;
  signature: Signature;
  source: SourceRef;
}
/**
 * Allow-listed JDBC adapter configuration (see wm_doc.adapters); never credentials.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "AdapterInfo".
 */
export interface AdapterInfo {
  adapterType: string | null;
  connection: string | null;
  databaseName: string | null;
  databaseProduct: string | null;
  decoding: ("decoded" | "partial") | null;
  jdbc: JdbcInfo | null;
  operation: string | null;
  tables: string[];
  template: string | null;
  transactionType: string | null;
}
/**
 * A decoded JDBC adapter service's configuration and SQL (owner decision, M15 extension).
 *
 * `sql` is the template exactly as configured when the analysis kept it and the build did
 * not exclude it; `sql_state` says which. `conditions` are the comparisons with a value
 * written in that SQL (`CHANNEL = 'WEB'`), present only with it. Everything else is
 * identifiers and structure.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcInfo".
 */
export interface JdbcInfo {
  binds: JdbcBind[];
  conditions: string[];
  findings: JdbcFinding[];
  hypotheses: string[];
  keyFindings: JdbcFinding[];
  maxRows: string | null;
  notes: string[];
  procedure: string | null;
  queryTimeout: string | null;
  readStatus: string | null;
  results: JdbcResult[];
  shape: string[];
  sql: string | null;
  sqlLength: number | null;
  sqlState: "included" | "withheld" | "excluded" | "absent";
  statement: string | null;
  statementOutput: string | null;
  substitutions: JdbcSubstitution[];
  supported: boolean;
  tables: JdbcTable[];
  templateKind: string;
}
/**
 * One `?` of the SQL and the input bound to it, by position.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcBind".
 */
export interface JdbcBind {
  column: string | null;
  field: string | null;
  javaType: string | null;
  jdbcType: string | null;
  operator: string | null;
  position: number;
  role: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcFinding".
 */
export interface JdbcFinding {
  basis: string;
  code: string;
  kind: "fact" | "inferred" | "risk" | "unknown" | "not-read";
  text: (TextSegment | CodeSegment)[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "TextSegment".
 */
export interface TextSegment {
  kind: "text";
  text: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "CodeSegment".
 */
export interface CodeSegment {
  code: string;
  kind: "code";
  ref: string | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcResult".
 */
export interface JdbcResult {
  field: string | null;
  jdbcType: string | null;
  position: number;
  resultField: string | null;
  resultType: string | null;
}
/**
 * A DynamicSQL `${name}`: replaced by the text of an input before the statement runs.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcSubstitution".
 */
export interface JdbcSubstitution {
  column: string | null;
  contexts: string[];
  field: string | null;
  javaType: string | null;
  name: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "JdbcTable".
 */
export interface JdbcTable {
  access: "read" | "write" | "read-write";
  clauses: string[];
  entry: string | null;
  name: string;
  schemaName: string | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "AnalysisInfo".
 */
export interface AnalysisInfo {
  disabledSteps: number;
  findings: Finding[];
  findingsTotal: number;
  status: "full" | "partial" | "configuration" | "configuration-part" | "opaque";
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Finding".
 */
export interface Finding {
  code: string;
  count: number;
  message: string;
  severity: "info" | "warning" | "error";
  source: SourceRef | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SourceRef".
 */
export interface SourceRef {
  path: string;
  xmlPath: string | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "ServiceLink".
 */
export interface ServiceLink {
  id: string;
  name: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Call".
 */
export interface Call {
  count: number;
  evidence: SourceRef[];
  firstOrder: number | null;
  note: string | null;
  relation: "invokes" | "transformer" | "java-invoke" | "call-like";
  status: "resolved" | "platform" | "outside" | "unresolved" | "dynamic" | "unsupported";
  target: string;
  targetAnalysis: ("full" | "partial" | "configuration" | "configuration-part" | "opaque") | null;
  targetId: string | null;
  targetKind: ("flow" | "java" | "adapter" | "opaque") | null;
}
/**
 * A reviewed or drafted description file: model-written, never a fact.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Description".
 */
export interface Description {
  detail: string | null;
  factsChanged: boolean;
  factsMismatch: boolean;
  model: string;
  sections: DescriptionSection[];
  state: "approved" | "stale" | "draft" | "edited";
  unverifiedNames: string[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "DescriptionSection".
 */
export interface DescriptionSection {
  items: (TextSegment | CodeSegment)[][];
  key:
    | "purpose"
    | "usage"
    | "dataEffects"
    | "mainSteps"
    | "detailedFlow"
    | "errorHandling"
    | "capabilities"
    | "areas"
    | "entryPoints"
    | "systemsAndData"
    | "comesIn"
    | "whatHappens"
    | "decisions"
    | "failures";
  paragraphs: (TextSegment | CodeSegment)[][];
  parts: DescriptionPart[];
}
/**
 * One part of the detailed flow of a large service.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "DescriptionPart".
 */
export interface DescriptionPart {
  heading: (TextSegment | CodeSegment)[];
  items: (TextSegment | CodeSegment)[][];
  paragraphs: (TextSegment | CodeSegment)[][];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "DocumentUse".
 */
export interface DocumentUse {
  name: string;
  resolved: boolean;
  role: "input" | "output" | "input-output";
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Effect".
 */
export interface Effect {
  action: string;
  knownFrom: string;
  object: (TextSegment | CodeSegment)[];
  via: PathStep[];
  where: (TextSegment | CodeSegment)[];
}
/**
 * A service on a call chain; `id` is set when it is an analysed service.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PathStep".
 */
export interface PathStep {
  id: string | null;
  name: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "EntryPoint".
 */
export interface EntryPoint {
  entry: string | null;
  kind: string;
  name: (TextSegment | CodeSegment)[];
  path: PathStep[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "FlowRef".
 */
export interface FlowRef {
  calls: number;
  decisions: number;
  exits: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageRef".
 */
export interface PackageRef {
  id: string;
  name: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "Signature".
 */
export interface Signature {
  inputs: SignatureField[];
  origin: "service" | "specification";
  outputs: SignatureField[];
  specification: string | null;
  truncated: boolean;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SignatureField".
 */
export interface SignatureField {
  children: SignatureField[];
  dimension: number;
  document: DocumentRef | null;
  name: string;
  optional: boolean | null;
  type: string | null;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "DocumentRef".
 */
export interface DocumentRef {
  name: string;
  resolved: boolean;
}
/**
 * What happens when work arrives at one trigger or exposed service.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "EntryDetail".
 */
export interface EntryDetail {
  contract: "wm-doc-explorer.v1";
  description: Description | null;
  id: string;
  kind: string;
  label: (TextSegment | CodeSegment)[];
  name: string;
  package: PackageRef;
  sections: EntrySection[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "EntrySection".
 */
export interface EntrySection {
  heading: string;
  key: string;
  lines: EntryLine[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "EntryLine".
 */
export interface EntryLine {
  depth: number;
  text: (TextSegment | CodeSegment)[];
}
/**
 * A field some decision tests, and where its value may come from.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "FlowSource".
 */
export interface FlowSource {
  path: string;
  text: (TextSegment | CodeSegment)[];
}
/**
 * One step, with the steps inside it.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "FlowStep".
 */
export interface FlowStep {
  children: FlowStep[];
  kind:
    | "sequence"
    | "try"
    | "catch"
    | "finally"
    | "branch"
    | "case"
    | "loop"
    | "repeat"
    | "map"
    | "call"
    | "transformer"
    | "exit"
    | "none";
  never: boolean;
  targetId: string | null;
  text: (TextSegment | CodeSegment)[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "FlowView".
 */
export interface FlowView {
  contract: "wm-doc-explorer.v1";
  intro: string;
  limits: (TextSegment | CodeSegment)[][];
  serviceId: string;
  sources: FlowSource[];
  sourcesHidden: number;
  sourcesIntro: string;
  steps: FlowStep[];
  stepsHidden: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "GraphData".
 */
export interface GraphData {
  contract: "wm-doc-explorer.v1";
  edges: [number, number, "invokes" | "transformer" | "java-invoke" | "call-like", number][];
  services: string[];
  targets: GraphTarget[];
}
/**
 * A call target that is not an analysed service.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "GraphTarget".
 */
export interface GraphTarget {
  name: string;
  note: string | null;
  status: "resolved" | "platform" | "outside" | "unresolved" | "dynamic" | "unsupported";
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageDetail".
 */
export interface PackageDetail {
  calledFrom: PackageLink[];
  callsInto: PackageLink[];
  contract: "wm-doc-explorer.v1";
  documentTypes: number;
  effects: PackageEffect[];
  effectsTotal: number;
  entryPoints: PackageEntryPoint[];
  entryPointsTotal: number;
  id: string;
  name: string;
  overview: Description | null;
  services: PackageService[];
  servicesTotal: number;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageLink".
 */
export interface PackageLink {
  calls: number;
  id: string | null;
  name: string;
}
/**
 * Data or a system the package's own services touch (not through other packages).
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageEffect".
 */
export interface PackageEffect {
  action: string;
  knownFrom: string[];
  object: (TextSegment | CodeSegment)[];
  services: PathStep[];
  servicesTotal: number;
  where: (TextSegment | CodeSegment)[];
}
/**
 * A service that work reaches from outside its package, and from where.
 *
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageEntryPoint".
 */
export interface PackageEntryPoint {
  reachedFrom: (TextSegment | CodeSegment)[][];
  service: PathStep;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "PackageService".
 */
export interface PackageService {
  analysis: "full" | "partial" | "configuration" | "configuration-part" | "opaque";
  description: "approved" | "stale" | "draft" | "edited" | "none";
  id: string;
  kind: "flow" | "java" | "adapter" | "opaque";
  name: string;
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "ServerOverview".
 */
export interface ServerOverview {
  contract: "wm-doc-explorer.v1";
  description: Description | null;
  skippedPackages: SkippedPackage[];
}
/**
 * This interface was referenced by `ExplorerContractFiles`'s JSON-Schema
 * via the `definition` "SkippedPackage".
 */
export interface SkippedPackage {
  name: string;
  reason: string;
}
