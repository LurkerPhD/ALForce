#!/usr/bin/env python3
"""Order an audit round's review by measured bug density, not by file order.

Why this exists: a complexity ranking alone is not actionable (84 functions at
grade D, most of them legitimately complex parser/lowering code).  But the
functions radon ranks worst turn out to be disproportionately the ones that
needed repeated fixes — measured on this repo, the F-grade functions carry a
fix rate around 86% against a 45% whole-history baseline.  That is a useful
signal for deciding WHAT TO READ FIRST, which is exactly what an audit round
needs and what a plain `radon cc` list does not provide.

So each candidate is scored on evidence rather than on complexity alone:

    score = fix_count * 2 + touch_count      (complexity only orders ties)

and the output is a review queue: the top N functions, with the evidence that
put them there, so a round can start where defects have actually concentrated.

Usage:
    python3 scripts_v2/util/audit_hotspots.py            # top 20
    python3 scripts_v2/util/audit_hotspots.py -n 40
    python3 scripts_v2/util/audit_hotspots.py --min-complexity 20
    python3 scripts_v2/util/audit_hotspots.py --json

Requires `radon` (and a git checkout for the history half).  Exits 0 even when
a tool is missing: this is an advisory input for a human or an audit agent,
never a gate.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional, Tuple


def _tool(name: str) -> Optional[str]:
    """Resolve *name* the way the pre-commit hook does: repo venv, then PATH.

    `python3` on PATH is often NOT the interpreter that has radon installed
    (here the repos's .venv holds it), so a bare `radon` invocation finds
    nothing and this tool would silently report an empty queue — a
    false-negative that looks like "nothing to review".
    """
    here = Path(__file__).resolve().parents[2]
    for cand in (here / ".venv/bin" / name, here / "venv/bin" / name):
        if cand.exists():
            return str(cand)
    found = shutil.which(name)
    return found


def _run(cmd: List[str]) -> str:
    """Run *cmd* (PATH-resolved for git), returning stdout ('' on failure)."""
    if cmd and cmd[0] == "radon":
        resolved = _tool("radon")
        if resolved is None:
            return ""
        cmd = [resolved] + cmd[1:]
    try:
        return subprocess.run(cmd, capture_output=True, text=True,
                              check=False).stdout
    except OSError:
        return ""


def _radon_blocks(path: str, min_complexity: int) -> List[Tuple[int, str, int]]:
    """``[(complexity, qualified_name, lineno)]`` at or above the threshold."""
    raw = _run(["radon", "cc", path, "-s", "--json"])
    if not raw.strip():
        return []
    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return []
    out: List[Tuple[int, str, int]] = []
    for fname, blocks in data.items():
        for blk in blocks:
            cx = blk.get("complexity")
            if cx is not None and cx >= min_complexity:
                out.append((cx, f"{fname}::{blk.get('name', '?')}",
                            blk.get("lineno", 0)))
    return out


def _history(qual: str) -> Tuple[int, int]:
    """``(touches, fixes)`` for the function qualified as ``<file>::<name>``.

    `-S<name>` is scoped to the FUNCTION'S OWN FILE, not the whole tree.  A
    bare name search is useless here: this codebase has dozens of methods
    called ``run`` / ``render`` / ``_scan``, and a tree-wide search scored
    every one of them identically at the top (measured: 895 for three
    unrelated functions, all of them just "some method named `run`").  Scoping
    to the file makes the count mean "this file's history", which is a sound
    proxy for the function's own churn: a function cannot change without its
    file changing.

    `fixes` is the part that matters — a function touched 30 times for
    features is not a defect hotspot; one touched 6 times for bugs is.
    """
    path, _, name = qual.partition("::")
    if not name or not path:
        return 0, 0
    touches = _run(["git", "log", "--oneline", "-S", name, "--", path])
    fixes = _run(["git", "log", "--oneline", "--grep=^fix", "-S", name,
                  "--", path])
    return (len(touches.strip().splitlines()),
            len(fixes.strip().splitlines()))


def build_queue(root: str, min_complexity: int, limit: int) -> List[Dict]:
    rows = []
    for cx, qual, line in _radon_blocks(root, min_complexity):
        touches, fixes = _history(qual)
        rows.append({
            "function": qual,
            "complexity": cx,
            "touches": touches,
            "fixes": fixes,
            "score": fixes * 2 + touches,
        })
    # Complexity only orders ties — the score is the evidence-based part.
    rows.sort(key=lambda r: (r["score"], r["complexity"]), reverse=True)
    return rows[:limit]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-n", "--limit", type=int, default=20,
                    help="how many functions to list (default 20)")
    ap.add_argument("--min-complexity", type=int, default=21,
                    help="radon grade D floor (default 21)")
    ap.add_argument("--root", default="src", help="tree to scan (default src)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    args = ap.parse_args()

    queue = build_queue(args.root, args.min_complexity, args.limit)
    if args.json:
        print(json.dumps(queue, indent=1))
        return 0

    if not queue:
        print("no functions at or above the threshold "
              f"(is `radon` installed and `{args.root}` a real path?)")
        return 0

    print(f"audit review queue — top {len(queue)} by measured fix density")
    print("(score = fixes*2 + touches; complexity breaks ties)\n")
    print(f"{'score':>5} {'fix/touch':>9} {'cx':>4}  function")
    for r in queue:
        print(f"{r['score']:>5} {r['fixes']:>4}/{r['touches']:<4} "
              f"{r['complexity']:>4}  {r['function']}")
    print("\nReview these first: measured fix density concentrates here.")
    print("This is an advisory input for an audit — NOT a gate.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
