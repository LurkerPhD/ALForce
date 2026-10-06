"""Conversion block: scan sources → generate state → run pipeline →
organize output → mark F2C_FAIL.  Same behavior as v1's action_f2c.
"""


import json
import hashlib
import shutil

from pathlib import Path

import convert_project  # from .github/skills/convert/scripts (see context)

from . import state as st
from alcorpora.verify import log
from alcorpora.verify.log import Action
from .config import PROJECT_ROOT

RUN_PIPELINE = PROJECT_ROOT / 'scripts_v2' / 'run_pipeline.py'
GEN_SNAPSHOT = '_gen_snapshot.json'


def _hash_cpp_tree(cpp_candidates: Path) -> dict:
    """SHA-256 of every generated .cpp under *cpp_candidates* (rel path → hash)."""
    out = {}
    for p in sorted(cpp_candidates.rglob('*.cpp')):
        if '.f2c_work' in p.parts:
            continue
        rel = str(p.relative_to(cpp_candidates))
        out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    return out


def _check_gen_snapshot(cpp_candidates: Path) -> None:
    """Warn when a re-conversion changed previously generated .cpp output.

    A src/ change that alters what the transpiler emits for a previously
    PASSing file is exactly the class of regression that gap tests and EDD
    per-stem runs miss (gap_char_arg_call_count / 4159bbc9 re-classified a
    CHARACTER array actual; only the full rebuild surfaced it).  Compare the
    current .cpp hashes against the last conversion's snapshot; a difference
    is a loud warning so the author decides whether it is intended.
    """
    snap = cpp_candidates / GEN_SNAPSHOT
    if not snap.exists():
        return
    try:
        prev = json.loads(snap.read_text())
    except (OSError, ValueError):
        return
    cur = _hash_cpp_tree(cpp_candidates)
    changed = []
    for rel, h in sorted(cur.items()):
        if prev.get(rel) != h:
            changed.append(rel)
    for rel in sorted(prev):
        if rel not in cur:
            changed.append(f"{rel} (removed)")
    if changed:
        log.action(
            f"Generated .cpp changed vs last conversion ({len(changed)} files): "
            f"{', '.join(changed[:8])}{' ...' if len(changed) > 8 else ''}",
            action=Action.WARN)


def _write_gen_snapshot(cpp_candidates: Path) -> None:
    """Persist the current .cpp hashes as the baseline for the next run."""
    (cpp_candidates / GEN_SNAPSHOT).write_text(
        json.dumps(_hash_cpp_tree(cpp_candidates), indent=0, sort_keys=True))


def run(ctx, reset: bool = False, force: bool = False,
        targets: list[str] | None = None,
        timeout: int | None = None, explicit: bool = False) -> None:
    """Scan sources, generate f2c_state.json, run the alforce pipeline.

    When *explicit* is True (user passed the f2c action), the pipeline
    always runs, ignoring the ``_pipeline_done`` sentinel.
    """
    cfg = ctx.cfg
    target_dir = ctx.target_dir
    cpp_candidates = ctx.cpp_candidates
    state_path = ctx.state_path

    # Read the plan resolved at config load (see scripts_v2.build_plan.resolve).
    from scripts_v2.build_plan import from_plan
    log.action("Reading the resolved source plan ...", action=Action.INFO)
    all_sources, stem_to_subdir = from_plan(cfg)
    per_dir = {}
    for s in all_sources:
        d = stem_to_subdir.get(s) or s.parent.name
        per_dir[d] = per_dir.get(d, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    log.action(f"Found {len(all_sources)} Fortran files ({dir_summary})",
               action=Action.INFO)

    # Generate state
    existing = None
    if not reset and state_path.exists():
        log.action(f"Reading {state_path}", action=Action.INFO)
        existing = json.loads(state_path.read_text())
        n_pass = sum(1 for v in existing.get('stem_status', {}).values()
                     if v == st.STATE_PASS)
        n_wip = sum(1 for v in existing.get('stem_status', {}).values()
                    if v == st.STATE_WIP)
        log.action(f"Merging with existing state ({n_pass} PASS, {n_wip} WIP)",
                   action=Action.INFO)

    state = convert_project.generate_state(all_sources, stem_to_subdir, existing)
    n_todo = sum(1 for v in state['stem_status'].values() if v == st.STATE_TODO)
    n_pass = sum(1 for v in state['stem_status'].values() if v == st.STATE_PASS)
    n_other = len(state['stem_status']) - n_todo - n_pass

    target_dir.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + '\n')
    log.action(f"Written {state_path} ({n_todo} TODO, {n_pass} PASS, "
               f"{n_other} other)", action=Action.INFO)

    # Target filter
    if targets:
        target_stems = {t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t
                        else t.rsplit('.', 1)[0] for t in targets}
        sources = [s for s in all_sources if s.stem in target_stems]
        log.action(f"Target filter: {len(sources)} of {len(all_sources)} files",
                   action=Action.INFO)
    else:
        sources = all_sources

    # Sentinel (skip only when not explicit and not forced)
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not explicit and not force and done_sentinel.exists():
        log.action("Pipeline already done — skipping (use --force to re-run)",
                   action=Action.INFO)
        log.action("DONE", indent=0, action=Action.OK)
        return

    if force and cpp_candidates.exists():
        log.action("--force: removing old cpp_candidates/ ...",
                   action=Action.INFO)
        shutil.rmtree(cpp_candidates)
    else:
        _check_gen_snapshot(cpp_candidates)

    # Run pipeline
    pipeline_log = convert_project.run_pipeline(sources, cpp_candidates, cfg,
                                                timeout=timeout)
    convert_project.organize_pipeline_output(cpp_candidates, stem_to_subdir)
    _write_gen_snapshot(cpp_candidates)
    done_sentinel.touch()

    # Parse & mark failures
    pipeline_failed = convert_project.parse_pipeline_failures(pipeline_log)
    if pipeline_failed and state_path.exists():
        log.action(f"Reading {state_path}", action=Action.INFO)
        state = json.loads(state_path.read_text())
        modified = False
        # Keyed by the failed file's own directory: a bare-stem match marked
        # whichever same-named file came first and left the rest TODO.
        for key in list(state.get('stem_status', {}).keys()):
            if Path(key).with_suffix('').as_posix() in pipeline_failed and \
                    state['stem_status'][key] not in (st.STATE_PASS,
                                                      st.STATE_F2C_FAIL):
                state['stem_status'][key] = st.STATE_F2C_FAIL
                modified = True
        if modified:
            state['updated'] = log.now_str()
            state_path.write_text(json.dumps(state, indent=2) + '\n')
            log.action(f"Marked {len(pipeline_failed)} pipeline-failed files "
                       f"as F2C_FAIL", action=Action.INFO)

    # Summary
    categorize = []
    for src in sources:
        sub = stem_to_subdir[src]
        if convert_project.stem_key(src, stem_to_subdir).rsplit(
                '.', 1)[0] in pipeline_failed:
            categorize.append(src)
            continue
        if not (cpp_candidates / sub / (src.stem + '.cpp')).exists():
            categorize.append(src)

    if not targets:
        convert_project.write_failure_logs(target_dir, pipeline_failed,
                                           categorize, stem_to_subdir)

    n_ok = len(sources) - len(categorize)
    log.action(f"Converted: {n_ok} / {len(sources)} files have .cpp",
               action=Action.INFO)
    if pipeline_failed:
        log.action(f"  (excluded {len(pipeline_failed)} pipeline [FAIL] files)",
                   action=Action.INFO)
    log.action("F2C COMPLETE", action=Action.OK)
