"""Conversion block: scan sources → generate state → run pipeline →
organize output → mark F2C_FAIL.  Same behavior as v1's action_f2c.
"""


import json
import shutil

import time
from pathlib import Path

import convert_project  # from .github/skills/convert/scripts (see context)

from . import state as st
from . import log
from .config import PROJECT_ROOT

RUN_PIPELINE = PROJECT_ROOT / 'scripts_v2' / 'run_pipeline.py'


def run(ctx, reset: bool = False, force: bool = False,
        targets: list[str] | None = None,
        timeout: int = 1800, explicit: bool = False) -> None:
    """Scan sources, generate f2c_state.json, run the deepf2c pipeline.

    When *explicit* is True (user passed the f2c action), the pipeline
    always runs, ignoring the ``_pipeline_done`` sentinel.
    """
    cfg = ctx.cfg
    target_dir = ctx.target_dir
    cpp_candidates = ctx.cpp_candidates
    source_dirs = cfg['source_dirs']
    state_path = ctx.state_path

    # Scan
    log.info(f"Scanning source tree ...")
    all_sources = convert_project.scan_sources(source_dirs)
    stem_to_subdir = convert_project.build_stem_map(all_sources, source_dirs)
    per_dir = {}
    for s in all_sources:
        per_dir[s.parent.name] = per_dir.get(s.parent.name, 0) + 1
    dir_summary = ', '.join(f'{k}={v}' for k, v in sorted(per_dir.items()))
    log.info(f"Found {len(all_sources)} Fortran files ({dir_summary})")

    # Generate state
    existing = None
    if not reset and state_path.exists():
        log.info(f"Reading {state_path}")
        existing = json.loads(state_path.read_text())
        n_pass = sum(1 for v in existing.get('stem_status', {}).values()
                     if v == st.STATE_PASS)
        n_wip = sum(1 for v in existing.get('stem_status', {}).values()
                    if v == st.STATE_WIP)
        log.info(f"Merging with existing state ({n_pass} PASS, {n_wip} WIP)")

    state = convert_project.generate_state(all_sources, stem_to_subdir, existing)
    n_todo = sum(1 for v in state['stem_status'].values() if v == st.STATE_TODO)
    n_pass = sum(1 for v in state['stem_status'].values() if v == st.STATE_PASS)
    n_other = len(state['stem_status']) - n_todo - n_pass

    target_dir.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2) + '\n')
    log.info(f"Written {state_path} ({n_todo} TODO, {n_pass} PASS, {n_other} other)")

    # Target filter
    if targets:
        target_stems = {t.split('/', 1)[1].rsplit('.', 1)[0] if '/' in t
                        else t.rsplit('.', 1)[0] for t in targets}
        sources = [s for s in all_sources if s.stem in target_stems]
        log.info(f"Target filter: {len(sources)} of {len(all_sources)} files")
    else:
        sources = all_sources

    # Sentinel (skip only when not explicit and not forced)
    done_sentinel = cpp_candidates / '_pipeline_done'
    if not explicit and not force and done_sentinel.exists():
        log.info(f"Pipeline already done — skipping (use --force to re-run)")
        log.ok("DONE", indent=0)
        return

    if force and cpp_candidates.exists():
        log.info(f"--force: removing old cpp_candidates/ ...")
        shutil.rmtree(cpp_candidates)

    # Run pipeline
    pipeline_log = convert_project.run_pipeline(sources, cpp_candidates, cfg,
                                                timeout=timeout)
    convert_project.organize_pipeline_output(cpp_candidates, stem_to_subdir)
    done_sentinel.touch()

    # Parse & mark failures
    pipeline_failed = convert_project.parse_pipeline_failures(pipeline_log)
    if pipeline_failed and state_path.exists():
        log.info(f"Reading {state_path}")
        state = json.loads(state_path.read_text())
        modified = False
        for stem in pipeline_failed:
            for key in list(state.get('stem_status', {}).keys()):
                if Path(key).stem == stem and state['stem_status'][key] \
                        not in (st.STATE_PASS, st.STATE_F2C_FAIL):
                    state['stem_status'][key] = st.STATE_F2C_FAIL
                    modified = True
                    break
        if modified:
            state['updated'] = time.strftime('%Y-%m-%d %H:%M:%S')
            state_path.write_text(json.dumps(state, indent=2) + '\n')
            log.info(f"Marked {len(pipeline_failed)} pipeline-failed files as F2C_FAIL")

    # Summary
    categorize = []
    for src in sources:
        sub = stem_to_subdir[src.stem]
        if src.stem in pipeline_failed:
            categorize.append(src)
            continue
        if not (cpp_candidates / sub / (src.stem + '.cpp')).exists():
            categorize.append(src)

    if not targets:
        convert_project.write_failure_logs(target_dir, pipeline_failed,
                                           categorize, stem_to_subdir)

    n_ok = len(sources) - len(categorize)
    log.info(f"Converted: {n_ok} / {len(sources)} files have .cpp")
    if pipeline_failed:
        log.info(f"  (excluded {len(pipeline_failed)} pipeline [FAIL] files)")
    log.ok("F2C COMPLETE", indent=0)
