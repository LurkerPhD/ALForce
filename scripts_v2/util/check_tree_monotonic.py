#!/usr/bin/env python3
"""Verification-side gate checking workflow tree timestamp monotonicity.

Production projection (``edd.projection``) and the live TUI (``edd.watch``)
render database state faithfully without runtime assertions or forced sorting;
this verifier enforces strict chronological monotonicity in tests and audits.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any

from textual.widgets import Tree

_SCRIPTS_V2 = Path(__file__).resolve().parents[1]
if str(_SCRIPTS_V2) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_V2))

from edd import projection, store, watch  # noqa: E402


def validate_tree_monotonic(tree: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return any non-monotonic timestamp transitions in projected DFS pre-order."""
    violations: list[dict[str, Any]] = []
    prev_ts = ''
    prev_unit: dict[str, Any] | None = None

    def _walk_entries(entries: list[dict[str, Any]]) -> None:
        nonlocal prev_ts, prev_unit
        for entry in entries:
            if entry.get('type') == 'unit':
                u = entry['unit']
                ts = str(u.get('started') or u.get('finished') or '').strip()
                if prev_ts and ts and ts < prev_ts:
                    violations.append({
                        'prev_ts': prev_ts,
                        'prev_unit_key': (prev_unit or {}).get('unit_key', ''),
                        'prev_kind': (prev_unit or {}).get('kind', ''),
                        'curr_ts': ts,
                        'curr_unit_key': u.get('unit_key', ''),
                        'curr_kind': u.get('kind', ''),
                    })
                if ts:
                    prev_ts = ts
                    prev_unit = u
                for c_wf in entry.get('children') or ():
                    _walk_wf(c_wf)
                _walk_entries(entry.get('entries') or ())
            else:
                _walk_wf(entry['workflow'])

    def _walk_wf(wf_node: dict[str, Any]) -> None:
        _walk_entries(wf_node.get('entries') or ())

    for grp in tree:
        for st_grp in grp.get('stages') or ():
            for wf_node in st_grp.get('workflows') or ():
                _walk_wf(wf_node)
        for wf_node in grp.get('workflows') or ():
            _walk_wf(wf_node)
    return violations


def assert_tree_monotonic(tree: list[dict[str, Any]]) -> None:
    """Raise ``ValueError`` if projected workflow tree has non-monotonic time."""
    violations = validate_tree_monotonic(tree)
    if violations:
        v = violations[0]
        raise ValueError(
            f"workflow tree timestamp inversion ({len(violations)} total): "
            f"{v['prev_ts']} [{v['prev_kind']} {v['prev_unit_key']}] -> "
            f"{v['curr_ts']} [{v['curr_kind']} {v['curr_unit_key']}]"
        )


def validate_rendered_tree_monotonic(tree: Tree) -> list[dict[str, Any]]:
    """Return any non-monotonic timestamp transitions in a rendered Textual ``Tree``."""
    violations: list[dict[str, Any]] = []
    prev_ts = ''
    prev_label = ''
    prev_unit_key = ''

    def _walk(node: Any) -> None:
        nonlocal prev_ts, prev_label, prev_unit_key
        d = getattr(node, 'data', None)
        if isinstance(d, dict) and d.get('kind') == 'unit':
            u = d.get('data') or {}
            ts = str(u.get('started') or u.get('finished') or '').strip()
            lbl = node.label.plain if hasattr(node.label, 'plain') else str(node.label)
            uk = str(u.get('unit_key') or '')
            if prev_ts and ts and ts < prev_ts:
                violations.append({
                    'prev_ts': prev_ts,
                    'prev_label': prev_label,
                    'prev_unit_key': prev_unit_key,
                    'curr_ts': ts,
                    'curr_label': lbl,
                    'curr_unit_key': uk,
                })
            if ts:
                prev_ts = ts
                prev_label = lbl
                prev_unit_key = uk
        for ch in getattr(node, 'children', ()):
            _walk(ch)

    _walk(tree.root)
    return violations


def assert_rendered_tree_monotonic(tree: Tree) -> None:
    """Raise ``ValueError`` if final rendered ``Tree`` has non-monotonic time."""
    violations = validate_rendered_tree_monotonic(tree)
    if violations:
        v = violations[0]
        raise ValueError(
            f"rendered workflow tree timestamp inversion ({len(violations)} total): "
            f"{v['prev_ts']} ({v['prev_label']}) -> {v['curr_ts']} ({v['curr_label']})"
        )


def check_db(
    db_path: Path,
    *,
    recent_units: int = 2000,
    lang: str = 'zh',
) -> list[dict[str, Any]]:
    """Populate workflow tree from *db_path* and return any monotonic violations."""
    snap = projection.collect_snapshot(db_path, recent_units=recent_units)
    merged_units, active_keys = watch._merge_tree_units(snap, include_active=True)
    tree_data = projection.build_workflow_tree_data(
        merged_units, active_keys=active_keys, corpora=snap.get('corpora'),
    )
    tree_viols = validate_tree_monotonic(tree_data)
    tree: Tree = Tree('')
    watch._populate_workflow_tree(tree, snap, lang=lang)
    rendered_viols = validate_rendered_tree_monotonic(tree)
    return rendered_viols or tree_viols


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Verify workflow tree timestamp monotonicity.')
    parser.add_argument(
        'db_path',
        nargs='?',
        default=None,
        help='Path to state.db (default: repository .alforce/state.db)',
    )
    parser.add_argument('--recent-units', type=int, default=2000)
    args = parser.parse_args(argv)

    db_path = Path(args.db_path) if args.db_path else store.default_db_path()
    violations = check_db(db_path, recent_units=args.recent_units)
    if violations:
        print(
            f'workflow tree monotonic check failed ({len(violations)} inversions):',
            file=sys.stderr,
        )
        for v in violations:
            print(
                f"  {v['prev_ts']} [{v.get('prev_unit_key', '')}] -> "
                f"{v['curr_ts']} [{v.get('curr_unit_key', '')}]",
                file=sys.stderr,
            )
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
