"""Fine-grained 10-unit Temporal activities for ``BisectWorkflow`` (Plan §2.2D).

Splits build vs. bench-classify and splits inline ``_fix_bad_stem`` at the
``FixWorkflow`` child boundary (solving C6), while persisting all bisect DFS
state in ``Store.bisect`` (replacing ``bisect_ckpt.json`` as source of truth
and exporting it read-only):

1. ``u_bisect_ensure_origin`` (key ``bisect:origin:{corpus}:{origin_fingerprint}``)
2. ``u_bisect_prepare``
3. ``u_bisect_all_cpp_probe_build`` (key ``bisect:allcpp_build:{corpus}:{src_tree_hash}``)
4. ``u_bisect_all_cpp_probe_bench`` (key ``bisect:allcpp_bench:{corpus}:{src_tree_hash}``)
5. ``u_bisect_baseline`` (conditional, ``--resume`` only)
6. ``u_bisect_batch_build`` (key ``bisect:batch_build:{corpus}:{batch_seq}:{src_tree_hash}``)
7. ``u_bisect_batch_bench_classify``
8. ``u_bisect_after_fix``
9. ``u_bisect_report``
10. ``u_bisect_final_probe``
"""

from __future__ import annotations

import hashlib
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
from edd import reconcile as reconcile_mod
from edd import state as st
from edd import store as store_mod
from edd.store import resolve_corpus as _resolve_corpus
from edd.mod import ABORT, AGENT_FAILED, NEXT
from edd.modules import bisect_mods, edd_mods

from .bisect_types import (
    ACT_BISECT_AFTER_FIX,
    ACT_BISECT_ALL_CPP_PROBE_BENCH,
    ACT_BISECT_ALL_CPP_PROBE_BUILD,
    ACT_BISECT_BASELINE,
    ACT_BISECT_BATCH_BENCH_CLASSIFY,
    ACT_BISECT_BATCH_BUILD,
    ACT_BISECT_ENSURE_ORIGIN,
    ACT_BISECT_FINAL_PROBE,
    ACT_BISECT_PREPARE,
    ACT_BISECT_REPORT,
    BisectAfterFixInput,
    BisectAfterFixResult,
    BisectAllCppProbeBenchInput,
    BisectAllCppProbeBenchResult,
    BisectAllCppProbeBuildInput,
    BisectAllCppProbeBuildResult,
    BisectBaselineInput,
    BisectBaselineResult,
    BisectBatchBenchClassifyInput,
    BisectBatchBenchClassifyResult,
    BisectBatchBuildInput,
    BisectBatchBuildResult,
    BisectEnsureOriginInput,
    BisectEnsureOriginResult,
    BisectFinalProbeInput,
    BisectFinalProbeResult,
    BisectPrepareInput,
    BisectPrepareResult,
    BisectReportInput,
    BisectReportResult,
)
from .ctx_shim import CtxShim, WorkflowConfig
from .unit import UnitHandle, _activity_meta, run_unit, src_tree_hash

_MAX_DETAIL_LEN = 2000


# ── Helpers ──────────────────────────────────────────────────────────────

def _resolve_repo_root(repo_root: str) -> Path:
    return Path(repo_root).resolve() if repo_root else edd_config.PROJECT_ROOT


def _resolve_db_path(db_path: str, ctx: Any) -> Path:
    if db_path:
        return Path(db_path).resolve()
    return store_mod.db_path_for_artifact(ctx.state_path)


def _origin_fingerprint(config_path: str, mode: str) -> str:
    """Deterministic fingerprint for the pure-Fortran origin (independent of ``src/``)."""
    h = hashlib.sha256()
    h.update(b'builder_policy=v2-align-default-opt\0')
    h.update(f'mode={mode}\0'.encode('utf-8'))
    if config_path:
        p = Path(config_path)
        h.update(f'cfg={p.name}\0'.encode('utf-8'))
        try:
            h.update(p.read_bytes())
        except OSError:
            pass
    return h.hexdigest()[:16]


def _align_batch_meta(
    batch_queue: list[Any],
    raw_meta: list[Any] | None,
) -> list[dict[str, Any]]:
    """Return a ``batch_meta`` list aligned 1:1 with *batch_queue*."""
    n = len(batch_queue)
    items = list(raw_meta or ())
    aligned = [
        dict(items[i]) if i < len(items) and isinstance(items[i], dict) else {}
        for i in range(n)
    ]
    return aligned


def _ensure_batch_meta(ctx: Any) -> list[dict[str, Any]]:
    """Normalize ``ctx.batch_meta`` to match ``len(ctx.batch_queue)``."""
    bq = list(getattr(ctx, 'batch_queue', None) or ())
    bm = _align_batch_meta(bq, getattr(ctx, 'batch_meta', None))
    ctx.batch_meta = bm
    return bm


def _peek_batch_meta(ctx: Any) -> dict[str, Any]:
    """Peek top metadata dict aligned with ``ctx.batch_queue[-1]``."""
    bm = _ensure_batch_meta(ctx)
    return dict(bm[-1]) if bm else {}


def _hydrate_bisect_state(ctx: Any, state: dict[str, Any] | None) -> None:
    """Attach persisted bisect DFS fields from ``Store.bisect`` onto *ctx*."""
    if state is None:
        ctx.clean = set()
        ctx.suspect = []
        ctx.bad = set()
        ctx.pending = []
        ctx.batch_queue = []
        ctx.batch_meta = []
        ctx.layer_queue = []
        ctx.timeout_retried = set()
        ctx.cur_converted = None
        ctx.bisect_log_seq = 0
        ctx.all_cpp_probe_passed = False
        return
    ctx.clean = set(state.get('clean') or ())
    ctx.suspect = list(state.get('suspect') or ())
    ctx.bad = set(state.get('bad') or ())
    ctx.pending = list(state.get('pending') or ())
    ctx.batch_queue = list(state.get('batch_queue') or ())
    ctx.batch_meta = _align_batch_meta(ctx.batch_queue, state.get('batch_meta'))
    ctx.layer_queue = list(state.get('layer_queue') or ())
    ctx.timeout_retried = set(state.get('timeout_retried') or ())
    cur_conv = state.get('cur_converted', None)
    ctx.cur_converted = None if cur_conv is None else set(cur_conv)
    ctx.bisect_log_seq = int(state.get('bisect_log_seq', 0))
    ctx.all_cpp_probe_passed = bool(state.get('all_cpp_probe_passed', False))


def _extract_bisect_state(ctx: Any) -> dict[str, Any]:
    """Snapshot bisect DFS fields from *ctx* for ``Store.bisect.save``."""
    bq = list(getattr(ctx, 'batch_queue', []) or ())
    return {
        'clean': set(getattr(ctx, 'clean', set()) or ()),
        'suspect': list(getattr(ctx, 'suspect', []) or ()),
        'bad': set(getattr(ctx, 'bad', set()) or ()),
        'pending': list(getattr(ctx, 'pending', []) or ()),
        'batch_queue': bq,
        'batch_meta': _align_batch_meta(bq, getattr(ctx, 'batch_meta', None)),
        'layer_queue': list(getattr(ctx, 'layer_queue', []) or ()),
        'timeout_retried': set(getattr(ctx, 'timeout_retried', set()) or ()),
        'cur_converted': getattr(ctx, 'cur_converted', None),
        'bisect_log_seq': int(getattr(ctx, 'bisect_log_seq', 0)),
        'all_cpp_probe_passed': bool(getattr(ctx, 'all_cpp_probe_passed', False)),
    }


def _persist_bisect_state(store: store_mod.Store, corpus: str, ctx: Any) -> None:
    store.bisect.save(corpus, _extract_bisect_state(ctx))


def _ensure_deps_and_line_counts(ctx: Any) -> None:
    """Reconstruct ``ctx.deps`` and ``ctx.stem_line_counts`` from ``parse.json`` (C7)."""
    if getattr(ctx, 'deps', None) is not None and getattr(ctx, 'stem_line_counts', None):
        return
    try:
        all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
        ctx.stem_line_counts = bisect_mods._build_line_counts(
            all_sources, stem_to_subdir
        )
    except Exception:
        # Fallback if parse.json is absent in synthetic fixtures.
        pass


def _build_ctx(
    *,
    config_path: str,
    repo_root: str,
    db_path: str,
    corpus: str,
    mode: str = 'release',
    strategy: str = 'overwrite',
    jobs: int = 16,
    agent: str = '',
    fix: bool = False,
    resume: bool = False,
    all_cpp: bool = False,
    target: list[str] | None = None,
    batch_size: int = 3,
    dry_run: bool = False,
    resolve_plan: bool = True,
    load_deps: bool = False,
    load_bisect_state: bool = True,
) -> tuple[Any, str, Path]:
    """Reconstruct an ``EddContext`` via ``CtxShim`` and hydrate ``bisect_state``."""
    resolved_corpus = _resolve_corpus(corpus, config_path)
    wf_cfg = WorkflowConfig(
        config_path=config_path,
        repo_root=repo_root,
        db_path=db_path,
        corpus=resolved_corpus,
        mode=mode,
        strategy=strategy,
        agent=agent,
        dry_run=dry_run,
        fix=fix,
        jobs=jobs,
        extra_args={
            'resume': resume,
            'all_cpp': all_cpp,
            'target': list(target) if target is not None else ['PASS'],
            'batches': int(batch_size),
        },
    )
    ctx = CtxShim.from_config(
        wf_cfg,
        resolve_plan=resolve_plan,
        load_deps=False,
    )
    ctx.bisect_log_dir = ctx.target_dir / bisect_mods.LOG_DIR
    db_p = _resolve_db_path(db_path, ctx)

    if load_deps:
        _ensure_deps_and_line_counts(ctx)

    if load_bisect_state:
        with store_mod.Store(db_p) as s:
            _hydrate_bisect_state(ctx, s.bisect.load(resolved_corpus))

    return ctx, resolved_corpus, db_p


def _build_mixed_only(
    ctx: Any,
    *,
    clean: bool = False,
    prev_converted: set[str] | None = None,
    incremental_override: bool | None = None,
) -> tuple[bool, str]:
    """Compile the mixed Fortran/C++ tree without running benchmarks."""
    reconcile_mod.ensure_current(ctx)
    builder = ctx.builder
    state = {'stem_status': ctx.stem_status}
    build_mod._purge_stale_module_files(ctx)
    incremental = (not clean) and (
        incremental_override if incremental_override is not None else ctx.incr
    )
    ok, build_output = builder._build_mixed(
        ctx.build_curr,
        state,
        ctx.args.jobs,
        ctx.fflags,
        ctx.cxxflags,
        clean=clean,
        incremental=incremental,
        cpp_candidates_dir=ctx.cpp_candidates,
        prev_converted=prev_converted,
    )
    if ok:
        log.action(f'build OK — {ctx.build_curr.name}', action=Action.OK)
        exe_path = ctx.build_curr / 'bin' / builder.BINARY_NAME
        log.action(
            f'build hash: {build_mod._binary_hash(exe_path)}',
            action=Action.INFO,
        )
    return bool(ok), str(build_output or '')


def _extract_failed_test_names(fail_details: str) -> list[str]:
    """Parse failed test case names from ``extract_fail_details`` summary text.

    Lines look like ``FAIL AWT_YFree_WTurb (reported ***Failed) (298.2s)`` or
    ``TIMEOUT case_x (300.1s)`` joined by ``'; '``.  Synthetic summary ids
    (``'suite'``) and generic ``'DIFF'`` markers are excluded so callers never
    pass an un-discoverable name to ``ctest -R``.
    """
    names: list[str] = []
    seen: set[str] = set()
    for part in (fail_details or '').split(';'):
        tokens = part.strip().split()
        if len(tokens) < 2:
            continue
        verb, name = tokens[0], tokens[1]
        if verb not in ('FAIL', 'CRASHED', 'TIMEOUT', 'SLOW'):
            continue
        if not name or name == 'suite' or name.startswith('('):
            continue
        if name not in seen:
            seen.add(name)
            names.append(name)
    return names


def _rebuild_remaining_layer_queue(ctx: Any) -> list[tuple[int, list[str]]]:
    """Rebuild ``layer_queue`` excluding stems already clean, bad, or queued in ``batch_queue``."""
    queued = {k for b, _, _ in (getattr(ctx, 'batch_queue', None) or ()) for k in b}
    done = set(getattr(ctx, 'clean', set()) or ()) | set(getattr(ctx, 'bad', set()) or ())
    skip = queued | done
    rebuilt: list[tuple[int, list[str]]] = []
    for li, ks in bisect_mods._build_layer_queue(ctx):
        rem = [k for k in ks if k not in skip]
        if rem:
            rebuilt.append((li, rem))
    return rebuilt


def _run_bench_only(
    ctx: Any,
    *,
    keep_going: bool = False,
    only: list[str] | None = None,
    record_metrics: bool = True,
) -> tuple[str, str, float]:
    """Run the benchmark suite on the already-built ``ctx.build_curr``."""
    bench_start = time.monotonic()
    kwargs: dict[str, Any] = {
        'cfg': ctx.cfg,
        'origin_dir': ctx.origin_dir,
        'keep_going': keep_going,
        'build_dir': ctx.build_curr,
    }
    if only is not None:
        kwargs['only'] = list(only)
    bench_output, bench_ok = bench.run_benchmark_suite(None, **kwargs)
    bench_elapsed = time.monotonic() - bench_start
    fail_details = bench.extract_fail_details(bench_output, bench_ok)
    bench_cpu = bench.parse_total_cpu(bench_output, ctx.cfg)
    time_s = bench_cpu if bench_cpu is not None else bench_elapsed
    suffix = ' (cpu)' if bench_cpu is not None else ' (wall)'
    scope_tag = f' [focus:{len(only)}]' if only else ''
    if bench_ok and not fail_details:
        log.action(f'benchmark{scope_tag} OK — {time_s:.3f}s{suffix}', action=Action.OK)
    else:
        log.action(
            f'benchmark{scope_tag} FAIL — {time_s:.3f}s{suffix} '
            f'({fail_details or "DIFF (unknown)"})',
            action=Action.FAIL,
        )
    db_p = getattr(ctx, 'db_path', None)
    if db_p is not None and record_metrics:
        stem_map = getattr(ctx, 'stem_status', {}) or {}
        n_total = len(stem_map)
        n_cpp = sum(
            1 for v in stem_map.values()
            if v in (st.STATE_PASS, st.STATE_WIP)
        )
        side = 'cpp' if (n_total > 0 and n_cpp == n_total) else 'mixed'
        corpus_name = getattr(ctx, 'corpus_name', '') or Path(ctx.target_dir).name
        bench_metrics.record_bench_run(
            db_p,
            corpus=corpus_name,
            stage='bisect',
            side=side,
            ok=bool(bench_ok and not fail_details),
            bench_out=str(bench_output or ''),
            build_dir=ctx.build_curr,
            wall_seconds=float(bench_elapsed),
            repo_root=getattr(ctx, 'root', None),
            n_cpp_stems=n_cpp,
            n_total_stems=n_total,
        )
    return str(bench_output or ''), str(fail_details or ''), float(bench_elapsed)


# ── Unit 1: u_bisect_ensure_origin ───────────────────────────────────────

@activity.defn(name=ACT_BISECT_ENSURE_ORIGIN)
def u_bisect_ensure_origin(
    inp: BisectEnsureOriginInput,
) -> BisectEnsureOriginResult:
    """Pure-Fortran reference build (keyed by ``origin_fingerprint``, not ``src/``)."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        jobs=inp.jobs,
        dry_run=inp.dry_run,
        resolve_plan=False,
        load_deps=False,
        load_bisect_state=False,
    )
    origin_fp = _origin_fingerprint(inp.config_path, inp.mode)
    unit_key = f'bisect:origin:{corpus}:{origin_fp}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'ensure_origin', 'corpus': corpus})
        if inp.dry_run:
            return {'ok': True, 'origin_fingerprint': origin_fp, 'reason': 'dry_run'}
        t0 = time.monotonic()
        sig = bisect_mods.bisect_ensure_origin(ctx)
        wall_s = time.monotonic() - t0
        ok = sig == NEXT
        handle.store.corpus.set_origin(corpus, origin_fp, ok)
        bench_metrics.record_bench_run(
            db_p,
            corpus=corpus,
            stage='origin',
            side='fortran',
            ok=ok,
            build_dir=ctx.origin_dir,
            wall_seconds=wall_s,
            repo_root=_resolve_repo_root(inp.repo_root),
            unit_key=unit_key,
        )
        return {
            'ok': ok,
            'origin_fingerprint': origin_fp,
            'reason': '' if ok else 'origin build/benchmark failed',
        }

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_ENSURE_ORIGIN,
        db_path=db_p,
        repo_root=_resolve_repo_root(inp.repo_root),
        corpus=corpus,
        stage='setup',
    )
    data = res.data
    return BisectEnsureOriginResult(
        ok=bool(data.get('ok', False)),
        origin_fingerprint=str(data.get('origin_fingerprint', origin_fp)),
        reason=str(data.get('reason', '')),
        skipped=res.skipped,
    )


# ── Unit 2: u_bisect_prepare ─────────────────────────────────────────────

def _max_fix_round_for_corpus(store_obj: store_mod.Store, corpus: str) -> int:
    """Return max numeric trailing ``:<round>`` from prior ``fix_begin`` units."""
    rows = store_obj.conn.execute(
        "SELECT unit_key FROM units WHERE corpus = ? AND kind = 'fix_begin'",
        (corpus,),
    ).fetchall()
    best = 0
    for r in rows:
        uk = str(r['unit_key'] or '')
        tail = uk.rsplit(':', 1)[-1]
        if tail.isdigit():
            best = max(best, int(tail))
    return best


@activity.defn(name=ACT_BISECT_PREPARE)
def u_bisect_prepare(inp: BisectPrepareInput) -> BisectPrepareResult:
    """Initialize or resume ``bisect_state`` in ``Store.bisect``."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        agent=inp.agent,
        fix=inp.fix,
        resume=inp.resume,
        all_cpp=inp.all_cpp,
        target=inp.target,
        batch_size=inp.batch_size,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=False,
        load_bisect_state=False,
    )

    with store_mod.Store(db_p) as s:
        existing_bisect = s.bisect.load(corpus) if inp.resume else None

        if inp.resume and existing_bisect is not None:
            # Validate --target compatibility on resume (mirror bisect_prepare).
            if inp.target and bisect_mods._normalize_states(inp.target) != {st.STATE_PASS}:
                return BisectPrepareResult(
                    ok=False,
                    has_work=False,
                    resume_mode=True,
                    reason='--resume ignores non-default --target',
                )
            _hydrate_bisect_state(ctx, existing_bisect)
            ctx.bad -= ctx.clean
            requeued_bad = [
                k for k in sorted(ctx.bad)
                if k not in ctx.clean and ctx.stem_status.get(k) != st.STATE_F2C_FAIL
            ]
            if requeued_bad:
                for k in requeued_bad:
                    ctx.bad.discard(k)
                    if k not in ctx.suspect:
                        ctx.suspect.append(k)
                log.action(
                    f'reconciled {len(requeued_bad)} stale bad stem(s) back to suspect '
                    f'(status != F2C_FAIL): {", ".join(requeued_bad[:5])}',
                    action=Action.INFO,
                )
            # Force clean first build on resume against potentially partial .o files,
            # while preserving exact batch_queue / layer_queue so completed batches
            # are never re-run.
            ctx.cur_converted = None
            _ensure_deps_and_line_counts(ctx)
            queued = {k for b, _, _ in ctx.batch_queue for k in b} | {
                k for _, keys in ctx.layer_queue for k in keys
            }
            unresolved_suspects = [
                k for k in ctx.suspect if k not in ctx.clean and k not in ctx.bad
            ]
            if any(k not in queued for k in unresolved_suspects) or (
                not ctx.batch_queue and not ctx.layer_queue and ctx.suspect
            ):
                ctx.batch_queue = []
                ctx.batch_meta = []
                ctx.layer_queue = bisect_mods._build_layer_queue(ctx)
            _persist_bisect_state(s, corpus, ctx)
            return BisectPrepareResult(
                ok=True,
                has_work=bisect_mods.bisect_has_batch(ctx),
                resume_mode=True,
                suspect_count=len(ctx.suspect),
                initial_fix_round=_max_fix_round_for_corpus(s, corpus),
            )

        if inp.embedded_in_edd:
            loaded = st.load_state(ctx.state_path)
            if loaded:
                ctx.stem_status = loaded
            try:
                all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
            except ValueError as exc:
                log.action(f'module dependency analysis failed: {exc}', action=Action.ERROR)
                return BisectPrepareResult(
                    ok=False,
                    has_work=False,
                    resume_mode=False,
                    reason=str(exc),
                )
            added_new = False
            for src in all_sources:
                key = f'{stem_to_subdir[src]}/{src.name}'
                if key not in ctx.stem_status:
                    ctx.stem_status[key] = st.STATE_TODO
                    added_new = True
            if added_new:
                try:
                    all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
                except ValueError as exc:
                    log.action(f'module dependency analysis failed: {exc}', action=Action.ERROR)
                    return BisectPrepareResult(
                        ok=False,
                        has_work=False,
                        resume_mode=False,
                        reason=str(exc),
                    )
            ctx.stem_line_counts = bisect_mods._build_line_counts(all_sources, stem_to_subdir)
            ctx.bisect_log_dir = ctx.target_dir / bisect_mods.LOG_DIR
            if inp.resume:
                ctx.clean = {
                    k for k, v in ctx.stem_status.items()
                    if v == st.STATE_PASS
                }
                ctx.suspect = [
                    k for k, v in ctx.stem_status.items()
                    if k not in ctx.clean and v != st.STATE_F2C_FAIL
                ]
            else:
                ctx.clean = set()
                ctx.suspect = [
                    k for k, v in ctx.stem_status.items()
                    if v != st.STATE_F2C_FAIL
                ]
            ctx.bad = set()
            ctx.bisect_log_seq = 0
            ctx.pending = []
            ctx.all_cpp_probe_passed = False
            ctx.batch_queue = []
            ctx.batch_meta = []
            ctx.timeout_retried = set()
            ctx.layer_queue = bisect_mods._build_layer_queue(ctx)
            if ctx.bisect_log_dir.exists():
                shutil.rmtree(ctx.bisect_log_dir)
            (ctx.target_dir / bisect_mods.CKPT_NAME).unlink(missing_ok=True)
            bisect_mods._save_state(ctx)
            _persist_bisect_state(s, corpus, ctx)
            return BisectPrepareResult(
                ok=True,
                has_work=bisect_mods.bisect_has_batch(ctx),
                resume_mode=False,
                suspect_count=len(ctx.suspect),
                initial_fix_round=_max_fix_round_for_corpus(s, corpus),
            )

        # Fresh start (or legacy --resume from bisect_ckpt.json when DB has no row)
        sig = bisect_mods.bisect_prepare(ctx)
        if sig == AGENT_FAILED:
            return BisectPrepareResult(
                ok=False,
                has_work=False,
                resume_mode=False,
                agent_failed=True,
                reason='agent failed during bisect_prepare',
            )
        if sig == ABORT:
            return BisectPrepareResult(
                ok=False,
                has_work=False,
                resume_mode=bool(inp.resume),
                reason='bisect_prepare aborted',
            )

        _persist_bisect_state(s, corpus, ctx)
        resumed_from_ckpt = bool(inp.resume and len(ctx.clean) > 0)
        return BisectPrepareResult(
            ok=True,
            has_work=bisect_mods.bisect_has_batch(ctx),
            resume_mode=resumed_from_ckpt,
            suspect_count=len(ctx.suspect),
            initial_fix_round=_max_fix_round_for_corpus(s, corpus),
        )


# ── Unit 3: u_bisect_all_cpp_probe_build ─────────────────────────────────

@activity.defn(name=ACT_BISECT_ALL_CPP_PROBE_BUILD)
def u_bisect_all_cpp_probe_build(
    inp: BisectAllCppProbeBuildInput,
) -> BisectAllCppProbeBuildResult:
    """Build all-C++ probe binary (keyed by ``src_tree_hash``)."""
    if not inp.all_cpp:
        return BisectAllCppProbeBuildResult(applicable=False, build_ok=True)

    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        all_cpp=True,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
        load_bisect_state=True,
    )
    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = f'bisect:allcpp_build:{corpus}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'all_cpp_probe_build', 'corpus': corpus})
        saved_status = dict(ctx.stem_status)
        if inp.dry_run:
            ok, build_output = True, ''
        else:
            for k in ctx.stem_status:
                ctx.stem_status[k] = st.STATE_PASS
            try:
                ok, build_output = _build_mixed_only(
                    ctx,
                    clean=False,
                    prev_converted=None,
                    incremental_override=False,
                )
            finally:
                ctx.stem_status = saved_status

        ctx.cur_converted = set(saved_status)
        ctx.bisect_log_seq += 1
        log_path = ctx.bisect_log_dir / f'{ctx.bisect_log_seq:03d}_all_cpp.log'
        log.write_log(log_path, build_output)
        _persist_bisect_state(handle.store, corpus, ctx)
        return {
            'applicable': True,
            'build_ok': ok,
            'fail_details': '' if ok else 'all-C++ build failed',
            'log_seq': ctx.bisect_log_seq,
            'log_path': str(log_path),
        }

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_ALL_CPP_PROBE_BUILD,
        db_path=db_p,
        repo_root=root,
        corpus=corpus,
        stage='runtime' if inp.embedded_in_edd else 'build',
        parent_workflow_id=inp.parent_workflow_id,
    )
    d = res.data
    return BisectAllCppProbeBuildResult(
        applicable=bool(d.get('applicable', True)),
        build_ok=bool(d.get('build_ok', False)),
        fail_details=str(d.get('fail_details', '')),
        log_seq=int(d.get('log_seq', 0)),
        log_path=str(d.get('log_path', '')),
        skipped=res.skipped,
    )


# ── Unit 4: u_bisect_all_cpp_probe_bench ─────────────────────────────────

@activity.defn(name=ACT_BISECT_ALL_CPP_PROBE_BENCH)
def u_bisect_all_cpp_probe_bench(
    inp: BisectAllCppProbeBenchInput,
) -> BisectAllCppProbeBenchResult:
    """Benchmark all-C++ probe binary and update ``bisect_state``."""
    if not inp.all_cpp:
        return BisectAllCppProbeBenchResult(applicable=False)

    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        all_cpp=True,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=False,
        load_bisect_state=True,
    )
    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = f'bisect:allcpp_bench:{corpus}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'all_cpp_probe_bench', 'corpus': corpus})
        log_path = Path(inp.log_path) if inp.log_path else None
        build_output = ''
        if log_path is not None and log_path.is_file():
            build_output = log_path.read_text(encoding='utf-8', errors='replace')

        if inp.dry_run:
            full_output = build_output
            fail_details = inp.fail_details
            bc = count.BenchCounts(crash=0, timeout=0, diff=0)
            passed = bool(inp.build_ok) and not fail_details
        else:
            if inp.build_ok:
                bench_output, fail_details, _elapsed = _run_bench_only(
                    ctx, keep_going=False
                )
                full_output = (build_output + '\n' + bench_output) if build_output else bench_output
                if log_path is not None:
                    log.write_log(log_path, full_output)
            else:
                full_output = build_output
                fail_details = inp.fail_details

            bc = count.BenchCounts.parse(full_output)
            passed = (
                inp.build_ok
                and bc.crash == 0
                and bc.timeout == 0
                and bc.diff == 0
                and not fail_details
            )
        if passed:
            ctx.clean = set(ctx.stem_status)
            ctx.suspect = []
            ctx.bad = set()
            ctx.batch_queue = []
            ctx.batch_meta = []
            ctx.layer_queue = []
            ctx.all_cpp_probe_passed = True
            for key in ctx.stem_status:
                ctx.stem_status[key] = st.STATE_PASS
            bisect_mods._save_state(ctx)
            bisect_mods._emit_event(ctx, {'type': 'probe', 'outcome': 'clean'})
            log.action(
                f'All {len(ctx.clean)} stems PASS as C++ — nothing to bisect',
                action=Action.OK,
            )
        else:
            bisect_mods._emit_event(
                ctx,
                {
                    'type': 'probe',
                    'outcome': 'fail',
                    'diff': bc.diff,
                    'crash': bc.crash,
                    'timeout': bc.timeout,
                },
            )
            log.action(
                f'Full C++ has failures ({bc.diff} diff, {bc.crash} crash, '
                f'{bc.timeout} timeout) — bisecting all {len(ctx.suspect)} stems',
                action=Action.WARN,
            )
        _persist_bisect_state(handle.store, corpus, ctx)
        return {
            'applicable': True,
            'passed': passed,
            'all_cpp_probe_passed': bool(ctx.all_cpp_probe_passed),
            'clean_count': len(ctx.clean),
            'suspect_count': len(ctx.suspect),
        }

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_ALL_CPP_PROBE_BENCH,
        db_path=db_p,
        repo_root=root,
        corpus=corpus,
        stage='runtime',
        parent_workflow_id=inp.parent_workflow_id,
    )
    d = res.data
    return BisectAllCppProbeBenchResult(
        applicable=bool(d.get('applicable', True)),
        passed=bool(d.get('passed', False)),
        all_cpp_probe_passed=bool(d.get('all_cpp_probe_passed', False)),
        clean_count=int(d.get('clean_count', 0)),
        suspect_count=int(d.get('suspect_count', 0)),
        skipped=res.skipped,
    )


# ── Unit 5: u_bisect_baseline ────────────────────────────────────────────

@activity.defn(name=ACT_BISECT_BASELINE)
def u_bisect_baseline(inp: BisectBaselineInput) -> BisectBaselineResult:
    """Validate resumed clean set as one build+benchmark before splitting."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        resume=True,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
        load_bisect_state=True,
    )
    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = f'bisect:baseline:{corpus}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'bisect_baseline', 'corpus': corpus})
        if inp.dry_run:
            ok = True
        else:
            sig = bisect_mods.bisect_baseline(ctx)
            ok = sig == NEXT
        with store_mod.Store(db_p) as s:
            _persist_bisect_state(s, corpus, ctx)
        return asdict(
            BisectBaselineResult(
                ok=ok,
                clean_count=len(ctx.clean),
                log_path=str(getattr(ctx, 'log_path', '') or ''),
                reason='' if ok else 'baseline clean-set build/benchmark failed',
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_BASELINE,
        db_path=db_p,
        repo_root=root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
        parent_workflow_id=inp.parent_workflow_id,
    )
    payload = dict(res.data or {})
    return BisectBaselineResult(
        ok=bool(payload.get('ok', False)),
        clean_count=int(payload.get('clean_count', 0)),
        log_path=str(payload.get('log_path', '')),
        reason=str(payload.get('reason', '')),
    )


# ── Unit 6: u_bisect_batch_build ─────────────────────────────────────────

@activity.defn(name=ACT_BISECT_BATCH_BUILD)
def u_bisect_batch_build(inp: BisectBatchBuildInput) -> BisectBatchBuildResult:
    """Pop next batch (advancing ``layer_queue`` if needed) and compile mixed binary."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        batch_size=inp.batch_size,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
        load_bisect_state=True,
    )

    # Strip any already-clean/bad stems from queued batches before building
    # so resumed or rebuilt queues never waste a full bench on proven stems.
    bm = _ensure_batch_meta(ctx)
    done_stems = set(getattr(ctx, 'clean', ()) or ()) | set(getattr(ctx, 'bad', ()) or ())
    while ctx.batch_queue:
        top_batch, top_level, top_parent = ctx.batch_queue[-1]
        rem_batch = [k for k in top_batch if k not in done_stems]
        if not rem_batch:
            ctx.batch_queue.pop()
            if bm:
                bm.pop()
            continue
        if len(rem_batch) != len(top_batch):
            ctx.batch_queue[-1] = (rem_batch, top_level, top_parent)
        break

    if not ctx.batch_queue:
        bisect_mods.bisect_layer_start(ctx)

    if not ctx.batch_queue:
        with store_mod.Store(db_p) as s:
            _persist_bisect_state(s, corpus, ctx)
        return BisectBatchBuildResult(has_batch=False)

    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    next_seq = ctx.bisect_log_seq + 1
    unit_key = f'bisect:batch_build:{corpus}:{next_seq}:{src_hash}'

    # Peek (do not pop) so a crash or request_stop between build and
    # bench_classify never loses the batch; bench_classify pops it
    # atomically when persisting the classification.
    batch, level, parent_seq = ctx.batch_queue[-1]
    meta = _peek_batch_meta(ctx)
    batch_parent_uk = str(meta.get('parent_unit_key') or '')
    retest_anchor_uk = str(meta.get('retest_anchor_uk') or '')
    raw_layer = meta.get('layer')
    layer_idx = int(raw_layer) if raw_layer is not None else getattr(ctx, 'cur_layer', None)
    layer_total = int(meta.get('layer_total') or 0) or len(batch)
    slice_start = int(meta.get('slice_start') or 0) or 1
    slice_end = int(meta.get('slice_end') or 0) or (slice_start + len(batch) - 1)
    split_depth = int(meta.get('split_depth') or 0)
    is_retest = bool(meta.get('is_retest', False))
    focus_tests = [str(t) for t in (meta.get('focus_tests') or ()) if str(t)]

    # Cross-workflow --resume guard: never link a resumed batch to a parent unit
    # that belonged to a different Temporal workflow execution.
    effective_parent_uk = batch_parent_uk
    if batch_parent_uk:
        cur_wf_id = _activity_meta()[0]
        with store_mod.Store(db_p) as s:
            prow = s.conn.execute(
                'SELECT workflow_id FROM units WHERE unit_key = ? ORDER BY id DESC LIMIT 1',
                (batch_parent_uk,),
            ).fetchone()
        if prow is not None and str(prow['workflow_id'] or '') != cur_wf_id:
            effective_parent_uk = ''
            retest_anchor_uk = ''

    def _body(handle: UnitHandle) -> dict[str, Any]:
        ctx.batch = batch
        ctx.batch_level = level
        ctx.cur_layer = layer_idx
        ctx.cur_parent = parent_seq
        ctx.bisect_log_seq = next_seq
        ctx.cur_seq = next_seq
        batch_log = ctx.bisect_log_dir / f'{next_seq:03d}.log'

        handle.heartbeat({
            'phase': 'batch_build',
            'seq': next_seq,
            'parent_seq': parent_seq,
            'batch_size': len(batch),
            'level': level,
            'layer': layer_idx,
            'layer_total': layer_total,
            'slice_start': slice_start,
            'slice_end': slice_end,
            'split_depth': split_depth,
            'is_retest': is_retest,
            'batch': list(batch),
        })
        log.raw(f"  {'─' * 50}")
        log.action(
            f'batch ({len(batch)} stems | {level} level): '
            f'{batch[0]} .. {batch[-1]} — log {batch_log.name}',
            action=Action.BATCH,
        )

        ctx.prev_converted = getattr(ctx, 'cur_converted', None)
        ctx.cur_converted = set(ctx.clean) | set(batch)

        saved_status = dict(ctx.stem_status)
        if inp.dry_run:
            build_ok, build_output = True, ''
        else:
            for k in ctx.stem_status:
                ctx.stem_status[k] = st.STATE_TODO
            for k in ctx.clean | set(batch):
                if k in ctx.stem_status:
                    ctx.stem_status[k] = st.STATE_PASS
            try:
                build_ok, build_output = _build_mixed_only(
                    ctx,
                    clean=False,
                    prev_converted=ctx.prev_converted,
                    incremental_override=False,
                )
            finally:
                ctx.stem_status = saved_status

        log.write_log(batch_log, build_output)
        _persist_bisect_state(handle.store, corpus, ctx)
        return {
            'has_batch': True,
            'batch': list(batch),
            'batch_level': int(level),
            'cur_layer': layer_idx,
            'cur_seq': int(next_seq),
            'cur_parent': parent_seq,
            'build_ok': bool(build_ok),
            'fail_details': '',
            'log_path': str(batch_log),
            'unit_key': unit_key,
            'parent_unit_key': effective_parent_uk,
            'retest_anchor_uk': retest_anchor_uk,
            'layer_total': layer_total,
            'slice_start': slice_start,
            'slice_end': slice_end,
            'split_depth': split_depth,
            'is_retest': is_retest,
            'focus_tests': list(focus_tests),
        }

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_BATCH_BUILD,
        db_path=db_p,
        repo_root=root,
        corpus=corpus,
        stage='runtime',
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=effective_parent_uk,
    )
    d = res.data
    return BisectBatchBuildResult(
        has_batch=bool(d.get('has_batch', False)),
        batch=list(d.get('batch') or []),
        batch_level=int(d.get('batch_level', 0)),
        cur_layer=d.get('cur_layer', None),
        cur_seq=int(d.get('cur_seq', 0)),
        cur_parent=d.get('cur_parent', None),
        build_ok=bool(d.get('build_ok', False)),
        fail_details=str(d.get('fail_details', '')),
        log_path=str(d.get('log_path', '')),
        unit_key=str(d.get('unit_key') or unit_key),
        parent_unit_key=str(d.get('parent_unit_key') or effective_parent_uk),
        retest_anchor_uk=str(d.get('retest_anchor_uk') or retest_anchor_uk),
        layer_total=int(d.get('layer_total', layer_total) or 0),
        slice_start=int(d.get('slice_start', slice_start) or 0),
        slice_end=int(d.get('slice_end', slice_end) or 0),
        split_depth=int(d.get('split_depth', split_depth) or 0),
        is_retest=bool(d.get('is_retest', is_retest)),
        focus_tests=list(d.get('focus_tests') or focus_tests),
        skipped=res.skipped,
    )


# ── Unit 7: u_bisect_batch_bench_classify ────────────────────────────────

@activity.defn(name=ACT_BISECT_BATCH_BENCH_CLASSIFY)
def u_bisect_batch_bench_classify(
    inp: BisectBatchBenchClassifyInput,
) -> BisectBatchBenchClassifyResult:
    """Benchmark built batch, classify outcome, update ``Store.bisect``, or request ``FixWorkflow``."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        fix=inp.fix,
        batch_size=inp.batch_size,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
        load_bisect_state=True,
    )

    batch = list(inp.batch)
    ctx.batch = batch
    ctx.batch_level = inp.batch_level
    ctx.cur_layer = inp.cur_layer
    ctx.cur_seq = inp.cur_seq
    ctx.cur_parent = inp.cur_parent
    ctx.build_ok = inp.build_ok
    log_path = Path(inp.log_path) if inp.log_path else None
    ctx.log_path = log_path

    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = f'bisect:batch_bench:{corpus}:{inp.cur_seq}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'batch_bench', 'seq': inp.cur_seq, 'batch_size': len(batch)})
        build_output = ''
        if log_path is not None and log_path.is_file():
            build_output = log_path.read_text(encoding='utf-8', errors='replace')

        if inp.dry_run:
            ctx.output = build_output
            ctx.fail_details = inp.fail_details
            ctx.bench_elapsed = 0.0
            bc = count.BenchCounts(crash=0, timeout=0, diff=0)
            passed = bool(ctx.build_ok) and not ctx.fail_details
        else:
            if inp.build_ok:
                focus_tests = [str(t) for t in (inp.focus_tests or ()) if str(t)]
                focused_failed = False
                bench_output = ''
                fail_details = ''
                bench_elapsed = 0.0
                if focus_tests:
                    # Fast-prune: when bisecting a parent failure (or retesting
                    # a fix), check the known failing test(s) first.  If any
                    # still fails we can SPLIT/NEEDS_FIX immediately; if all
                    # pass we MUST run the full suite before promoting to PASS.
                    try:
                        f_out, f_fail, f_elapsed = _run_bench_only(
                            ctx,
                            keep_going=False,
                            only=focus_tests,
                            record_metrics=False,
                        )
                        f_bc = count.BenchCounts.parse(f_out)
                        f_passed = (
                            f_bc.crash == 0
                            and f_bc.timeout == 0
                            and f_bc.diff == 0
                            and not f_fail
                        )
                        if not f_passed:
                            focused_failed = True
                            bench_output = f_out
                            fail_details = f_fail
                            bench_elapsed = f_elapsed
                    except bench.PlanRunError:
                        # Unknown/synthetic test id — fall back to full suite.
                        focused_failed = False
                if not focused_failed:
                    bench_output, fail_details, bench_elapsed = _run_bench_only(
                        ctx, keep_going=False
                    )
                ctx.output = (build_output + '\n' + bench_output) if build_output else bench_output
                ctx.fail_details = fail_details
                ctx.bench_elapsed = bench_elapsed
                if log_path is not None:
                    log.write_log(log_path, ctx.output)
            else:
                ctx.output = build_output
                ctx.fail_details = inp.fail_details
                ctx.bench_elapsed = 0.0

            bc = count.BenchCounts.parse(ctx.output)
            passed = (
                ctx.build_ok
                and bc.crash == 0
                and bc.timeout == 0
                and bc.diff == 0
                and not ctx.fail_details
            )

        def _batch_event(outcome: str, **extra: Any) -> dict[str, Any]:
            ev: dict[str, Any] = {
                'type': 'batch',
                'seq': inp.cur_seq,
                'layer': inp.cur_layer,
                'level': inp.batch_level,
                'parent': inp.cur_parent,
                'stems': sorted(batch),
                'outcome': outcome,
            }
            ev.update(extra)
            return ev

        with store_mod.Store(db_p) as s:
            bm = _ensure_batch_meta(ctx)
            popped_meta: dict[str, Any] = {}
            # Pop the peeked batch now that we are committing its classification.
            if ctx.batch_queue and list(ctx.batch_queue[-1][0]) == batch:
                ctx.batch_queue.pop()
                if bm:
                    popped_meta = bm.pop()
            cur_meta: dict[str, Any] = {
                'parent_unit_key': inp.batch_parent_unit_key or str(popped_meta.get('parent_unit_key') or ''),
                'retest_anchor_uk': inp.retest_anchor_uk or str(popped_meta.get('retest_anchor_uk') or ''),
                'layer': inp.cur_layer if inp.cur_layer is not None else popped_meta.get('layer'),
                'layer_total': int(inp.layer_total or popped_meta.get('layer_total') or len(batch)),
                'slice_start': int(inp.slice_start or popped_meta.get('slice_start') or 1),
                'slice_end': int(
                    inp.slice_end
                    or popped_meta.get('slice_end')
                    or ((int(inp.slice_start or popped_meta.get('slice_start') or 1)) + len(batch) - 1)
                ),
                'split_depth': int(inp.split_depth if inp.split_depth else (popped_meta.get('split_depth') or 0)),
                'is_retest': bool(inp.is_retest or popped_meta.get('is_retest', False)),
            }

            # 1. Pure-TIMEOUT retry guard (retry once before splitting / blaming)
            timeout_only = (
                ctx.build_ok
                and bc.crash == 0
                and bc.diff == 0
                and bc.timeout > 0
                and ctx.fail_details
                and all(
                    line.startswith(('TIMEOUT', 'SLOW'))
                    for line in ctx.fail_details.split('; ')
                )
            )
            retry_key = (tuple(sorted(batch)), inp.batch_level)
            if timeout_only and retry_key not in ctx.timeout_retried:
                ctx.timeout_retried.add(retry_key)
                ctx.batch_queue.append((batch, inp.batch_level, inp.cur_parent))
                bm.append(dict(cur_meta))
                bisect_mods._emit_event(ctx, _batch_event('timeout_retry'))
                log.action(
                    f'— {len(batch)} stems failed by TIMEOUT only — retrying once '
                    f'to rule out timing variance',
                    action=Action.WARN,
                )
                _persist_bisect_state(s, corpus, ctx)
                return asdict(
                    BisectBatchBenchClassifyResult(
                        outcome='TIMEOUT_RETRY',
                        ok=True,
                        log_path=inp.log_path,
                        has_more=bisect_mods.bisect_has_batch(ctx),
                        clean_count=len(ctx.clean),
                        suspect_count=len(ctx.suspect),
                        bad_count=len(ctx.bad),
                    )
                )

            # 2. Global build failure guard (not bisectable)
            if not ctx.build_ok:
                global_error = bisect_mods._global_build_failure(ctx, batch)
                if global_error:
                    bisect_mods._emit_event(
                        ctx,
                        _batch_event('global_failure', detail=global_error[:400]),
                    )
                    log.action(
                        f'build failed for a reason that names none of this batch\'s '
                        f'{len(batch)} stem(s) — not bisectable: {global_error[:200]}',
                        action=Action.ERROR,
                    )
                    ctx.batch_queue.append((batch, inp.batch_level, inp.cur_parent))
                    bm.append(dict(cur_meta))
                    _persist_bisect_state(s, corpus, ctx)
                    return asdict(
                        BisectBatchBenchClassifyResult(
                            outcome='GLOBAL_FAIL',
                            ok=False,
                            global_fail=True,
                            fail_details=global_error[:_MAX_DETAIL_LEN],
                            log_path=inp.log_path,
                            has_more=bisect_mods.bisect_has_batch(ctx),
                            clean_count=len(ctx.clean),
                            suspect_count=len(ctx.suspect),
                            bad_count=len(ctx.bad),
                            reason=global_error[:_MAX_DETAIL_LEN],
                        )
                    )

            # 3. PASS -> verify C++ compilation (anti-false-clean), promote to clean
            if passed:
                if not inp.dry_run and not bisect_mods._batch_stems_verified(ctx, batch):
                    missing = [
                        k for k in batch
                        if not bisect_mods._batch_stems_verified(ctx, [k])
                    ]
                    msg = (
                        f'batch judged clean but {len(missing)} stem(s) have no '
                        f'.cpp build artifact: {", ".join(missing[:5])}'
                    )
                    log.action(msg, action=Action.ERROR)
                    ctx.batch_queue.append((batch, inp.batch_level, inp.cur_parent))
                    bm.append(dict(cur_meta))
                    _persist_bisect_state(s, corpus, ctx)
                    return asdict(
                        BisectBatchBenchClassifyResult(
                            outcome='FALSE_CLEAN',
                            ok=False,
                            global_fail=True,
                            fail_details=msg[:_MAX_DETAIL_LEN],
                            log_path=inp.log_path,
                            has_more=bisect_mods.bisect_has_batch(ctx),
                            clean_count=len(ctx.clean),
                            suspect_count=len(ctx.suspect),
                            bad_count=len(ctx.bad),
                            reason=msg[:_MAX_DETAIL_LEN],
                        )
                    )

                batch_set = set(batch)
                ctx.clean |= batch_set
                ctx.suspect = [k for k in ctx.suspect if k not in batch_set]
                for key in batch:
                    ctx.stem_status[key] = st.STATE_PASS
                bisect_mods._save_state(ctx)
                bisect_mods._emit_event(ctx, _batch_event('clean'))
                log.action(
                    log.color(
                        f'— {len(batch)} stems → clean '
                        f'(clean={len(ctx.clean)}, suspect={len(ctx.suspect)})',
                        'green',
                    ),
                    action=Action.OK,
                )
                _persist_bisect_state(s, corpus, ctx)
                return asdict(
                    BisectBatchBenchClassifyResult(
                        outcome='PASS',
                        ok=True,
                        log_path=inp.log_path,
                        has_more=bisect_mods.bisect_has_batch(ctx),
                        clean_count=len(ctx.clean),
                        suspect_count=len(ctx.suspect),
                        bad_count=len(ctx.bad),
                    )
                )

            # 4. Single-stem failure -> either request FixWorkflow (C6) or fallback to Fortran
            if len(batch) == 1:
                key = batch[0]
                stem = Path(key.split('/', 1)[1]).stem if '/' in key else Path(key).stem
                status = decision.classify(ctx.build_ok, ctx.fail_details, bc)
                if inp.fix and status in ctx.tuning.fix_trigger_states:
                    log.action(
                        f'{key} confirmed bad ({status}) — handing off to FixWorkflow',
                        action=Action.AGENT,
                    )
                    _persist_bisect_state(s, corpus, ctx)
                    return asdict(
                        BisectBatchBenchClassifyResult(
                            outcome='NEEDS_FIX',
                            ok=True,
                            needs_fix=True,
                            key=key,
                            stem=stem,
                            fail_status=status,
                            fail_details=(ctx.fail_details or status)[:_MAX_DETAIL_LEN],
                            log_path=inp.log_path,
                            has_more=bisect_mods.bisect_has_batch(ctx),
                            clean_count=len(ctx.clean),
                            suspect_count=len(ctx.suspect),
                            bad_count=len(ctx.bad),
                        )
                    )

                # Not in fix target -> fallback to Fortran
                bisect_mods._fallback_to_fortran(ctx, key)
                ctx.bad |= {key}
                ctx.suspect = [k for k in ctx.suspect if k != key]
                ctx.stem_status[key] = st.STATE_F2C_FAIL
                bisect_mods._save_state(ctx)
                bisect_mods._emit_event(
                    ctx,
                    _batch_event(
                        'fallback', detail='not in fix target — fallback to Fortran'
                    ),
                )
                log.action(
                    f'{key} not in fix target — fallback to Fortran '
                    f'(bad={len(ctx.bad)}, suspect={len(ctx.suspect)})',
                    action=Action.WARN,
                )
                _persist_bisect_state(s, corpus, ctx)
                return asdict(
                    BisectBatchBenchClassifyResult(
                        outcome='FALLBACK',
                        ok=True,
                        key=key,
                        stem=stem,
                        fail_status=status,
                        fail_details=(ctx.fail_details or status)[:_MAX_DETAIL_LEN],
                        log_path=inp.log_path,
                        has_more=bisect_mods.bisect_has_batch(ctx),
                        clean_count=len(ctx.clean),
                        suspect_count=len(ctx.suspect),
                        bad_count=len(ctx.bad),
                    )
                )

            # 5. Multi-stem failure -> depth-first split
            sub_batches = bisect_mods._split(batch, inp.batch_size)
            pos = int(cur_meta['slice_start'])
            child_depth = int(cur_meta['split_depth']) + 1
            layer_idx = cur_meta['layer']
            layer_total = int(cur_meta['layer_total'])
            child_focus = _extract_failed_test_names(ctx.fail_details)
            child_meta_forward: list[dict[str, Any]] = []
            for sb in sub_batches:
                lo = pos
                hi = pos + len(sb) - 1
                pos = hi + 1
                child_meta_forward.append({
                    'parent_unit_key': inp.build_unit_key,
                    'retest_anchor_uk': '',
                    'layer': layer_idx,
                    'layer_total': layer_total,
                    'slice_start': lo,
                    'slice_end': hi,
                    'split_depth': child_depth,
                    'is_retest': False,
                    'focus_tests': list(child_focus),
                })
            ctx.batch_queue.extend(
                (sb, inp.batch_level + 1, inp.cur_seq)
                for sb in reversed(sub_batches)
            )
            bm.extend(reversed(child_meta_forward))
            bisect_mods._emit_event(ctx, _batch_event('split', sub=len(sub_batches)))
            log.action(
                f'— {len(batch)} stems → {len(sub_batches)} sub-batches '
                f'(depth-first, level {inp.batch_level + 1})',
                action=Action.WARN,
            )
            _persist_bisect_state(s, corpus, ctx)
            return asdict(
                BisectBatchBenchClassifyResult(
                    outcome='SPLIT',
                    ok=True,
                    log_path=inp.log_path,
                    has_more=bisect_mods.bisect_has_batch(ctx),
                    clean_count=len(ctx.clean),
                    suspect_count=len(ctx.suspect),
                    bad_count=len(ctx.bad),
                )
            )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_BATCH_BENCH_CLASSIFY,
        db_path=db_p,
        repo_root=root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.build_unit_key,
    )
    payload = dict(res.data or {})
    return BisectBatchBenchClassifyResult(
        outcome=str(payload.get('outcome', 'PASS')),
        ok=bool(payload.get('ok', False)),
        global_fail=bool(payload.get('global_fail', False)),
        agent_failed=bool(payload.get('agent_failed', False)),
        needs_fix=bool(payload.get('needs_fix', False)),
        key=str(payload.get('key', '')),
        stem=str(payload.get('stem', '')),
        fail_status=str(payload.get('fail_status', '')),
        fail_details=str(payload.get('fail_details', '')),
        log_path=str(payload.get('log_path', inp.log_path)),
        has_more=bool(payload.get('has_more', False)),
        clean_count=int(payload.get('clean_count', 0)),
        suspect_count=int(payload.get('suspect_count', 0)),
        bad_count=int(payload.get('bad_count', 0)),
        reason=str(payload.get('reason', '')),
        unit_key=unit_key,
        skipped=bool(res.skipped),
    )


# ── Unit 8: u_bisect_after_fix ───────────────────────────────────────────

@activity.defn(name=ACT_BISECT_AFTER_FIX)
def u_bisect_after_fix(inp: BisectAfterFixInput) -> BisectAfterFixResult:
    """Reconcile dependency index, ``layer_queue``, and ``bad``/``suspect`` after ``FixWorkflow``."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        resolve_plan=True,
        load_deps=False,
        load_bisect_state=True,
    )

    outcome = inp.fix_outcome
    key = inp.key

    if outcome in ('done', 'retry'):
        try:
            all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
            ctx.stem_line_counts = bisect_mods._build_line_counts(
                all_sources, stem_to_subdir
            )
        except ValueError as exc:
            log.action(
                f'module dependency analysis failed after fix: {exc}',
                action=Action.ERROR,
            )
            outcome = 'giveup'

    bisect_mods._emit_event(ctx, {'type': 'fix', 'stem': key, 'outcome': outcome})

    with store_mod.Store(db_p) as s:
        if outcome == 'done':
            ctx.bad.discard(key)
            if key not in ctx.suspect:
                ctx.suspect.append(key)
            bm = _ensure_batch_meta(ctx)
            anchor_uk = inp.retest_anchor_uk or inp.build_unit_key
            s_lo = int(inp.slice_start or 0) or 1
            s_hi = int(inp.slice_end or 0) or s_lo
            ctx.batch_queue.append(([key], inp.batch_level, inp.cur_parent))
            bm.append({
                'parent_unit_key': anchor_uk,
                'retest_anchor_uk': anchor_uk,
                'layer': inp.cur_layer,
                'layer_total': int(inp.layer_total or 0) or 1,
                'slice_start': s_lo,
                'slice_end': s_hi,
                'split_depth': int(inp.split_depth or 0),
                'is_retest': True,
                'focus_tests': _extract_failed_test_names(inp.fail_details),
            })
            if getattr(ctx, 'deps', None) is not None:
                ctx.layer_queue = _rebuild_remaining_layer_queue(ctx)
            log.action(
                f'{key} fix done — re-verifying immediately',
                action=Action.VERIFY,
            )
        elif outcome == 'retry':
            ctx.bad.discard(key)
            if key not in ctx.suspect:
                ctx.suspect.append(key)
            if getattr(ctx, 'deps', None) is not None:
                ctx.layer_queue = _rebuild_remaining_layer_queue(ctx)
            log.action(
                f'{key} fix needs retry — keeping suspect',
                action=Action.WARN,
            )
        else:
            log.action(f'{key} fix gave up', action=Action.FAIL)
            ctx.bad |= {key}
            ctx.suspect = [k for k in ctx.suspect if k != key]
            ctx.stem_status[key] = st.STATE_F2C_FAIL
            bisect_mods._save_state(ctx)
            bisect_mods._emit_event(
                ctx,
                {
                    'type': 'batch',
                    'seq': inp.cur_seq,
                    'layer': inp.cur_layer,
                    'level': inp.batch_level,
                    'parent': inp.cur_parent,
                    'stems': [key],
                    'outcome': 'bad',
                    'detail': inp.fail_details or 'build/benchmark failed',
                    'log': f'{bisect_mods.LOG_DIR}/{inp.cur_seq:03d}.log',
                },
            )

        _persist_bisect_state(s, corpus, ctx)
        return BisectAfterFixResult(
            ok=True,
            has_more=bisect_mods.bisect_has_batch(ctx),
            clean_count=len(ctx.clean),
            suspect_count=len(ctx.suspect),
            bad_count=len(ctx.bad),
        )


# ── Unit 9: u_bisect_report ──────────────────────────────────────────────

@activity.defn(name=ACT_BISECT_REPORT)
def u_bisect_report(inp: BisectReportInput) -> BisectReportResult:
    """Print and return final bisect summary (``bad_stems``, ``clean_count``)."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        resolve_plan=False,
        load_deps=False,
        load_bisect_state=True,
    )
    bisect_mods.bisect_report(ctx)
    with store_mod.Store(db_p) as s:
        _persist_bisect_state(s, corpus, ctx)
    return BisectReportResult(
        bad_stems=sorted(ctx.bad),
        clean_count=len(ctx.clean),
        suspect_count=len(ctx.suspect),
    )


# ── Unit 10: u_bisect_final_probe ────────────────────────────────────────

@activity.defn(name=ACT_BISECT_FINAL_PROBE)
def u_bisect_final_probe(inp: BisectFinalProbeInput) -> BisectFinalProbeResult:
    """Run final full-C++ verification probe after ``--all-cpp`` bisection."""
    ctx, corpus, db_p = _build_ctx(
        config_path=inp.config_path,
        repo_root=inp.repo_root,
        db_path=inp.db_path,
        corpus=inp.corpus,
        mode=inp.mode,
        strategy=inp.strategy,
        jobs=inp.jobs,
        all_cpp=inp.all_cpp,
        dry_run=inp.dry_run,
        resolve_plan=True,
        load_deps=True,
        load_bisect_state=True,
    )
    if not inp.all_cpp or getattr(ctx, 'all_cpp_probe_passed', False):
        return BisectFinalProbeResult(applicable=False, ok=True)

    root = _resolve_repo_root(inp.repo_root)
    src_hash = src_tree_hash(root, 'src') or 'nosrc'
    unit_key = f'bisect:final_probe:{corpus}:{src_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        handle.heartbeat({'phase': 'final_probe', 'corpus': corpus})
        if inp.dry_run:
            for key, val in list(ctx.stem_status.items()):
                if val != st.STATE_F2C_FAIL:
                    ctx.stem_status[key] = st.STATE_PASS
            bisect_mods._save_state(ctx)
            ok = True
        else:
            sig = bisect_mods.bisect_final_probe(ctx)
            ok = sig == NEXT
        with store_mod.Store(db_p) as s:
            _persist_bisect_state(s, corpus, ctx)
        return asdict(
            BisectFinalProbeResult(
                applicable=True,
                ok=ok,
                reason='' if ok else 'final all-C++ probe failed',
            )
        )

    res = run_unit(
        unit_key,
        _body,
        kind=ACT_BISECT_FINAL_PROBE,
        db_path=db_p,
        repo_root=root,
        skip_if_completed=False,
        corpus=corpus,
        stage='runtime',
        parent_workflow_id=inp.parent_workflow_id,
    )
    payload = dict(res.data or {})
    return BisectFinalProbeResult(
        applicable=bool(payload.get('applicable', True)),
        ok=bool(payload.get('ok', False)),
        reason=str(payload.get('reason', '')),
    )


BISECT_ACTIVITIES = [
    u_bisect_ensure_origin,
    u_bisect_prepare,
    u_bisect_all_cpp_probe_build,
    u_bisect_all_cpp_probe_bench,
    u_bisect_baseline,
    u_bisect_batch_build,
    u_bisect_batch_bench_classify,
    u_bisect_after_fix,
    u_bisect_report,
    u_bisect_final_probe,
]
