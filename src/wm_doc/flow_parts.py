"""Splitting a large FLOW service into parts a model can describe one at a time.

A flow with many calls neither fits a prompt in full nor an answer of a sensible length, so
`describe` asks about it part by part and then puts the description together
(`describe_parts`). A part is a run of whole steps in the order they run. It is cut where the
flow itself has a boundary: between steps, never between a step and its mappings, never right
after a heading such as a BRANCH or a case, and rather between outer steps than inside a
nested block. When a cut does fall inside a block, the part starts with the headings around
it, so its conditions stay visible.

Everything here is deterministic and works on the lines the pseudo-code already has
(`pseudocode.flow_step_lines`); nothing is reworded.
"""

from __future__ import annotations

import math
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from wm_doc.pseudocode import SQL_SHOWN_BEFORE, LineKind, StepLine

LARGE_CALLS = 20  # a flow with more calls that matter is described in parts
PART_CALLS = 12  # calls that matter in one part
PART_CHARS = 24_000  # pseudo-code of one part, also when the context window has more room
MAX_PARTS = 20  # beyond it parts get more calls instead of becoming more
SMALL_REST_CALLS = 2  # a rest this small joins the part before it

AROUND = "  (around this part)"
SQL_IN_EARLIER_CALL = "SQL: the same as for the first call of this service"


@dataclass(frozen=True, slots=True)
class FlowPart:
    start: int  # index of its first line
    around: tuple[StepLine, ...]  # headings of the blocks it starts inside of
    lines: tuple[StepLine, ...]

    @property
    def refs(self) -> frozenset[str]:
        """The ids of its own steps, decisions and cases."""
        return frozenset(line.ref for line in self.lines if line.ref)

    @property
    def shown(self) -> frozenset[str]:
        """The ids its text shows: its own and those of the blocks around it."""
        return self.refs | {line.ref for line in self.around if line.ref}

    def text(self) -> str:
        around = [f"{line.text}{AROUND}" for line in self.around]
        own = [line.text.replace(SQL_SHOWN_BEFORE, SQL_IN_EARLIER_CALL) for line in self.lines]
        return "\n".join(around + own)


def largest_step(lines: Sequence[StepLine]) -> int:
    """Characters of the largest piece that is never split."""
    bounds = [0, *_cuts(lines), len(lines)]
    return max(
        sum(len(line.text) + 1 for line in lines[start:end])
        for start, end in zip(bounds, bounds[1:], strict=False)
    )


def split_steps(
    lines: Sequence[StepLine], significant: Collection[str], max_chars: int
) -> tuple[FlowPart, ...]:
    """The flow in parts of at most `max_chars` characters and PART_CALLS `significant` calls.

    A single step larger than that is a part of its own. `significant` holds call ids.
    """
    cuts = _cuts(lines)
    chars = [0]
    calls = [0]
    for line in lines:
        chars.append(chars[-1] + len(line.text) + 1)
        calls.append(calls[-1] + (line.ref in significant))
    end = len(lines)
    max_calls = max(PART_CALLS, math.ceil(calls[end] / MAX_PARTS))

    bounds = [0]
    while bounds[-1] < end:
        start = bounds[-1]
        around = sum(len(line.text) + len(AROUND) + 1 for line in _around(lines, start))
        # How full a part from `start` to each boundary is: 1.0 is the limit.
        full = {
            cut: max(
                (chars[cut] - chars[start] + around) / max_chars,
                (calls[cut] - calls[start]) / max_calls,
            )
            for cut in [*(cut for cut in cuts if cut > start), end]
        }
        if full[end] <= 1:
            break
        fitting = [cut for cut, share in full.items() if share <= 1]
        if not fitting:
            bounds.append(next(iter(full)))
            continue
        # At least half full, then the outermost boundary, then the fullest part.
        candidates = [cut for cut in fitting if full[cut] >= 0.5] or fitting[-1:]
        bounds.append(min(candidates, key=lambda cut: (cuts[cut], -cut)))
    if bounds[-1] == end and len(bounds) > 1:
        bounds.pop()
    if len(bounds) > 1:
        before, last = bounds[-2:]
        if (
            calls[end] - calls[last] <= SMALL_REST_CALLS
            and calls[end] - calls[before] <= max_calls + SMALL_REST_CALLS
            and chars[end] - chars[before] <= max_chars
        ):
            bounds.pop()
    return tuple(
        FlowPart(start, tuple(_around(lines, start)), tuple(lines[start:stop]))
        for start, stop in zip(bounds, [*bounds[1:], end], strict=True)
    )


def _cuts(lines: Sequence[StepLine]) -> dict[int, int]:
    """Where a part may start: index of a step's first line -> how deep the step is."""
    found: dict[int, int] = {}
    leaf: int | None = None  # the depth of the single step whose lines follow
    for index, line in enumerate(lines):
        if line.kind is LineKind.DETAIL or (leaf is not None and line.depth > leaf):
            continue
        leaf = line.depth if line.kind is LineKind.STEP else None
        if index and lines[index - 1].kind is not LineKind.BLOCK:
            found[index] = line.depth
    return found


def _around(lines: Sequence[StepLine], start: int) -> list[StepLine]:
    """The headings of the blocks that are open where line `start` begins, outermost first."""
    found: list[StepLine] = []
    if start >= len(lines):
        return found
    depth = lines[start].depth
    for line in reversed(lines[:start]):
        if line.kind is LineKind.BLOCK and line.depth < depth:
            found.append(line)
            depth = line.depth
    return found[::-1]
