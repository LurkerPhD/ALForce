#!/usr/bin/env python3
"""Deterministic AST gate enforcing ALForce harness invariants in ``scripts_v2/``.

Rules enforced:
1. Workflow determinism (``orch/*_workflow.py``): module-level code and
   ``@workflow.defn`` classes (including methods) must not import non-deterministic
   runtime/DB/process modules (``sqlite3``, ``subprocess``, ``os``, ``shutil``,
   ``tempfile``, ``requests``, ``edd.store``, ``edd.state``, ``edd.f2c``,
   ``edd.verify``, ``edd.runner``, ``edd.generic_builder``).
2. Projection read-only & unidirectional (``edd/projection.py``): must not
   import ``rich``, ``textual``, ``watch``, ``edd.watch``, or ``orch``; must not contain
   non-docstring SQL write tokens (``INSERT ``, ``UPDATE ``, ``DELETE ``,
   ``CREATE TABLE``, ``DROP TABLE``, ``ALTER TABLE``).
3. No repo-wide destructive rollback (``orch/*.py``, ``edd/*.py``): must not
   construct list/tuple git commands with ``reset --hard`` or ``checkout -- .``.
4. Single corpus resolver & no ``todo_v2.yml`` regressions (``orch/*.py``,
   ``edd/*.py``): must not define ``_resolve_corpus`` inside ``orch/`` and must
   not contain non-docstring string literals referencing ``todo_v2.yml``.
5. Monotonic guardrail separation (``edd/projection.py``, ``edd/watch.py``):
   must not import ``check_tree_monotonic``, and ``edd/projection.py`` must not
   reintroduce forced timestamp sorting, ownership relocation, or stage
   rewriting (``_unit_ts_key``, ``_relocate_concurrent_control_signals``,
   ``_effective_stage_for_unit``).
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

_WORKFLOW_FORBIDDEN_IMPORTS = frozenset({
    'sqlite3',
    'subprocess',
    'os',
    'shutil',
    'tempfile',
    'requests',
    'edd.store',
    'edd.state',
    'edd.f2c',
    'edd.verify',
    'edd.runner',
    'edd.generic_builder',
})

_WORKFLOW_FORBIDDEN_EDD_NAMES = frozenset({
    'store',
    'state',
    'f2c',
    'verify',
    'runner',
    'generic_builder',
})

_PROJECTION_FORBIDDEN_IMPORTS = frozenset({
    'rich',
    'textual',
    'watch',
    'edd.watch',
    'orch',
})

_PROJECTION_WRITE_SQL_TOKENS = (
    'INSERT ',
    'UPDATE ',
    'DELETE ',
    'CREATE TABLE',
    'DROP TABLE',
    'ALTER TABLE',
)

_MONOTONIC_VERIFIER_IMPORTS = frozenset({
    'check_tree_monotonic',
    'util.check_tree_monotonic',
})

_FORBIDDEN_PROJECTION_REORDER_NAMES = frozenset({
    '_unit_ts_key',
    '_relocate_concurrent_control_signals',
    '_effective_stage_for_unit',
})


def _docstring_node_ids(tree: ast.AST) -> set[int]:
    ids: set[int] = set()
    for node in ast.walk(tree):
        if isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            if (
                node.body
                and isinstance(node.body[0], ast.Expr)
                and isinstance(node.body[0].value, ast.Constant)
                and isinstance(node.body[0].value.value, str)
            ):
                ids.add(id(node.body[0].value))
    return ids


def _is_workflow_defn_class(node: ast.ClassDef) -> bool:
    for dec in node.decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if isinstance(target, ast.Attribute) and target.attr == 'defn':
            return True
        if isinstance(target, ast.Name) and target.id == 'defn':
            return True
    return False


def _iter_import_targets(node: ast.AST) -> list[str]:
    targets: list[str] = []
    if isinstance(node, ast.Import):
        for alias in node.names:
            targets.append(alias.name)
            targets.append(alias.name.split('.', 1)[0])
    elif isinstance(node, ast.ImportFrom):
        mod = node.module or ''
        if mod:
            targets.append(mod)
            targets.append(mod.split('.', 1)[0])
        for alias in node.names:
            if mod:
                targets.append(f'{mod}.{alias.name}')
            targets.append(alias.name)
    return targets


def _check_workflow_determinism(
    tree: ast.Module, rel_path: str,
) -> list[str]:
    errors: list[str] = []
    norm = rel_path.replace('\\', '/')
    if not (norm.startswith('orch/') and norm.endswith('_workflow.py')):
        return errors

    def _scan_stmt_tree(stmt: ast.AST) -> None:
        for node in ast.walk(stmt):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            if isinstance(node, ast.ImportFrom):
                mod = node.module or ''
                mod_tail = mod.rsplit('.', 1)[-1] if mod else ''
                for alias in node.names:
                    full = f'{mod}.{alias.name}' if mod else alias.name
                    top = mod.split('.', 1)[0] if mod else ''
                    if (
                        mod in _WORKFLOW_FORBIDDEN_IMPORTS
                        or top in _WORKFLOW_FORBIDDEN_IMPORTS
                        or full in _WORKFLOW_FORBIDDEN_IMPORTS
                        or (
                            (mod in ('', 'edd') or mod_tail == 'edd')
                            and alias.name in _WORKFLOW_FORBIDDEN_EDD_NAMES
                        )
                    ):
                        errors.append(
                            f'{rel_path}:{node.lineno}: workflow-determinism: '
                            f'forbidden import {full!r}'
                        )
            else:
                for alias in node.names:
                    top = alias.name.split('.', 1)[0]
                    if (
                        alias.name in _WORKFLOW_FORBIDDEN_IMPORTS
                        or top in _WORKFLOW_FORBIDDEN_IMPORTS
                    ):
                        errors.append(
                            f'{rel_path}:{node.lineno}: workflow-determinism: '
                            f'forbidden import {alias.name!r}'
                        )

    for top_stmt in tree.body:
        if isinstance(top_stmt, ast.ClassDef) and _is_workflow_defn_class(top_stmt):
            _scan_stmt_tree(top_stmt)
        elif not isinstance(top_stmt, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            _scan_stmt_tree(top_stmt)

    return errors


def _check_projection_readonly(
    tree: ast.Module, doc_ids: set[int], rel_path: str,
) -> list[str]:
    errors: list[str] = []
    if rel_path.replace('\\', '/') != 'edd/projection.py':
        return errors

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            seen: set[str] = set()
            for tgt in _iter_import_targets(node):
                if tgt in _PROJECTION_FORBIDDEN_IMPORTS and tgt not in seen:
                    seen.add(tgt)
                    errors.append(
                        f'{rel_path}:{node.lineno}: projection-readonly: '
                        f'forbidden import {tgt!r}'
                    )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            upper = node.value.upper()
            for token in _PROJECTION_WRITE_SQL_TOKENS:
                if token in upper:
                    errors.append(
                        f'{rel_path}:{node.lineno}: projection-readonly: '
                        f'forbidden SQL write token {token!r}'
                    )

    return errors


def _check_destructive_rollback(tree: ast.Module, rel_path: str) -> list[str]:
    errors: list[str] = []
    norm = rel_path.replace('\\', '/')
    if not (norm.startswith('orch/') or norm.startswith('edd/')):
        return errors

    for node in ast.walk(tree):
        if not isinstance(node, (ast.List, ast.Tuple)):
            continue
        strs = [
            elt.value
            for elt in node.elts
            if isinstance(elt, ast.Constant) and isinstance(elt.value, str)
        ]
        if not strs:
            continue
        for idx, val in enumerate(strs):
            if val == 'reset' and '--hard' in strs[idx + 1 :]:
                errors.append(
                    f'{rel_path}:{node.lineno}: bounded-rollback: '
                    "forbidden git command sequence ['reset', ..., '--hard']"
                )
            elif val == 'checkout':
                rest = strs[idx + 1 :]
                if '--' in rest:
                    dash_idx = rest.index('--')
                    if '.' in rest[dash_idx + 1 :]:
                        errors.append(
                            f'{rel_path}:{node.lineno}: bounded-rollback: '
                            "forbidden git command sequence ['checkout', ..., '--', '.']"
                        )

    return errors


def _check_single_resolver_and_no_todo_yml(
    tree: ast.Module, doc_ids: set[int], rel_path: str,
) -> list[str]:
    errors: list[str] = []
    norm = rel_path.replace('\\', '/')
    if not (norm.startswith('orch/') or norm.startswith('edd/')):
        return errors

    for node in ast.walk(tree):
        if norm.startswith('orch/') and isinstance(
            node, (ast.FunctionDef, ast.AsyncFunctionDef),
        ):
            if node.name == '_resolve_corpus':
                errors.append(
                    f'{rel_path}:{node.lineno}: single-corpus-resolver: '
                    'define edd.store.resolve_corpus instead of orch._resolve_corpus'
                )
        elif isinstance(node, ast.Constant) and isinstance(node.value, str):
            if id(node) in doc_ids:
                continue
            if 'todo_v2.yml' in node.value:
                errors.append(
                    f'{rel_path}:{node.lineno}: no-todo-yml: '
                    "forbidden literal referencing 'todo_v2.yml'"
                )

    return errors


def _check_monotonic_guardrail_separation(
    tree: ast.Module, rel_path: str,
) -> list[str]:
    errors: list[str] = []
    norm = rel_path.replace('\\', '/')
    if norm not in ('edd/projection.py', 'edd/watch.py'):
        return errors

    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            seen: set[str] = set()
            for tgt in _iter_import_targets(node):
                if tgt in _MONOTONIC_VERIFIER_IMPORTS and tgt not in seen:
                    seen.add(tgt)
                    errors.append(
                        f'{rel_path}:{node.lineno}: monotonic-verification-separation: '
                        f'forbidden import {tgt!r}'
                    )
        elif norm == 'edd/projection.py':
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                if node.name in _FORBIDDEN_PROJECTION_REORDER_NAMES:
                    errors.append(
                        f'{rel_path}:{node.lineno}: no-forced-projection-reorder: '
                        f'forbidden helper def {node.name!r}'
                    )
            elif isinstance(node, ast.Name):
                if node.id in _FORBIDDEN_PROJECTION_REORDER_NAMES:
                    errors.append(
                        f'{rel_path}:{node.lineno}: no-forced-projection-reorder: '
                        f'forbidden reference {node.id!r}'
                    )

    return errors


def check_source(source: str, rel_path: str) -> list[str]:
    """Check Python *source* at repo/scripts_v2-relative *rel_path*."""
    tree = ast.parse(source, filename=rel_path)
    doc_ids = _docstring_node_ids(tree)
    errors: list[str] = []
    errors.extend(_check_workflow_determinism(tree, rel_path))
    errors.extend(_check_projection_readonly(tree, doc_ids, rel_path))
    errors.extend(_check_destructive_rollback(tree, rel_path))
    errors.extend(_check_single_resolver_and_no_todo_yml(tree, doc_ids, rel_path))
    errors.extend(_check_monotonic_guardrail_separation(tree, rel_path))
    return errors


def check_repo(scripts_v2_dir: Path | None = None) -> list[str]:
    """Scan ``scripts_v2/orch`` and ``scripts_v2/edd`` and return all violations."""
    base = (
        scripts_v2_dir.resolve()
        if scripts_v2_dir is not None
        else Path(__file__).resolve().parents[1]
    )
    targets: list[Path] = []
    for sub in ('orch', 'edd'):
        sub_dir = base / sub
        if sub_dir.is_dir():
            targets.extend(sorted(sub_dir.rglob('*.py')))

    errors: list[str] = []
    for path in targets:
        rel = path.relative_to(base).as_posix()
        errors.extend(check_source(path.read_text(encoding='utf-8'), rel))
    return errors


def main(argv: list[str] | None = None) -> int:
    args = argv if argv is not None else sys.argv[1:]
    if args:
        base = Path(__file__).resolve().parents[1]
        errors: list[str] = []
        for raw in args:
            p = Path(raw).resolve()
            try:
                rel = p.relative_to(base).as_posix()
            except ValueError:
                rel = p.as_posix()
            errors.extend(check_source(p.read_text(encoding='utf-8'), rel))
    else:
        errors = check_repo()

    for err in errors:
        print(err, file=sys.stderr)
    return 1 if errors else 0


if __name__ == '__main__':
    raise SystemExit(main())
