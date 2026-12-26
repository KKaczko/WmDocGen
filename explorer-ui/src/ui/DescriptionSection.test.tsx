import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router";
import { describe, expect, it } from "vitest";

import type { Description, Segment } from "../contract";
import { Blocks, UnverifiedNotes } from "./DescriptionSection";

const text = (value: string): Segment => ({ kind: "text", text: value });

describe("Blocks", () => {
  it("shows the parts of a large flow with their own headings and lists", () => {
    const out = renderToStaticMarkup(
      <MemoryRouter>
        <Blocks
          section={{
            key: "detailedFlow",
            paragraphs: [],
            items: [],
            parts: [
              {
                heading: [text("Part 1: Reading <b>")],
                paragraphs: [[text("Reads the batch.")]],
                items: [[text("First.")], [text("Second.")]],
              },
              { heading: [text("Part 2")], paragraphs: [], items: [[text("Third.")]] },
            ],
          }}
        />
      </MemoryRouter>,
    );
    expect(out).toContain("<h4><span>Part 1: Reading &lt;b&gt;</span></h4>");
    expect(out).toContain("<p><span>Reads the batch.</span></p>");
    expect(out.match(/<ol>/g)).toHaveLength(2);
    expect(out.indexOf("Second.")).toBeLessThan(out.indexOf("Part 2"));
  });
});

describe("UnverifiedNotes", () => {
  const draft: Description = {
    state: "draft",
    model: "some-model",
    detail: null,
    unverifiedNames: [],
    factsMismatch: false,
    factsChanged: true,
    sections: [],
  };

  it("says that a draft is older than its facts", () => {
    expect(renderToStaticMarkup(<UnverifiedNotes description={draft} />)).toContain(
      "The facts changed after this text was written.",
    );
  });

  it("leaves it to the state of an approved text and says nothing about a current one", () => {
    const approved: Description = { ...draft, state: "stale" };
    const current: Description = { ...draft, factsChanged: false };
    expect(renderToStaticMarkup(<UnverifiedNotes description={approved} />)).toBe("");
    expect(renderToStaticMarkup(<UnverifiedNotes description={current} />)).toBe("");
  });
});
