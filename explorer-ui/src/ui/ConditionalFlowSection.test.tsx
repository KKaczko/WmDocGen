import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { FlowStep, FlowView, Segment } from "../contract";
import { FlowContent } from "./ConditionalFlowSection";

const text = (value: string): Segment => ({ kind: "text", text: value });
const code = (value: string, ref: string | null = null): Segment => ({
  kind: "code",
  code: value,
  ref,
});

const VALIDATE = "0123456789abcdef";

const leaf = (kind: FlowStep["kind"], ...segments: Segment[]): FlowStep => ({
  kind,
  text: segments,
  targetId: null,
  never: false,
  children: [],
});

const CALL: FlowStep = {
  ...leaf("call", text("Calls "), code("orders.api:validateOrder", VALIDATE)),
  targetId: VALIDATE,
};

const FLOW: FlowView = {
  contract: "wm-doc-explorer.v1",
  serviceId: "fedcba9876543210",
  intro: "The steps in the order they run, read from the FLOW.",
  steps: [
    {
      ...leaf("branch", text("Depending on "), code("/order/status")),
      children: [
        { ...leaf("case", code("ACTIVE")), children: [CALL] },
        { ...leaf("case", text('<img src=x onerror="window.__pwned=1">')), never: true },
      ],
    },
  ],
  stepsHidden: 3,
  sourcesIntro: "Where the values it decides on may come from:",
  sources: [{ path: "/order/status", text: [text("the input of this service")] }],
  sourcesHidden: 0,
  limits: [],
};

function html(flow: FlowView, conditionValues: "included" | "excluded" = "included"): string {
  return renderToStaticMarkup(
    <MemoryRouter>
      <FlowContent flow={flow} conditionValues={conditionValues} />
    </MemoryRouter>,
  );
}

describe("FlowContent", () => {
  it("shows the steps, their conditions and where the tested fields come from", () => {
    const out = html(FLOW);
    expect(out).toContain("The steps in the order they run");
    expect(out).toContain("<span>Depending on </span><code>/order/status</code>:");
    expect(out).toContain("<code>ACTIVE</code>:");
    expect(out).toContain("<code>/order/status</code>: <span>the input of this service</span>");
    expect(out).toContain("never runs");
    expect(out).toContain("And 3 more steps not shown.");
  });

  it("renders hostile text inert and links only analysed services", () => {
    const out = html(FLOW);
    expect(out).not.toContain("<img");
    expect(out).toContain("&lt;img src=x onerror=&quot;window.__pwned=1&quot;&gt;");
    expect(out.match(/href="\/s\/orders\.api%3AvalidateOrder"/g)).toHaveLength(1);
    expect(out).not.toContain('href="javascript');
  });

  it("keeps links out of the summary of a step that can be folded", () => {
    const helper = leaf("transformer", text("Maps data with "), code("common:toUpper"));
    const out = html({ ...FLOW, steps: [{ ...CALL, children: [helper] }] });
    const summary = /<summary>(.*?)<\/summary>/s.exec(out);
    expect(summary?.[1]).not.toContain("<a ");
    expect(out).toContain('<p class="flow-open"><a');
  });

  it("says when condition values are left out", () => {
    expect(html(FLOW, "excluded")).toContain("Condition values (case labels) are not included");
    expect(html(FLOW)).not.toContain("Condition values (case labels) are not included");
  });
});
