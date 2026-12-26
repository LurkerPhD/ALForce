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
import json
import re
import sys
from pathlib import Path

import yaml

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


_MD_LINK_RE = re.compile(r'(?<!!)\[[^\]]+\]\(([^)]+)\)')


def _check_skill_markdown_links(repo_root: Path, md_path: Path) -> list[str]:
    """Return errors for broken relative links in a markdown file."""
    errors: list[str] = []
    rel = md_path.relative_to(repo_root).as_posix()
    in_fence = False
    for lineno, line in enumerate(md_path.read_text(encoding='utf-8').splitlines(), 1):
        stripped = line.lstrip()
        if stripped.startswith('```'):
            in_fence = not in_fence
            continue
        if in_fence:
            continue
        for match in _MD_LINK_RE.finditer(line):
            raw = match.group(1).strip().strip('<>')
            if not raw or raw.startswith(('http://', 'https://', 'mailto:', 'file://', '#')):
                continue
            target_part = raw.split('#', 1)[0].strip()
            if not target_part:
                continue
            # docs/ignore/ is gitignored and absent in fresh checkouts/worktrees.
            if rel == 'docs/AGENTS.md' and target_part.rstrip('/') == 'ignore':
                continue
            resolved = (md_path.parent / target_part).resolve()
            if not resolved.exists():
                errors.append(
                    f'{rel}:{lineno}: broken-skill-link: target {raw!r} does not exist'
                )
    return errors


def _validate_effective_config(cfg: dict, rel_cfg: str) -> list[str]:
    """Validate effective (merged) harness config schema."""
    errors: list[str] = []
    agents = cfg.get('agent')
    profile_names: set[str] = set()
    if not isinstance(agents, list) or not agents:
        errors.append(f'{rel_cfg}:1: config-json: agent must be a non-empty list')
    else:
        for i, item in enumerate(agents):
            err = _validate_agent_profile(item)
            if err is not None:
                errors.append(f'{rel_cfg}:1: config-json: invalid agent profile at index {i} ({err})')
            else:
                profile_names.add(item['name'])
    roles = cfg.get('agent_roles')
    if not isinstance(roles, dict):
        errors.append(f'{rel_cfg}:1: config-json: agent_roles must be a JSON object')
    else:
        for req_role in ('default', 'error_to_test', 'tdd', 'repair_test_case', 'codereview'):
            val = roles.get(req_role)
            if not isinstance(val, str) or not val.strip():
                errors.append(f'{rel_cfg}:1: config-json: missing agent_roles.{req_role}')
        for rname, pname in roles.items():
            if isinstance(pname, str) and pname.strip() and profile_names and pname not in profile_names:
                errors.append(
                    f'{rel_cfg}:1: config-json: agent_roles.{rname} references unknown profile {pname!r}'
                )
    prompt = cfg.get('prompt')
    if not isinstance(prompt, dict):
        errors.append(f'{rel_cfg}:1: config-json: prompt must be a JSON object')
    else:
        for req in ('tdd', 'error_to_test', 'error_to_test_baseline', 'codereview'):
            if not prompt.get(req):
                errors.append(f'{rel_cfg}:1: config-json: missing prompt.{req}')
    flow = cfg.get('flow')
    if not isinstance(flow, dict):
        errors.append(f'{rel_cfg}:1: config-json: flow must be a JSON object')
    else:
        ftdd = flow.get('tdd')
        if not isinstance(ftdd, dict):
            errors.append(f'{rel_cfg}:1: config-json: flow.tdd must be a JSON object')
        else:
            fcr = ftdd.get('codereview')
            if not isinstance(fcr, dict):
                errors.append(f'{rel_cfg}:1: config-json: flow.tdd.codereview must be a JSON object')
            else:
                if not isinstance(fcr.get('enabled'), bool):
                    errors.append(f'{rel_cfg}:1: config-json: flow.tdd.codereview.enabled must be bool')
                mr = fcr.get('max_rejects')
                if not isinstance(mr, int) or isinstance(mr, bool) or mr < 1:
                    errors.append(f'{rel_cfg}:1: config-json: flow.tdd.codereview.max_rejects must be int >= 1')
            frep = ftdd.get('repair_test_case')
            if not isinstance(frep, dict) or not isinstance(frep.get('enabled'), bool):
                errors.append(f'{rel_cfg}:1: config-json: flow.tdd.repair_test_case.enabled must be bool')
        fedd = flow.get('edd')
        if not isinstance(fedd, dict):
            errors.append(f'{rel_cfg}:1: config-json: flow.edd must be a JSON object')
        else:
            if not isinstance(fedd.get('sweep_benchmark'), bool):
                errors.append(f'{rel_cfg}:1: config-json: flow.edd.sweep_benchmark must be bool')
            rm = fedd.get('runtime_mode')
            if not isinstance(rm, str) or rm not in ('bisect', 'stem'):
                errors.append(f'{rel_cfg}:1: config-json: flow.edd.runtime_mode must be bisect or stem')
    return errors


def _validate_agent_profile(profile: object) -> str | None:
    scripts_v2 = str(Path(__file__).resolve().parents[1])
    if scripts_v2 not in sys.path:
        sys.path.insert(0, scripts_v2)
    from util.agent_runner import validate_agent_profile
    return validate_agent_profile(profile)


def _merge_config_overlay(base: dict, override: dict) -> dict:
    scripts_v2 = str(Path(__file__).resolve().parents[1])
    if scripts_v2 not in sys.path:
        sys.path.insert(0, scripts_v2)
    from edd.config import deep_merge_config
    return deep_merge_config(base, override)


def check_resources(repo_root: Path) -> list[str]:
    """Validate skill frontmatter uniqueness, repair-test-case contract, and harness config JSON."""
    errors: list[str] = []
    skills_dir = repo_root / '.github' / 'skills'
    if skills_dir.is_dir():
        seen_names: dict[str, Path] = {}
        for skill_md in sorted(skills_dir.glob('*/SKILL.md')):
            rel = skill_md.relative_to(repo_root).as_posix()
            text = skill_md.read_text(encoding='utf-8')
            lines = text.splitlines()
            if not lines or lines[0].strip() != '---':
                errors.append(f'{rel}:1: skill-frontmatter: missing YAML frontmatter start')
                continue
            end_idx = None
            for idx in range(1, len(lines)):
                if lines[idx].strip() == '---':
                    end_idx = idx
                    break
            if end_idx is None:
                errors.append(f'{rel}:1: skill-frontmatter: unterminated YAML frontmatter')
                continue
            try:
                meta = yaml.safe_load('\n'.join(lines[1:end_idx]))
            except yaml.YAMLError as exc:
                errors.append(f'{rel}:1: skill-frontmatter: invalid YAML ({exc})')
                continue
            if not isinstance(meta, dict) or not isinstance(meta.get('name'), str) or not meta['name'].strip():
                errors.append(f'{rel}:1: skill-frontmatter: missing non-empty name')
                continue
            sname = meta['name'].strip()
            if sname in seen_names:
                prev_rel = seen_names[sname].relative_to(repo_root).as_posix()
                errors.append(f'{rel}:2: duplicate-skill-name: {sname!r} already claimed by {prev_rel}')
            else:
                seen_names[sname] = skill_md
            if skill_md.parent.name == 'repair-test-case' and 'todo_v2.yml' in text:
                errors.append(
                    f'{rel}:1: repair-test-case-contract: automated SKILL.md must not reference todo_v2.yml'
                )
        for md_file in sorted(skills_dir.rglob('*.md')):
            errors.extend(_check_skill_markdown_links(repo_root, md_file))

    for agents_rel in (
        'AGENTS.md',
        'src/AGENTS.md',
        'tests/AGENTS.md',
        'scripts_v2/AGENTS.md',
        'docs/AGENTS.md',
        'src/alforce/runtime/AGENTS.md',
    ):
        agents_md = repo_root / agents_rel
        if agents_md.is_file():
            errors.extend(_check_skill_markdown_links(repo_root, agents_md))

    def_path = repo_root / 'configs' / 'default_config.json'
    def_cfg: dict | None = None
    if def_path.is_file():
        rel_def = def_path.relative_to(repo_root).as_posix()
        try:
            raw_def = json.loads(def_path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f'{rel_def}:1: config-json: invalid JSON ({exc})')
        else:
            if not isinstance(raw_def, dict):
                errors.append(f'{rel_def}:1: config-json: root must be a JSON object')
            else:
                def_cfg = raw_def
                errors.extend(_validate_effective_config(raw_def, rel_def))

    local_path = repo_root / 'configs' / 'config.json'
    if local_path.is_file():
        rel_loc = local_path.relative_to(repo_root).as_posix()
        try:
            raw_loc = json.loads(local_path.read_text(encoding='utf-8'))
        except (json.JSONDecodeError, OSError) as exc:
            errors.append(f'{rel_loc}:1: config-json: invalid JSON ({exc})')
        else:
            if not isinstance(raw_loc, dict):
                errors.append(f'{rel_loc}:1: config-json: root must be a JSON object')
            else:
                effective = _merge_config_overlay(def_cfg, raw_loc) if def_cfg is not None else raw_loc
                errors.extend(_validate_effective_config(effective, rel_loc))
    return errors


def check_repo(scripts_v2_dir: Path | None = None) -> list[str]:
    """Scan ``scripts_v2/orch``, ``scripts_v2/edd`` and repo harness resources."""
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
    repo_root = base.parent
    if (
        (repo_root / '.github' / 'skills').is_dir()
        or (repo_root / 'configs' / 'default_config.json').is_file()
        or (repo_root / 'configs' / 'config.json').is_file()
    ):
        errors.extend(check_resources(repo_root))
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
