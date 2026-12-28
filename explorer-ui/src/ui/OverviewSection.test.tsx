import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { Description, DescriptionSection, Segment } from "../contract";
import { OverviewSection } from "./OverviewSection";

const text = (value: string): Segment[] => [{ kind: "text", text: value }];

const render = (sections: DescriptionSection[]) => {
  const description: Description = {
    state: "approved",
    model: "some-model",
    detail: null,
    unverifiedNames: [],
    factsMismatch: false,
    factsChanged: false,
    sections,
  };
  return renderToStaticMarkup(
    <MemoryRouter>
      <OverviewSection id="title" title="What happens" description={description} missing="None." />
    </MemoryRouter>,
  );
};

describe("OverviewSection", () => {
  it("folds the chapters of a long text away under their number", () => {
    const part = (heading: string) => ({
      heading: text(heading),
      paragraphs: [text("Stores the claim.")],
      items: [text("On the kind.")],
    });
    const out = render([
      { key: "whatHappens", paragraphs: [], items: [text("Stage 1: Stores it.")], parts: [] },
      {
        key: "detailedFlow",
        paragraphs: [],
        items: [],
        parts: [part("Part 1: Stage 1"), part("Part 2: Stage 2")],
      },
      { key: "failures", paragraphs: [text("Nothing.")], items: [], parts: [] },
    ]);

    expect(out).toContain("<summary>Detailed flow, in 2 parts</summary>");
    expect(out).not.toContain("<details open");
    expect(out).toContain("<h4><span>Part 2: Stage 2</span></h4>");
    expect(out.indexOf("Stage 1: Stores it.")).toBeLessThan(out.indexOf("<details"));
    expect(out.indexOf("</details>")).toBeLessThan(out.indexOf("When something fails"));
  });

  it("shows a short text without anything folded away", () => {
    const out = render([
      { key: "purpose", paragraphs: [text("Takes a claim.")], items: [], parts: [] },
    ]);

    expect(out).toContain("<h3>Purpose</h3>");
    expect(out).not.toContain("<details");
  });
});
