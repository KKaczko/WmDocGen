"""What a description says about the services it calls: every one, when it runs, what it is
passed and what it does (`render.called_markdown`).

The tool writes this list from the facts and from the called services' own descriptions, so it
is complete whatever a model leaves out.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from describe_answers import flow_items
from fake_model import FakeModel
from flowxml import (
    FlowPackage,
    branch,
    case,
    copy,
    invoke,
    loop,
    map_,
    set_,
    string,
    transform,
    try_catch,
)

from wm_doc.config import load_config
from wm_doc.describer import DescribeOptions, DescribeResult, TextLength, describe_services
from wm_doc.ir import AnalysisResult
from wm_doc.render.service_markdown import write_service_markdown
from wm_doc.service_docs import doc_path, read_doc, write_doc

SUBJECT = "shop.api:ship"
READ, PACK, SEND, UNDO = "shop.db:read", "shop.box:pack", "shop.post:send", "shop.db:undo"
HEADING = "### What it calls"
Payload = dict[str, Any]


def _package(root: Path) -> FlowPackage:
    pkg = FlowPackage(root, "Shop")
    for name in (READ, PACK, SEND, UNDO):
        pkg.service(name, inputs=[string("id")], outputs=[string("status")])
    pkg.service(
        SUBJECT,
        invoke(READ, inputs=[copy("/orderId", "/id"), set_("/mode", "FULL")]),
        loop(
            branch(
                case("BOX", invoke(PACK, inputs=[copy("/lines/id", "/id")])),
                case("BAG", invoke(PACK, inputs=[copy("/lines/id", "/id")])),
                switch="/lines/kind",
            ),
            in_array="/lines",
        ),
        try_catch([invoke(SEND)], [invoke(UNDO)]),
        invoke("partner.api:notify"),
        invoke("pub.publish:publish"),
        invoke("pub.string:concat"),
        invoke("pub.string:concat"),
        inputs=[string("orderId")],
    )
    return pkg


def _asked(prompt: str) -> str:
    """The service a prompt is about."""
    return prompt.split("Facts:\n```\n", 1)[1].splitlines()[0].split()[1].strip("`")


def _answer(prompt: str) -> Payload:
    name = _asked(prompt)
    return {
        "purpose": f"Does the work of `{name}`. It is a second sentence.",
        "usage": "Not shown in the facts.",
        "data_effects": "Not shown in the facts.",
        "steps": ["Runs."],
        "detailed_steps": flow_items(prompt),
        "error_handling": "Not shown in the facts.",
        "designer_comment": "Runs.",
    }


class Setup:
    def __init__(self, tmp_path: Path) -> None:
        self.root = tmp_path / "packages"
        self.analysis: AnalysisResult = _package(self.root).analyze()
        self.docs = tmp_path / "service-docs"
        self.site = tmp_path / "site"

    def describe(
        self, *names: str, answer: Callable[[str], Payload] = _answer, **overrides: Any
    ) -> list[DescribeResult]:
        options = DescribeOptions(
            model="fake-model",
            scan_root=self.root,
            config=load_config(None),
            docs_dir=self.docs,
            **overrides,
        )
        return describe_services(self.analysis, list(names), FakeModel(answer), options)[0]

    def path(self, name: str = SUBJECT) -> Path:
        return doc_path(self.docs, "Shop", name)

    def calls(self) -> str:
        """The list in the description file of the subject."""
        text = self.path().read_text(encoding="utf-8")
        assert text.index("wm-doc:facts:start") < text.index(HEADING)
        return text.split(HEADING)[1].split("\n### ")[0]

    def page(self) -> str:
        docs = {name: doc for name in (SUBJECT, READ) if (doc := read_doc(self.path(name)))}
        write_service_markdown(self.site, self.analysis.services, service_docs=docs)
        return (self.site / "services" / "shop.api_ship.md").read_text(encoding="utf-8")


def test_every_call_is_listed_with_its_context_and_what_it_does(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(READ, PACK, SEND, UNDO, SUBJECT)

    lines = setup.calls().splitlines()

    first = lines.index(f"1. `{READ}`: Does the work of `{READ}`. It is a second sentence.")
    assert lines[first + 1 : first + 3] == [
        "   - Passes: `id` from `/orderId`; `mode` = `FULL`",
        "   - Declared outputs: status: string",
    ]
    assert (
        f"2. `{PACK}`, once per element of `/lines`, when `/lines/kind` is `BOX`: "
        f"Does the work of `{PACK}`. It is a second sentence."
    ) in lines
    # The same service again: another condition, the same description.
    assert (
        f"3. `{PACK}`, once per element of `/lines`, when `/lines/kind` is `BAG`: see 2."
    ) in lines
    assert any(line.startswith(f"4. `{SEND}`: Does") for line in lines)
    undo = next(line for line in lines if line.startswith(f"5. `{UNDO}`, after "))
    assert undo.endswith(f"Does the work of `{UNDO}`. It is a second sentence.")
    assert "6. `partner.api:notify`: outside the analysed packages." in lines
    assert any(line.startswith("7. `pub.publish:publish`: ") for line in lines)


def test_platform_helpers_are_counted_in_one_line(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(SUBJECT)

    helpers = [line for line in setup.calls().splitlines() if "pub.string:concat" in line]

    assert len(helpers) == 1
    assert helpers[0].startswith("Platform helpers: `pub.string:concat` (")
    assert helpers[0].endswith(", 2 calls).")


def test_a_service_without_a_description_is_told_from_the_facts(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(SUBJECT)

    line = next(line for line in setup.calls().splitlines() if line.startswith(f"1. `{READ}`"))

    assert line.startswith(f"1. `{READ}`: not described yet. ")


def test_the_list_follows_the_descriptions_without_the_model(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(READ, SUBJECT)
    approved = read_doc(setup.path(READ))
    assert approved is not None
    approved.narrative = approved.narrative.replace("Does the work of", "Loads the order for")
    write_doc(setup.path(READ), approved)

    def never(_prompt: str) -> Payload:
        raise AssertionError("nothing changed, so nothing is asked")

    setup.describe(SUBJECT, answer=never)

    assert f"1. `{READ}`: Loads the order for `{READ}`." in setup.calls()


def test_a_text_that_failed_the_checks_is_not_repeated(tmp_path: Path) -> None:
    setup = Setup(tmp_path)

    def invents(prompt: str) -> Payload:
        payload = _answer(prompt)
        if _asked(prompt) != SUBJECT:
            payload["purpose"] = "Writes to `secret.ledger:book`."
        return payload

    setup.describe(READ, SUBJECT, answer=invents, keep_unverified=True)

    assert "secret.ledger:book" in setup.path(READ).read_text(encoding="utf-8")
    assert "secret.ledger:book" not in setup.calls()
    assert f"1. `{READ}`: not described yet. " in setup.calls()


def test_transformers_and_calls_that_never_run_are_listed(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path / "packages", "Shop")
    pkg.service(READ)
    pkg.service(PACK)
    pkg.service(
        SUBJECT,
        map_(transform(READ, inputs=[copy("/a", "/id")], outputs=[copy("/status", "/b")])),
        branch(
            case("A", invoke(SEND)),
            case("A", invoke(PACK)),
            switch="/kind",
        ),
    )
    setup = Setup.__new__(Setup)
    setup.root, setup.docs = tmp_path / "packages", tmp_path / "service-docs"
    setup.analysis = pkg.analyze()
    setup.describe(SUBJECT)

    text = setup.calls()

    assert f"1. `{READ}` (as a transformer in a map): " in text
    assert f"3. `{PACK}` (never runs): " in text


def test_the_service_page_has_the_same_list(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(READ, SUBJECT)

    page = setup.page()

    section = page.split("## Calls\n")[1].split("\n## ")[0]
    assert f"1. `{READ}`: Does the work of `{READ}`. It is a second sentence." in section
    assert "   - Passes: `id` from `/orderId`; `mode` = `FULL`" in section
    assert f"4. `{SEND}`: not described yet. " in section


# --- what the model is told about the called services -----------------------------------------

BLOCK = "called services, from their own descriptions"


def _reads(prompt: str) -> Payload:
    payload = _answer(prompt)
    if _asked(prompt) == READ:
        payload["data_effects"] = "Reads the order and locks it."
    return payload


def _prompts(setup: Setup, **overrides: Any) -> dict[str, str]:
    """The prompt about each service of a run over the package."""
    model = FakeModel(_reads)
    options = DescribeOptions(
        model="fake-model",
        scan_root=setup.root,
        config=load_config(None),
        docs_dir=setup.docs,
        **overrides,
    )
    describe_services(setup.analysis, [READ, PACK, SUBJECT], model, options)
    return {_asked(prompt): prompt for prompt in model.prompts}


def test_the_model_reads_what_the_called_services_are_for(tmp_path: Path) -> None:
    prompt = _prompts(Setup(tmp_path))[SUBJECT]

    assert "what the called service does" in prompt
    block = prompt.split(BLOCK)[1].split("```")[0]
    assert (
        f"  {READ}: Does the work of `{READ}`. It is a second sentence. "
        "Data: Reads the order and locks it.\n"
    ) in block
    assert block.count(f"  {PACK}: ") == 1  # called twice, told once
    assert "Not shown in the facts" not in block
    assert f"  {SEND}: " not in block  # not described


def test_short_descriptions_are_asked_for_as_before(tmp_path: Path) -> None:
    prompt = _prompts(Setup(tmp_path), length=TextLength.SHORT)[SUBJECT]

    assert BLOCK not in prompt
    assert "what the called service does" not in prompt
    assert f"# Does the work of `{READ}`." in prompt


def test_descriptions_of_called_services_never_push_steps_out(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path / "packages", "Shop")
    called = [f"shop.api:step{number}" for number in range(8)]
    for name in called:
        pkg.service(name)
    pkg.service(SUBJECT, *(invoke(name, inputs=[copy("/a", "/id")]) for name in called))
    analysis = pkg.analyze()

    def asked(num_ctx: int) -> str:
        def answer(prompt: str) -> Payload:
            return {**_answer(prompt), "purpose": "Runs. " + "It says much more here. " * 15}

        model = FakeModel(answer)
        options = DescribeOptions(
            model="fake-model",
            scan_root=tmp_path / "packages",
            config=load_config(None),
            docs_dir=tmp_path / f"docs{num_ctx}",
            num_ctx=num_ctx,
        )
        describe_services(analysis, [*called, SUBJECT], model, options)
        return next(prompt for prompt in model.prompts if _asked(prompt) == SUBJECT)

    roomy, tight = asked(16_384), asked(6_400)

    assert roomy.split(BLOCK)[0] == tight.split(BLOCK)[0]  # every step with its mappings
    assert all(f"  {name}: Runs." in roomy for name in called)
    told = [name for name in called if f"  {name}: Runs." in tight]
    assert told == called[: len(told)] and 0 < len(told) < len(called)
    assert f"  ... and {len(called) - len(told)} more, described only after `#` above" in tight


def test_each_part_is_told_about_its_own_calls(tmp_path: Path) -> None:
    pkg = FlowPackage(tmp_path / "packages", "Shop")
    called = [f"shop.api:step{number}" for number in range(24)]
    for name in called:
        pkg.service(name)
    pkg.service(SUBJECT, *(invoke(name) for name in called))

    def answer(prompt: str) -> Payload:
        if "\nsteps of part " in prompt:
            own = prompt.split("\nsteps of part ")[1]
            return {"heading": "Some", "summary": "Runs.", "detailed_steps": flow_items(own)}
        return _answer(prompt)

    model = FakeModel(answer)
    options = DescribeOptions(
        model="fake-model",
        scan_root=tmp_path / "packages",
        config=load_config(None),
        docs_dir=tmp_path / "service-docs",
    )
    describe_services(pkg.analyze(), [*called, SUBJECT], model, options)

    parts = [prompt for prompt in model.prompts if "\nsteps of part " in prompt]
    assert len(parts) > 1
    told: list[str] = []
    for prompt in parts:
        block = prompt.split(BLOCK)[1].split("```")[0]
        found = [name for name in called if f"  {name}: Does" in block]
        steps = prompt.split("\nsteps of part ")[1].split(BLOCK)[0]
        assert found and all(f"CALL {name} " in f"{steps} " for name in found)
        told += found
    assert told == called


def test_a_service_that_calls_nothing_has_no_list(tmp_path: Path) -> None:
    setup = Setup(tmp_path)
    setup.describe(READ)

    assert HEADING not in setup.path(READ).read_text(encoding="utf-8")
