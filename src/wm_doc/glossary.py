"""The owner's glossary: what abbreviations and domain names mean.

A YAML file with one line per term, `spelling[, other spelling ...]: meaning`::

    KRS: National Court Register (company register)
    polNo, nrPol: insurance policy number

A model cannot know these words, and the packages do not explain them. For each prompt the tool
picks only the terms that occur in the facts of that service, package or entry point
(:meth:`Glossary.note`) and adds their meanings after the facts. Nothing else from the file is
sent, and a prompt in which no term occurs is unchanged.

Terms are compared by the word parts of a name, without case: `KRS` occurs in `getKRSData`,
`krs_number` and `orders.krs:check`, not in `markrs`. A term written in capitals does not match
a lone lower-case word (`PO` is not the word "po"); write the lower-case spelling next to it
(`PO, po`) when fields are named so.

Meanings are context for wording, not facts: they are not part of any facts hash, so a changed
glossary never marks an approved description as outdated. A draft records the hash of the
meanings it was written with (`glossary_hash`), and a run with a glossary writes unedited drafts
again when that differs.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from wm_doc.disclosure import unsafe_disclosure_label
from wm_doc.secret_guard import name_parts

MAX_TERMS = 5000
MAX_TERM_CHARS = 80
MAX_SPELLINGS = 10
MAX_MEANING_CHARS = 300
# Terms sent with one prompt, in the order of the file.
MAX_TERMS_PER_PROMPT = 40
# Front-matter key of a draft: the hash of the glossary lines its prompt carried.
GLOSSARY_KEY = "glossary_hash"

GLOSSARY_HEADING = (
    "glossary (what names and abbreviations in these facts mean, given by the documentation "
    "owner; use the meanings to explain them in plain words, but write every name exactly as "
    "in the facts; a meaning says nothing about what the service does):"
)

_CHUNK_RE = re.compile(r"[^\s`'\"(),;=<>\[\]{}|]+")


class GlossaryError(ValueError):
    """Raised when a glossary file cannot be used as written."""


@dataclass(frozen=True)
class _Spelling:
    parts: tuple[str, ...]
    # A single word in capitals: it does not match a lone lower-case word.
    strict: bool


@dataclass(frozen=True)
class GlossaryTerm:
    shown: str  # the spellings as written in the file
    meaning: str
    spellings: tuple[_Spelling, ...]


@dataclass(frozen=True)
class GlossaryNote:
    """The glossary lines of one prompt."""

    text: str = ""  # "" when no term occurs
    terms: int = 0
    left_out: int = 0  # terms that occur but are over MAX_TERMS_PER_PROMPT

    @property
    def hash(self) -> str:
        if not self.text:
            return ""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()[:16]

    def after(self, facts: str) -> str:
        """The facts followed by the glossary lines, or the facts alone."""
        return f"{facts}\n{self.text}" if self.text else facts


NO_NOTE = GlossaryNote()


@dataclass(frozen=True)
class Glossary:
    terms: tuple[GlossaryTerm, ...] = ()
    _lengths: frozenset[int] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        lengths = {len(item.parts) for term in self.terms for item in term.spellings}
        object.__setattr__(self, "_lengths", frozenset(length for length in lengths if length > 1))

    def __bool__(self) -> bool:
        return bool(self.terms)

    def note(self, facts: str) -> GlossaryNote:
        """The terms that occur in `facts`, with their meanings."""
        if not self.terms:
            return NO_NOTE
        words, named, runs = _names_in(facts, self._lengths)
        found = [
            term
            for term in self.terms
            if any(_occurs(item, words, named, runs) for item in term.spellings)
        ]
        if not found:
            return NO_NOTE
        shown = found[:MAX_TERMS_PER_PROMPT]
        lines = [GLOSSARY_HEADING, *(f"  {term.shown}: {term.meaning}" for term in shown)]
        return GlossaryNote("\n".join(lines), len(shown), len(found) - len(shown))


EMPTY_GLOSSARY = Glossary()


def is_outdated(glossary: Glossary, note: GlossaryNote, recorded: object) -> bool:
    """Whether a draft was written with other meanings than this run's glossary gives it.

    A run without a glossary never says so: it must not undo what a glossary improved.
    """
    return bool(glossary) and (recorded if isinstance(recorded, str) else "") != note.hash


def _names_in(
    facts: str, lengths: Iterable[int]
) -> tuple[set[str], set[str], set[tuple[str, ...]]]:
    """Every word part, the parts that are more than a lone lower-case word, and part runs."""
    words: set[str] = set()
    named: set[str] = set()
    runs: set[tuple[str, ...]] = set()
    lengths = tuple(lengths)
    for line in facts.splitlines():
        parts = name_parts(line)
        words.update(parts)
        for length in lengths:
            runs.update(
                tuple(parts[start : start + length]) for start in range(len(parts) - length + 1)
            )
    for chunk in set(_CHUNK_RE.findall(facts)):
        word = chunk.strip(".:!?*")
        if not (word.isalpha() and word.islower()):
            named.update(name_parts(word))
    return words, named, runs


def _occurs(
    item: _Spelling, words: set[str], named: set[str], runs: set[tuple[str, ...]]
) -> bool:
    if len(item.parts) > 1:
        return item.parts in runs
    return item.parts[0] in (named if item.strict else words)


def load_glossary(path: Path | None) -> Glossary:
    """Read and check a glossary file; the empty glossary when there is none."""
    if path is None:
        return EMPTY_GLOSSARY
    try:
        text = path.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError) as exc:
        raise GlossaryError("the file could not be read as UTF-8 text.") from exc
    try:
        # BaseLoader keeps every scalar as text: `NO`, `ON` or `007` stay what was written.
        root = yaml.compose(text, Loader=yaml.BaseLoader)
    except yaml.YAMLError as exc:
        mark = getattr(exc, "problem_mark", None)
        where = f"line {mark.line + 1}: " if mark is not None else ""
        raise GlossaryError(
            f"{where}not valid YAML; write `TERM: meaning`, and put a meaning that contains "
            '": " or " #" in double quotes.'
        ) from exc
    if root is None:
        return EMPTY_GLOSSARY
    if not isinstance(root, yaml.MappingNode):
        raise GlossaryError("line 1: write one `TERM: meaning` per line.")
    if len(root.value) > MAX_TERMS:
        raise GlossaryError(f"the file has more than {MAX_TERMS} terms.")
    terms: list[GlossaryTerm] = []
    seen: dict[tuple[str, ...], int] = {}
    for key, value in root.value:
        line = key.start_mark.line + 1
        term = _term(key, value, line)
        for parts in dict.fromkeys(item.parts for item in term.spellings):
            if parts in seen:
                raise GlossaryError(f"line {line}: this term is already on line {seen[parts]}.")
            seen[parts] = line
        terms.append(term)
    return Glossary(tuple(terms))


def _term(key: yaml.Node, value: yaml.Node, line: int) -> GlossaryTerm:
    if not isinstance(key, yaml.ScalarNode) or not isinstance(value, yaml.ScalarNode):
        raise GlossaryError(f"line {line}: write one `TERM: meaning` per line.")
    spellings = [part.strip() for part in key.value.split(",") if part.strip()]
    meaning = " ".join(value.value.split())
    if not spellings or len(spellings) > MAX_SPELLINGS:
        raise GlossaryError(f"line {line}: give a term 1 to {MAX_SPELLINGS} spellings.")
    if not meaning:
        raise GlossaryError(f"line {line}: the meaning is empty.")
    if len(meaning) > MAX_MEANING_CHARS or any(len(part) > MAX_TERM_CHARS for part in spellings):
        raise GlossaryError(
            f"line {line}: a term has at most {MAX_TERM_CHARS} characters and a meaning at "
            f"most {MAX_MEANING_CHARS}."
        )
    shown = ", ".join(spellings)
    # An answer that repeats such a text would fail the disclosure scan.
    label = unsafe_disclosure_label(f"{shown}: {meaning}")
    if label is not None:
        raise GlossaryError(f"line {line}: it holds text that must not be published ({label}).")
    found: list[_Spelling] = []
    for part in spellings:
        parts = tuple(name_parts(part))
        if not parts:
            raise GlossaryError(f"line {line}: a term needs at least one letter or digit.")
        found.append(_Spelling(parts, strict=len(parts) == 1 and part.isupper()))
    return GlossaryTerm(shown, meaning, tuple(found))
