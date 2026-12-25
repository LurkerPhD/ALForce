#!/usr/bin/env python3
"""Deterministic AST gate keeping ``scripts_v2/edd/watch.py`` presentation-only.

Verifies that ``watch.py`` never imports DB/state/JSON modules, never defines or
calls raw-JSON / legacy-ID / business-outcome helpers, and never touches raw DB
columns (``result_json``, ``parent_workflow_id``, ``parent_unit_key``, ``build_``)
or SQL statements.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

_FORBIDDEN_IMPORTS = frozenset({
    'sqlite3',
    'json',
    'store',
    'edd.store',
    'state',
    'edd.state',
    'todo_v2',
    'edd.todo_v2',
    'orch',
})

_FORBIDDEN_EXACT_STRINGS = frozenset({
    'build_',
    'bisect_batch',
    'bisect_layer',
})

_FORBIDDEN_STRINGS = (
    'result_json',
    'parent_workflow_id',
    'parent_unit_key',
    'alforce-EddWorkflow',
    'alforce-TddWorkflow',
    'SELECT ',
    'INSERT ',
    'UPDATE ',
    'DELETE ',
    'PRAGMA ',
    'CREATE TABLE',
)

_FORBIDDEN_NAMES = frozenset({
    '_parse_json',
    '_is_unit_business_failed',
    '_translate_legacy_wf_id',
})

_FORBIDDEN_FUNC_PREFIXES = (
    '_nest_',
    '_reparent_',
    '_group_bisect',
    '_synthesize_',
)


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


def check_source(source: str, filename: str = 'watch.py') -> list[str]:
    """Return deterministic violation messages for *source*."""
    tree = ast.parse(source, filename=filename)
    doc_ids = _docstring_node_ids(tree)
    errors: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                top = alias.name.split('.', 1)[0]
                if alias.name in _FORBIDDEN_IMPORTS or top in _FORBIDDEN_IMPORTS:
                    errors.append(
                        f'{filename}:{node.lineno}: forbidden import {alias.name!r}'
                    )
        elif isinstance(node, ast.ImportFrom):
            mod = node.module or ''
            top = mod.split('.', 1)[0]
            if mod in _FORBIDDEN_IMPORTS or top in _FORBIDDEN_IMPORTS:
                errors.append(
                    f'{filename}:{node.lineno}: forbidden from-import {mod!r}'
                )
            for alias in node.names:
                if alias.name in _FORBIDDEN_IMPORTS or (
                    mod in ('', 'edd') and alias.name in ('store', 'state', 'todo_v2')
                ):
                    errors.append(
                        f'{filename}:{node.lineno}: forbidden import name {alias.name!r}'
                    )
                if alias.name in _FORBIDDEN_NAMES:
                    errors.append(
                        f'{filename}:{node.lineno}: forbidden helper import {alias.name!r}'
                    )
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if node.name in _FORBIDDEN_NAMES:
                errors.append(
                    f'{filename}:{node.lineno}: forbidden function def {node.name!r}'
                )
            elif node.name.startswith(_FORBIDDEN_FUNC_PREFIXES):
                errors.append(
                    f'{filename}:{node.lineno}: forbidden structural helper {node.name!r}'
                )
        elif isinstance(node, ast.Name):
            if node.id in _FORBIDDEN_NAMES:
                errors.append(
                    f'{filename}:{node.lineno}: forbidden reference {node.id!r}'
                )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            if node.value in _FORBIDDEN_EXACT_STRINGS:
                errors.append(
                    f'{filename}:{node.lineno}: forbidden string {node.value!r}'
                )
            for token in _FORBIDDEN_STRINGS:
                if token in node.value:
                    errors.append(
                        f'{filename}:{node.lineno}: forbidden string {token!r}'
                    )

    return errors


def check_file(path: Path) -> list[str]:
    """Read *path* and return deterministic AST gate violations."""
    return check_source(path.read_text(encoding='utf-8'), filename=str(path))


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args:
        targets = [Path(a) for a in args]
    else:
        targets = [Path(__file__).resolve().parents[1] / 'edd' / 'watch.py']
    all_errors: list[str] = []
    for target in targets:
        all_errors.extend(check_file(target))
    for err in all_errors:
        print(err, file=sys.stderr)
    return 1 if all_errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
