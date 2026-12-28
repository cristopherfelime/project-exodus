"""Architectural isolation test for ``src/exodus/render/``.

Enforces ADR-002 / DATA_CONTRACTS.md Sec 5.1: renderer modules must consume only
``exodus.payload.models``, ``exodus.payload.formatting``, ``pptx``, ``lxml``,
``matplotlib``, ``PIL``, ``exodus.render.*``, and Python stdlib.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

RENDER_DIR = Path(__file__).resolve().parents[1] / "src" / "exodus" / "render"

FORBIDDEN_ROOTS: set[str] = {
    "duckdb",
    "dbt",
    "pyarrow",
    "pandas",
    "httpx",
}

FORBIDDEN_EXODUS_PREFIXES: tuple[str, ...] = (
    "exodus.warehouse",
    "exodus.marts",
    "exodus.narrative",
    "exodus.ingest",
    "exodus.demo",
    "exodus.config",
    "exodus.qa",
)

ALLOWED_THIRD_PARTY_ROOTS: set[str] = {
    "pptx",
    "lxml",
    "matplotlib",
    "PIL",
}

ALLOWED_EXODUS_PREFIXES: tuple[str, ...] = (
    "exodus.payload.models",
    "exodus.payload.formatting",
    "exodus.render",
)


def _extract_imported_modules(file_path: Path) -> list[str]:
    tree = ast.parse(file_path.read_text(encoding="utf-8"), filename=str(file_path))
    modules: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                modules.append(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level > 0:
                # Resolve relative imports within exodus.render
                if node.module:
                    modules.append(f"exodus.render.{node.module}")
                else:
                    modules.append("exodus.render")
            elif node.module:
                modules.append(node.module)
    return modules


def test_render_package_modules_exist() -> None:
    py_files = {p.name for p in RENDER_DIR.glob("*.py")}
    expected = {
        "__init__.py",
        "base.py",
        "fonts.py",
        "charts.py",
        "pptx_xml.py",
        "pptx_renderer.py",
    }
    assert expected.issubset(py_files)


def test_renderer_has_zero_forbidden_imports() -> None:
    """No module under ``src/exodus/render/`` may import warehouse, dbt, or DuckDB layers."""
    py_files = sorted(RENDER_DIR.rglob("*.py"))
    assert py_files, "Expected renderer Python files under src/exodus/render/"

    violations: list[str] = []
    stdlib_names = sys.stdlib_module_names

    for file_path in py_files:
        rel = file_path.relative_to(RENDER_DIR.parents[2])
        for mod in _extract_imported_modules(file_path):
            root = mod.split(".", maxsplit=1)[0]

            if root in FORBIDDEN_ROOTS:
                violations.append(f"{rel}: forbidden import '{mod}'")
                continue

            if mod.startswith(FORBIDDEN_EXODUS_PREFIXES):
                violations.append(f"{rel}: forbidden internal import '{mod}'")
                continue

            if root == "exodus":
                if not any(
                    mod == prefix or mod.startswith(f"{prefix}.")
                    for prefix in ALLOWED_EXODUS_PREFIXES
                ):
                    violations.append(f"{rel}: disallowed exodus import '{mod}'")
                continue

            if root not in stdlib_names and root not in ALLOWED_THIRD_PARTY_ROOTS:
                violations.append(f"{rel}: disallowed third-party import '{mod}'")

    assert not violations, "Renderer isolation violations:\n" + "\n".join(violations)
