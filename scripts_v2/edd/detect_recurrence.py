#!/usr/bin/env python3
"""Detect symptom-fix recurrence: stem families fixed more than N times.

A gap stem family (``entry_*``, ``module_array_*``, ...) that is re-fixed
again and again is the empirical signature of proxy fixing — each fix lands
on a per-variant side path instead of the authority (single source of
truth), so the next variant re-breaks.  This script scans ``git log`` and
flags families whose fix count exceeds a threshold.

Usage:
    python3 scripts_v2/edd/detect_recurrence.py [--since DATE] [--threshold N]

The report lists each recurring family with its fix count and the stem
members — the EDD loop / code review can use it as a signal to stop patching
and refactor the authority structure instead.
"""

import argparse
import re
import subprocess
from collections import Counter, defaultdict


STEM_RE = re.compile(r"gap_([a-z0-9_]+)")


def _log() -> str:
    args = ["git", "log", "--format=%s"]
    return subprocess.check_output(args, text=True)


def _family(stem: str) -> str:
    """Normalize a gap stem to its family root.

    ``gap_entry_equiv_bridge_dup_decl_2`` → ``entry_equiv_bridge_dup_decl``;
    ``gap_module_array_slice_bare`` stays.  Trailing ``_<N>`` variant
    suffixes (``_2``/``_3``/``_4``) are dropped; the remaining root is the
    authority-level behavior family.
    """
    root = stem
    while re.search(r"_(\d+)$", root):
        root = re.sub(r"_(\d+)$", "", root)
    return root


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--since", default="", help="only commits since this ref/date")
    ap.add_argument("--threshold", type=int, default=2,
                    help="flag families with more than this many fixes (default 2)")
    args = ap.parse_args()

    cmd = ["git", "log", "--format=%s"]
    if args.since:
        cmd += [args.since + ".."]
    log = subprocess.check_output(cmd, text=True)

    # gap: <name> commits register the family; every other commit mentioning
    # gap_<stem> counts as a fix reference.
    fixes = defaultdict(set)   # family -> set of explicit stems seen
    family_fixes = Counter()   # family -> number of fix mentions
    for line in log.splitlines():
        for m in STEM_RE.finditer(line):
            fam = _family(m.group(1))
            fixes[fam].add(m.group(1))
            family_fixes[fam] += 1

    flagged = [(fam, n) for fam, n in family_fixes.items() if n > args.threshold]
    flagged.sort(key=lambda kv: -kv[1])

    if not flagged:
        print(f"no recurring families (threshold {args.threshold}+ fixes) "
              f"since {args.since or 'repo start'}")
        return 0

    print(f"recurring stem families — likely symptom-fix cycles "
          f"(threshold >{args.threshold}):\n")
    for fam, n in flagged:
        members = ", ".join(sorted(fixes[fam]))
        print(f"  {n:3d}x  {fam}\n         members: {members}")
    print(f"\n{len(flagged)} recurring families.  For each, stop patching and "
          f"refactor the authority structure (single source of truth).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
