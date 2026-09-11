#!/usr/bin/env python3
"""Archive the NASTRAN/MYSTRAN build binaries after a regression run.

Every ``regression_test.sh`` run produces fresh binaries through those build
directories.  Once the next run purges them, the only way back to "the
binary that produced these numbers" is to rebuild — which is exactly what
you cannot trust when a timing looks wrong, because a rebuild differs by
~1.6s from the original (see docs/HANDOFF_module_unify.md §8).  This keeps
the actual artifacts, labelled with the revision and timing that produced
them, under ``benchmarks/history/``.

Layout::

    benchmarks/history/
      index.tsv                    one row per archived run (grep-able)
      <stamp>_<rev>/
        nastran_curr                the C++ NASTRAN build
        nastran_chkfil, nastran_nastplot, nastran_libfcom.so
        mystran_curr                the C++ MYSTRAN build
        mystran_origin              the pure-Fortran reference build
        META                        revision, timing, gate verdict

Usage::

    python3 scripts_v2/archive_binaries.py                 # after a gate run
    python3 scripts_v2/archive_binaries.py --label "..."   # annotate
    python3 scripts_v2/archive_binaries.py --list          # show the index
    python3 scripts_v2/archive_binaries.py --prune 10      # keep newest 10

The directory is under the already-ignored ``benchmarks/`` tree, so archives
never enter git history.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / 'benchmarks' / 'history'
INDEX = HISTORY / 'index.tsv'

# (label in the archive, source path).  Missing sources are reported, not
# fatal: a partial run archives what it has.
ARTIFACTS = [
    ('nastran_curr',   'build_nastran/curr/bin/nastran'),
    ('nastran_chkfil', 'build_nastran/curr/bin/chkfil'),
    ('nastran_nastplot', 'build_nastran/curr/bin/nastplot'),
    ('nastran_libfcom.so', 'build_nastran/curr/bin/libfcom.so'),
    ('mystran_curr',   'build_mystran/curr/bin/mystran'),
    ('mystran_origin', 'build_mystran/origin_release/bin/mystran'),
]


def _git(*args: str) -> str:
    try:
        return subprocess.run(['git', *args], cwd=ROOT, capture_output=True,
                              text=True, timeout=30).stdout.strip()
    except Exception:
        return ''


def _revision() -> tuple:
    """(short hash, description) of the working tree being archived."""
    rev = _git('rev-parse', '--short', 'HEAD') or 'unknown'
    branch = _git('rev-parse', '--abbrev-ref', 'HEAD') or 'detached'
    dirty = bool(_git('status', '--porcelain'))
    return rev, branch, dirty


def _gate_timings() -> dict:
    """CPU timings recorded by the last regression run, when present."""
    import re
    log = ROOT / 'regression_test.sh.log'
    if not log.exists():
        return {}
    text = log.read_text(errors='replace')
    cpu = re.findall(r'benchmark OK — ([0-9.]+)s \(cpu\)', text)
    verdict = ('PASS' if 'ALL TESTS PASSED' in text
               else 'FAIL' if 'FAILED' in text else 'UNKNOWN')
    # Gate order is TEST3 (nastran origin, nastran curr), then TEST4
    # (mystran origin, mystran curr).
    out = {'gate': verdict}
    names = ['nastran_origin_s', 'nastran_curr_s',
             'mystran_origin_s', 'mystran_curr_s']
    for name, val in zip(names, cpu):
        out[name] = val
    return out


def archive(label: str = '') -> Path:
    rev, branch, dirty = _revision()
    stamp = time.strftime('%Y%m%d-%H%M%S')
    name = f'{stamp}_{rev}' + ('' if not label else f'_{label}')
    dest = HISTORY / name
    dest.mkdir(parents=True, exist_ok=True)

    copied, missing = [], []
    for name, rel in ARTIFACTS:
        src = ROOT / rel
        if not src.exists():
            missing.append(rel)
            continue
        shutil.copy2(src, dest / name)
        copied.append(name)

    meta = {
        'revision': rev,
        'branch': branch,
        'dirty_worktree': dirty,
        'label': label,
        'archived_at': time.strftime('%Y-%m-%d %H:%M:%S'),
        'artifacts': copied,
        'missing': missing,
        'timings': _gate_timings(),
        # The binary hash is what identifies "the artifact I measured";
        # two builds of the same revision can differ (~1.6s of variance).
        'sha256': {n: _sha256(dest / n) for n in copied},
    }
    (dest / 'META').write_text(json.dumps(meta, indent=2) + '\n')

    with INDEX.open('a') as f:
        t = meta['timings']
        f.write('\t'.join([
            dest.name, rev, branch, 'dirty' if dirty else 'clean', label,
            meta['sha256'].get('mystran_curr', '-')[:12],
            meta['sha256'].get('nastran_curr', '-')[:12],
            t.get('mystran_curr_s', '-'), t.get('nastran_curr_s', '-'),
            t.get('gate', '-'),
        ]) + '\n')

    print(f'archived {len(copied)} binar{"y" if len(copied) == 1 else "ies"} '
          f'-> {dest.relative_to(ROOT)}')
    if missing:
        print(f'  (not built in this run: {", ".join(missing)})')
    return dest


def _sha256(path: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def show_index() -> int:
    if not INDEX.exists():
        print('no archives yet')
        return 0
    header = ('dir\trev\tbranch\tstate\tlabel\tmystran_sha\tnastran_sha\t'
              'mystran_s\tnastran_s\tgate')
    print(header)
    for line in INDEX.read_text().splitlines():
        print(line)
    return 0


def prune(keep: int) -> int:
    """Delete all but the newest *keep* archives (never the index itself)."""
    dirs = sorted(d for d in HISTORY.iterdir() if d.is_dir())
    for d in dirs[:-keep] if keep > 0 else dirs:
        shutil.rmtree(d)
        print(f'pruned {d.name}')
    return 0


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--label', default='', help='short tag for this archive')
    p.add_argument('--list', action='store_true', help='show the index')
    p.add_argument('--prune', type=int, metavar='N',
                   help='keep only the newest N archives')
    args = p.parse_args()
    HISTORY.mkdir(parents=True, exist_ok=True)
    if args.list:
        return show_index()
    if args.prune is not None:
        return prune(args.prune)
    archive(args.label)
    show_index()
    return 0


if __name__ == '__main__':
    sys.exit(main())
