import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { Call, SearchService } from "../contract";
import { CallsSection } from "./CallsSection";

const call = (target: string, changes: Partial<Call> = {}): Call => ({
  target,
  targetId: `id-${target}`,
  status: "resolved",
  targetKind: "flow",
  targetAnalysis: "full",
  relation: "invokes",
  count: 1,
  firstOrder: 0,
  note: null,
  evidence: [],
  ...changes,
});

const service = (name: string, changes: Partial<SearchService> = {}): SearchService => ({
  id: `id-${name}`,
  name,
  package: "Orders",
  kind: "flow",
  analysis: "full",
  description: "draft",
  purpose: null,
  ...changes,
});

const render = (calls: Call[], services: SearchService[], descriptionsIncluded = true): string =>
  renderToStaticMarkup(
    <MemoryRouter>
      <CallsSection
        calls={calls}
        total={calls.length}
        services={new Map(services.map((item) => [item.name, [item]]))}
        descriptionsIncluded={descriptionsIncluded}
      />
    </MemoryRouter>,
  );

describe("CallsSection", () => {
  it("says what a called service does and how far that text was reviewed", () => {
    const out = render(
      [call("orders.db:insertOrder"), call("orders.api:check")],
      [
        service("orders.db:insertOrder", { purpose: "Stores <one> order." }),
        service("orders.api:check", { purpose: "Checks an order.", description: "approved" }),
      ],
    );
    expect(out).toContain("Stores &lt;one&gt; order.");
    expect(out).toContain("(draft description)");
    expect(out).toContain("Checks an order.");
    expect(out).toContain("(approved description)");
  });

  it("says when a called service has no description yet", () => {
    const calls = [call("orders.api:check")];
    const services = [service("orders.api:check", { description: "none" })];
    expect(render(calls, services)).toContain("Not described yet.");
    expect(render(calls, services, false)).not.toContain("Not described yet.");
  });

  it("takes the called service itself, not one with the same name in another package", () => {
    const own = service("orders.api:check", { purpose: "The right one." });
    const other = service("orders.api:check", { id: "other", purpose: "Another one." });
    const out = renderToStaticMarkup(
      <MemoryRouter>
        <CallsSection
          calls={[call("orders.api:check")]}
          total={1}
          services={new Map([[own.name, [other, own]]])}
          descriptionsIncluded
        />
      </MemoryRouter>,
    );
    expect(out).toContain("The right one.");
    expect(out).not.toContain("Another one.");
  });

  it("keeps the note of a built-in service and claims nothing about an outside one", () => {
    const out = render(
      [
        call("pub.client:http", { status: "platform", targetId: null, note: "Sends a request." }),
        call("billing.api:post", { status: "outside", targetId: null }),
      ],
      [],
    );
    expect(out).toContain("Sends a request.");
    expect(out).not.toContain("Not described yet.");
  });
});
