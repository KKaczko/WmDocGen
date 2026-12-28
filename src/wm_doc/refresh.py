"""When a description is written again, and what is remembered about refused answers.

A normal run asks the model only where something is missing: no description, changed facts, a
draft kept although it failed the checks, or other glossary meanings. Two wider runs exist:

- `--update-drafts` also writes the drafts again that were made with another model, detail level
  or prompts (:class:`Recipe`). Answers in the cache still count.
- `--regenerate` writes every unedited draft again with new answers, once per
  :func:`generation_id`: the same command continues an interrupted run, and does nothing when it
  is complete. An updated wm-doc, model, detail level, length or instructions start a new one.

Approved and edited texts are never written again, and an answer that fails the checks never
replaces a draft that passed them while the service is unchanged (:func:`is_good`).

:class:`RejectionLog` lists what is left without a good description because the answer was
refused: `_rejected.json` in the descriptions folder. It holds the kind of problem, never the
text of an answer. `--rejected` describes exactly these again, for example with a stronger model.
"""

from __future__ import annotations

import hashlib
import json
import os
import threading
from collections.abc import Collection, Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

from wm_doc.code_version import code_fingerprint
from wm_doc.service_docs import DETAIL_KEY, ServiceDoc

# Front-matter keys. `written_with`: hash of the prompts and instructions of a draft.
WRITTEN_WITH_KEY = "written_with"
# The `--regenerate` run that wrote the draft, or that kept it because its answer was refused.
GENERATION_KEY = "generation"
# Recipes whose answer was refused while this text passed, so they do not make it "older".
KEPT_AGAINST_KEY = "kept_against"
MAX_KEPT_AGAINST = 5

REJECTED_FILE = "_rejected.json"
REJECTED_FORMAT = "wm-doc-rejected.v1"

_HASH_LENGTH = 12
# What shapes a description: reading the facts, building the prompts and checking the answers.
DESCRIBE_MODULES = (
    "describer",
    "describe_parts",
    "describe_chapters",
    "entrypoint_docs",
    "overviews",
)


class Need(StrEnum):
    """Why a description is written, in the words of the preview."""

    NONE = "nothing changed"
    NEW = "no description yet"
    CHANGED = "facts changed"
    UNVERIFIED = "the draft does not pass the checks"
    PARTS = "the model failed at a part of it"  # with --rejected
    GLOSSARY = "other glossary meanings"
    OLDER = "written with another model, detail level or prompts"
    REGENERATE = "not yet part of this clean generation"
    REDO = "asked for with --redo-drafts"


class Refresh(StrEnum):
    """How far a run goes beyond what is missing or changed."""

    CHANGED = "changed"
    UPDATE = "update"  # --update-drafts
    REGENERATE = "regenerate"  # --regenerate
    REDO = "redo"  # --redo-drafts


def short_hash(*parts: str) -> str:
    digest = hashlib.sha256()
    for part in parts:
        encoded = part.encode("utf-8")
        digest.update(f"{len(encoded)}\0".encode())
        digest.update(encoded)
    return digest.hexdigest()[:_HASH_LENGTH]


@dataclass(frozen=True)
class Recipe:
    """What a draft is written with, apart from the facts: model, detail level and prompts."""

    model: str
    detail: str  # "" for overviews and entry points
    whole: str  # hash of the prompts for one request
    parts: str = ""  # the same for a large service described in parts, when that is possible

    @property
    def id(self) -> str:
        return short_hash(self.model, self.detail, self.whole, self.parts)

    def prompts(self, in_parts: bool) -> str:
        return self.parts if in_parts and self.parts else self.whole


def checks_version() -> str:
    """The code that builds prompts and checks answers. Another version may accept an answer
    that was refused, so what was remembered about it no longer counts."""
    return code_fingerprint(*DESCRIBE_MODULES)


def generation_id(model: str, detail: str, instructions: str, length: str = "") -> str:
    """Names one clean generation; the same inputs and the same wm-doc give the same name."""
    return short_hash(checks_version(), model, detail, instructions, length)


def is_good(doc: ServiceDoc | None, current_hash: str) -> bool:
    """A text that passed the checks and describes the facts as they are now."""
    return (
        doc is not None
        and doc.facts_hash == current_hash
        and not doc.unverified_names
        and not doc.unverified_flow
    )


def is_older(doc: ServiceDoc, recipe: Recipe) -> bool:
    """Whether the draft was written with something else than this run would use.

    Drafts written before wm-doc recorded it count as older.
    """
    extra = doc.extra_front_matter
    same = (
        doc.model == recipe.model
        and str(extra.get(DETAIL_KEY, "")) == recipe.detail
        and extra.get(WRITTEN_WITH_KEY) == recipe.prompts(doc.in_parts)
    )
    return not same and recipe.id not in _kept_against(extra)


def draft_need(
    doc: ServiceDoc | None,
    current_hash: str,
    recipe: Recipe,
    mode: Refresh,
    generation: str,
    *,
    glossary_changed: bool,
    retry_parts: bool = False,
) -> Need:
    """Why the description has to be written, or NONE to keep the text of the file."""
    if doc is None:
        return Need.NEW
    if doc.protected:
        return Need.NONE
    if doc.facts_hash != current_hash:
        return Need.CHANGED
    if not is_good(doc, current_hash):
        return Need.UNVERIFIED
    if retry_parts and doc.tool_parts:
        return Need.PARTS
    if glossary_changed:
        return Need.GLOSSARY
    if mode is Refresh.REDO:
        return Need.REDO
    if mode is Refresh.REGENERATE and doc.extra_front_matter.get(GENERATION_KEY) != generation:
        return Need.REGENERATE
    if mode is Refresh.UPDATE and is_older(doc, recipe):
        return Need.OLDER
    return Need.NONE


@dataclass(frozen=True)
class Rejection:
    """Why there is no good description: never what the model wrote."""

    reason: str
    model: str
    detail: str
    recipe: str  # `Recipe.id` of the refused answer


def mark_written(
    extra: dict[str, Any],
    recipe: Recipe,
    *,
    in_parts: bool,
    generation: str,
    rejection: Rejection | None,
) -> None:
    """Record in the front matter of a new draft what it was written with.

    `rejection` is what the log says about it: that recipe failed here, so a later run with it
    does not take this draft for an older one.
    """
    extra[WRITTEN_WITH_KEY] = recipe.prompts(in_parts)
    extra.pop(GENERATION_KEY, None)
    extra.pop(KEPT_AGAINST_KEY, None)
    if generation:
        extra[GENERATION_KEY] = generation
    if rejection is not None and rejection.recipe and rejection.recipe != recipe.id:
        extra[KEPT_AGAINST_KEY] = [rejection.recipe]


def mark_kept(extra: dict[str, Any], recipe: Recipe, generation: str) -> None:
    """Record that this text stays because the answer that would replace it was refused."""
    earlier = [item for item in _kept_against(extra) if item != recipe.id]
    extra[KEPT_AGAINST_KEY] = [*earlier, recipe.id][-MAX_KEPT_AGAINST:]
    if generation:
        extra[GENERATION_KEY] = generation


def _kept_against(extra: Mapping[str, Any]) -> list[str]:
    value = extra.get(KEPT_AGAINST_KEY)
    return [str(item) for item in value] if isinstance(value, list) else []


class RejectionLog:
    """`_rejected.json`: the descriptions whose last answer did not pass the checks.

    Changed as each result comes in, so an interrupted run keeps what it found. The file is
    read again before each change, because another run may work on another package.
    """

    def __init__(self, docs_dir: Path) -> None:
        self.path = docs_dir / REJECTED_FILE
        self._lock = threading.Lock()

    def read(self) -> dict[str, Rejection]:
        try:
            payload = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        items = payload.get("items") if isinstance(payload, dict) else None
        if not isinstance(items, dict):
            return {}
        return {
            str(key): Rejection(*(str(item.get(name, "")) for name in _FIELDS))
            for key, item in items.items()
            if isinstance(item, dict)
        }

    def put(self, key: str, rejection: Rejection) -> None:
        with self._lock:
            items = self.read()
            if items.get(key) != rejection:
                self._write({**items, key: rejection})

    def drop(self, key: str) -> None:
        with self._lock:
            items = self.read()
            if items.pop(key, None) is not None:
                self._write(items)

    def _write(self, items: dict[str, Rejection]) -> None:
        if not items:
            self.path.unlink(missing_ok=True)
            return
        payload = {
            "format": REJECTED_FORMAT,
            "items": {
                key: {name: getattr(items[key], name) for name in _FIELDS}
                for key in sorted(items, key=lambda name: (name.casefold(), name))
            },
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(temp, self.path)


_FIELDS = ("reason", "model", "detail", "recipe")


def without_good_text(
    keys: Iterable[str], logged: Collection[str], docs: Mapping[str, ServiceDoc]
) -> list[str]:
    """What `--rejected` selects: the logged ones and drafts the model failed at in part."""
    return [
        key
        for key in keys
        if key in logged or ((doc := docs.get(key)) is not None and failure_in_text(doc))
    ]


def failure_in_text(doc: ServiceDoc) -> str:
    """What is left of a refused answer in an unedited draft; "" when nothing is."""
    if doc.protected:
        return ""
    if doc.unverified_names or doc.unverified_flow:
        return "the draft is kept although it does not pass the checks"
    if doc.tool_parts:
        return f"{doc.tool_parts} part(s) written by the tool, not by the model"
    return ""
