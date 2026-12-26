"""A fingerprint of wm-doc's own code, so results of an older version are recognised.

The version number changes rarely, while the code that reads packages or checks answers can
change with every update. :func:`code_fingerprint` hashes the source of the named modules and of
every wm-doc module they import, also inside functions. Changing any of them gives another
fingerprint; changing something they do not use, such as the command line, does not.
"""

from __future__ import annotations

import ast
import hashlib
from functools import cache
from pathlib import Path

PACKAGE = "wm_doc"
_ROOT = Path(__file__).parent


@cache
def code_fingerprint(*modules: str) -> str:
    """Hash of the code behind `modules` (names inside `wm_doc`, for example `analysis`)."""
    digest = hashlib.sha256()
    for name in used_modules(*modules):
        # Line endings depend on how the code was checked out, not on what it does.
        source = _source(name).replace(b"\r\n", b"\n")
        digest.update(f"{name}\0{len(source)}\0".encode())
        digest.update(source)
    return digest.hexdigest()[:16]


@cache
def used_modules(*modules: str) -> tuple[str, ...]:
    """The named modules and every wm-doc module they import, directly or not, sorted."""
    found: set[str] = set()
    waiting = list(modules)
    while waiting:
        name = waiting.pop()
        if name in found:
            continue
        found.add(name)
        waiting += _imported(name)
    return tuple(sorted(found))


def _path(name: str) -> Path | None:
    base = _ROOT.joinpath(*name.split("."))
    for path in (base.with_suffix(".py"), base / "__init__.py"):
        if path.is_file():
            return path
    return None


def _source(name: str) -> bytes:
    path = _path(name)
    return path.read_bytes() if path is not None else b""


@cache
def _imported(name: str) -> tuple[str, ...]:
    found: list[str] = []
    for node in ast.walk(ast.parse(_source(name))):
        if isinstance(node, ast.Import):
            targets = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            # `from wm_doc.render import x` may name a module or something defined in one.
            targets = [node.module, *(f"{node.module}.{alias.name}" for alias in node.names)]
        else:
            continue
        found += [target.removeprefix(f"{PACKAGE}.") for target in targets if _is_module(target)]
    return tuple(found)


def _is_module(target: str) -> bool:
    name = target.removeprefix(f"{PACKAGE}.")
    return name != target and _path(name) is not None
