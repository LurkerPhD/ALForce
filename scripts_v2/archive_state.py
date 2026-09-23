#!/usr/bin/env python3
"""Archive the COMPLETE state of a build, so any revision can be investigated
later without rebuilding it — and rebuilt identically when it must be.

A binary alone answers "what did it measure".  It cannot answer *why* one
revision differed from another, because that needs the generated C++ (to diff),
the compiler sources (to inspect), the stem state (to see what was converted),
and the exact flags (to reproduce the build).  All of that is ephemeral:
``build_mystran/`` is purged and rewritten by the next gate run.

So one archive directory captures everything a run consisted of::

    benchmarks/history/<stamp>_<rev>[_label]/
      META                              revision, timings, ratios, gate, flags,
                                        content digests, source inventory
      nastran_curr, nastran_chkfil, …   the binaries that were measured
      mystran_curr, mystran_origin
      lapack_bin.tar.zst                LAPACK is a directory of 62 test
      lapack_ref_bin.tar.zst            drivers rather than one binary; the
                                        tar of the runnable files is what CTest
                                        ran (…_ref_… is the pure-Fortran side).
                                        The .a files beside them are linked in.
      mystran_cpp_candidates.tar.zst    generated C++ tree (1964 stems)
      mystran_f2c_state.json            stem state at that moment
      nastran_cpp_candidates.tar.zst    (same, for NASTRAN)
      nastran_f2c_state.json
      lapack_cpp_candidates.tar.zst     (same, for LAPACK)
      lapack_f2c_state.json
      src.tar.zst                       the compiler's src/, including the
                                        runtime/ headers the generated code
                                        includes as "runtime/common.h"
      uncommitted.diff                  a DIRTY tree's version, which has no
                                        commit id at all — without this it is
                                        unrecoverable
      untracked.txt

``cpp_candidates`` + ``src`` together are *sufficient* for a full-C++ build:
the build overlay copies ``Source/`` from the MYSTRAN checkout and takes every
``.cpp``/``.h`` from ``cpp_candidates``, and the only other thing the generated
code needs is the runtime headers under ``src/``.  ``rebuild_from_archive.py``
performs exactly that reconstruction in a scratch directory.

Everything is content-addressed by digest, never by revision: that is what
detects a *different* or *dirty* tree, and what lets a rebuild refuse to mix
inputs from two different builds.

Usage::

    python3 scripts_v2/archive_state.py                    # archive everything
    python3 scripts_v2/archive_state.py --label all_pass
    python3 scripts_v2/archive_state.py --list             # timings index
    python3 scripts_v2/archive_state.py --list-sources     # what is archived
    python3 scripts_v2/archive_state.py --prune-behind all_pass
    python3 scripts_v2/archive_state.py --rebuild-index    # from META files
    python3 scripts_v2/archive_state.py --root /some/tree  # another checkout

``--prune-behind TAG`` implements the rolling-baseline rule: once the tag
moves forward, every archive strictly behind it is superseded — its numbers
are no longer a comparison anchor — so it is deleted to bound the history.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / 'benchmarks' / 'history'
INDEX = HISTORY / 'index.tsv'
SOURCES_JSON = 'sources.json'

# All times are the load-immune CPU aggregate the gate prints
# ("Benchmark Total CPU time"), in seconds.  <proj>_origin = pure Fortran
# reference, <proj>_curr = the C++ build, <proj>_ratio = curr/origin.
INDEX_HEADER = '\t'.join([
    'dir', 'rev', 'branch', 'state', 'label',
    'mystran_sha', 'nastran_sha', 'lapack_sha',
    'mystran_origin_s', 'mystran_curr_s', 'mystran_ratio',
    'nastran_origin_s', 'nastran_curr_s', 'nastran_ratio',
    'lapack_origin_s', 'lapack_curr_s', 'lapack_ratio',
    'src_sha', 'gate', 'srcs',
])

# (label in the archive, source path).  Missing sources are reported, not
# fatal: a partial run archives what it has.
#
# A path is normally one file, copied in.  It may also be a DIRECTORY of
# programs, which is tarred — LAPACK has no single binary: CTest runs its 62
# test drivers, so the directory holding them is the artifact.  The ``.a``
# files beside them are not executables and are left out; they were linked
# INTO those drivers.
ARTIFACTS = [
    ('nastran_curr',   'build_nastran/curr/bin/nastran'),
    ('nastran_chkfil', 'build_nastran/curr/bin/chkfil'),
    ('nastran_nastplot', 'build_nastran/curr/bin/nastplot'),
    ('nastran_libfcom.so', 'build_nastran/curr/bin/libfcom.so'),
    ('mystran_curr',   'build_mystran/curr/bin/mystran'),
    ('mystran_origin', 'build_mystran/origin_release/bin/mystran'),
    ('lapack_bin.tar.zst',     'build_lapack/curr/bin'),
    ('lapack_ref_bin.tar.zst', 'build_lapack/origin_release/bin'),
]

# Project → its build dir.  Drives both the binary paths above and the
# per-project state (generated tree, stem state, flags) captured below.
PROJECT_DIRS = {'nastran': 'build_nastran', 'mystran': 'build_mystran',
                'lapack': 'build_lapack'}

# CMakeCache entries that fix how a build was compiled.  Read from the build
# itself rather than re-derived from the mode, so a hand-edited or unusual
# build is recorded as it actually was.
FLAG_KEYS = [
    'CMAKE_BUILD_TYPE', 'CMAKE_Fortran_FLAGS', 'CMAKE_Fortran_FLAGS_RELEASE',
    'CMAKE_CXX_FLAGS', 'CMAKE_CXX_FLAGS_RELEASE', 'CMAKE_C_FLAGS',
    'CMAKE_Fortran_COMPILER', 'CMAKE_CXX_COMPILER', 'CMAKE_C_COMPILER',
]


def _git(*args: str, cwd: Path | None = None) -> str:
    try:
        return subprocess.run(['git', *args], cwd=cwd or ROOT,
                              capture_output=True, text=True,
                              timeout=60).stdout.strip()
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


# ── content addressing ────────────────────────────────────────
def _dir_digest(base: Path) -> tuple[str, int]:
    """sha256 over (relative path, contents) of every file under *base*.

    The path is fed in as well as the contents, so a rename registers as a
    change; contents stream, so a 185 MB tree never has to fit in memory.
    """
    if not base.exists():
        return '', 0
    h = hashlib.sha256()
    n = 0
    for f in sorted(p for p in base.rglob('*') if p.is_file()):
        h.update(str(f.relative_to(base)).encode())
        with f.open('rb') as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b''):
                h.update(chunk)
        n += 1
    return h.hexdigest(), n


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _tar_zst(src_dir: Path, dest: Path, member: str,
             executables_only: bool = False) -> None:
    """``tar --zstd`` *src_dir* into *dest*, stored under the name *member*.

    GNU tar rather than Python's tarfile: the tree is 185 MB of highly
    redundant text, the external zstd streams it without a Python-level copy,
    and the result is a plain .tar.zst that tar can list and extract by hand
    if a rebuild ever needs debugging.

    ``executables_only`` archives just the runnable files, for a directory of
    programs beside the static libraries they were linked from.
    """
    dest.parent.mkdir(parents=True, exist_ok=True)
    if executables_only:
        names = sorted(f'{src_dir.name}/{f.name}' for f in src_dir.iterdir()
                       if f.is_file() and os.access(f, os.X_OK))
        if not names:
            raise RuntimeError(f'no executables under {src_dir}')
        cmd = ['tar', '--zstd', '-cf', str(dest),
               '-C', str(src_dir.parent)] + names
    else:
        cmd = ['tar', '--zstd', '-cf', str(dest),
               '-C', str(src_dir.parent), member]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RuntimeError(f'tar failed for {src_dir}: {proc.stderr.strip()}')


def _cache_flags(build_dir: Path) -> dict:
    """Compiler/linker flags recorded by the build's own CMakeCache.

    Where the build put it is a fact about the corpus's layout, not something
    to assume: MYSTRAN builds into ``curr/_build``, LAPACK into ``curr/build``.
    Read whichever the corpus actually made.
    """
    cache = None
    for rel in ('curr/_build/CMakeCache.txt', 'curr/build/CMakeCache.txt'):
        if (build_dir / rel).exists():
            cache = build_dir / rel
            break
    if cache is None:
        return {}
    out = {}
    for line in cache.read_text(errors='replace').splitlines():
        k, _, v = line.partition('=')
        if k in FLAG_KEYS and v:
            out[k] = v
    return out


def _archive_sources(src_root: Path, dest: Path, meta: dict) -> dict:
    """Capture the per-project generated trees + stem state, and ``src/``.

    Returns the ``sources`` block of META.  A project that was not built in
    this run is skipped (partial archives are normal), but if a project HAS a
    generated tree it is always captured — that tree is the thing a later
    investigation will diff against another revision's.
    """
    info = {}
    src_dir = src_root / 'src'
    parts = []

    for proj, bdir_name in PROJECT_DIRS.items():
        bdir = src_root / bdir_name
        cc = bdir / 'cpp_candidates'
        j = {}
        if cc.exists():
            real = cc.resolve()
            tar_path = dest / f'{proj}_cpp_candidates.tar.zst'
            _tar_zst(real, tar_path, real.name)
            digest, files = _dir_digest(real)
            j.update({
                'cpp_candidates_member': real.name,
                'cpp_candidates_files': files,
                'cpp_candidates_digest': digest,
                'cpp_candidates_tar': tar_path.name,
                'cpp_candidates_tar_sha256': _sha256_file(tar_path),
                'cpp_candidates_tar_bytes': tar_path.stat().st_size,
            })
        state = bdir / 'f2c_state.json'
        if state.exists():
            dst = dest / f'{proj}_f2c_state.json'
            shutil.copy2(state, dst)
            j['f2c_state_sha256'] = _sha256_file(dst)
        flags = _cache_flags(bdir)
        if flags:
            j['flags'] = flags
        if j:
            info[proj] = j
            parts.append(proj)

    if src_dir.exists():
        rt_digest, rt_files = _dir_digest(src_dir / 'runtime')
        src_full, src_files = _dir_digest(src_dir)
        tar_path = dest / 'src.tar.zst'
        _tar_zst(src_dir, tar_path, 'src')
        info['_src'] = {
            'src_files': src_files,
            'src_tree_sha256': src_full,
            'runtime_files': rt_files,
            'runtime_digest': rt_digest,
            'src_tar': tar_path.name,
            'src_tar_sha256': _sha256_file(tar_path),
            'src_tar_bytes': tar_path.stat().st_size,
        }
        parts.append('src')

    meta['sources'] = info
    meta['sources_archived'] = ','.join(parts)
    return info


# ── gate timings ──────────────────────────────────────────────
def _persisted_reference(project_dir: Path) -> float | None:
    """The last reference (pure-Fortran) suite time EDD recorded for a project.

    ``edd.bench.reference_origin`` writes ``origin_<mode>_time.txt`` beside the
    target dir each time it measures the reference binary.  The reference build
    does not depend on ``src/``, so that number stays valid across revisions —
    reading it is what lets a run that skipped the reference still record a
    ratio, and every record must carry one.
    """
    for p in sorted(project_dir.glob('origin_*_time.txt')):
        try:
            return float(p.read_text().strip())
        except (OSError, ValueError):
            continue
    return None


def _gate_timings(root: Path | None = None) -> dict:
    """CPU timings and verdict from that tree's last regression run.

    The verdict is read from the per-TEST ``✔``/``✘`` lines rather than the
    closing banner: the archive runs BEFORE that banner is printed, so a
    banner-based check would record ``UNKNOWN`` on every run.  The TEST lines
    are already on disk at archive time.

    The log is read from *root*, never from this checkout: archiving another
    tree (``--root``) must not paste THIS tree's last gate numbers onto that
    tree's binaries — they are a different build on a different run.
    """
    base = root or ROOT
    log = base / 'regression_test.sh.log'
    if not log.exists():
        return {}
    text = log.read_text(errors='replace')
    if '✘' in text or 'FAILED — aborting' in text:
        verdict = 'FAIL'
    elif text.count('✔') >= 4:
        verdict = 'PASS'
    else:
        verdict = 'UNKNOWN'

    # Attribute each time to its TEST *by position in the log*, not by the
    # order the numbers happen to appear in.  A gate emits four benchmark
    # lines when both reference builds are measured, but only two when the
    # origin is already built and just re-verified — reading the numbers
    # ordinally then shifted MYSTRAN's time into NASTRAN's column.
    out = {'gate': verdict}
    blocks = re.split(r'^\s+TEST (\d+) — ', text, flags=re.M)
    # TEST number → the project whose benchmark it runs.  TEST 5 is LAPACK,
    # a tree corpus: its product is a set of 62 test drivers rather than one
    # binary, so the gate measures the registered suite (215 CTest cases).
    _by_test = {'3': 'nastran', '4': 'mystran', '5': 'lapack'}
    for i in range(1, len(blocks) - 1, 2):
        num, body = blocks[i], blocks[i + 1]
        proj = _by_test.get(num)
        if proj is None:
            continue
        origin = re.findall(
            r'origin[^\n]*\n(?:[^\n]*\n){0,8}?[^\n]*benchmark OK — ([0-9.]+)s',
            body)
        allt = re.findall(r'benchmark OK — ([0-9.]+)s', body)
        # Fall back to the reference time this project PERSISTED, used when the
        # run's log carries no reference number of its own (the summary log is
        # overwritten each run, so a run that could not measure the reference
        # would otherwise lose the denominator entirely).
        if not origin:
            _ref = _persisted_reference(base / PROJECT_DIRS[proj])
            if _ref is not None:
                origin = [f'{_ref:.3f}']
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

    A revision alone is not enough: a build may come from a worktree that is
    DIRTY (uncommitted src/ edits — a temporary version with no commit id at
    all), and without recording what those edits were the archive cannot be
    rebuilt or interpreted.  Records the src/ tree digest, a per-file status
    summary, and the diff text itself (written beside the archive).
    """
    files = _git('ls-files', 'src', cwd=root).splitlines()
    digest, _n = _dir_digest(root / 'src')
    out = {
        'src_tracked_files': len(files),
        'src_tree_sha256': digest,
        'head_commit_subject': _git('log', '-1', '--pretty=%s', cwd=root),
        'head_commit_date': _git('log', '-1', '--pretty=%cI', cwd=root),
    }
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


# ── the archive ───────────────────────────────────────────────
def archive(label: str = '', root: Path | None = None,
            with_sources: bool = True) -> Path:
    """Copy a tree's full build state into the history.

    *root* defaults to this checkout.  Pointing it at another checkout
    archives THAT build, labelled with its own revision — which is how a
    comparison against a baseline keeps the exact inputs it measured.
    """
    src_root = root or ROOT
    rev, branch, dirty = _revision(src_root)
    stamp = time.strftime('%Y%m%d-%H%M%S')
    name = f'{stamp}_{rev}' + ('' if not label else f'_{label}')
    dest = HISTORY / name
    dest.mkdir(parents=True, exist_ok=True)

    copied, missing = [], []
    for art, rel in ARTIFACTS:
        src = src_root / rel
        if src.is_dir():
            _tar_zst(src, dest / art, src.name, executables_only=True)
            copied.append(art)
        elif src.exists():
            shutil.copy2(src, dest / art)
            copied.append(art)
        else:
            missing.append(rel)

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
        'sha256': {n: _sha256_file(dest / n) for n in copied},
    }
    # A tarred directory's own sha would be a fact about the tar — its
    # timestamps move on every run.  The drivers' CONTENT digest is the one
    # that answers "was this the same artifact", so it is recorded too.
    for art, rel in ARTIFACTS:
        if (src_root / rel).is_dir():
            meta['sha256'][f'{art}:drivers'] = _dir_digest(src_root / rel)[0]
    if with_sources:
        _archive_sources(src_root, dest, meta)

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
                           meta['source_state']['src_tree_sha256'],
                           meta.get('sources_archived', '')) + '\n')

    print(f'archived {len(copied)} binar{"y" if len(copied) == 1 else "ies"} '
          f'-> {dest.relative_to(ROOT)}')
    if missing:
        print(f'  (not built in this run: {", ".join(missing)})')
    if meta.get('sources'):
        for proj, j in meta['sources'].items():
            if proj == '_src':
                print(f'  src: {j["src_files"]} files, '
                      f'{j["src_tar_bytes"] / 1e6:.1f}MB '
                      f'(runtime digest {j["runtime_digest"][:12]})')
            else:
                print(f'  {proj} cpp_candidates: {j.get("cpp_candidates_files", 0)} '
                      f'files, {j.get("cpp_candidates_tar_bytes", 0) / 1e6:.1f}MB '
                      f'(digest {j.get("cpp_candidates_digest", "")[:12]})')
    return dest


def _ratio(num, den) -> str:
    """``num/den`` to 3 decimals, or ``-`` when either side is missing/zero."""
    try:
        n, d = float(num), float(den)
    except (TypeError, ValueError):
        return '-'
    return f'{n / d:.3f}' if d else '-'


def _index_row(name, rev, branch, dirty, label, sha, timings,
               src_sha: str = '-', sources: str = '-') -> str:
    """One TSV row of the archive index.

    Both sides of every benchmark are recorded — the pure-Fortran ``origin``
    reference and the ``curr`` C++ build — plus their ratio.  The origin time
    is not decoration: it drifts with machine load between runs (the SAME
    reference sources measured 47.504s and 49.503s on consecutive gates), so
    a ``curr`` number is uninterpretable without the origin measured
    alongside it.  ``curr/origin`` is the figure to compare across rows.

    LAPACK is carried for its ``curr`` number only: the gate does not build a
    pure-Fortran reference of it, so its origin and ratio are ``-``.  That is
    a real absence, not a missing measurement — writing a number there would
    invent a denominator.  (A reference build of it CAN be made, and was, for
    the LAPACK perf baseline — see ``docs/reference/lapack-perf-baseline.md``.
    The gate simply does not, so no gate row has one.)
    """
    mo, mc = timings.get('mystran_origin_s', '-'), timings.get('mystran_curr_s', '-')
    no, nc = timings.get('nastran_origin_s', '-'), timings.get('nastran_curr_s', '-')
    lo, lc = timings.get('lapack_origin_s', '-'), timings.get('lapack_curr_s', '-')
    mr = timings.get('mystran_ratio') or _ratio(mc, mo)
    nr = timings.get('nastran_ratio') or _ratio(nc, no)
    lr = timings.get('lapack_ratio') or _ratio(lc, lo)
    return '\t'.join([
        name, rev, branch, 'dirty' if dirty else 'clean', label,
        sha.get('mystran_curr', '-')[:12],
        sha.get('nastran_curr', '-')[:12],
        # LAPACK has no single binary: its artifact is the set of 62 test
        # drivers, so the drivers' content digest identifies it (not the tar
        # sha, which moves with the tar's timestamps).
        sha.get('lapack_bin.tar.zst:drivers', '-')[:12],
        mo, mc, mr,
        no, nc, nr,
        lo, lc, lr,
        src_sha[:12] if src_sha else '-',
        timings.get('gate', '-'),
        sources or '-',
    ])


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


def show_sources() -> int:
    """What each archive actually holds — the investigation inventory."""
    rows = []
    for m in _all_meta():
        src = m.get('meta', {}).get('sources', {})
        if not src:
            continue
        proj_bits = []
        for proj, j in src.items():
            if proj == '_src':
                proj_bits.append(f'src({j.get("src_files", 0)}f/'
                                 f'{j.get("src_tar_bytes", 0) / 1e6:.1f}M)')
            else:
                proj_bits.append(f'{proj}({j.get("cpp_candidates_files", 0)}f/'
                                 f'{j.get("cpp_candidates_tar_bytes", 0) / 1e6:.1f}M)')
        rows.append((m['dir'], m['meta'].get('revision', '?'),
                     m['meta'].get('label', ''), ' '.join(proj_bits)))
    if not rows:
        print('no source archives yet')
        return 0
    print(f'{"dir":44} {"rev":9} {"label":12} contents')
    for r in rows:
        print(f'{r[0]:44} {r[1]:9} {r[2]:12} {r[3]}')
    return 0


def _all_meta() -> list[dict]:
    out = []
    for d in sorted(p for p in HISTORY.glob('*') if p.is_dir()):
        mp = d / 'META'
        if not mp.exists():
            continue
        try:
            out.append({'dir': d.name, 'meta': json.loads(mp.read_text())})
        except (OSError, ValueError):
            continue
    return out


def rebuild_index() -> int:
    """Regenerate ``index.tsv`` from every archive's META.

    META is the source of truth (it holds the full timing set); the index is
    a derived view.  Rebuilding is how a format change — e.g. adding the
    origin times, ratios, or the sources column — reaches rows written by an
    older version, instead of leaving the file half in each schema.
    """
    rows = []
    for m in _all_meta():
        d, meta = m['dir'], m['meta']
        rows.append(_index_row(
            d, meta.get('revision', '?'), meta.get('branch', '?'),
            meta.get('dirty_worktree', False), meta.get('label', ''),
            meta.get('sha256', {}), meta.get('timings', {}),
            meta.get('source_state', {}).get('src_tree_sha256', ''),
            meta.get('sources_archived', '')))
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


def prune_behind(tag: str) -> int:
    """Delete every archive strictly behind *tag*.

    ``all_pass`` is a rolling baseline: once it moves forward, everything
    before it has been superseded and its numbers are no longer a comparison
    anchor — only the tag's own revision matters.  Ancestry is decided by git,
    not by directory names, so an archive whose label merely mentions the tag
    is not spared on that account.
    """
    tag_rev = _git('rev-parse', '--short', tag)
    if not tag_rev:
        raise SystemExit(f'unknown tag/revision: {tag}')

    kept, removed = [], []
    for d in sorted(p for p in HISTORY.glob('*') if p.is_dir()):
        rev = _git('rev-parse', '--short', _rev_of_dir(d))
        if not rev:
            kept.append(d.name)  # unparseable rev — leave it alone
            continue
        behind = rev != tag_rev and subprocess.run(
            ['git', 'merge-base', '--is-ancestor', rev, tag],
            cwd=ROOT, capture_output=True).returncode == 0
        if behind:
            shutil.rmtree(d)
            removed.append(f'{d.name} ({rev})')
        else:
            kept.append(d.name)

    print(f'{tag} = {tag_rev}')
    for n in removed:
        print(f'  pruned {n}')
    print(f'  kept {len(kept)} archive(s)')
    return 0


def _rev_of_dir(d: Path) -> str:
    """The revision an archive directory records — from META when possible,
    else the trailing ``_<rev>`` of the directory name."""
    mp = d / 'META'
    if mp.exists():
        try:
            r = json.loads(mp.read_text()).get('revision', '')
            if r:
                return r
        except (OSError, ValueError):
            pass
    m = re.match(r'^\d{8}-\d{6}_([0-9a-f]{7,40})', d.name)
    return m.group(1) if m else ''


def main() -> int:
    p = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--label', default='', help='short tag for this archive')
    p.add_argument('--root', type=Path, default=None,
                   help='archive the build state of another checkout')
    p.add_argument('--no-sources', action='store_true',
                   help='binaries + META only (skip the tar archives)')
    p.add_argument('--list', action='store_true', help='show the timings index')
    p.add_argument('--list-sources', action='store_true',
                   help='show what each archive holds')
    p.add_argument('--rebuild-index', action='store_true',
                   help='regenerate index.tsv from every archive META')
    p.add_argument('--prune', type=int, metavar='N',
                   help='keep only the newest N archives')
    p.add_argument('--prune-behind', metavar='TAG', default=None,
                   help='delete archives behind a rolling tag (e.g. all_pass)')
    args = p.parse_args()

    HISTORY.mkdir(parents=True, exist_ok=True)
    if args.list:
        return show_index()
    if args.list_sources:
        return show_sources()
    if args.rebuild_index:
        return rebuild_index()
    if args.prune is not None:
        return prune(args.prune)
    if args.prune_behind:
        return prune_behind(args.prune_behind)
    archive(args.label, root=args.root, with_sources=not args.no_sources)
    return 0


if __name__ == '__main__':
    sys.exit(main())
