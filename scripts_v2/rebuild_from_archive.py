#!/usr/bin/env python3
"""Inspect, rebuild, and hand-patch any archived version — the ONLY way to
build a version that is not the current working tree.

Three jobs, one tool::

    1. Inspect a version's sources
       --cat PATH            print one generated file from the archive
       --diff REV_A REV_B    what codegen changed between two revisions
       --list                which archives exist, with their timings

    2. Reproduce a version, quickly and identically
       python3 scripts_v2/rebuild_from_archive.py --rev 8f4d11b2
       (extracts the archived generated tree + stem state + src/, then
        builds it in a scratch root; --verify compares with the archived
        binary)

    3. Try a temporary manual change to the generated C++, without touching
       the checkout and without a hand-rolled build script
       python3 scripts_v2/rebuild_from_archive.py --rev 8f4d11b2 --extract-only
       $EDITOR /tmp/f2c_rebuild/cc/mystran/<subdir>/<STEM>.cpp
       python3 scripts_v2/rebuild_from_archive.py --rev 8f4d11b2 --build-only
       (--build-only reuses the scratch tree as-is, so edits survive; the
        diff against the archive is written to <scratch>/manual.diff so the
        temporary version is recoverable)

**This tool replaces ad-hoc build scripts.** Never assemble a build by hand:
the traps are silent. `--cpp-candidates` only takes effect together with
`--f2c-state` (otherwise the build is pure Fortran and looks fine); the
generated tree must be in subdirectory layout, not flat, or every stem logs
"*.cpp not found*" and falls back to Fortran; and the runtime include path is
derived from the build script's own location, so a build outside the checkout
silently compiles against the wrong `src/`. Every one of those produces a
plausible binary that is not the one you think you built.

What an archived build needs, and where each piece comes from::

    <scratch>/benchmarks/MYSTRAN/   MYSTRAN Fortran sources (from THIS
                                    checkout — they are not part of a
                                    alforce revision)
    <scratch>/src/                  the archive's src.tar.zst — the runtime
                                    headers the generated code includes as
                                    "runtime/common.h", plus the compiler's
                                    own build script
    <scratch>/cc/<proj>/            the archive's <proj>_cpp_candidates
    <scratch>/build_<proj>/         the build (bin/<proj>)

`--project-root` is passed to the build script so those paths resolve against
the extracted tree rather than against this checkout.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HISTORY = ROOT / 'benchmarks' / 'history'

# The build *driver* is this checkout's copy.  It is a driver, not an input to
# the compiled result: the inputs are pinned by --project-root (MYSTRAN
# sources + runtime) and --f2c-state/--cpp-candidates (the generated tree).
#
# It is the GENERIC driver, not a corpus module: a corpus is described by a
# private protocol plus its config, and the two things a rebuild needs are
# "build this state of this corpus" and "what corpus is this" — both of which
# are that description, not code.
BUILD_DRIVER = ROOT / 'scripts_v2' / 'edd' / 'generic_builder.py'
#: The corpora this checkout describes, DISCOVERED from its ``f2c_*.json``
#: rather than listed: the driver is generic, so a `--project nastran` that
#: kept MYSTRAN's config would build NASTRAN from MYSTRAN's protocol — a wrong
#: binary or a confusing failure, in the tool you reach for when something is
#: already wrong.  The key is the corpus's ``binary_name``, the same id the
#: archive names its artifacts (``<id>_curr`` et al.) by.  A name written here
#: is a corpus this tool knows and any other does not.
sys.path.insert(0, str(ROOT / 'scripts_v2'))
from edd.config import discover_configs  # noqa: E402


def _corpora() -> dict:
    return {c['id']: c for c in discover_configs(ROOT)}


def _fail(msg: str) -> None:
    print(f'error: {msg}', file=sys.stderr)
    raise SystemExit(1)


def _config_path(proj: str) -> Path:
    c = _corpora().get(proj)
    if c is None:
        _fail(f'unknown corpus {proj!r}; this checkout describes: '
              f'{", ".join(sorted(_corpora())) or "(none)"}')
    return c['path']


def _corpus_cfg(proj: str) -> dict:
    try:
        return json.loads(_config_path(proj).read_text())
    except (OSError, ValueError):
        return {}


def _binary_name(proj: str) -> str:
    return _corpus_cfg(proj).get('binary_name') or proj


def _pick_proj(available, proj: str | None) -> str:
    """The corpus to act on: the one asked for, or the only/first present."""
    av = [p for p in available if p != '_src']
    if proj is not None:
        if proj not in av:
            _fail(f'no {proj!r} in this archive (has: {", ".join(av) or "none"})')
        return proj
    if not av:
        _fail('this archive holds no corpus sources')
    return av[0]


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _tar(args: list[str]) -> subprocess.CompletedProcess:
    return subprocess.run(['tar', '--zstd', *args], capture_output=True, text=True)


# ── locating archives ─────────────────────────────────────────
def find_archive(rev: str | None = None, archive: str | None = None,
                 newest: bool = False) -> Path:
    """Resolve a revision (or unique prefix) to an archive directory.

    *newest* picks the most recent archive regardless of revision — the
    convenient default for "start from the last thing that ran".
    """
    if archive:
        d = Path(archive)
        if not d.is_absolute():
            d = ROOT / d
        if not (d / 'META').exists():
            _fail(f'{d} has no META — not an archive directory')
        return d
    if newest and not rev:
        cands = [d for d in sorted(HISTORY.glob('*'), reverse=True)
                 if d.is_dir() and (d / 'META').exists()]
        if not cands:
            _fail(f'no archives under {HISTORY}')
        return cands[0]
    if not rev:
        _fail('give --rev, --archive, or --newest')
    matches = [d for d in sorted(HISTORY.glob(f'*_{rev}*'), reverse=True)
               if d.is_dir() and (d / 'META').exists()]
    if not matches:
        _fail(f'no archive for revision {rev} under {HISTORY}')
    if len(matches) > 1:
        print(f'note: {len(matches)} archives match {rev}; using '
              f'{matches[0].name}')
    return matches[0]


def load_meta(archive_dir: Path) -> dict:
    return json.loads((archive_dir / 'META').read_text())


def _sources(meta: dict, archive_dir: Path) -> dict:
    srcs = meta.get('sources') or {}
    if not srcs:
        _fail(f'{archive_dir.name} has no archived sources — it was written '
              f'before archive_state.py, or with --no-sources')
    return srcs


# ── 1. inspect ────────────────────────────────────────────────
def cmd_cat(archive_dir: Path, relpath: str, proj: str | None = None) -> int:
    """Print one generated file straight out of an archive, no extraction."""
    srcs = _sources(load_meta(archive_dir), archive_dir)
    proj = _pick_proj(srcs, proj)
    j = srcs.get(proj) or _fail(f'archive holds no {proj} sources')
    tarp = archive_dir / j['cpp_candidates_tar']
    member = f'{j["cpp_candidates_member"]}/{relpath.lstrip("/")}'
    p = _tar(['-xOf', str(tarp), member])
    if p.returncode != 0:
        _fail(f'{member} not in {tarp.name}: {p.stderr.strip()}')
    sys.stdout.write(p.stdout)
    return 0


def _extract_for_diff(archive_dir: Path, proj: str | None, dest: Path) -> Path:
    srcs = _sources(load_meta(archive_dir), archive_dir)
    proj = _pick_proj(srcs, proj)
    j = srcs.get(proj) or _fail(f'{archive_dir.name} holds no {proj} sources')
    dest.mkdir(parents=True, exist_ok=True)
    p = _tar(['-xf', str(archive_dir / j['cpp_candidates_tar']), '-C', str(dest)])
    if p.returncode != 0:
        _fail(f'extract failed: {p.stderr.strip()}')
    return dest / j['cpp_candidates_member']


def cmd_diff(rev_a: str, rev_b: str, proj: str | None = None,
             full: bool = False, out: Path | None = None) -> int:
    """Compare two archives' generated trees file by file.

    This is the question a performance investigation actually asks — *which
    generated code changed between these two revisions* — and answering it
    from the archives costs no rebuild and cannot drift.
    """
    a_dir, b_dir = find_archive(rev_a), find_archive(rev_b)
    tmp = Path(tempfile.mkdtemp(prefix='f2c_diff_'))
    try:
        a = _extract_for_diff(a_dir, proj, tmp / 'A')
        b = _extract_for_diff(b_dir, proj, tmp / 'B')
        p = subprocess.run(['diff', '-rq', str(a), str(b)],
                           capture_output=True, text=True)
        lines = [ln for ln in p.stdout.splitlines() if ln.strip()]
        only_a = [ln for ln in lines if ln.startswith('Only in ' + str(a))]
        only_b = [ln for ln in lines if ln.startswith('Only in ' + str(b))]
        differ = [ln for ln in lines if ln.startswith('Files ')]
        print(f'{a_dir.name}  vs  {b_dir.name}   ({proj})')
        print(f'  files differing : {len(differ)}')
        print(f'  only in A       : {len(only_a)}')
        print(f'  only in B       : {len(only_b)}')
        for ln in differ[:40]:
            print('   ~', Path(ln.split()[1]).name)
            print('     ', Path(ln.split()[3]).name)
        if len(differ) > 40:
            print(f'   … {len(differ) - 40} more')
        if full:
            dest = out or (ROOT / 'benchmarks' / f'diff_{rev_a}_{rev_b}.txt')
            p2 = subprocess.run(['diff', '-ru', str(a), str(b)],
                                capture_output=True, text=True)
            dest.write_text(p2.stdout)
            print(f'  full diff -> {dest}')
        return 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def cmd_list() -> int:
    # Summarize by the archive's OWN per-corpus times rather than one baked-in
    # corpus's: the timings block is keyed ``<id>_curr_s`` for whichever
    # corpora exist, so the columns are the first corpus the archive names.
    rows = []
    for d in sorted(p for p in HISTORY.glob('*') if p.is_dir()):
        mp = d / 'META'
        if not mp.exists():
            continue
        m = json.loads(mp.read_text())
        t = m.get('timings', {})
        ids = [k[:-len('_curr_s')] for k in t if k.endswith('_curr_s')]
        ids.sort()
        i = ids[0] if ids else None
        has_src = 'yes' if m.get('sources_archived') else '-'
        rows.append((d.name, m.get('revision', '?'), m.get('label', ''),
                     i or '-',
                     t.get(f'{i}_curr_s', '-') if i else '-',
                     t.get(f'{i}_ratio', '-') if i else '-',
                     t.get('gate', '-'), has_src))
    if not rows:
        print('no archives yet')
        return 0
    print(f'{"dir":44} {"rev":9} {"label":14} {"corpus":12} {"curr":>8} '
          f'{"ratio":>6} {"gate":7} srcs')
    for r in rows:
        print(f'{r[0]:44} {r[1]:9} {r[2]:14} {r[3]:12} {r[4]:>8} {r[5]:>6} '
              f'{r[6]:7} {r[7]}')
    return 0


# ── 2/3. reproduce or patch, then build ───────────────────────
def materialize(archive_dir: Path, scratch: Path, force: bool = False) -> dict:
    """Unpack an archive into a scratch project root.  Returns the plan.

    Every tar is checked against the sha256 in META first: a truncated or
    hand-edited archive must fail here rather than produce a build that
    silently differs from the one that was measured.

    An already-materialized scratch is REUSED unless *force*, which is what
    makes the manual-edit workflow possible — re-extracting would discard the
    edit.  Use ``--reset`` to discard deliberately.
    """
    meta = load_meta(archive_dir)
    srcs = _sources(meta, archive_dir)
    plan_path = scratch / '.rebuild-plan.json'
    if plan_path.exists() and not force:
        plan = json.loads(plan_path.read_text())
        if plan.get('archive') == archive_dir.name:
            return plan
        _fail(f'{scratch} holds a different archive ({plan.get("archive")}); '
              f'pass --reset to discard it')

    if scratch.exists():
        shutil.rmtree(scratch)
    scratch.mkdir(parents=True)

    # A corpus's Fortran sources are NOT part of a alforce revision; take them
    # from this checkout.  Every source path the corpus DECLARES — its
    # ``corpus_root`` and the source side of each ``overlay`` entry, which may
    # be sibling directories under one parent — is symlinked into the scratch
    # at the SAME repo-relative path, so the protocol resolves there exactly as
    # it does in the real tree.  No name and no common prefix is assumed here:
    # the corpus says where its sources are and the scratch mirrors each one.
    for proj in (p for p in srcs if p != '_src'):
        cfg = _corpus_cfg(proj)
        rel_roots = [cfg.get('corpus_root')]
        rel_roots += [ov[0] for ov in (cfg.get('overlay') or ()) if ov]
        rel_roots = [r for r in rel_roots if r]
        if not rel_roots:
            _fail(f'{proj}: config declares no corpus_root/overlay to take '
                  f'sources from')
        for root_rel in rel_roots:
            src_path = (ROOT / root_rel).resolve()
            if not src_path.exists():
                _fail(f'{proj}: corpus source {root_rel} not found at '
                      f'{src_path}')
            link = scratch / root_rel
            link.parent.mkdir(parents=True, exist_ok=True)
            if not link.exists():
                link.symlink_to(src_path)

    plan = {'archive': archive_dir.name, 'revision': meta.get('revision'),
            'scratch': str(scratch), 'projects': {}}

    src_info = srcs.get('_src')
    if not src_info:
        _fail('archive holds no src/ — cannot resolve "runtime/..." includes')
    tarp = archive_dir / src_info['src_tar']
    got = _sha256_file(tarp)
    if got != src_info['src_tar_sha256']:
        _fail(f'{tarp.name} sha256 mismatch: {got[:12]} != '
              f'{src_info["src_tar_sha256"][:12]}')
    p = _tar(['-xf', str(tarp), '-C', str(scratch)])       # member is "src"
    if p.returncode != 0:
        _fail(f'extract failed for {tarp.name}: {p.stderr.strip()}')
    alforce_dir = scratch / 'src' / 'alforce'
    plan['src'] = str(alforce_dir if (alforce_dir / 'runtime').is_dir() else (scratch / 'src'))
    plan['runtime_digest'] = src_info.get('runtime_digest', '')[:12]

    for proj, j in srcs.items():
        if proj == '_src':
            continue
        tarp = archive_dir / j['cpp_candidates_tar']
        got = _sha256_file(tarp)
        if got != j['cpp_candidates_tar_sha256']:
            _fail(f'{tarp.name} sha256 mismatch: {got[:12]} != '
                  f'{j["cpp_candidates_tar_sha256"][:12]}')
        cc_dir = scratch / 'cc' / proj
        cc_dir.mkdir(parents=True, exist_ok=True)
        p = _tar(['-xf', str(tarp), '-C', str(cc_dir)])
        if p.returncode != 0:
            _fail(f'extract failed for {tarp.name}: {p.stderr.strip()}')
        state = archive_dir / f'{proj}_f2c_state.json'
        if not state.exists():
            _fail(f'{state.name} missing from archive')
        if _sha256_file(state) != j.get('f2c_state_sha256'):
            _fail(f'{state.name} sha256 mismatch')
        # ``digest_archive`` is the digest recorded in META — the ground truth
        # of what the archive holds.  Checking the extracted tree against it
        # makes materialization self-verifying, and it is also the reference
        # manual_diff() compares against to tell an edited tree from a
        # pristine one (which is why it must NOT be overwritten with the
        # extracted digest).
        digest_archive = j.get('cpp_candidates_digest', '')
        got_tree, got_files = _tree_digest(cc_dir / j['cpp_candidates_member'])
        if digest_archive and got_tree != digest_archive:
            _fail(f'{proj}: extracted tree digest {got_tree[:12]} != '
                  f'archive digest {digest_archive[:12]} — the tar is not a '
                  f'faithful copy of the archived tree')
        plan['projects'][proj] = {
            'cpp_candidates': str(cc_dir / j['cpp_candidates_member']),
            'f2c_state': str(state),
            'files': j.get('cpp_candidates_files'),
            'digest': digest_archive[:12],
            'digest_archive': digest_archive,
            'extracted_files': got_files,
            'flags': j.get('flags', {}),
        }

    plan_path.write_text(json.dumps(plan, indent=2) + '\n')
    return plan


def _tree_digest(base: Path) -> tuple[str, int]:
    """sha256 over (relative path, contents) — mirrors archive_state.py, so a
    digest computed here is comparable with the one recorded in META."""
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


def manual_diff(plan: dict, proj: str) -> Path | None:
    """Write ``<scratch>/manual.diff`` if the scratch tree was hand-edited.

    A hand-edited build is a version with no id at all — without this record
    the temporary change is unrecoverable once the scratch is cleared.  The
    common case is *no* edits, so the scratch digest is compared against the
    archive's recorded digest first and the (expensive) re-extract is skipped
    when they match.
    """
    p = plan['projects'][proj]
    cc = Path(p['cpp_candidates'])
    digest, _n = _tree_digest(cc)
    if digest == p.get('digest_archive'):
        return None                       # pristine — nothing to record

    tmp = Path(tempfile.mkdtemp(prefix='f2c_mdiff_'))
    try:
        base = _extract_for_diff(HISTORY / plan['archive'], proj, tmp)
        diff = subprocess.run(['diff', '-ru', str(base), str(cc)],
                              capture_output=True, text=True).stdout
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    if not diff.strip():
        return None
    dest = Path(plan['scratch']) / 'manual.diff'
    dest.write_text(diff)
    return dest


def build(plan: dict, proj: str, jobs: int | None = None,
          mode: str = 'release', clean: bool = True,
          extra_cxx_flags: str = '', extra_fflags: str = '') -> Path:
    """Build *proj* from the materialized scratch tree; return the binary."""
    if proj not in plan['projects']:
        _fail(f'archive has no {proj} sources (has: '
              f'{", ".join(plan["projects"])})')
    p = plan['projects'][proj]
    scratch = Path(plan['scratch'])
    build_dir = scratch / f'build_{proj}'
    binary = _binary_name(proj)

    cmd = [sys.executable, '-u', str(BUILD_DRIVER),
           '-b', str(build_dir),
           '--config', str(_config_path(proj)),
           '--mode', mode or 'release',
           '-j', str(jobs or (os.cpu_count() or 4)),
           '--project-root', plan['scratch'],
           '--f2c-state', p['f2c_state'],
           '--cpp-candidates', p['cpp_candidates']]
    # ``--flag=value``, never ``--flag value``: these values start with a dash
    # (``-falign-functions=64``), and argparse reads a following ``-x`` token as
    # another option and aborts with "expected one argument".  A build that
    # fails this way looks like a build problem, not a quoting problem.
    if extra_cxx_flags:
        cmd.append(f'--extra-cxx-flags={extra_cxx_flags}')
    if extra_fflags:
        cmd.append(f'--extra-fflags={extra_fflags}')
    if clean:
        cmd.append('--clean')
    print('build:', ' '.join(cmd))
    if subprocess.run(cmd, cwd=str(ROOT)).returncode != 0:
        _fail('build failed')

    exe = build_dir / 'bin' / binary
    if not exe.exists():
        _fail(f'build reported success but {exe} is missing')
    return exe

def verify(plan: dict, exe: Path, proj: str) -> None:
    """Report the rebuilt binary against the archived one.

    Informational, not a pass/fail gate: two builds of identical inputs still
    differ in bytes (paths and timestamps land in the binary).  What must
    match is the *input* identity — the generated-tree digest — and what is
    reported alongside is size and `.text`, the quickest signal that the
    rebuild is in the same ballpark.
    """
    archived = HISTORY / plan['archive'] / f'{proj}_curr'
    p = plan['projects'][proj]
    print(f'\nverify {proj}:')
    print(f'  generated tree digest (archive) : {p["digest"]}')
    if not archived.exists():
        print('  archived binary missing — cannot compare')
        return
    print(f'  archived binary : {archived.stat().st_size} bytes')
    print(f'  rebuilt  binary : {exe.stat().st_size} bytes')
    for tag, path in (('archived', archived), ('rebuilt ', exe)):
        txt = subprocess.run(['readelf', '-SW', str(path)],
                             capture_output=True, text=True).stdout
        for line in txt.splitlines():
            if line.strip().startswith('.text'):
                print(f'  {tag} .text = {int(line.split()[5], 16)} bytes')
                break


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--rev', help='revision (or unique prefix)')
    ap.add_argument('--archive', help='archive directory instead of --rev')
    ap.add_argument('--newest', action='store_true',
                    help='use the newest archive')
    ap.add_argument('--project', default=None,
                    help='corpus to act on, by its id (a config\'s '
                         'binary_name).  Defaults to the only corpus the '
                         'archive holds.')
    ap.add_argument('--mode', default='release',
                    choices=['release', 'debug', 'relwithdebinfo'])
    ap.add_argument('-j', '--jobs', type=int)
    ap.add_argument('--scratch', type=Path, default=Path('/tmp/f2c_rebuild'))

    g = ap.add_mutually_exclusive_group()
    g.add_argument('--extract-only', '--materialize-only', dest='extract_only',
                   action='store_true',
                   help='unpack + verify the inputs, do not build (then edit '
                        'the tree and re-run with --build-only)')
    g.add_argument('--build-only', action='store_true',
                   help='build the existing scratch tree as-is, keeping any '
                        'manual edits')
    g.add_argument('--diff', nargs=2, metavar=('REV_A', 'REV_B'),
                   help='compare two archives\' generated trees')
    g.add_argument('--cat', metavar='PATH',
                   help='print one generated file from the archive')
    g.add_argument('--list', action='store_true', help='list archives')

    ap.add_argument('--extra-fflags', default='',
                    help='extra options for Fortran compilation, applied '
                         'globally on the Fortran side (dgemv_/dtrsv_ live in '
                         'the embedded BLAS subproject, where a C++ target '
                         'option cannot reach them).')
    ap.add_argument('--extra-cxx-flags', default='',
                    help='extra options for the generated C++ TUs (e.g. '
                         '-falign-functions=64).  Passed to the build script '
                         'language-guarded, so bundled C sources are not '
                         'affected.')
    ap.add_argument('--reset', action='store_true',
                    help='re-extract, discarding manual edits')
    ap.add_argument('--verify', action='store_true',
                    help='compare the rebuilt binary with the archived one')
    ap.add_argument('--full', action='store_true',
                    help='with --diff: write the complete unified diff')
    args = ap.parse_args()

    if args.list:
        return cmd_list()
    if args.diff:
        return cmd_diff(args.diff[0], args.diff[1], args.project, args.full)
    if args.cat:
        return cmd_cat(find_archive(args.rev, args.archive, args.newest),
                       args.cat, args.project)

    if args.build_only:
        plan_path = args.scratch / '.rebuild-plan.json'
        if not plan_path.exists():
            _fail(f'{args.scratch} is not materialized — run without '
                  f'--build-only first')
        plan = json.loads(plan_path.read_text())
        proj = args.project or next(
            (p for p in plan['projects']), None)
        if proj is None:
            _fail('the scratch plan holds no corpus')
    else:
        archive_dir = find_archive(args.rev, args.archive, args.newest)
        print(f'archive: {archive_dir.relative_to(ROOT)}')
        plan = materialize(archive_dir, args.scratch, force=args.reset)
        print(f'scratch: {plan["scratch"]}')
        print(f'  src     : {plan["src"]} '
              f'(runtime digest {plan["runtime_digest"]})')
        for proj, p in plan['projects'].items():
            print(f'  {proj:8}: {p["cpp_candidates"]}')
            print(f'            {p["files"]} files, digest {p["digest"]}')
        if args.extract_only:
            print('\nmaterialized — edit the tree above, then re-run with '
                  '--build-only')
            return 0
        proj = _pick_proj(plan['projects'], args.project)

    # Record any manual edits BEFORE building, so a failed build still leaves
    # the attempt recoverable.
    md = manual_diff(plan, proj)
    if md:
        print(f'note: local edits vs archive recorded in {md}')

    exe = build(plan, proj, args.jobs, args.mode, clean=True,
                extra_cxx_flags=args.extra_cxx_flags,
                extra_fflags=args.extra_fflags)
    print(f'\nbuilt: {exe}')
    if args.verify:
        verify(plan, exe, proj)
    return 0


if __name__ == '__main__':
    sys.exit(main())
