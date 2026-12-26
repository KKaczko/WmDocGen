"""The fingerprint that tells results of an older wm-doc from those of this one."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from wm_doc import code_version


@pytest.fixture
def package(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    root = tmp_path / "wm_doc"
    (root / "render").mkdir(parents=True)
    (root / "__init__.py").write_bytes(b"")
    (root / "render" / "__init__.py").write_bytes(b"")
    (root / "reader.py").write_bytes(
        b"import re\nfrom wm_doc.values import text\n\n"
        b"def late():\n    from wm_doc.render import page\n"
    )
    (root / "values.py").write_bytes(b"text = 1\n")
    (root / "render" / "page.py").write_bytes(b"import wm_doc.values\n")
    (root / "other.py").write_bytes(b"from wm_doc.reader import late\n")
    monkeypatch.setattr(code_version, "_ROOT", root)
    _forget()
    yield root
    _forget()


def _forget() -> None:
    code_version.code_fingerprint.cache_clear()
    code_version.used_modules.cache_clear()
    code_version._imported.cache_clear()


def _fingerprint() -> str:
    _forget()
    return code_version.code_fingerprint("reader")


def test_every_imported_module_counts_also_inside_functions(package: Path) -> None:
    assert code_version.used_modules("reader") == ("reader", "render", "render.page", "values")

    before = _fingerprint()
    (package / "render" / "page.py").write_bytes(b"import wm_doc.values\nlayout = 2\n")

    assert _fingerprint() != before


def test_modules_it_does_not_use_and_line_endings_do_not_count(package: Path) -> None:
    before = _fingerprint()
    (package / "other.py").write_bytes(b"changed = True\n")
    (package / "values.py").write_bytes(b"text = 1\r\n")

    assert _fingerprint() == before


def test_the_analysis_covers_its_readers_and_not_the_command_line() -> None:
    used = code_version.used_modules("analysis")

    assert {"analysis", "java_analysis", "adapters", "sql_analysis", "triggers"} <= set(used)
    assert not {"cli", "describer", "render.service_markdown"} & set(used)
