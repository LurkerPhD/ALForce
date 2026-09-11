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
    python3 scripts_v2/archive_binaries.py --rebuild-index # from META files
    python3 scripts_v2/archive_binaries.py --prune 10      # keep newest 10
    python3 scripts_v2/archive_binaries.py --root /tmp/wt_allpass --label all_pass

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

# All times are the load-immune CPU aggregate the gate prints
# ("Benchmark Total CPU time"), in seconds.  <proj>_origin = pure Fortran
# reference, <proj>_curr = the C++ build, <proj>_ratio = curr/origin.
INDEX_HEADER = '\t'.join([
    'dir', 'rev', 'branch', 'state', 'label',
    'mystran_sha', 'nastran_sha',
    'mystran_origin_s', 'mystran_curr_s', 'mystran_ratio',
    'nastran_origin_s', 'nastran_curr_s', 'nastran_ratio',
    'src_sha', 'gate',
])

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


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        return subprocess.run(['git', *args], cwd=cwd or ROOT,
                              capture_output=True, text=True,
                              timeout=30).stdout.strip()
    except Exception:
        return ''


def _revision(root: Path | None = None) -> tuple:
    """(short hash, branch, dirty) of the tree being archived.

    Read from *root* so archiving a second checkout (``--root``) records
    THAT revision, not the one this script happens to live in.
    """
    cwd = root or ROOT
    rev = _git('rev-parse', '--short', 'HEAD', cwd=cwd) or 'unknown'
    branch = _git('rev-parse', '--abbrev-ref', 'HEAD', cwd=cwd) or 'detached'
    dirty = bool(_git('status', '--porcelain', cwd=cwd))
    return rev, branch, dirty


def _gate_timings(root: Path | None = None) -> dict:
    """CPU timings and verdict from that tree's last regression run.

    The verdict is read from the per-TEST ``✔``/``✘`` lines rather than the
    closing banner: the archive hook runs BEFORE that banner is printed, so
    a banner-based check records ``UNKNOWN`` on every run.  The TEST lines
    are already on disk at archive time.

    The log is read from *root*, never from this checkout: archiving another
    tree (``--root``) must not paste THIS tree's last gate numbers onto that
    tree's binaries — they are a different build on a different run.
    """
    import re
    log = (root or ROOT) / 'regression_test.sh.log'
    if not log.exists():
        return {}
    text = log.read_text(errors='replace')
    if '\u2718' in text or 'FAILED \u2014 aborting' in text:
        verdict = 'FAIL'
    elif text.count('\u2714') >= 4:
        verdict = 'PASS'
    else:
        verdict = 'UNKNOWN'

    # Attribute each time to its TEST *by position in the log*, not by the
    # order the numbers happen to appear in.  A gate emits four benchmark
    # lines when both reference builds are measured, but only two when the
    # origin is already built and just re-verified — reading the numbers
    # ordinally then shifted MYSTRAN's time into NASTRAN's column.
    out = {'gate': verdict}
    blocks = re.split(r'^\s+TEST (\d+) \u2014 ', text, flags=re.M)
    # blocks = [preamble, '3', body3, '4', body4, ...]
    for i in range(1, len(blocks) - 1, 2):
        num, body = blocks[i], blocks[i + 1]
        proj = 'nastran' if num == '3' else 'mystran' if num == '4' else None
        if proj is None:
            continue
        # Within a TEST, the origin build's benchmark follows the origin
        # build marker; anything else is the curr build.  Take the LAST of
        # each, which is the figure the gate reports.
        origin = re.findall(r'origin[^\n]*\n(?:[^\n]*\n){0,8}?[^\n]*benchmark OK \u2014 ([0-9.]+)s',
                            body)
        allt = re.findall(r'benchmark OK \u2014 ([0-9.]+)s', body)
        if origin:
            out[f'{proj}_origin_s'] = origin[-1]
        if allt:
            out[f'{proj}_curr_s'] = allt[-1]
        if origin and allt:
            try:
                out[f'{proj}_ratio'] = f'{float(allt[-1]) / float(origin[-1]):.3f}'
            except (ValueError, ZeroDivisionError):
                pass
    return out


def _source_state(root: Path) -> dict:
    """Describe exactly which sources produced the archived binaries.

    A revision alone is not enough: a build may be made from a worktree
    that is DIRTY (uncommitted src/ edits — a temporary version with no
    commit id at all), and without recording what those edits were the
    archive cannot be rebuilt or interpreted later.

    Records:
      * the sha256 of every tracked file under src/ (one digest for the
        whole tree) — identifies the compiler that ran;
      * a per-file diff summary (status, path, added/removed line counts)
        so a dirty build states WHAT was different;
      * the diff text itself, appended to the archive as ``uncommitted.diff``
        when the tree is dirty, so the temporary version is recoverable.
    """
    import hashlib
    files = _git('ls-files', 'src', cwd=root).splitlines()
    h = hashlib.sha256()
    for rel in sorted(files):
        f = root / rel
        if not f.exists():
            continue
        h.update(rel.encode())
        h.update(f.read_bytes())
    out = {
        'src_tracked_files': len(files),
        'src_tree_sha256': h.hexdigest(),
        'head_commit_subject': _git('log', '-1', '--pretty=%s', cwd=root),
        'head_commit_date': _git('log', '-1', '--pretty=%cI', cwd=root),
    }
    # `--numstat` gives "added<TAB>removed<TAB>path"; `git status --porcelain`
    # gives the status letter (M/A/D/R) including untracked files.
    status = {}
    for line in _git('status', '--porcelain', cwd=root).splitlines():
        if len(line) > 3:
            status[line[3:].strip()] = line[:2].strip()
    changes = []
    for line in _git('diff', 'HEAD', '--numstat', cwd=root).splitlines():
        parts = line.split('\t')
        if len(parts) == 3:
            changes.append({'status': status.get(parts[2], 'M'),
                            'added': parts[0], 'removed': parts[1],
                            'path': parts[2]})
    for path, st in status.items():
        if st == '??' and path not in {c['path'] for c in changes}:
            changes.append({'status': '??', 'added': 'new',
                            'removed': '-', 'path': path})
    out['uncommitted'] = changes
    return out


def archive(label: str = '', root: Path | None = None) -> Path:
    """Copy a tree's build artifacts into the history.

    *root* defaults to this checkout.  Pointing it at another checkout
    (a worktree of a different revision, say) archives THAT build, labelled
    with its own revision — which is how a comparison against a baseline
    keeps the exact binary it measured.
    """
    src_root = root or ROOT
    rev, branch, dirty = _revision(src_root)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    name = f'{stamp}_{rev}' + ('' if not label else f'_{label}')
    dest = HISTORY / name
    dest.mkdir(parents=True, exist_ok=True)

    copied, missing = [], []
    for name, rel in ARTIFACTS:
        src = src_root / rel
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
        'timings': _gate_timings(src_root),
        'source_state': _source_state(src_root),
        # The binary hash is what identifies "the artifact I measured";
        # two builds of the same revision can differ (~1.6s of variance).
        'sha256': {n: _sha256(dest / n) for n in copied},
    }
    # A dirty build is a version with no commit id — keep the actual diff
    # next to the binary so it can be reproduced and diffed later.
    diff = _git('diff', 'HEAD', cwd=src_root)
    if diff:
        (dest / 'uncommitted.diff').write_text(diff + '\n')
        untracked = [c['path'] for c in meta['source_state']['uncommitted']
                     if c['status'] == '??']
        if untracked:
            (dest / 'untracked.txt').write_text('\n'.join(untracked) + '\n')
    (dest / 'META').write_text(json.dumps(meta, indent=2) + '\n')

    with INDEX.open('a') as f:
        if f.tell() == 0:
            f.write(INDEX_HEADER + '\n')
        f.write(_index_row(dest.name, rev, branch, dirty, label,
                           meta['sha256'], meta['timings'],
                           meta['source_state']['src_tree_sha256']) + '\n')

    print(f'archived {len(copied)} binar{"y" if len(copied) == 1 else "ies"} '
          f'-> {dest.relative_to(ROOT)}')
    if missing:
        print(f'  (not built in this run: {", ".join(missing)})')
    return dest


def _ratio(num, den) -> str:
    """``num/den`` to 3 decimals, or ``-`` when either side is missing/zero."""
    try:
        n, d = float(num), float(den)
    except (TypeError, ValueError):
        return '-'
    return f'{n / d:.3f}' if d else '-'


def _index_row(name, rev, branch, dirty, label, sha, timings,
               src_sha: str = '-') -> str:
    """One TSV row of the archive index.

    Both sides of every benchmark are recorded — the pure-Fortran ``origin``
    reference and the ``curr`` C++ build — plus their ratio.  The origin time
    is not decoration: it drifts with machine load between runs (the SAME
    reference sources measured 47.504s and 49.503s on consecutive gates), so
    a ``curr`` number is uninterpretable without the origin measured
    alongside it.  ``curr/origin`` is the figure to compare across rows.
    """
    mo, mc = timings.get('mystran_origin_s', '-'), timings.get('mystran_curr_s', '-')
    no, nc = timings.get('nastran_origin_s', '-'), timings.get('nastran_curr_s', '-')
    mr = timings.get('mystran_ratio') or _ratio(mc, mo)
    nr = timings.get('nastran_ratio') or _ratio(nc, no)
    return '\t'.join([
        name, rev, branch, 'dirty' if dirty else 'clean', label,
        sha.get('mystran_curr', '-')[:12],
        sha.get('nastran_curr', '-')[:12],
        # MYSTRAN (wall-independent CPU seconds, pure Fortran vs C++)
        mo, mc, mr,
        # NASTRAN
        no, nc, nr,
        src_sha[:12] if src_sha else '-',
        timings.get('gate', '-'),
    ])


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
    print(INDEX_HEADER)
    for line in INDEX.read_text().splitlines():
        if line.startswith('dir\t'):
            continue  # the file's own header; already printed above
        print(line)
    return 0


def rebuild_index() -> int:
    """Regenerate ``index.tsv`` from every archive's META.

    META is the source of truth (it holds the full timing set); the index is
    a derived view.  Rebuilding is how a format change — e.g. adding the
    origin times and ratios — reaches rows written by an older version,
    instead of leaving the file half in each schema.
    """
    rows = []
    for d in sorted(p for p in HISTORY.iterdir() if p.is_dir()):
        meta_path = d / 'META'
        if not meta_path.exists():
            continue
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            continue
        rows.append(_index_row(
            d.name, meta.get('revision', '?'), meta.get('branch', '?'),
            meta.get('dirty_worktree', False), meta.get('label', ''),
            meta.get('sha256', {}), meta.get('timings', {}),
            meta.get('source_state', {}).get('src_tree_sha256', '')))
    INDEX.write_text(INDEX_HEADER + '\n' + ''.join(r + '\n' for r in rows))
    print(f'rebuilt {INDEX.relative_to(ROOT)} from {len(rows)} archives')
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
    p.add_argument('--rebuild-index', action='store_true',
                   help='regenerate index.tsv from every archive META')
    p.add_argument('--root', type=Path, default=None, metavar='DIR',
                   help='archive the build artifacts of another checkout')
    args = p.parse_args()
    HISTORY.mkdir(parents=True, exist_ok=True)
    if args.list:
        return show_index()
    if args.rebuild_index:
        return rebuild_index()
    if args.prune is not None:
        return prune(args.prune)
    archive(args.label, root=args.root)
    show_index()
    return 0


if __name__ == '__main__':
    sys.exit(main())
