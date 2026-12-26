import type { EntryLine } from "../contract";

export interface LineNode {
  readonly line: EntryLine;
  readonly children: LineNode[];
}

/** Lines with a depth as a tree: a deeper line belongs to the last shallower line above it. */
export function nestLines(lines: readonly EntryLine[]): LineNode[] {
  const roots: LineNode[] = [];
  const open: LineNode[] = [];
  for (const line of lines) {
    while (open.length > 0 && (open.at(-1)?.line.depth ?? 0) >= line.depth) open.pop();
    const node: LineNode = { line, children: [] };
    (open.at(-1)?.children ?? roots).push(node);
    open.push(node);
  }
  return roots;
}
