import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { JdbcInfo } from "../contract";
import { JdbcDetails, KeyFindings } from "./FactsSections";
import { Provenance } from "./Provenance";

function jdbc(overrides: Partial<JdbcInfo> = {}): JdbcInfo {
  return {
    templateKind: "DynamicSQL",
    supported: true,
    hypotheses: [],
    sql: "SELECT a\nFROM t WHERE x = ? AND y IN (${IDS})",
    sqlState: "included",
    sqlLength: 42,
    statement: "SELECT",
    readStatus: "analysed",
    tables: [{ name: "t", schemaName: null, access: "read", clauses: ["FROM"], entry: "T" }],
    procedure: null,
    shape: ["WHERE: yes", "ORDER BY: none", "pagination: none"],
    conditions: ["t.CHANNEL = 'WEB'"],
    binds: [
      {
        position: 1,
        field: "x",
        javaType: "java.lang.String",
        jdbcType: "VARCHAR",
        column: "x",
        operator: "=",
        role: "value",
      },
    ],
    substitutions: [
      {
        name: "IDS",
        field: "IDS",
        javaType: "java.lang.String",
        contexts: ["value list"],
        column: "y",
      },
    ],
    results: [],
    statementOutput: "SQLStatement",
    maxRows: "0",
    queryTimeout: "-1",
    keyFindings: [],
    findings: [
      {
        kind: "risk",
        code: "sql-injection-exposure",
        text: [{ kind: "text", text: "Potential SQL injection exposure." }],
        basis: "DynamicSQL text substitution",
      },
    ],
    notes: [],
    ...overrides,
  };
}

function html(info: JdbcInfo): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <JdbcDetails jdbc={info} />
    </MemoryRouter>,
  );
}

describe("JdbcDetails", () => {
  it("shows the SQL as plain text with its line breaks", () => {
    const out = html(jdbc());
    expect(out).toContain('<pre class="sql" aria-label="SQL template"><code>SELECT a\nFROM t');
    expect(out).toContain("${IDS}");
    expect(out).toContain("Potential risk:");
    expect(out).toContain("= x");
  });

  it("never turns SQL text into markup", () => {
    const out = html(jdbc({ sql: "SELECT '<img src=x onerror=alert(1)>' FROM t</code><script>" }));
    expect(out).not.toContain("<img");
    expect(out).not.toContain("<script");
    expect(out).toContain("&lt;img src=x onerror=alert(1)&gt;");
  });

  it("says why the SQL is not shown", () => {
    expect(html(jdbc({ sql: null, sqlState: "excluded" }))).toContain("--sql exclude");
    expect(html(jdbc({ sql: null, sqlState: "withheld" }))).toContain("withheld");
    expect(html(jdbc({ supported: false }))).toContain("only DynamicSQL and CustomSQL");
  });

  it("shows the findings before the SQL and links each known table", () => {
    const out = html(jdbc());
    expect(out.indexOf("Findings")).toBeLessThan(out.indexOf("SQL template"));
    expect(out).toContain('href="/t/T"');
    expect(out).toContain("t.CHANNEL = &#x27;WEB&#x27;");
    const unnamed = jdbc({
      tables: [{ name: "T", schemaName: "${S}", access: "read", clauses: [], entry: null }],
    });
    expect(html(unnamed)).not.toContain('href="/t/');
  });

  it("shows how much of the SQL was read, and the reader's notes", () => {
    expect(html(jdbc())).toContain("read completely");
    const out = html(jdbc({ readStatus: "partial", notes: ["a TABLE(...) expression"] }));
    expect(out).toContain("read in part");
    expect(out).toContain("a TABLE(...) expression");
  });

  it("does not call a decoded adapter service unanalysed", () => {
    const text = (status: Parameters<typeof Provenance>[0]["analysis"]) =>
      renderToStaticMarkup(<Provenance analysis={status} />);
    expect(text("configuration")).toContain("decoded configuration");
    expect(text("configuration-part")).toContain("read in part");
    expect(text("configuration") + text("configuration-part")).not.toContain("Not analysed");
  });

  it("names a limit of the tool as one", () => {
    const out = renderToStaticMarkup(
      <MemoryRouter>
        <KeyFindings findings={[{ kind: "not-read", code: "x", text: [], basis: "sql" }]} />
      </MemoryRouter>,
    );
    expect(out).toContain("Not read by wm-doc:");
    expect(renderToStaticMarkup(<KeyFindings findings={[]} />)).toBe("");
  });

  it("marks an unconfirmed reading", () => {
    expect(html(jdbc({ hypotheses: ["length:vlq"] }))).toContain("Unconfirmed reading");
  });
});
