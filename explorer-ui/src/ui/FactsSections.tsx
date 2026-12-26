import { Link } from "react-router";

import type {
  AdapterInfo,
  DocumentUse,
  Effect,
  EntryPoint,
  JdbcFinding,
  JdbcInfo,
} from "../contract";
import { entryPath, tablePath } from "./labels";
import { PathChain, RichText } from "./RichText";
import { SectionHeading } from "./SectionHeading";

export function EntryPointsSection({
  entryPoints,
  total,
  hasCallers,
}: {
  entryPoints: readonly EntryPoint[];
  total: number;
  hasCallers: boolean;
}) {
  return (
    <section className="section" aria-labelledby="entry-title">
      <SectionHeading id="entry-title" source="analysis">
        Entry points
      </SectionHeading>
      {entryPoints.length === 0 ? (
        <p className="muted">
          {hasCallers
            ? "No entry point was found within the depth limit."
            : "Nothing in the analysed packages starts this service. It may be started from outside them (over HTTP, by a scheduler, or by a trigger in a package that was not analysed)."}
        </p>
      ) : (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Entry point</th>
                <th scope="col">Kind</th>
                <th scope="col">Path to this service</th>
              </tr>
            </thead>
            <tbody>
              {entryPoints.map((entry, index) => (
                <tr key={`${entry.kind}-${String(index)}`}>
                  <td>
                    <RichText segments={entry.name} />
                    {entry.entry !== null ? (
                      <div className="small">
                        <Link
                          to={entryPath(entry.entry)}
                          aria-label={`What happens: ${entry.entry}`}
                        >
                          What happens
                        </Link>
                      </div>
                    ) : null}
                  </td>
                  <td>{entry.kind}</td>
                  <td>
                    <PathChain steps={entry.path} />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {total > entryPoints.length ? (
        <p className="note">
          Showing {entryPoints.length} of {total} entry points.
        </p>
      ) : null}
    </section>
  );
}

export function EffectsSection({
  effects,
  hidden,
}: {
  effects: readonly Effect[];
  hidden: number;
}) {
  return (
    <section className="section" aria-labelledby="effects-title">
      <SectionHeading id="effects-title" source="analysis">
        Data and systems touched
      </SectionHeading>
      {effects.length === 0 ? (
        <p className="muted">No data objects or external systems were found for this service.</p>
      ) : (
        <>
          <p className="note">
            By this service itself or through services it calls. Every row says how it is known.
          </p>
          <div className="table-wrap">
            <table className="table effects">
              <thead>
                <tr>
                  <th scope="col">Action</th>
                  <th scope="col">Object</th>
                  <th scope="col">Where</th>
                  <th scope="col">Via</th>
                  <th scope="col">Known from</th>
                </tr>
              </thead>
              <tbody>
                {effects.map((effect, index) => (
                  <tr key={`${effect.action}-${String(index)}`}>
                    <td>{effect.action}</td>
                    <td>
                      <RichText segments={effect.object} />
                    </td>
                    <td>
                      <RichText segments={effect.where} />
                    </td>
                    <td>
                      {effect.via.length === 0 ? (
                        <span className="muted">this service</span>
                      ) : (
                        <PathChain steps={effect.via} />
                      )}
                    </td>
                    <td className="muted">{effect.knownFrom}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      {hidden > 0 ? <p className="note">And {hidden} more not shown.</p> : null}
    </section>
  );
}

const ROLE: Record<DocumentUse["role"], string> = {
  input: "input",
  output: "output",
  "input-output": "input and output",
};

export function DocumentsSection({ documents }: { documents: readonly DocumentUse[] }) {
  if (documents.length === 0) return null;
  return (
    <section className="section" aria-labelledby="documents-title">
      <SectionHeading id="documents-title" source="analysis">
        Document types used
      </SectionHeading>
      <ul className="link-list">
        {documents.map((document) => (
          <li key={`${document.name}-${document.role}`}>
            <code>{document.name}</code> <span className="muted">({ROLE[document.role]})</span>
            {document.resolved ? null : (
              <span className="chip status-unresolved"> not found in the packages</span>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

export function AdapterSection({ adapter }: { adapter: AdapterInfo | null }) {
  if (adapter === null) return null;
  const rows: [string, string | null][] = [
    ["Operation", adapter.operation],
    ["Tables", adapter.tables.length > 0 ? adapter.tables.join(", ") : null],
    ["Connection", adapter.connection],
    ["Database product", adapter.databaseProduct],
    ["Database name", adapter.databaseName],
    ["Transaction type", adapter.transactionType],
    ["Adapter", adapter.adapterType],
    ["Template", adapter.template],
  ];
  return (
    <section className="section" aria-labelledby="adapter-title">
      <SectionHeading id="adapter-title" source="adapter">
        Adapter configuration
      </SectionHeading>
      <dl className="facts">
        {rows
          .filter((row): row is [string, string] => row[1] !== null)
          .map(([label, value]) => (
            <div key={label} className="fact-row">
              <dt>{label}</dt>
              <dd>
                <code>{value}</code>
              </dd>
            </div>
          ))}
      </dl>
      {adapter.jdbc !== null ? <JdbcDetails jdbc={adapter.jdbc} /> : null}
      <p className="note">
        Read from the adapter service&apos;s configuration. Credentials, hosts and connection
        properties are never read; the SQL text follows the disclosure policy.
      </p>
    </section>
  );
}

const FINDING_KINDS: Record<JdbcFinding["kind"], string> = {
  fact: "Fact",
  inferred: "Inferred",
  risk: "Potential risk",
  unknown: "Unknown at run time",
  "not-read": "Not read by wm-doc",
};

const READ_STATUS: Record<string, string> = {
  analysed: "The SQL was read completely.",
  partial: "The SQL was read in part: tables, columns or conditions may be missing here.",
  not_analysed: "The SQL was not read.",
};

function Findings({ findings }: { findings: readonly JdbcFinding[] }) {
  return (
    <ul className="fields jdbc-findings">
      {findings.map((finding, index) => (
        <li key={`${finding.code}-${String(index)}`}>
          <strong>{FINDING_KINDS[finding.kind]}:</strong> <RichText segments={finding.text} />{" "}
          <span className="field-type">({finding.basis})</span>
        </li>
      ))}
    </ul>
  );
}

/** What to check first about a JDBC adapter service, right under its description. */
export function KeyFindings({ findings }: { findings: readonly JdbcFinding[] }) {
  if (findings.length === 0) return null;
  return (
    <section className="section" aria-labelledby="key-findings-title">
      <SectionHeading id="key-findings-title" source="adapter">
        Worth checking
      </SectionHeading>
      <Findings findings={findings} />
    </section>
  );
}

const SQL_STATES: Record<JdbcInfo["sqlState"], string> = {
  included: "",
  withheld: "The SQL text is withheld by the disclosure policy.",
  excluded: "The SQL text was left out of this explorer (--sql exclude).",
  absent: "No SQL template is configured.",
};

function text(value: string | null): string {
  return value ?? "-";
}

/** A decoded JDBC adapter service: SQL as plain text, parameters, tables and findings. */
export function JdbcDetails({ jdbc }: { jdbc: JdbcInfo }) {
  if (!jdbc.supported) {
    return (
      <p className="muted">
        This template is decoded, but only DynamicSQL and CustomSQL configurations are interpreted
        so far.
      </p>
    );
  }
  return (
    <div className="jdbc">
      {jdbc.hypotheses.length > 0 ? (
        <p className="note warning">
          Unconfirmed reading: decoded with {jdbc.hypotheses.join(", ")}, which no sample has
          confirmed yet.
        </p>
      ) : null}
      {jdbc.findings.length > 0 ? (
        <>
          <h3>Findings</h3>
          <Findings findings={jdbc.findings} />
        </>
      ) : null}
      <h3>SQL template</h3>
      {jdbc.sql !== null ? (
        <pre className="sql" aria-label="SQL template">
          <code>{jdbc.sql}</code>
        </pre>
      ) : (
        <p className="muted">{SQL_STATES[jdbc.sqlState]}</p>
      )}
      <h3>Database operations</h3>
      <p>
        {jdbc.statement !== null ? <code>{jdbc.statement}</code> : "Not read"}
        {jdbc.shape.length > 0 ? `: ${jdbc.shape.join("; ")}` : null}
      </p>
      {jdbc.procedure !== null ? (
        <p>
          Calls procedure <code>{jdbc.procedure}</code>.
        </p>
      ) : null}
      {jdbc.readStatus !== null ? (
        <p className={jdbc.readStatus === "analysed" ? "muted" : "note warning"}>
          {READ_STATUS[jdbc.readStatus] ?? jdbc.readStatus}
        </p>
      ) : null}
      {jdbc.notes.length > 0 ? (
        <ul className="fields" aria-label="Notes of the SQL reader">
          {jdbc.notes.map((note, index) => (
            <li key={`${String(index)}-${note}`}>{note}</li>
          ))}
        </ul>
      ) : null}
      {jdbc.tables.length > 0 ? (
        <div className="table-wrap">
          <table className="table">
            <thead>
              <tr>
                <th scope="col">Table or view</th>
                <th scope="col">Schema</th>
                <th scope="col">Access</th>
              </tr>
            </thead>
            <tbody>
              {jdbc.tables.map((table) => (
                <tr key={`${table.schemaName ?? ""}.${table.name}`}>
                  <td>
                    {table.entry !== null ? (
                      <Link to={tablePath(table.entry)} className="service-link">
                        {table.name}
                      </Link>
                    ) : (
                      <code>{table.name}</code>
                    )}
                  </td>
                  <td>{text(table.schemaName)}</td>
                  <td>{table.access}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      {jdbc.conditions.length > 0 ? (
        <>
          <h3>Values written in the SQL</h3>
          <ul className="fields">
            {jdbc.conditions.map((condition, index) => (
              <li key={`${String(index)}-${condition}`}>
                <code>{condition}</code>
              </li>
            ))}
          </ul>
          <p className="note">How they combine (AND, OR or NOT) is in the SQL text.</p>
        </>
      ) : null}
      {jdbc.binds.length > 0 ? (
        <>
          <h3>Bind parameters</h3>
          <div className="table-wrap">
            <table className="table">
              <thead>
                <tr>
                  <th scope="col">#</th>
                  <th scope="col">Input field</th>
                  <th scope="col">JDBC type</th>
                  <th scope="col">In the SQL</th>
                </tr>
              </thead>
              <tbody>
                {jdbc.binds.map((bind) => (
                  <tr key={bind.position}>
                    <td className="number">{bind.position}</td>
                    <td>
                      <code>{text(bind.field)}</code>
                    </td>
                    <td>{text(bind.jdbcType)}</td>
                    <td>
                      {bind.column !== null
                        ? `${bind.operator ?? ""} ${bind.column}`.trim()
                        : bind.role}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      ) : null}
      {jdbc.substitutions.length > 0 ? (
        <>
          <h3>Text substitutions</h3>
          <ul className="fields">
            {jdbc.substitutions.map((item) => (
              <li key={item.name}>
                <code>{`\${${item.name}}`}</code> takes the text of <code>{text(item.field)}</code>
                {`: ${item.contexts.join(", ")}`}
                {item.column !== null ? ` for ${item.column}` : null}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {jdbc.results.length > 0 ? (
        <>
          <h3>Results</h3>
          <ul className="fields">
            {jdbc.results.map((item) => (
              <li key={item.position}>
                <code>{text(item.resultField)}</code>
                <span className="field-type">{text(item.jdbcType)}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
    </div>
  );
}
