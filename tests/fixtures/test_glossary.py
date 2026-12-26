"""The owner's glossary: reading the file, finding terms, and what reaches the model."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from describe_answers import flow_items
from fake_model import FakeModel
from flowxml import FlowPackage, invoke, string
from typer.testing import CliRunner

from wm_doc.cli import app
from wm_doc.config import load_config
from wm_doc.describer import DescribeOptions, DescribeOutcome, approve_docs, describe_services
from wm_doc.glossary import (
    GLOSSARY_HEADING,
    GLOSSARY_KEY,
    MAX_TERMS_PER_PROMPT,
    Glossary,
    GlossaryError,
    load_glossary,
)
from wm_doc.ir import AnalysisResult
from wm_doc.overviews import describe_overviews
from wm_doc.service_docs import DocState, doc_path, read_doc

CHECK_KRS = "orders.krs:checkKRSEntry"
PLAIN = "orders.api:copyFields"
EXAMPLE = Path(__file__).resolve().parents[2] / "examples" / "glossary.yml"


def _glossary(tmp_path: Path, text: str) -> Glossary:
    path = tmp_path / "glossary.yml"
    path.write_text(text, encoding="utf-8")
    return load_glossary(path)


def _found(tmp_path: Path, text: str, facts: str) -> list[str]:
    note = _glossary(tmp_path, text).note(facts)
    return [line.strip().split(":", 1)[0] for line in note.text.splitlines()[1:]]


# --- the file ------------------------------------------------------------------------------


def test_terms_keep_their_text_even_when_yaml_has_another_meaning(tmp_path: Path) -> None:
    glossary = _glossary(tmp_path, "NO: order number\n007: agent code\n'ON, onr': offer number\n")

    assert [(term.shown, term.meaning) for term in glossary.terms] == [
        ("NO", "order number"),
        ("007", "agent code"),
        ("ON, onr", "offer number"),
    ]


def test_no_file_and_an_empty_file_mean_no_glossary(tmp_path: Path) -> None:
    assert not load_glossary(None)
    assert not _glossary(tmp_path, "# only a comment\n")


@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("KRS: a\nOC: b: c\n", r"line 2: not valid YAML"),
        ("- KRS\n- OC\n", r"line 1: write one"),
        ("KRS: a\nOC:\n  nested: b\n", r"line 2: write one"),
        ("KRS: a\nOC:\n", r"line 2: the meaning is empty"),
        ("KRS: a\nOC: b\nkrs: c\n", r"line 3: this term is already on line 1"),
        ("'--': a\n", r"line 1: a term needs at least one letter"),
        ("KRS: password=hunter2horse\n", r"line 1: it holds text that must not be published"),
        ("KRS: " + "x" * 301 + "\n", r"line 1: a term has at most 80 characters"),
    ],
)
def test_a_wrong_line_is_named(tmp_path: Path, text: str, message: str) -> None:
    with pytest.raises(GlossaryError, match=message):
        _glossary(tmp_path, text)


def test_a_rejected_line_does_not_repeat_its_text(tmp_path: Path) -> None:
    with pytest.raises(GlossaryError) as caught:
        _glossary(tmp_path, "KRS: password=hunter2horse\n")

    assert "hunter2horse" not in str(caught.value)


def test_the_example_file_is_valid() -> None:
    assert load_glossary(EXAMPLE).terms


# --- finding terms -------------------------------------------------------------------------


@pytest.mark.parametrize(
    "facts",
    [
        "CALL orders.krs:check",
        "  krs_number: string",
        "CALL a.b:getKRSData",
        "copy /krs -> /number",
        "status is `KRS`",
    ],
)
def test_a_term_is_found_inside_names(tmp_path: Path, facts: str) -> None:
    assert _found(tmp_path, "KRS: National Court Register\n", facts) == ["KRS"]


def test_a_term_is_not_found_inside_another_word(tmp_path: Path) -> None:
    facts = "CALL a.b:markrsState and response"

    assert _found(tmp_path, "KRS: register\nPO: purchase order\n", facts) == []


def test_a_term_in_capitals_is_not_the_lower_case_word(tmp_path: Path) -> None:
    facts = "service a:b  // kopiuje dane po zapisie do bazy"

    assert _found(tmp_path, "PO: purchase order\nDO: district office\n", facts) == []
    assert _found(tmp_path, "PO, po: purchase order\n", "  po: string") == ["PO, po"]
    assert _found(tmp_path, "PO: purchase order\n", "  poNumber: string") == ["PO"]


def test_a_term_of_several_words_is_found_in_every_writing(tmp_path: Path) -> None:
    text = "numer polisy: policy number\n"

    for facts in ("  numerPolisy: string", "  numer_polisy: string", "// zapis numer polisy"):
        assert _found(tmp_path, text, facts) == ["numer polisy"]
    assert _found(tmp_path, text, "  numer: string\n  polisy: string") == []


def test_polish_letters_match_with_and_without_diacritics(tmp_path: Path) -> None:
    assert _found(tmp_path, "zgłoszenie: claim report\n", "CALL a:zapiszZgloszenie") == [
        "zgłoszenie"
    ]


def test_a_prompt_gets_a_limited_number_of_terms_in_file_order(tmp_path: Path) -> None:
    names = [f"term{index}x" for index in range(MAX_TERMS_PER_PROMPT + 5)]
    glossary = _glossary(tmp_path, "".join(f"{name}: meaning\n" for name in names))

    note = glossary.note(" ".join(reversed(names)))

    assert (note.terms, note.left_out) == (MAX_TERMS_PER_PROMPT, 5)
    assert note.text.splitlines()[1].strip() == "term0x: meaning"


# --- prompts and drafts --------------------------------------------------------------------


@pytest.fixture(scope="module")
def packages(tmp_path_factory: pytest.TempPathFactory) -> FlowPackage:
    package = FlowPackage(tmp_path_factory.mktemp("glossary"), "Orders")
    package.service(PLAIN)
    package.service(CHECK_KRS, invoke(PLAIN), inputs=[string("krsNumber")])
    return package


@pytest.fixture(scope="module")
def analysis(packages: FlowPackage) -> AnalysisResult:
    return packages.analyze()


def _answer(prompt: str) -> dict[str, Any]:
    return {
        "purpose": "Checks an entry of the register.",
        "usage": "Used by no service.",
        "data_effects": "None.",
        "steps": ["Calls the listed services."],
        "detailed_steps": flow_items(prompt),
        "error_handling": "Not shown in the facts.",
        "designer_comment": "Checks an entry.",
    }


def _options(tmp_path: Path, packages: FlowPackage, **overrides: Any) -> DescribeOptions:
    values: dict[str, Any] = {
        "model": "fake-model",
        "scan_root": packages.root,
        "config": load_config(None),
        "docs_dir": tmp_path / "service-docs",
    }
    values.update(overrides)
    return DescribeOptions(**values)


TEXT = "KRS: National Court Register\nSARA: policy system\n"


def test_only_terms_of_the_service_reach_its_prompt(
    analysis: AnalysisResult, packages: FlowPackage, tmp_path: Path
) -> None:
    model = FakeModel(_answer)
    options = _options(tmp_path, packages, glossary=_glossary(tmp_path, TEXT))

    _results, stats = describe_services(analysis, [PLAIN, CHECK_KRS], model, options)

    plain, check = model.prompts
    assert "  KRS: National Court Register" in check and GLOSSARY_HEADING in check
    assert "SARA" not in check
    # Its caller's name holds the term, so the called service is explained too.
    assert "KRS: National Court Register" in plain
    assert stats.glossary_prompts == 2


def test_a_prompt_without_terms_is_unchanged(
    analysis: AnalysisResult, packages: FlowPackage, tmp_path: Path
) -> None:
    without, with_other = FakeModel(_answer), FakeModel(_answer)
    describe_services(analysis, [CHECK_KRS], without, _options(tmp_path / "a", packages))
    describe_services(
        analysis,
        [CHECK_KRS],
        with_other,
        _options(tmp_path / "b", packages, glossary=_glossary(tmp_path, "SARA: policy system\n")),
    )

    assert without.requests[0].messages == with_other.requests[0].messages
    doc = read_doc(doc_path(tmp_path / "b" / "service-docs", "Orders", CHECK_KRS))
    assert doc is not None and GLOSSARY_KEY not in doc.extra_front_matter


def test_names_used_in_a_meaning_may_be_used_in_the_answer(
    analysis: AnalysisResult, packages: FlowPackage, tmp_path: Path
) -> None:
    def answer(prompt: str) -> dict[str, Any]:
        return {**_answer(prompt), "purpose": "Checks the company in eKRS."}

    def outcome(name: str, glossary: Glossary) -> DescribeOutcome:
        options = _options(tmp_path / name, packages, glossary=glossary)
        results, _ = describe_services(analysis, [CHECK_KRS], FakeModel(answer), options)
        return results[0].outcome

    assert outcome("with", _glossary(tmp_path, "KRS: register read through eKRS\n")) is (
        DescribeOutcome.GENERATED
    )
    assert outcome("without", Glossary()) is DescribeOutcome.REJECTED


def test_a_changed_meaning_rewrites_drafts_but_never_approved_text(
    analysis: AnalysisResult, packages: FlowPackage, tmp_path: Path
) -> None:
    def run(text: str | None) -> DescribeOutcome:
        glossary = _glossary(tmp_path, text) if text is not None else Glossary()
        results, _ = describe_services(
            analysis,
            [CHECK_KRS],
            FakeModel(_answer),
            _options(tmp_path, packages, glossary=glossary),
        )
        return results[0].outcome

    assert run(None) is DescribeOutcome.GENERATED
    assert run(TEXT) is DescribeOutcome.GENERATED  # the draft had no meanings
    assert run(TEXT) is DescribeOutcome.UNCHANGED
    assert run(TEXT + "OC: liability insurance\n") is DescribeOutcome.UNCHANGED  # not used here
    assert run(None) is DescribeOutcome.UNCHANGED  # a run without the file undoes nothing
    assert run("KRS: company register\n") is DescribeOutcome.GENERATED
    docs = tmp_path / "service-docs"
    approve_docs(docs, services=[CHECK_KRS])
    assert run("KRS: something else\n") is DescribeOutcome.PROTECTED
    doc = read_doc(doc_path(docs, "Orders", CHECK_KRS))
    assert doc is not None and doc.state() is DocState.APPROVED


def test_overviews_carry_the_terms_of_the_package(
    analysis: AnalysisResult, packages: FlowPackage, tmp_path: Path
) -> None:
    model = FakeModel(
        lambda _prompt: {
            "purpose": "Checks companies.",
            "items": ["Checks entries."],
            "entry_points": "Services nothing calls.",
            "systems_and_data": "None.",
        }
    )
    options = _options(tmp_path, packages, glossary=_glossary(tmp_path, TEXT))

    describe_overviews(analysis, ["Orders"], model, options, server=True)
    again, _ = describe_overviews(analysis, ["Orders"], model, options)

    package, server = model.prompts
    assert "  KRS: National Court Register" in package and "SARA" not in package
    assert GLOSSARY_HEADING not in server  # the server facts name packages, not services
    assert again[0].outcome is DescribeOutcome.UNCHANGED


def test_the_command_reads_the_file_and_names_a_wrong_line(
    packages: FlowPackage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = FakeModel(_answer)
    monkeypatch.setattr("wm_doc.cli.DESCRIBE_PROVIDER_FACTORY", lambda *a, **k: model)
    path = tmp_path / "glossary.yml"
    command = [
        "describe", str(packages.root), "--model", "m", "--service", CHECK_KRS, "--no-cache",
        "--docs-dir", str(tmp_path / "docs"), "--glossary", str(path),
    ]  # fmt: skip

    path.write_text("KRS\n", encoding="utf-8")
    wrong = CliRunner().invoke(app, command)
    path.write_text(TEXT, encoding="utf-8")
    right = CliRunner().invoke(app, command)

    assert wrong.exit_code == 2 and "GLOSSARY_INVALID: line 1" in wrong.output
    assert right.exit_code == 0, right.output
    assert "- prompts with glossary terms: 1" in right.output
    assert "National Court Register" in model.prompts[0]
