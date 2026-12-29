"""Fine-grained 16-unit Temporal activities for ``EddWorkflow`` (Plan §2.2C).

Resolves conflicts C5, C6, C7, C8, and C9 from ``docs/ignore/ctx-migration-table.md``:
- Setup (1–4): ``u_edd_preflight``, ``u_edd_ensure_origin`` (keyed on
  ``origin_fingerprint``, never ``src_tree_hash``), ``u_edd_resolve_plan``,
  ``u_convert_candidates`` (keyed on ``src_tree_hash``, enforcing ``_pipeline_done``).
- Phase ① (5–6): ``u_f2c_scan_pending``, ``u_f2c_check_fatal``.
- Phase ② (7–8): ``u_sweep_build_all_cpp``, ``u_sweep_bench_all_cpp`` — uses an
  **in-memory** all-PASS overlay passed to ``builder._build_mixed``, NEVER mutating
  ``state.db``'s ``stems`` table (solves C8).
- State load (9): ``u_edd_load_state`` (deps/dep_order rebuilt in ``CtxShim``,
  never serialized to Temporal — solves C7).
- Baseline branch (10–11): ``u_baseline_build``, ``u_baseline_bench_apply``.
- Per-stem branch (12–16 + summary): ``u_stem_select_setup``, ``u_stem_build``,
  ``u_stem_bench_classify``, ``u_stem_apply_pass``, ``u_stem_record_fail``,
  ``u_stem_finalize_fail``, ``u_edd_summary`` (solves C6).
"""

from __future__ import annotations

import hashlib
import inspect
import json
import shutil
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

from temporalio import activity

from alcorpora.verify import counts as count
from alcorpora.verify import log
from alcorpora.verify import reference as bench
from alcorpora.verify.log import Action

from edd import bench_metrics
from edd import build as build_mod
from edd import config as edd_config
from edd import decision
from edd import events
from edd import f2c as f2c_mod
from edd import reconcile as reconcile_mod
from edd import state as st
from edd import store as store_mod
from edd.store import resolve_corpus as _resolve_corpus
from edd.gitguard import check_critical_clean, corpus_guard_paths, git_status_all
from edd.modules import edd_mods
from edd.stem import _copy_curr_to_latest

from .ctx_shim import CtxShim, WorkflowConfig
from .edd_types import (
    ACT_BASELINE_BENCH_APPLY,
    ACT_BASELINE_BUILD,
    ACT_CONVERT_CANDIDATES,
    ACT_EDD_ENSURE_ORIGIN,
    ACT_EDD_LOAD_STATE,
    ACT_EDD_PREFLIGHT,
    ACT_EDD_RESOLVE_PLAN,
    ACT_EDD_SUMMARY,
    ACT_F2C_CHECK_FATAL,
    ACT_F2C_SCAN_PENDING,
    ACT_STEM_APPLY_PASS,
    ACT_STEM_BENCH_CLASSIFY,
    ACT_STEM_BUILD,
    ACT_STEM_FINALIZE_FAIL,
    ACT_STEM_RECORD_FAIL,
    ACT_STEM_SELECT_SETUP,
    ACT_SWEEP_BENCH_ALL_CPP,
    ACT_SWEEP_BUILD_ALL_CPP,
    BaselineBenchApplyInput,
    BaselineBenchApplyResult,
    BaselineBuildInput,
    BaselineBuildResult,
    ConvertCandidatesInput,
    ConvertCandidatesResult,
    EddEnsureOriginInput,
    EddEnsureOriginResult,
    EddLoadStateInput,
    EddLoadStateResult,
    EddPreflightInput,
    EddPreflightResult,
    EddResolvePlanInput,
    EddResolvePlanResult,
    EddSummaryInput,
    EddSummaryResult,
    F2cCheckFatalInput,
    F2cCheckFatalResult,
    F2cPendingStem,
    F2cScanPendingInput,
    F2cScanPendingResult,
    StemApplyPassInput,
    StemApplyPassResult,
    StemBenchClassifyInput,
    StemBenchClassifyResult,
    StemBuildInput,
    StemBuildResult,
    StemFinalizeFailInput,
    StemFinalizeFailResult,
    StemRecordFailInput,
    StemRecordFailResult,
    StemSelectSetupInput,
    StemSelectSetupResult,
    SweepBenchInput,
    SweepBenchResult,
    SweepBuildInput,
    SweepBuildResult,
)
from .unit import UnitHandle, _activity_meta, run_unit, src_tree_hash


# ── Shared helpers ───────────────────────────────────────────────────────

def _state_str(val: Any) -> str:
    """Convert a ``StemState`` enum or string to its canonical string value."""
    return str(getattr(val, 'value', val))


def _resolve_root_and_db(
    repo_root: str,
    db_path: str,
    config_path: str = '',
) -> tuple[Path, Path]:
    root = Path(repo_root).resolve() if repo_root else edd_config.PROJECT_ROOT
    if db_path:
        return root, Path(db_path).resolve()
    if config_path:
        try:
            raw = json.loads(Path(config_path).read_text(encoding='utf-8'))
            tdir = raw.get('target_dir')
            if tdir:
                return root, store_mod.db_path_for_artifact(Path(tdir) / st.STATE_FILE)
        except (OSError, json.JSONDecodeError, TypeError):
            pass
    return root, store_mod.db_path_for_repo(root)


def _make_sink(s: store_mod.Store, unit_key: str) -> events.EventSink:
    wf_id, run_id, _attempt = _activity_meta()
    return events.EventSink(
        store=s,
        run_id=run_id,
        workflow_id=wf_id,
        unit_key=unit_key,
    )


def _record_stage_pass(
    db_path: Path,
    corpus: str,
    stage: str,
    *,
    n_pass: int,
    n_total: int,
) -> None:
    """Record a first-class ``stage_gate`` milestone unit in ``state.db``."""
    wf_id, run_id, attempt_no = _activity_meta()
    unit_key = f'edd:stage_pass:{corpus}:{stage}'
    payload = {'passed': True, 'stage': stage, 'n_pass': int(n_pass), 'n_total': int(n_total)}
    with store_mod.Store(db_path) as s, s.tx():
        exec_id = s.units.start(
            unit_key,
            workflow_id=wf_id,
            run_id=run_id,
            corpus=corpus,
            stage=stage,
            kind='stage_gate',
            attempt=attempt_no,
        )
        s.units.finish(
            unit_key,
            exec_id=exec_id,
            status='completed',
            result=payload,
            corpus=corpus,
            stage=stage,
        )


def _save_stems_to_store(
    ctx: Any,
    db_path: Path,
    corpus: str,
) -> None:
    """Persist ``ctx.stem_status`` to *db_path*."""
    with store_mod.Store(db_path) as s:
        s.stems.replace_all(corpus, ctx.stem_status, target_dir=str(ctx.target_dir))


def _load_stems_from_store_or_file(
    ctx: Any,
    db_path: Path,
    corpus: str,
) -> dict[str, str]:
    """Read stems from *db_path*, falling back to ``ctx.stem_status``."""
    if db_path.exists():
        with store_mod.Store(db_path) as s:
            stems = s.stems.get_all(corpus)
            if stems:
                return dict(stems)
    return dict(getattr(ctx, 'stem_status', {}) or {})


def _bootstrap_stems_from_artifacts(
    ctx: Any,
    *,
    reset: bool,
) -> dict[str, str]:
    """Derive stem states from generated ``.cpp`` artifacts when ``stems`` is empty."""
    cfg = getattr(ctx, 'cfg', None)
    if not isinstance(cfg, dict) or 'sources' not in cfg or 'source_to_dir' not in cfg:
        return {}
    from scripts_v2.build_plan import from_plan

    all_sources, stem_to_subdir = from_plan(cfg)
    if not all_sources:
        return {}
    status, _, _, _ = f2c_mod.judge_stems_from_artifacts(
        ctx.cpp_candidates,
        cfg,
        all_sources,
        stem_to_subdir,
        {},
        reset=reset,
    )
    return status


def _build_ctx(
    *,
    config_path: str,
    repo_root: str,
    db_path: str,
    corpus: str,
    mode: str = 'debug',
    strategy: str = 'overwrite',
    jobs: int = 16,
    fix: bool = False,
    keep_going: bool = False,
    advance: int | None = None,
    dry_run: bool = False,
    action: str = 'resume',
    resolve_plan: bool = True,
    load_deps: bool = False,
) -> tuple[Any, Path, Path, str]:
    root, dpath = _resolve_root_and_db(repo_root, db_path, config_path)
    resolved_corpus = _resolve_corpus(corpus, config_path)
    extra_args = {
        'resume': action == 'resume',
        'reset': action == 'reset',
        'retry': action == 'retry',
        'all_cpp': action == 'allcpp',
    }
    wf_cfg = WorkflowConfig(
        config_path=config_path,
        repo_root=str(root),
        db_path=str(dpath),
        corpus=resolved_corpus,
        mode=mode,
        strategy=strategy,
        dry_run=dry_run,
        fix=fix,
        keep_going=keep_going,
        advance=advance,
        jobs=jobs,
        extra_args=extra_args,
    )
    ctx = CtxShim.from_config(
        wf_cfg,
        resolve_plan=resolve_plan,
        load_deps=load_deps,
    )
    # Bind ctx.save() so legacy modules write atomically to Store(dpath) + export.
    ctx.save = lambda: _save_stems_to_store(ctx, dpath, resolved_corpus)
    return ctx, root, dpath, resolved_corpus


def _compute_origin_fingerprint(ctx: Any, config_path: str, mode: str) -> str:
    """Compute a deterministic origin fingerprint independent of ``src/`` (Plan §2.1)."""
    h = hashlib.sha256()
    h.update(b'builder_policy=v2-align-default-opt\0')
    h.update(f'mode={mode}\0'.encode('utf-8'))
    h.update(f'fflags={ctx.fflags!r}\0'.encode('utf-8'))
    policy = getattr(getattr(ctx, 'builder', None), 'layout', None)
    if policy is not None and getattr(policy, 'policy_flags', None):
        h.update(f'policy_flags={tuple(policy.policy_flags)!r}\0'.encode('utf-8'))
    cfg_p = Path(config_path)
    if cfg_p.is_file():
        h.update(b'cfg\0')
        h.update(cfg_p.read_bytes())
        h.update(b'\0')
    proto = ctx.cfg.get('protocol')
    if proto:
        proto_p = Path(proto)
        if not proto_p.is_absolute():
            proto_p = cfg_p.parent / proto_p
        if proto_p.is_file():
            h.update(b'protocol\0')
            h.update(proto_p.read_bytes())
            h.update(b'\0')
    return h.hexdigest()[:16]


def _compute_candidate_fp(
    root: Path,
    ctx: Any,
    key: str,
) -> str:
    """Compute deterministic fingerprint for stem build/bench idempotency."""
    h = hashlib.sha256()
    h.update(f'src={src_tree_hash(root, "src")}\0'.encode('utf-8'))
    h.update(f'key={key}\0'.encode('utf-8'))
    pass_wip = sorted(ctx.pass_wip_set())
    h.update(('pass_wip=' + ','.join(pass_wip) + '\0').encode('utf-8'))
    from edd import f2c as edd_f2c
    for cpp_path in edd_f2c.candidate_cpp_paths(ctx.cpp_candidates, key):
        if cpp_path.is_file():
            rel = cpp_path.relative_to(ctx.cpp_candidates).as_posix()
            h.update(f'cpp:{rel}\0'.encode('utf-8'))
            h.update(cpp_path.read_bytes())
    return h.hexdigest()[:16]


def _bound_failure_sig(sig: str) -> str:
    """Keep Temporal activity payload signatures bounded even on huge logs."""
    if len(sig) > 512:
        return 'sha256:' + hashlib.sha256(
            sig.encode('utf-8', errors='replace'),
        ).hexdigest()
    return sig


def _failure_signature(output: str, fail_status: str) -> str:
    """Fingerprint a sweep build/bench failure via ``full_cpp_sweep._failure_signature``."""
    import full_cpp_sweep
    status, detail = full_cpp_sweep._failure_signature(output, fail_status)
    return _bound_failure_sig(f'{status}|{detail}')


def _extract_error_summary(output: str, fail_status: str) -> str:
    import full_cpp_sweep
    specific = full_cpp_sweep._extract_diagnostic_lines(output)
    if specific:
        return '; '.join(specific[:10])[:2000]
    err_lines = [
        line.strip()
        for line in output.splitlines()
        if ': error:' in line
        or line.strip().startswith(('CRASHED', 'TIMEOUT', 'SLOW', 'FAIL '))
    ]
    if err_lines:
        return '; '.join(err_lines[:10])[:2000]
    return fail_status


# ── Setup activities (1–4) ───────────────────────────────────────────────

@activity.defn(name=ACT_EDD_PREFLIGHT)
def u_edd_preflight(inp: EddPreflightInput) -> EddPreflightResult:
    """Unit 1: fresh purge (if requested) + git critical guard + prepare + setup sources."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        fix=inp.fix,
        dry_run=inp.dry_run,
        resolve_plan=False,
    )
    if inp.fresh and not inp.dry_run:
        if ctx.target_dir.exists():
            log.action(f'purging {ctx.target_dir} ...', action=Action.PURGE)
            shutil.rmtree(ctx.target_dir)
        if db_path.exists():
            with store_mod.Store(db_path) as s:
                s.corpus.delete(corpus)

    # Git critical check against repo_root (same semantics as edd_mods.edd_git_critical).
    if (root / '.git').exists():
        csrc, cbuild = corpus_guard_paths(ctx.cfg, root)
        critical_dirty = check_critical_clean(
            root, source_prefix=csrc, build_prefix=cbuild
        )
        if critical_dirty:
            if inp.fix:
                log.action('Uncommitted changes in critical paths:', action=Action.ERROR)
                return EddPreflightResult(
                    ok=False,
                    corpus=corpus,
                    reason=f'dirty critical paths ({len(critical_dirty)} file(s))',
                )
            log.action(
                f'Uncommitted changes in critical paths ({len(critical_dirty)} file(s)) — '
                f'continuing (no --fix)',
                action=Action.WARN,
            )
        else:
            gs = git_status_all(root, source_prefix=csrc, build_prefix=cbuild)
            non_critical = [f for f in gs['all'] if f not in critical_dirty]
            if non_critical:
                log.action(
                    f'Non-critical paths have uncommitted changes ({len(non_critical)} file(s))',
                    action=Action.WARN,
                )

    edd_mods.edd_prepare(ctx)
    edd_mods.edd_setup_sources(ctx)

    with store_mod.Store(db_path) as s:
        s.corpus.ensure(corpus, target_dir=str(ctx.target_dir))
        _make_sink(s, f'edd:preflight:{corpus}').emit(
            'edd.preflight', {'corpus': corpus, 'fresh': inp.fresh}
        )

    return EddPreflightResult(ok=True, corpus=corpus)


@activity.defn(name=ACT_EDD_ENSURE_ORIGIN)
def u_edd_ensure_origin(inp: EddEnsureOriginInput) -> EddEnsureOriginResult:
    """Unit 2: build pure-Fortran reference binary (keyed on ``origin_fingerprint`` only)."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        dry_run=inp.dry_run,
        resolve_plan=False,
    )
    fp = _compute_origin_fingerprint(ctx, inp.config_path, inp.mode)
    unit_key = f'edd:origin:{corpus}:{fp}:dry_run' if inp.dry_run else f'edd:origin:{corpus}:{fp}'

    # Fast-path idempotency: if Store already recorded origin_ok for this
    # fingerprint AND origin_dir still exists on disk, skip without rebuilding.
    if not inp.dry_run and db_path.exists() and ctx.origin_dir.exists():
        with store_mod.Store(db_path) as s:
            row = s.corpus.get(corpus)
            if (
                row is not None
                and row.get('origin_ok')
                and row.get('origin_fingerprint') == fp
            ):
                return EddEnsureOriginResult(
                    ok=True,
                    origin_fingerprint=fp,
                    skipped=True,
                )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'ensure_origin', 'corpus': corpus})
        # ``ensure_origin`` returns at once when the reference already exists; in
        # that case nothing was measured, and recording its (directory-check)
        # wall time as the Fortran baseline would poison every later ratio.
        origin_was_ready = (
            not inp.dry_run and bool(bench.origin_ready(ctx.origin_dir, ctx.cfg))
        )
        origin_timings: dict[str, float] = {}
        if inp.dry_run:
            ok = True
        else:
            sig_params = inspect.signature(bench.ensure_origin).parameters
            if 'timings' in sig_params or any(
                p.kind == inspect.Parameter.VAR_KEYWORD for p in sig_params.values()
            ):
                ok = bool(bench.ensure_origin(
                    ctx, mode=inp.mode, timeout=int(inp.bench_timeout),
                    timings=origin_timings,
                ))
            else:
                ok = bool(bench.ensure_origin(
                    ctx, mode=inp.mode, timeout=int(inp.bench_timeout),
                ))
        build_wall_s = origin_timings.get('build_wall_seconds')
        bench_wall_s = origin_timings.get('bench_wall_seconds')
        if not inp.dry_run and not origin_was_ready:
            wf_id, r_id, _ = _activity_meta()
            bench_metrics.record_bench_run(
                db_path,
                corpus=corpus,
                stage='origin',
                side='fortran',
                ok=ok,
                build_dir=ctx.origin_dir,
                wall_seconds=bench_wall_s,
                repo_root=root,
                workflow_id=wf_id,
                run_id=r_id,
                unit_key=unit_key,
            )
        with store_mod.Store(db_path) as s:
            if not inp.dry_run:
                s.corpus.ensure(corpus, target_dir=str(ctx.target_dir))
                s.corpus.set_origin(corpus, fp, ok)
            payload: dict[str, Any] = {
                'corpus': corpus,
                'fingerprint': fp,
                'ok': ok,
                'dry_run': bool(inp.dry_run),
            }
            if build_wall_s is not None:
                payload['build_wall_seconds'] = build_wall_s
            if bench_wall_s is not None:
                payload['bench_wall_seconds'] = bench_wall_s
            _make_sink(s, unit_key).emit('edd.ensure_origin', payload)
        return asdict(
            EddEnsureOriginResult(
                ok=ok,
                origin_fingerprint=fp,
                reason='' if ok else 'ensure_origin failed',
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_EDD_ENSURE_ORIGIN,
        db_path=db_path,
        repo_root=root,
        skip_if_completed=(False if inp.dry_run else ctx.origin_dir.exists()),
        corpus=corpus,
        stage='setup',
    )
    payload = dict(res.data or {})
    return EddEnsureOriginResult(
        ok=bool(payload.get('ok', False)),
        origin_fingerprint=str(payload.get('origin_fingerprint', fp)),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
    )


@activity.defn(name=ACT_EDD_RESOLVE_PLAN)
def u_edd_resolve_plan(inp: EddResolvePlanInput) -> EddResolvePlanResult:
    """Unit 3: resolve corpus build plan / compile DB after reference build."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        resolve_plan=False,
    )
    sig = edd_mods.edd_resolve_plan(ctx)
    ok = sig != edd_mods.ABORT
    n_sources = len(ctx.cfg.get('sources', [])) if ok else 0
    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:resolve_plan:{corpus}').emit(
            'edd.resolve_plan', {'corpus': corpus, 'ok': ok, 'n_sources': n_sources}
        )
    return EddResolvePlanResult(
        ok=ok,
        n_sources=n_sources,
        reason='' if ok else 'corpus plan unresolved',
    )


@activity.defn(name=ACT_CONVERT_CANDIDATES)
def u_convert_candidates(inp: ConvertCandidatesInput) -> ConvertCandidatesResult:
    """Unit 4: convert Fortran sources to C++ candidates (keyed on ``src_tree_hash``)."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        dry_run=inp.dry_run,
        action=inp.action,
        resolve_plan=True,
    )
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = (
        f'edd:convert:{corpus}:{src_hash}:dry_run'
        if inp.dry_run
        else f'edd:convert:{corpus}:{src_hash}'
    )
    sentinel = ctx.cpp_candidates / '_pipeline_done'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'convert_candidates', 'src_tree_hash': src_hash})
        if inp.dry_run:
            converted = False
            ok = True
            reason = ''
        else:
            converted = bool(
                reconcile_mod.ensure_current(ctx, reset=(inp.action != 'resume'))
            )
            ok = sentinel.exists()
            reason = '' if ok else '_pipeline_done sentinel missing after conversion'
            if ok:
                loaded = st.load_state(ctx.state_path)
                if not loaded:
                    loaded = _load_stems_from_store_or_file(ctx, db_path, corpus)
                if not loaded:
                    loaded = _bootstrap_stems_from_artifacts(
                        ctx, reset=(inp.action != 'resume'),
                    )
                if loaded:
                    ctx.stem_status = loaded
                    _save_stems_to_store(ctx, db_path, corpus)
        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.convert_candidates',
                {'corpus': corpus, 'src_tree_hash': src_hash, 'ok': ok, 'converted': converted, 'dry_run': bool(inp.dry_run)},
            )
        return asdict(
            ConvertCandidatesResult(
                ok=ok,
                src_tree_hash=src_hash,
                converted=converted,
                reason=reason,
                unit_key=unit_key,
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_CONVERT_CANDIDATES,
        db_path=db_path,
        repo_root=root,
        skip_if_completed=(False if inp.dry_run else sentinel.exists()),
        corpus=corpus,
        stage='convert',
    )
    payload = dict(res.data or {})
    return ConvertCandidatesResult(
        ok=bool(payload.get('ok', False)),
        src_tree_hash=str(payload.get('src_tree_hash', src_hash)),
        converted=bool(payload.get('converted', False)),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
        unit_key=str(payload.get('unit_key') or unit_key),
    )


# ── Phase ① activities (5–6): F2C_FAIL repair ────────────────────────────

@activity.defn(name=ACT_F2C_SCAN_PENDING)
def u_f2c_scan_pending(inp: F2cScanPendingInput) -> F2cScanPendingResult:
    """Unit 5: scan ``F2C_FAIL`` stems eligible for ``FixWorkflow`` repair."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        resolve_plan=True,
    )
    if st.STATE_F2C_FAIL not in ctx.tuning.fix_trigger_states:
        return F2cScanPendingResult(
            enabled=False,
            pending=[],
            total_f2c_fail=0,
            reason='F2C_FAIL not in fix_trigger_states',
        )

    stems = _load_stems_from_store_or_file(ctx, db_path, corpus)
    f2c_failed = [k for k, v in stems.items() if v == st.STATE_F2C_FAIL]
    if not f2c_failed:
        return F2cScanPendingResult(enabled=True, pending=[], total_f2c_fail=0)

    # Reconcile stale marks at scan time. The exit gate only reads the
    # resulting snapshot. Never clear a failure contradicted by the pipeline log.
    recovered = [k for k in f2c_failed if f2c_mod.converted(ctx.cpp_candidates, k)]
    attempts: dict[str, int] = {}
    if db_path.exists():
        with store_mod.Store(db_path) as s:
            if recovered:
                with s.tx():
                    for key in recovered:
                        row = s.stems.get(corpus, key)
                        if row and row['status'] == st.STATE_F2C_FAIL:
                            s.stems.set_status(corpus, key, st.STATE_TODO)
                    f2c_failed = [k for k, v in s.stems.get_all(corpus).items()
                                  if v == st.STATE_F2C_FAIL]
            attempts = s.stems.get_fix_attempts(corpus)

    max_att = inp.max_fix_attempts if inp.max_fix_attempts > 0 else ctx.tuning.max_fix_attempts
    log_path = f2c_mod.pipeline_log_path(ctx.cpp_candidates)
    errors = f2c_mod.parse_pipeline_errors(log_path)

    eligible = [k for k in f2c_failed if attempts.get(k, 0) < max_att]
    ordered_keys, triaged_details = f2c_mod.triage_f2c_failures(
        ctx.cpp_candidates,
        eligible,
        log_path=log_path,
    )

    next_rounds: dict[str, int] = {}
    if ordered_keys and db_path.exists():
        with store_mod.Store(db_path) as s:
            next_rounds = {
                key: _next_unfinalized_fix_round_with_store(s, corpus, key)
                for key in ordered_keys
            }

    pending: list[F2cPendingStem] = []
    for key in ordered_keys:
        stem = Path(key.split('/', 1)[1]).stem if '/' in key else Path(key).stem
        detail = (triaged_details.get(key) or errors.get(f2c_mod.failure_key(key), ''))[:2000]
        pending.append(
            F2cPendingStem(
                key=key,
                stem=stem,
                fail_details=detail,
                log_path=str(log_path),
                next_fix_round=next_rounds.get(key, 1),
            )
        )

    return F2cScanPendingResult(
        enabled=True,
        pending=pending,
        total_f2c_fail=len(f2c_failed),
    )


@activity.defn(name=ACT_F2C_CHECK_FATAL)
def u_f2c_check_fatal(inp: F2cCheckFatalInput) -> F2cCheckFatalResult:
    """Unit 6: gate that aborts if any ``F2C_FAIL`` stems remain unconverted."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        resolve_plan=True,
    )
    stems = _load_stems_from_store_or_file(ctx, db_path, corpus)
    failed = sorted(k for k, v in stems.items() if v == st.STATE_F2C_FAIL)
    if not failed:
        if stems and not inp.dry_run:
            _record_stage_pass(
                db_path, corpus, 'convert', n_pass=len(stems), n_total=len(stems),
            )
        return F2cCheckFatalResult(ok=True, failed_keys=[])

    edd_mods.log_conversion_failures(ctx.cpp_candidates, failed)
    return F2cCheckFatalResult(
        ok=False,
        failed_keys=failed,
        reason=f'{len(failed)} stem(s) failed f2c conversion',
    )


# ── Phase ② activities (7–8): BUILD_FAIL sweep (in-memory overlay, C8) ──

def _is_fix_round_settled(s: store_mod.Store, corpus: str, key: str, r: int) -> bool:
    if s.units.get_completed(f'fix:finalize:{corpus}:{key}:{r}') is not None:
        return True
    if s.units.get_completed(f'fix:et_exhausted:{corpus}:{key}:{r}') is not None:
        return True
    commit_row = s.units.get_completed(f'fix:et_commit:{corpus}:{key}:{r}')
    if commit_row is None:
        return False
    res = dict(commit_row.get('result') or {})
    entry_ids = [str(x) for x in (res.get('et_entry_ids') or []) if x]
    if not entry_ids and res.get('et_entry_id'):
        entry_ids = [str(res['et_entry_id'])]
    if not entry_ids:
        return False
    for eid in entry_ids:
        entry = s.todo.get(eid)
        if entry is None:
            # u_et_commit_gap inserts todo and finishes fix:et_commit atomically,
            # so a missing row means eid was already settled and dropped by sync
            # or pruned; resuming this round cannot pass u_et_verify_tdd.
            continue
        if entry.status != 'done':
            return False
    return True


def _next_unfinalized_fix_round_with_store(s: store_mod.Store, corpus: str, key: str) -> int:
    """Return the monotonic next fix_round, resuming only the latest unsettled round."""
    max_r = s.units.max_fix_round(corpus, key)
    if max_r <= 0:
        return 1
    if _is_fix_round_settled(s, corpus, key, max_r):
        return max_r + 1
    return max_r


def _next_unfinalized_fix_round(db_path: Path, corpus: str, key: str) -> int:
    """Return the lowest fix_round not finalized, exhausted (``fix:et_exhausted``), or settled in todo."""
    with store_mod.Store(db_path) as s:
        return _next_unfinalized_fix_round_with_store(s, corpus, key)


def _sweep_unit_can_skip(db_path: Path, unit_key: str, ok_key: str) -> bool:
    """Only replay a cached sweep unit when the prior completed record passed."""
    with store_mod.Store(db_path) as s:
        existing = s.units.get_completed(unit_key)
    if existing is None:
        return False
    result = existing.get('result')
    return isinstance(result, dict) and result.get(ok_key) is True


@activity.defn(name=ACT_SWEEP_BUILD_ALL_CPP)
def u_sweep_build_all_cpp(inp: SweepBuildInput) -> SweepBuildResult:
    """Unit 7: build whole tree as C++ using an IN-MEMORY all-PASS overlay (C8).

    NEVER mutates ``state.db``'s ``stems`` table or overwrites ``f2c_state.json``.
    """
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        dry_run=inp.dry_run,
        resolve_plan=True,
    )
    if st.STATE_BUILD not in ctx.tuning.fix_trigger_states:
        return SweepBuildResult(
            enabled=False,
            reason='BUILD_FAIL not in fix_trigger_states',
        )

    real_stems = _load_stems_from_store_or_file(ctx, db_path, corpus)
    if not real_stems:
        return SweepBuildResult(enabled=True, empty=True, reason='no stems to sweep')

    # Strictly IN-MEMORY all-PASS overlay — state.db stems table is NEVER touched!
    all_pass_overlay = {k: st.STATE_PASS for k in real_stems}
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = (
        f'edd:sweep_build:{corpus}:{src_hash}:{inp.round_no}:dry_run'
        if inp.dry_run
        else f'edd:sweep_build:{corpus}:{src_hash}:{inp.round_no}'
    )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'sweep_build', 'round': inp.round_no})
        ctx.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = ctx.log_dir / 'baseline.log'
        if inp.dry_run:
            ok, output = True, ''
        else:
            reconcile_mod.ensure_current(ctx)
            ok, output = ctx.builder._build_mixed(
                ctx.build_curr,
                {'stem_status': all_pass_overlay},
                ctx.args.jobs,
                ctx.fflags,
                ctx.cxxflags,
                clean=False,
                incremental=ctx.incr,
                cpp_candidates_dir=ctx.cpp_candidates,
            )
            log.write_log(log_path, output)

        fail_status = '' if ok else _state_str(st.STATE_BUILD)
        fail_details = '' if ok else _extract_error_summary(output, fail_status)
        sig = '' if ok else _failure_signature(output, fail_status)

        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.sweep_build',
                {
                    'corpus': corpus,
                    'round': inp.round_no,
                    'build_ok': ok,
                    'n_stems': len(all_pass_overlay),
                    'dry_run': bool(inp.dry_run),
                },
            )
        if not inp.dry_run and ok and all_pass_overlay:
            _record_stage_pass(
                db_path,
                corpus,
                'build',
                n_pass=len(all_pass_overlay),
                n_total=len(all_pass_overlay),
            )
        return asdict(
            SweepBuildResult(
                enabled=True,
                empty=False,
                build_ok=bool(ok),
                fail_status=fail_status,
                fail_details=fail_details,
                failure_sig=sig,
                log_path=str(log_path),
                n_stems=len(all_pass_overlay),
                unit_key=unit_key,
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_SWEEP_BUILD_ALL_CPP,
        db_path=db_path,
        repo_root=root,
        corpus=corpus,
        stage='build',
        skip_if_completed=_sweep_unit_can_skip(db_path, unit_key, 'build_ok'),
    )
    payload = dict(res.data or {})
    next_fix_round = _next_unfinalized_fix_round(db_path, corpus, 'baseline/baseline')
    edd_policy = edd_config.load_edd_flow_policy(root)
    return SweepBuildResult(
        enabled=bool(payload.get('enabled', True)),
        empty=bool(payload.get('empty', False)),
        build_ok=bool(payload.get('build_ok', False)),
        fail_status=str(payload.get('fail_status', '')),
        fail_details=str(payload.get('fail_details', '')),
        failure_sig=_bound_failure_sig(str(payload.get('failure_sig', ''))),
        log_path=str(payload.get('log_path', '')),
        n_stems=int(payload.get('n_stems', len(all_pass_overlay))),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
        unit_key=str(payload.get('unit_key') or unit_key),
        next_fix_round=next_fix_round,
        sweep_benchmark=edd_policy['sweep_benchmark'],
    )


@activity.defn(name=ACT_SWEEP_BENCH_ALL_CPP)
def u_sweep_bench_all_cpp(inp: SweepBenchInput) -> SweepBenchResult:
    """Unit 8: benchmark the all-C++ sweep build (never mutates ``stems``)."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        dry_run=inp.dry_run,
        resolve_plan=True,
    )
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = (
        f'edd:sweep_bench:{corpus}:{src_hash}:{inp.round_no}:dry_run'
        if inp.dry_run
        else f'edd:sweep_bench:{corpus}:{src_hash}:{inp.round_no}'
    )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'sweep_bench', 'round': inp.round_no})
        ctx.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = ctx.log_dir / 'baseline.log'
        prev_out = log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else ''

        if inp.dry_run:
            bench_ok = True
            bench_out = ''
            fail_status = ''
        else:
            t0 = time.monotonic()
            bench_out, suite_ok = bench.run_benchmark_suite(
                None,
                timeout=int(inp.bench_timeout),
                cfg=ctx.cfg,
                origin_dir=ctx.origin_dir,
                build_dir=ctx.build_curr,
            )
            wall_s = time.monotonic() - t0
            combined = (prev_out + '\n' + bench_out) if prev_out else bench_out
            log.write_log(log_path, combined)
            bc = count.BenchCounts.parse(bench_out)
            if bc.crash > 0:
                bench_ok, fail_status = False, _state_str(st.STATE_CRASHED)
            elif bc.timeout > 0:
                bench_ok, fail_status = False, _state_str(st.STATE_TIMEOUT)
            elif bc.diff > 0:
                bench_ok, fail_status = False, _state_str(st.STATE_DIFF)
            elif suite_ok:
                bench_ok, fail_status = True, ''
            else:
                bench_ok, fail_status = False, _state_str(st.STATE_DIFF)
            wf_id, r_id, _ = _activity_meta()
            n_stems = len(ctx.stem_status)
            bench_metrics.record_bench_run(
                db_path,
                corpus=corpus,
                stage='sweep',
                side='cpp',
                ok=bench_ok,
                bench_out=bench_out,
                build_dir=ctx.build_curr,
                wall_seconds=wall_s,
                repo_root=root,
                workflow_id=wf_id,
                run_id=r_id,
                unit_key=unit_key,
                n_cpp_stems=n_stems,
                n_total_stems=n_stems,
            )

        fail_details = '' if bench_ok else _extract_error_summary(bench_out, fail_status)
        sig = '' if bench_ok else _failure_signature(bench_out, fail_status)
        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.sweep_bench',
                {'corpus': corpus, 'round': inp.round_no, 'bench_ok': bench_ok, 'fail_status': fail_status},
            )
        return asdict(
            SweepBenchResult(
                bench_ok=bench_ok,
                fail_status=fail_status,
                fail_details=fail_details,
                failure_sig=sig,
                log_path=str(log_path),
                unit_key=unit_key,
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_SWEEP_BENCH_ALL_CPP,
        db_path=db_path,
        repo_root=root,
        corpus=corpus,
        stage='runtime',
        skip_if_completed=_sweep_unit_can_skip(db_path, unit_key, 'bench_ok'),
    )
    payload = dict(res.data or {})
    return SweepBenchResult(
        bench_ok=bool(payload.get('bench_ok', False)),
        fail_status=str(payload.get('fail_status', '')),
        fail_details=str(payload.get('fail_details', '')),
        failure_sig=_bound_failure_sig(str(payload.get('failure_sig', ''))),
        log_path=str(payload.get('log_path', '')),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
        unit_key=str(payload.get('unit_key') or unit_key),
    )


# ── State load activity (9) ──────────────────────────────────────────────

@activity.defn(name=ACT_EDD_LOAD_STATE)
def u_edd_load_state(inp: EddLoadStateInput) -> EddLoadStateResult:
    """Unit 9: load & normalize state, apply action (reset/retry/allcpp), build deps (C7)."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        action=inp.action,
        dry_run=inp.dry_run,
        resolve_plan=True,
    )
    read_only = bool(inp.dry_run) or inp.action == 'allcpp'
    # Ensure ctx.state_path reflects Store(db_path) before edd_load_state reads it.
    stems = _load_stems_from_store_or_file(ctx, db_path, corpus)
    if stems:
        ctx.stem_status = stems
        if not read_only:
            _save_stems_to_store(ctx, db_path, corpus)

    sig = edd_mods.edd_load_state(ctx)
    if sig == edd_mods.ABORT:
        return EddLoadStateResult(ok=False, reason='edd_load_state aborted')

    if not read_only:
        _save_stems_to_store(ctx, db_path, corpus)
    total = len(ctx.stem_status)
    done = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    edd_policy = edd_config.load_edd_flow_policy(_root)
    return EddLoadStateResult(
        ok=True,
        is_baseline=ctx.is_baseline(),
        total_stems=total,
        done_stems=done,
        runtime_mode=str(edd_policy['runtime_mode'] or ''),
    )


# ── Baseline branch activities (10–11) ───────────────────────────────────

@activity.defn(name=ACT_BASELINE_BUILD)
def u_baseline_build(inp: BaselineBuildInput) -> BaselineBuildResult:
    """Unit 10: ``bl_setup`` + build mixed/Fortran baseline binary."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        action=inp.action,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
    )
    edd_mods.bl_setup(ctx)
    is_allcpp = inp.action == 'allcpp'
    n_pass = int(getattr(ctx, 'bl_n_pass', 0))
    src_hash = src_tree_hash(_root, 'src') or 'nosrc'
    unit_key = f'edd:baseline_build:{corpus}:{src_hash}:{n_pass}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'baseline_build', 'corpus': corpus, 'n_pass': n_pass})
        if inp.dry_run:
            build_ok, build_out = True, ''
        elif n_pass == 0:
            build_ok, build_out = ctx.builder._build_fort(
                ctx.build_curr, ctx.args.jobs, ctx.fflags, clean=True
            )
        else:
            reconcile_mod.ensure_current(ctx)
            build_mod._purge_stale_module_files(ctx)
            selection = (
                {k: st.STATE_PASS for k in ctx.stem_status}
                if is_allcpp
                else ctx.stem_status
            )
            build_ok, build_out = ctx.builder._build_mixed(
                ctx.build_curr,
                {'stem_status': selection},
                ctx.args.jobs,
                ctx.fflags,
                ctx.cxxflags,
                clean=False,
                incremental=ctx.incr,
                cpp_candidates_dir=ctx.cpp_candidates,
            )

        ctx.log_dir.mkdir(parents=True, exist_ok=True)
        log_path = ctx.log_dir / 'baseline.log'
        log.write_log(log_path, build_out)
        fail_details = '' if build_ok else _extract_error_summary(build_out, _state_str(st.STATE_BUILD))

        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.baseline_build', {'corpus': corpus, 'build_ok': build_ok, 'n_pass': n_pass}
            )

        return asdict(
            BaselineBuildResult(
                build_ok=bool(build_ok),
                bl_n_pass=n_pass,
                fail_details=fail_details,
                log_path=str(log_path),
                output_tail=build_out[-2000:],
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BASELINE_BUILD,
        db_path=db_path,
        repo_root=_root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
    )
    payload = dict(res.data or {})
    return BaselineBuildResult(
        build_ok=bool(payload.get('build_ok', False)),
        bl_n_pass=int(payload.get('bl_n_pass', n_pass)),
        fail_details=str(payload.get('fail_details', '')),
        log_path=str(payload.get('log_path', '')),
        output_tail=str(payload.get('output_tail', '')),
    )


@activity.defn(name=ACT_BASELINE_BENCH_APPLY)
def u_baseline_bench_apply(inp: BaselineBenchApplyInput) -> BaselineBenchApplyResult:
    """Unit 11: run baseline benchmark (when ``build_ok``) + ``bl_classify`` + ``bl_apply``."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        advance=inp.advance,
        action=inp.action,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
    )
    is_allcpp = inp.action == 'allcpp'
    log_path = Path(inp.log_path) if inp.log_path else (ctx.log_dir / 'baseline.log')
    build_out = log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else ''
    src_hash = src_tree_hash(_root, 'src') or 'nosrc'
    unit_key = f'edd:baseline_bench:{corpus}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'baseline_bench', 'corpus': corpus})
        if inp.build_ok and not inp.dry_run:
            t0 = time.monotonic()
            bench_out, bench_ok = bench.run_benchmark_suite(
                None,
                timeout=int(inp.bench_timeout),
                cfg=ctx.cfg,
                origin_dir=ctx.origin_dir,
                build_dir=ctx.build_curr,
            )
            wall_s = time.monotonic() - t0
            ctx.bl_output = (build_out + '\n' + bench_out) if build_out else bench_out
            ctx.bl_fail_details = bench.extract_fail_details(bench_out, bench_ok)
            log.write_log(log_path, ctx.bl_output)
            n_total = len(ctx.stem_status)
            n_cpp = (
                n_total
                if is_allcpp
                else sum(
                    1 for v in ctx.stem_status.values()
                    if v in (st.STATE_PASS, st.STATE_WIP)
                )
            )
            side = 'cpp' if (n_total > 0 and n_cpp == n_total) else 'mixed'
            wf_id, r_id, _ = _activity_meta()
            bench_metrics.record_bench_run(
                db_path,
                corpus=corpus,
                stage='baseline',
                side=side,
                ok=bool(bench_ok),
                bench_out=bench_out,
                build_dir=ctx.build_curr,
                wall_seconds=wall_s,
                repo_root=_root,
                workflow_id=wf_id,
                run_id=r_id,
                unit_key=unit_key,
                n_cpp_stems=n_cpp,
                n_total_stems=n_total,
            )
        else:
            ctx.bl_output = build_out
            ctx.bl_fail_details = ''

        ctx.bl_ok = bool(inp.build_ok)
        edd_mods.bl_classify(ctx)
        if is_allcpp:
            bl_status = _state_str(getattr(ctx, 'bl_status', ''))
            ok = getattr(ctx, 'bl_status', None) == st.STATE_PASS
            done = ok
        else:
            sig = edd_mods.bl_apply(ctx)
            bl_status = _state_str(getattr(ctx, 'bl_status', ''))
            ok = sig != edd_mods.ABORT
            done = sig == edd_mods.EXIT

        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.baseline_apply',
                {'corpus': corpus, 'bl_status': bl_status, 'done': done},
            )

        return asdict(
            BaselineBenchApplyResult(
                bl_status=bl_status,
                ok=ok,
                done=done,
                reason='' if ok else f'baseline {bl_status}',
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BASELINE_BENCH_APPLY,
        db_path=db_path,
        repo_root=_root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
    )
    payload = dict(res.data or {})
    return BaselineBenchApplyResult(
        bl_status=str(payload.get('bl_status', '')),
        ok=bool(payload.get('ok', False)),
        done=bool(payload.get('done', False)),
        reason=str(payload.get('reason', '')),
    )


# ── Per-stem branch activities (12–16 + summary) ─────────────────────────

@activity.defn(name=ACT_STEM_SELECT_SETUP)
def u_stem_select_setup(inp: StemSelectSetupInput) -> StemSelectSetupResult:
    """Unit 12: ``stem_select`` + ``stem_mark_wip`` + ``stem_reconcile_setup``."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        advance=inp.advance,
        resolve_plan=True,
        load_deps=True,
    )
    # Normalize negative advance (-1 = unlimited) to None.
    ctx.advance = None if (inp.advance is not None and inp.advance < 0) else inp.advance
    ctx.n_processed = int(inp.n_processed)

    if ctx.advance is not None and ctx.n_processed >= ctx.advance:
        log.action(
            f'--advance={ctx.advance} — processed {ctx.n_processed} stems, exiting',
            action=Action.INFO,
        )
        return StemSelectSetupResult(
            has_stem=False,
            advance_reached=True,
            reason=f'advance={ctx.advance} reached',
        )

    sig = edd_mods.stem_select(ctx)
    if sig == edd_mods.EXIT:
        return StemSelectSetupResult(
            has_stem=False,
            advance_reached=False,
            reason='no remaining eligible stems',
        )

    edd_mods.stem_mark_wip(ctx)
    edd_mods.stem_reconcile_setup(ctx)
    fp = _compute_candidate_fp(root, ctx, ctx.key)

    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:stem_select:{corpus}:{ctx.key}').emit(
            'edd.stem_select', {'corpus': corpus, 'key': ctx.key, 'candidate_fp': fp}
        )

    return StemSelectSetupResult(
        has_stem=True,
        key=ctx.key,
        stem=ctx.stem,
        advance_reached=False,
        candidate_fp=fp,
    )


@activity.defn(name=ACT_STEM_BUILD)
def u_stem_build(inp: StemBuildInput) -> StemBuildResult:
    """Unit 13: compile mixed binary for one stem ONLY (separated from benchmark)."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
    )
    unit_key = f'edd:stem_build:{corpus}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'stem_build', 'key': inp.key})
        if inp.dry_run:
            ok, build_output = True, ''
        else:
            reconcile_mod.ensure_current(ctx)
            build_mod._purge_stale_module_files(ctx)
            ok, build_output = ctx.builder._build_mixed(
                ctx.build_curr,
                {'stem_status': ctx.stem_status},
                ctx.args.jobs,
                ctx.fflags,
                ctx.cxxflags,
                clean=False,
                incremental=ctx.incr,
                cpp_candidates_dir=ctx.cpp_candidates,
            )
        log_path = build_mod.write_stem_log(ctx, inp.key, build_output)
        fail_details = '' if ok else _extract_error_summary(build_output, _state_str(st.STATE_BUILD))
        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.stem_build', {'corpus': corpus, 'key': inp.key, 'build_ok': ok}
            )
        n_total = len(ctx.stem_status)
        n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
        out = asdict(
            StemBuildResult(
                build_ok=bool(ok),
                fail_details=fail_details,
                log_path=str(log_path),
                unit_key=unit_key,
            )
        )
        out.update({'latest_key': inp.key, 'n_pass': n_pass, 'n_total': n_total})
        return out

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_STEM_BUILD,
        db_path=db_path,
        repo_root=root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
    )
    payload = dict(res.data or {})
    return StemBuildResult(
        build_ok=bool(payload.get('build_ok', False)),
        fail_details=str(payload.get('fail_details', '')),
        log_path=str(payload.get('log_path', '')),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
        unit_key=str(payload.get('unit_key') or unit_key),
    )


@activity.defn(name=ACT_STEM_BENCH_CLASSIFY)
def u_stem_bench_classify(inp: StemBenchClassifyInput) -> StemBenchClassifyResult:
    """Unit 14: run benchmark (when ``build_ok``) + ``stem_classify``."""
    ctx, root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
    )
    unit_key = f'edd:stem_bench:{corpus}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'stem_bench', 'key': inp.key})
        log_path = Path(inp.log_path) if inp.log_path else build_mod.write_stem_log(ctx, inp.key, '')
        build_output = log_path.read_text(encoding='utf-8', errors='replace') if log_path.exists() else ''

        if inp.build_ok and not inp.dry_run:
            t0 = time.monotonic()
            bench_out, bench_ok = bench.run_benchmark_suite(
                None,
                timeout=int(inp.bench_timeout),
                cfg=ctx.cfg,
                origin_dir=ctx.origin_dir,
                keep_going=False,
                build_dir=ctx.build_curr,
            )
            bench_elapsed = time.monotonic() - t0
            combined = (build_output + '\n' + bench_out) if build_output else bench_out
            log_path = build_mod.write_stem_log(ctx, inp.key, combined)
            fail_details = bench.extract_fail_details(bench_out, bench_ok)
            n_total = len(ctx.stem_status)
            n_cpp = sum(
                1 for v in ctx.stem_status.values()
                if v in (st.STATE_PASS, st.STATE_WIP)
            )
            side = 'cpp' if (n_total > 0 and n_cpp == n_total) else 'mixed'
            wf_id, r_id, _ = _activity_meta()
            bench_metrics.record_bench_run(
                db_path,
                corpus=corpus,
                stage='stem',
                side=side,
                ok=bool(bench_ok),
                bench_out=bench_out,
                build_dir=ctx.build_curr,
                wall_seconds=bench_elapsed,
                repo_root=root,
                workflow_id=wf_id,
                run_id=r_id,
                unit_key=unit_key,
                n_cpp_stems=n_cpp,
                n_total_stems=n_total,
            )
        else:
            bench_elapsed = 0.0
            combined = build_output
            fail_details = ''

        ctx.key = inp.key
        ctx.stem = inp.stem
        ctx.build_ok = bool(inp.build_ok)
        ctx.output = combined
        ctx.fail_details = fail_details
        ctx.bench_elapsed = bench_elapsed
        ctx.log_path = log_path
        edd_mods.stem_classify(ctx)
        stem_result = _state_str(ctx.stem_result)

        with store_mod.Store(db_path) as s:
            _make_sink(s, unit_key).emit(
                'edd.stem_bench',
                {
                    'corpus': corpus,
                    'key': inp.key,
                    'stem_result': stem_result,
                    'bench_elapsed': round(bench_elapsed, 3),
                },
            )
        n_total = len(ctx.stem_status)
        n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
        out = asdict(
            StemBenchClassifyResult(
                stem_result=stem_result,
                fail_details=fail_details[:2000],
                log_path=str(log_path),
                bench_elapsed=round(bench_elapsed, 3),
                unit_key=unit_key,
            )
        )
        out.update({'latest_key': inp.key, 'n_pass': n_pass, 'n_total': n_total})
        return out

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_STEM_BENCH_CLASSIFY,
        db_path=db_path,
        repo_root=root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
    )
    payload = dict(res.data or {})
    return StemBenchClassifyResult(
        stem_result=str(payload.get('stem_result', '')),
        fail_details=str(payload.get('fail_details', '')),
        log_path=str(payload.get('log_path', inp.log_path)),
        bench_elapsed=float(payload.get('bench_elapsed', 0.0)),
        reason=str(payload.get('reason', '')),
        skipped=bool(res.skipped),
        unit_key=str(payload.get('unit_key') or unit_key),
    )


@activity.defn(name=ACT_STEM_APPLY_PASS)
def u_stem_apply_pass(inp: StemApplyPassInput) -> StemApplyPassResult:
    """Unit 15: land ``PASS`` in ``Store`` + ``advance_next`` + ``curr -> latest``."""
    if inp.dry_run:
        return StemApplyPassResult(ok=True, stats_line='dry_run', reason='dry_run')
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        resolve_plan=True,
        load_deps=True,
    )
    ctx.key = inp.key
    ctx.stem = inp.stem
    ctx.stem_status[ctx.key] = st.STATE_PASS
    decision.advance_next(
        ctx.stem_status,
        ctx.build_curr,
        dep_order=getattr(ctx, 'dep_order', None),
        deps=getattr(ctx, 'deps', None),
    )
    ctx.save()
    stats = ctx.stats_line()
    log.action(f'{ctx.key} → {st.color_status(st.STATE_PASS)}', action=Action.VERIFY)
    log.raw(f'    {stats}')
    edd_mods._progress_stem(ctx)
    if ctx.use_latest:
        _copy_curr_to_latest(ctx)

    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:stem_pass:{corpus}:{inp.key}').emit(
            'edd.stem_pass', {'corpus': corpus, 'key': inp.key, 'stats': stats}
        )
    return StemApplyPassResult(ok=True, stats_line=stats)


@activity.defn(name=ACT_STEM_RECORD_FAIL)
def u_stem_record_fail(inp: StemRecordFailInput) -> StemRecordFailResult:
    """Unit 16a (pre-fix, C6): land failure status in ``Store`` + clean ``.cpp/.h/.o``."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        fix=inp.fix,
        resolve_plan=True,
        load_deps=True,
    )
    subdir = inp.key.split('/', 1)[0] if '/' in inp.key else ''
    ctx.key = inp.key
    ctx.stem = inp.stem
    ctx.stem_status[inp.key] = inp.stem_result
    for ext in ('.cpp', '.h', '.o'):
        (ctx.build_curr / subdir / f'{inp.stem}{ext}').unlink(missing_ok=True)
    ctx.save()

    status = inp.stem_result
    log.action(
        f'{inp.key} → {st.color_status(status)} — {inp.fail_details[:60]}',
        action=Action.VERIFY,
    )
    log.raw(f'    {ctx.stats_line()} {inp.fail_details[:40]}')

    should_fix = bool(inp.fix and status in ctx.tuning.fix_trigger_states)
    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:stem_fail:{corpus}:{inp.key}').emit(
            'edd.stem_fail',
            {
                'corpus': corpus,
                'key': inp.key,
                'fail_status': status,
                'should_fix': should_fix,
            },
        )
    return StemRecordFailResult(
        should_fix=should_fix,
        fail_status=status,
        fail_details=inp.fail_details,
        log_path=inp.log_path,
    )


@activity.defn(name=ACT_STEM_FINALIZE_FAIL)
def u_stem_finalize_fail(inp: StemFinalizeFailInput) -> StemFinalizeFailResult:
    """Unit 16b (post-fix, C6): apply ``fix_outcome`` (retry vs advance_next) + progress."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        keep_going=inp.keep_going,
        resolve_plan=True,
        load_deps=True,
    )
    ctx.key = inp.key
    ctx.stem = inp.stem
    stem_retry = False

    if inp.fix_ran:
        if inp.fix_outcome == 'giveup':
            log.raw(f'    {inp.key} stays {st.color_status(inp.fail_status)}')
            decision.advance_next(
                ctx.stem_status,
                ctx.build_curr,
                dep_order=getattr(ctx, 'dep_order', None),
                deps=getattr(ctx, 'deps', None),
            )
            ctx.save()
        elif inp.fix_outcome == 'retry':
            stem_retry = True
        # 'done' -> stem kept WIP by FixWorkflow; next iteration re-runs it.
    else:
        decision.advance_next(
            ctx.stem_status,
            ctx.build_curr,
            dep_order=getattr(ctx, 'dep_order', None),
            deps=getattr(ctx, 'deps', None),
        )
        ctx.save()

    edd_mods._progress_stem(ctx)
    continue_loop = stem_retry or bool(inp.keep_going)

    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:stem_finalize:{corpus}:{inp.key}').emit(
            'edd.stem_finalize_fail',
            {
                'corpus': corpus,
                'key': inp.key,
                'fix_ran': inp.fix_ran,
                'fix_outcome': inp.fix_outcome,
                'stem_retry': stem_retry,
                'continue_loop': continue_loop,
            },
        )

    return StemFinalizeFailResult(
        stem_retry=stem_retry,
        continue_loop=continue_loop,
    )


@activity.defn(name=ACT_EDD_SUMMARY)
def u_edd_summary(inp: EddSummaryInput) -> EddSummaryResult:
    """Final unit: log and record EDD run summary."""
    ctx, _root, db_path, corpus = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        resolve_plan=True,
        load_deps=True,
    )
    edd_mods.edd_summary(ctx)
    n_pass = sum(1 for v in ctx.stem_status.values() if v == st.STATE_PASS)
    n_fail = sum(1 for v in ctx.stem_status.values() if v in st.ALL_FAILS)
    total = len(ctx.stem_status)
    if inp.dry_run:
        return EddSummaryResult(n_pass=n_pass, n_fail=n_fail, total=total)
    with store_mod.Store(db_path) as s:
        _make_sink(s, f'edd:summary:{corpus}').emit(
            'edd.summary', {'corpus': corpus, 'pass': n_pass, 'fail': n_fail, 'total': total}
        )
    if total > 0 and n_pass == total and n_fail == 0:
        _record_stage_pass(db_path, corpus, 'runtime', n_pass=n_pass, n_total=total)
    return EddSummaryResult(n_pass=n_pass, n_fail=n_fail, total=total)


EDD_ACTIVITIES = [
    u_edd_preflight,
    u_edd_ensure_origin,
    u_edd_resolve_plan,
    u_convert_candidates,
    u_f2c_scan_pending,
    u_f2c_check_fatal,
    u_sweep_build_all_cpp,
    u_sweep_bench_all_cpp,
    u_edd_load_state,
    u_baseline_build,
    u_baseline_bench_apply,
    u_stem_select_setup,
    u_stem_build,
    u_stem_bench_classify,
    u_stem_apply_pass,
    u_stem_record_fail,
    u_stem_finalize_fail,
    u_edd_summary,
]
