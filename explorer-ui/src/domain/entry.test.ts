import { describe, expect, it } from "vitest";

import type { LineNode } from "./entry";
import { nestLines } from "./entry";

const line = (depth: number, text: string) => ({
  depth,
  text: [{ kind: "text" as const, text }],
});

function shape(nodes: readonly LineNode[]): unknown[] {
  return nodes.map(({ line: item, children }) => {
    const [first] = item.text;
    return [first?.kind === "text" ? first.text : "", ...shape(children)];
  });
}

describe("nestLines", () => {
  it("puts deeper lines below the line above them", () => {
    const lines = [line(0, "a"), line(1, "b"), line(2, "c"), line(1, "d"), line(0, "e")];

    expect(shape(nestLines(lines))).toEqual([["a", ["b", ["c"]], ["d"]], ["e"]]);
  });

  it("keeps a line whose parent is missing", () => {
    expect(shape(nestLines([line(2, "a"), line(1, "b")]))).toEqual([["a"], ["b"]]);
  });
});
