#!/usr/bin/env python3
"""
convert — Generic Fortran→C++ Project Preparation
==================================================
Accepts a JSON config file that describes the project.
1. Scans source tree → generates f2c_state.json
2. Runs alforce pipeline → .cpp/.h in cpp_candidates/

Config JSON example (f2c_nastran95.json):
    {
        "protocol": "build_nastran/protocol_fortran.json",
        "tree_root": "/home/you/alforce/build_nastran",
        "include_dirs": [...],
        "fc": "gfortran",
        "pipeline_args": ["--int8"]
    }

The protocol is the corpus's ONE description — a compile-database superset,
so it carries both what to convert and each file's compiler flags.  It is
captured from a reference build by the onboard skill.

Usage:
    pypy3 convert_project.py --project path/to/f2c_nastran95.json --init
    pypy3 convert_project.py --project path/to/f2c_nastran95.json --resume --force
"""

from __future__ import annotations

import os
import signal
import sys
import shutil
import subprocess
import argparse
import json
import time
import threading
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent.parent
for _p in (str(PROJECT_ROOT / "src"), str(PROJECT_ROOT)):
    if _p not in sys.path:
        sys.path.insert(0, _p)
from alforce.output_layout import stem_key  # noqa: E402

RUN_PIPELINE = PROJECT_ROOT / 'scripts_v2' / 'run_pipeline.py'
STATE_FILE = 'f2c_state.json'

_C = {
    'green': '\033[32m',
    'red': '\033[31m',
    'yellow': '\033[33m',
    'cyan': '\033[36m',
    'reset': '\033[0m',
}


# Use the unified log timing, matching the module name the current
# process already uses: inside an EDD process ``scripts_v2`` is on
# sys.path and the process imports ``log``, so ``from log import``
# reuses the SAME module instance (same step clock).  ``alcorpora.verify.log``
# is only reached for standalone runs; a local copy is the last resort.
def _import_unified(*names):
    for pkg in ('log', 'alcorpora.verify.log'):
        try:
            mod = __import__(pkg, fromlist=names)
            if all(hasattr(mod, n) for n in names):
                return mod
        except ImportError:
            continue
    return None


_unified_log = _import_unified('ts', 'reset_ts')
if _unified_log is not None:
    _ts = _unified_log.ts
    _reset_ts = _unified_log.reset_ts
else:
    _START_TS = time.monotonic()
    _STEP_TS = time.monotonic()


    def _ts(step_override: float | None = None) -> str:
        """Combined timestamp + elapsed: ``[HH:MM:SS +step(total)]``."""
        global _STEP_TS
        now = time.monotonic()
        if step_override is not None:
            step = step_override
        else:
            step = now - _STEP_TS
            _STEP_TS = now
        total = now - _START_TS
        return f"[{time.strftime('%H:%M:%S')} +{step:.1f}({total:.1f})]"


    def _reset_ts() -> None:
        global _START_TS, _STEP_TS
        now = time.monotonic()
        _START_TS = now
        _STEP_TS = now


# ═══════════════════════════════════════════════════════════════
# Config
# ═══════════════════════════════════════════════════════════════

def load_project_config(config_path: Path) -> tuple[dict, Path]:
    """Load a project JSON config file.

    Returns (cfg, project_dir) where *project_dir* is the directory
    containing the config JSON — f2c_state.json and cpp_candidates/
    will be created here.  Relative paths in the config are resolved
    against *project_dir*.

    The corpus is described by its private PROTOCOL, as it is everywhere
    else now: ``source_dirs`` and ``compile_commands`` were the two other
    channels and both are gone (a directory scan cannot say what the build
    compiles; a bare database cannot describe the products).  A protocol IS
    a compile-database superset, so it carries the per-file compiler flags
    the pipeline's discover step reads, and this projects it back to that
    role under ``compile_commands``.
    """
    if not config_path.exists():
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} config not found: {config_path}",
              file=sys.stderr)
        sys.exit(1)
    cfg = json.loads(config_path.read_text())
    resolved_cfg = config_path.resolve()
    cfg_parent = resolved_cfg.parent
    project_dir = cfg_parent.parent if cfg_parent.name == 'configs' else cfg_parent

    if not cfg.get('protocol'):
        print(f"{_ts()} {_C['red']}ERROR:{_C['reset']} {config_path.name}: missing "
              f"'protocol' — every corpus is described by its private protocol "
              f"now (see ALCorpora/skills/onboard-project)",
              file=sys.stderr)
        sys.exit(1)

    # Resolve relative paths against *project_dir* (repo root when config lives
    # under ``configs/``, matching scripts_v2/edd/config.py::_config_base_dir).
    proto = Path(cfg['protocol'])
    cfg['protocol'] = str(proto if proto.is_absolute() else (project_dir / proto))
    cfg['include_dirs'] = [
        str(project_dir / d) if not Path(d).is_absolute() else d
        for d in cfg.get('include_dirs', [])
    ]
    cfg.setdefault('pipeline_args', [])
    # Resolve the corpus once, through the SAME resolver the EDD front end
    # uses — one plan, one answer, and nothing downstream re-derives it.
    from scripts_v2.build_plan import resolve as resolve_plan
    cfg = resolve_plan(cfg, project_dir)
    # The pipeline's discover step takes per-file flags from
    # `--compile-commands`; the protocol is where they live now.
    cfg['compile_commands'] = cfg['protocol']
    return cfg, project_dir


# ═══════════════════════════════════════════════════════════════
# Scan
# ═══════════════════════════════════════════════════════════════

def scan_sources(source_dirs: list[str]) -> list[Path]:
    """Every Fortran source below *source_dirs*, sorted by path.

    Thin alias for the front-end scan, kept for callers that hold a bare
    ``source_dirs`` list rather than a resolved plan.
    """
    from scripts_v2.build_plan import scan_sources as _scan
    return _scan(source_dirs)


def scan_sources_for_config(cfg: dict) -> list[Path]:
    """The files *cfg* names — the plan's answer, resolved once at load."""
    plan = cfg.get('sources')
    if plan is not None:
        return list(plan)
    from scripts_v2.build_plan import resolve as resolve_plan
    return list(resolve_plan(dict(cfg)).get('sources', []))


def build_stem_map(sources: list[Path] | None = None,
                   cfg: dict | None = None) -> dict[Path, str]:
    """``{source: output directory}`` — the plan's answer.

    Reads ``cfg['source_to_dir']`` when the corpus was resolved by
    :func:`load_project_config` / :func:`scripts_v2.build_plan.resolve`; a caller
    that only has a file list re-derives through the same rule rather than
    a second implementation of it.
    """
    if cfg is not None and 'source_to_dir' in cfg:
        return dict(cfg['source_to_dir'])
    from alforce.output_layout import final_dirs
    from scripts_v2.build_plan import roots_from_config
    srcs = list(sources or [])
    return final_dirs(srcs, roots_from_config(cfg))


# ═══════════════════════════════════════════════════════════════
# State generation
# ═══════════════════════════════════════════════════════════════

def generate_state(sources: list[Path], stem_to_subdir: dict[str, str],
                   existing: dict | None = None) -> dict:
    """Generate f2c_state.json contents.

    Keys are relative paths: ``"subdir/stem.ext"``.
    If *existing* is provided (--resume), preserve PASS/WIP and KEY ORDER;
    add new stems as TODO at the end.
    """
    stem_status: dict[str, str] = {}

    # Build set of valid keys from current sources
    valid_keys = {f"{stem_to_subdir[src]}/{src.name}" for src in sources}

    if existing and 'stem_status' in existing:
        old_status = existing['stem_status']
        # Preserve existing keys in their current order (user may have reordered)
        for key, val in old_status.items():
            if key in valid_keys:
                stem_status[key] = val
        # Append any new sources not yet in the state
        for src in sources:
            key = f"{stem_to_subdir[src]}/{src.name}"
            if key not in stem_status:
                stem_status[key] = 'TODO'
    else:
        for src in sources:
            key = f"{stem_to_subdir[src]}/{src.name}"
            stem_status[key] = 'TODO'

    return {
        'stem_status': stem_status,
        'updated': time.strftime('%Y-%m-%d %H:%M:%S'),
    }


# ═══════════════════════════════════════════════════════════════
# Pipeline
# ═══════════════════════════════════════════════════════════════

def _kill_process_group(proc: subprocess.Popen) -> None:
    """Terminate *proc* and its entire process group (SIGTERM → SIGKILL)."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        proc.wait()
        return
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        proc.poll()  # Reap the leader before checking the entire group.
        try:
            os.killpg(proc.pid, 0)
        except ProcessLookupError:
            return
        time.sleep(0.05)
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    proc.wait(timeout=5.0)


def _stream_subprocess(
    cmd: list[str],
    logf,
    timeout: int | None,
    *,
    cancel_check=None,
    heartbeat_cb=None,
    poll_interval: float = 1.0,
) -> int:
    """Run *cmd*, streaming stdout+stderr to *logf* in real time
    (no capture-then-flush).  Returns the exit code.  The pipeline's raw
    output goes ONLY to *logf* — the console stays clean and consistent
    with edd_loop.log (edd_loop's own prints are the only thing on screen)."""
    if cancel_check is None or heartbeat_cb is None:
        try:
            from temporalio import activity as _temporal_activity
            if _temporal_activity.in_activity():
                if cancel_check is None:
                    cancel_check = _temporal_activity.is_cancelled
                if heartbeat_cb is None:
                    def _default_hb() -> None:
                        _temporal_activity.heartbeat({'phase': 'run_pipeline'})
                    heartbeat_cb = _default_hb
        except Exception:
            pass

    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        start_new_session=True,
    )

    def _drain():
        if proc.stdout is None:
            return
        for line in proc.stdout:
            logf.write(line)
            logf.flush()

    t = threading.Thread(target=_drain, daemon=True)
    t.start()
    started = time.monotonic()
    last_hb = started
    try:
        while True:
            try:
                wait = poll_interval
                if timeout is not None:
                    wait = min(wait, max(0.0, started + timeout - time.monotonic()))
                proc.wait(timeout=wait)
                break
            except subprocess.TimeoutExpired:
                now = time.monotonic()
                if timeout is not None and (now - started) >= timeout:
                    _kill_process_group(proc)
                    t.join(timeout=5)
                    logf.write(f"# TIMEOUT after {timeout}s — killed\n")
                    logf.flush()
                    print(f"    {_ts()} {_C['red']}Pipeline TIMEOUT after {timeout}s — killed{_C['reset']}")
                    return -1
                if cancel_check is not None and cancel_check():
                    logf.write("# CANCELLED — terminating process group\n")
                    logf.flush()
                    raise RuntimeError("pipeline subprocess cancelled")
                if heartbeat_cb is not None and (now - last_hb) >= 15.0:
                    heartbeat_cb()
                    last_hb = now
    except BaseException:
        _kill_process_group(proc)
        t.join(timeout=2)
        raise
    t.join(timeout=5)
    return proc.returncode


def conversion_include_dirs(sources: list[Path], cfg: dict) -> list[str]:
    """The ``-I`` directories the conversion must be given, in order.

    A corpus's build compiles each source with the include dirs its own
    compile command carries, and for a corpus whose headers the build
    GENERATES that list is the only place the directory is written down —
    the config's ``include_dirs`` key, which the conversion command used to
    be built from alone, never names it.  Measured on 018-arpack-ng:
    ``SRC/icb*.F90`` do ``#include "arpackicb.h"``, a header the corpus's
    build configures into ``${TREE}/build``, so all 8 sources fell back to a
    stub header instead of a ``.cpp`` — and that stub is what leaves the C
    tests' ``dnaupd_c`` without a definition to link.

    The list comes from ``cfg['file_flags']`` — the per-file
    ``FileCompileFlags`` :func:`scripts_v2.build_plan.resolve` assembles from
    the protocol ONCE (``scripts_v2.compile_facts``), already parsed and
    already resolved to absolute paths.  Parsing the protocol again here
    would be a second reader of a fact that already has one.

    The UNION over the sources being converted, not over the whole corpus,
    and in source order: a target-filtered run must not carry the ``-I``
    dirs of files it is not converting, and for the single-source case this
    is exactly that source's own list, in the build's own order.  The
    config's own ``include_dirs`` are still appended — it is a statement the
    plan already folds in as its per-file default, so this normally adds
    nothing and only matters for a caller whose cfg was never resolved.
    """
    out: list[str] = []
    flags_by_source = cfg.get('file_flags') or {}
    for s in sources:
        flags = flags_by_source.get(str(Path(s).resolve()))
        for d in (flags.include_dirs if flags is not None else ()):
            if d not in out:
                out.append(d)
    for d in cfg.get('include_dirs') or []:
        if d not in out:
            out.append(d)
    return out


def run_pipeline(sources: list[Path], output_dir: Path, cfg: dict,
                 timeout: int | None = None,
                 *, exit_on_error: bool = True) -> Path:
    """Convert ALL source files via run_pipeline.py. Streams output to
    pipeline.log in real time (tee). Returns log path."""
    output_dir.mkdir(parents=True, exist_ok=True)
    print(f"    {_ts()} Running alforce pipeline on {len(sources)} source files ...")
    cmd = [
        sys.executable, str(RUN_PIPELINE),
        '--to-step', 'transpile',
        '--fc', cfg['fc'],
        '--output-dir', str(output_dir),
        '--force',
    ]
    for inc in conversion_include_dirs(sources, cfg):
        cmd += ['--include-dir', inc]
    for arg in cfg.get('pipeline_args', []):
        cmd.append(arg)
    if cfg.get('compile_commands'):
        cmd += ['--compile-commands', cfg['compile_commands']]
        # ...and what the protocol's two placeholders mean.  It cannot carry
        # the values without pinning itself to the machine it was captured
        # on, so the reader gets them from here — the ONE place that answers
        # them (``build_plan.protocol_tree`` / ``corpus_root``).  Without
        # this the discover step resolved ``${TREE}`` as a relative path and
        # refused the file, which killed every corpus.
        from scripts_v2.build_plan import corpus_root, protocol_tree
        for flag, value in (
                ('--compile-commands-tree-root', protocol_tree(cfg)),
                ('--compile-commands-corpus-root', corpus_root(cfg))):
            if value is not None:
                cmd += [flag, str(value)]
    # The tree roots are DATA the downstream steps consume — the emitter
    # places each file below the root that contains it.  Resolving them here,
    # once, keeps the database itself from being threaded through steps that
    # have no business parsing it.
    for root in cfg.get('tree_roots') or []:
        cmd += ['--tree-root', str(root)]
    cmd += [str(s) for s in sources]

    log_path = output_dir.parent / 'pipeline.log'
    log_path.parent.mkdir(parents=True, exist_ok=True)
    with log_path.open('w') as logf:
        logf.write(
            f"# alforce pipeline log\n"
            f"# {time.strftime('%Y-%m-%d %H:%M:%S')}\n"
            f"# command: {' '.join(cmd)}\n")
        logf.flush()
        returncode = _stream_subprocess(cmd, logf, timeout)
        logf.write(f"# return code: {returncode}\n")
    if returncode != 0:
        print(f"    {_ts()} {_C['red']}Pipeline failed!{_C['reset']} Full output written to {log_path}")
        if exit_on_error:
            sys.exit(1)
        if returncode < 0:
            raise RuntimeError(
                f'alforce pipeline killed/timed out (rc={returncode}); see {log_path}'
            )
        log_text = log_path.read_text(encoding='utf-8', errors='replace')
        has_work_state = (
            ('[F2C_ERROR]' in log_text)
            or ('Traceback (most recent call last):' in log_text)
            or (output_dir / '.f2c_work').is_dir()
        )
        if not has_work_state:
            raise RuntimeError(
                f'alforce pipeline failed before transpilation (rc={returncode}); see {log_path}'
            )
        return log_path
    print(f"    {_ts()} Pipeline complete — log: {log_path}")
    return log_path


def placement_dirs(sources: list[Path],
                   roots=None) -> dict[Path, str]:
    """The map :func:`organize_pipeline_output` must be handed.

    The mover repairs output written FLAT by an older pipeline, and it has to
    move each file to the directory the EMITTER writes to —
    ``assign_dirs`` (``src/steps/step6_transpile.py``), which the build's own
    mapping (``protocol_variant.converted_source_for``) also delegates to.

    Not ``final_dirs``, which differs from ``assign_dirs`` for exactly one
    shape: a source at the ROOT of its tree, where the emitter writes the bare
    ``<out>/u.cpp`` while ``final_dirs`` names the root's own directory.  Handed
    the latter, the mover MOVES such a file into ``<out>/<rootname>/u.cpp`` —
    away from the one place the build looks.  Measured with the mover's own
    input changed and nothing else: the files the generated build names but
    cannot find, that DO exist elsewhere under ``cpp_candidates``, went from 2
    to 0 on 018-arpack-ng (``dbgini``/``staini``) and from 14 to 0 on
    015-wannier90.

    ``final_dirs`` is still the right answer for STATE KEYS (``stem_key``);
    only the mover's input is this rule.
    """
    from alforce.output_layout import assign_dirs
    return assign_dirs(sources, roots)


def organize_pipeline_output(cpp_candidates: Path,
                             src_to_subdir: dict[Path, str]) -> None:
    """Move flat pipeline output into ``cpp_candidates/<dir>/`` folders.

    A repair path, not the normal one: the emitter writes each file to the
    directory its key names, so a correct run leaves nothing at the top
    level and this function moves nothing.  It exists for output written by
    an older pipeline (or by a caller that passed its own ``--output-dir``),
    where everything landed flat.

    Its map comes from :func:`placement_dirs`, so ``dst == src`` for a file
    the emitter already placed and nothing happens; a file that really is
    flat where its source is nested is moved.

    **Keyed by output name, and only when that name is unique.**  The map is
    ``{source: dir}``, but the files here are named after their *output*
    (``saxpy.cpp``), so the source spelling has to be translated.  A name
    claimed by two sources is left alone rather than guessed at: moving it
    would put one source's conversion where another source's build looks —
    the defect this whole path exists to avoid, and LAPACK has 96 such
    basenames.
    """
    for sub in set(src_to_subdir.values()):
        if sub:
            (cpp_candidates / sub).mkdir(parents=True, exist_ok=True)

    by_output: dict[str, set[str]] = {}
    for src, sub in src_to_subdir.items():
        stem = Path(src).stem
        by_output.setdefault(stem + '.cpp', set()).add(sub)
        by_output.setdefault(stem + '.h', set()).add(sub)

    for f in list(cpp_candidates.iterdir()):
        if f.suffix not in ('.cpp', '.h') or f.parent != cpp_candidates:
            continue
        subs = by_output.get(f.name)
        if not subs or len(subs) != 1:
            continue                       # unknown, or ambiguous: do not guess
        dst = cpp_candidates / subs.pop() / f.name
        if not dst.exists():
            shutil.move(str(f), str(dst))


def parse_pipeline_failures(pipeline_log: Path) -> set[str]:
    """Parse pipeline log for [FAIL] and [SKIP] markers (no .cpp produced).

    Returns the failed files' **state keys** (``mis/bound.cpp``,
    ``TESTING/LIN/chkxer.cpp``), not bare stems: the marker line already
    carries the key, and reducing it to the stem made every same-named file
    claim the failure.  LAPACK has 96 such basenames, so one ``chkxer.cpp``
    failing marked all 18 of them.
    """
    failed: set[str] = set()
    if not pipeline_log.exists():
        return failed
    for line in pipeline_log.read_text().splitlines():
        line = line.strip()
        if line.startswith('[FAIL]'):
            parts = line.split()
            if len(parts) >= 2:
                failed.add(Path(parts[1]).with_suffix('').as_posix())
        elif line.startswith('[SKIP]') and 'no .cpp produced' in line:
            # [SKIP] mis/bound.cpp — generator error, no .cpp produced
            parts = line.split()
            if len(parts) >= 2:
                failed.add(Path(parts[1]).with_suffix('').as_posix())
    return failed


# ═══════════════════════════════════════════════════════════════
# Logging
# ═══════════════════════════════════════════════════════════════

def write_failure_logs(project_dir: Path, pipeline_failed: set[str],
                       fallback_srcs: list[Path], stem_to_subdir: dict[str, str]) -> None:
    """Write pipeline_failed.txt and fallback_files.txt."""
    log_dir = project_dir / 'f2c_log'
    log_dir.mkdir(parents=True, exist_ok=True)

    if pipeline_failed:
        failed_log = log_dir / 'pipeline_failed.txt'
        with failed_log.open('w') as f:
            f.write("# Pipeline-failed files (excluded from C++ build/benchmark)\n")
            f.write(f"# Total: {len(pipeline_failed)}\n")
            for key in sorted(pipeline_failed):
                f.write(f"#   {key}\n")
        print(f"    {_ts()} Pipeline [FAIL]: {len(pipeline_failed)} files → {failed_log}")

    if fallback_srcs:
        fb_log = log_dir / 'fallback_files.txt'
        lines = ["# Pipeline-failed files (excluded from C++ build/benchmark)\n"]
        lines.append("# These files do NOT have valid .cpp output.\n")
        lines.append(f"# Total: {len(fallback_srcs)}\n")
        for src in sorted(fallback_srcs, key=lambda s: str(s)):
            marker = (" [FAIL]"
                      if stem_key(src, stem_to_subdir).rsplit('.', 1)[0]
                      in pipeline_failed else "")
            lines.append(f"#   {stem_key(src, stem_to_subdir)}{marker}\n")
        fb_log.write_text(''.join(lines))
        print(f"    {_ts()} Fallback: {len(fallback_srcs)} files → {fb_log}")


# ═══════════════════════════════════════════════════════════════
# Main
# ═══════════════════════════════════════════════════════════════

def main() -> None:
    parser = argparse.ArgumentParser(
        description='Generic Fortran→C++ Project Preparation')
    parser.add_argument('--project', '-p', required=True,
                        help='Path to project JSON config (e.g. f2c_nastran95.json). '
                             'f2c_state.json and cpp_candidates/ are created in the '
                             'same directory.')
    parser.add_argument('--jobs', '-j', type=int, default=1,
                        help='Parallelism (passed to pipeline)')
    parser.add_argument('--init', action='store_true',
                        help='Generate fresh f2c_state.json (all stems → TODO)')
    parser.add_argument('--resume', '-r', action='store_true',
                        help='Merge with existing f2c_state.json (preserve PASS/WIP)')
    parser.add_argument('--no-state', action='store_true',
                        help='Skip f2c_state.json generation (convert only)')
    parser.add_argument('--force', '-f', action='store_true',
                        help='Re-run pipeline even if _pipeline_done sentinel exists')
    parser.add_argument('--target', '-t', action='append', default=[],
                        help='Specific subdir/stem to convert (repeatable). '
                             'If omitted, converts all.')
    parser.add_argument('--timeout', type=int, default=1800,
                        help='Pipeline timeout in seconds (default: 1800)')
    args = parser.parse_args()

    config_path = Path(args.project).resolve()
    cfg, base_dir = load_project_config(config_path)
    if cfg.get('target_dir'):
        td = Path(cfg['target_dir'])
        project_dir = td.resolve() if td.is_absolute() else (base_dir / td).resolve()
    else:
        project_dir = base_dir
    cpp_candidates = project_dir / 'cpp_candidates'

    print(f"{_ts()} Project: {project_dir}")
    print(f"{_ts()} Config:  {config_path.name} (fc={cfg['fc']}, "
          f"protocol={Path(cfg['protocol']).name})")

    # ── Scan ──
    print(f"{_ts()} Reading the resolved source plan ...")
    all_sources = scan_sources_for_config(cfg)
    stem_to_subdir = build_stem_map(all_sources, cfg)
    per_dir = {}
    for s in all_sources:
        d = stem_to_subdir.get(s) or s.parent.name
        per_dir[d] = per_dir.get(d, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    print(f"{_ts()} Found {len(all_sources)} Fortran files ({dir_summary})")

    # ── Generate f2c_state.json ──
    state_path = project_dir / STATE_FILE
    if not args.no_state:
        existing = None
        if args.resume and state_path.exists():
            existing = json.loads(state_path.read_text())
            n_pass = sum(1 for v in existing.get('stem_status', {}).values() if v == 'PASS')
            n_wip  = sum(1 for v in existing.get('stem_status', {}).values() if v == 'WIP')
            print(f"{_ts()} Merging with existing state ({n_pass} PASS, {n_wip} WIP)")

        state = generate_state(all_sources, stem_to_subdir, existing)
        n_todo = sum(1 for v in state['stem_status'].values() if v == 'TODO')
        n_pass = sum(1 for v in state['stem_status'].values() if v == 'PASS')
        n_other = len(state['stem_status']) - n_todo - n_pass

        project_dir.mkdir(parents=True, exist_ok=True)
        state_path.write_text(json.dumps(state, indent=2) + '\n')
        print(f"{_ts()} Written {state_path} "
              f"({n_todo} TODO, {n_pass} PASS, {n_other} other)")

    # ── Target filter ──
    if args.target:
        target_stems: set[str] = set()
        for t in args.target:
            if '/' in t:
                target_stems.add(t.split('/', 1)[1].rsplit('.', 1)[0])
            else:
                target_stems.add(t.rsplit('.', 1)[0])
        sources = [s for s in all_sources if s.stem in target_stems]
        matched = {s.stem for s in sources}
        for t in args.target:
            stem = t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t else t.rsplit('.', 1)[0]
            if stem not in matched:
                print(f"{_ts()} {_C['yellow']}[SKIP]{_C['reset']} {t} — not found in sources")
        if not sources:
            print(f"{_ts()} No matching sources found")
            return
        print(f"{_ts()} Target filter: {len(sources)} of {len(all_sources)} files selected")
    else:
        sources = all_sources

    # ── Sentinel check ──
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not args.force and done_sentinel.exists():
        print(f"{_ts()} Pipeline already done — skipping (use --force to re-run)")
        print(f"{_C['green']}{_ts()} DONE{_C['reset']}")
        return

    if args.force and cpp_candidates.exists():
        print(f"{_ts()} --force: removing old cpp_candidates/ ...")
        shutil.rmtree(cpp_candidates)

    # ── Run pipeline ──
    pipeline_log = run_pipeline(sources, cpp_candidates, cfg, timeout=args.timeout)
    # The mover's input is the EMITTER's rule, not the state-key rule; see
    # `placement_dirs` (they differ only for a source at its tree's root).
    organize_pipeline_output(
        cpp_candidates, placement_dirs(sources, cfg.get('tree_roots')))
    done_sentinel.touch()

    # ── Parse failures ──
    pipeline_failed = parse_pipeline_failures(pipeline_log)

    # ── Mark pipeline-failed as F2C_FAIL in state ──
    if not args.no_state and pipeline_failed and state_path.exists():
        modified = False
        # Keyed by the failed file's own directory: matching on the bare stem
        # marked whichever same-named file came FIRST and left the others
        # TODO, and one failure could not be told from another's.
        for key in list(state.get('stem_status', {}).keys()):
            if Path(key).with_suffix('').as_posix() in pipeline_failed:
                if state['stem_status'][key] not in ('PASS', 'F2C_FAIL'):
                    state['stem_status'][key] = 'F2C_FAIL'
                    modified = True
        if modified:
            state['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
            state_path.write_text(json.dumps(state, indent=2) + '\n')
            print(f"{_ts()} Marked {len(pipeline_failed)} pipeline-failed files as F2C_FAIL")

    categorize = []
    for src in sources:
        sub = stem_to_subdir[src]
        if stem_key(src, stem_to_subdir).rsplit('.', 1)[0] in pipeline_failed:
            categorize.append(src)
            continue
        cpp = cpp_candidates / sub / (src.stem + '.cpp')
        if not cpp.exists():
            categorize.append(src)

    if not args.target:
        write_failure_logs(project_dir, pipeline_failed, categorize, stem_to_subdir)

    # ── Summary ──
    n_ok = len(sources) - len(categorize)
    print(f"{_ts()} Converted: {n_ok} / {len(sources)} files have .cpp")
    if pipeline_failed:
        print(f"{_ts()}   (excluded {len(pipeline_failed)} pipeline [FAIL] files)")
    print(f"{_ts()} Fallback:  {len(categorize)} files")
    print(f"{_C['green']}{_ts()} DONE{_C['reset']}")


if __name__ == '__main__':
    main()
