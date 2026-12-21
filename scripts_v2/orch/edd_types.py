"""Strictly sandbox-safe dataclasses for ``EddWorkflow`` and its fine-grained activities.

Contains ONLY stdlib ``dataclasses``/``typing`` and ``orch.signals`` — no I/O,
no ``subprocess``, no ``sqlite3``, no ``Path`` — so Temporal workflows can
import this module directly inside the workflow sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .signals import ACT_RECONCILE_CRASH, WorkflowStatus  # noqa: F401

# Canonical Temporal activity names (Plan §2.2C)
ACT_EDD_PREFLIGHT = 'u_edd_preflight'
ACT_EDD_ENSURE_ORIGIN = 'u_edd_ensure_origin'
ACT_EDD_RESOLVE_PLAN = 'u_edd_resolve_plan'
ACT_CONVERT_CANDIDATES = 'u_convert_candidates'
ACT_F2C_SCAN_PENDING = 'u_f2c_scan_pending'
ACT_F2C_CHECK_FATAL = 'u_f2c_check_fatal'
ACT_SWEEP_BUILD_ALL_CPP = 'u_sweep_build_all_cpp'
ACT_SWEEP_BENCH_ALL_CPP = 'u_sweep_bench_all_cpp'
ACT_EDD_LOAD_STATE = 'u_edd_load_state'
ACT_BASELINE_BUILD = 'u_baseline_build'
ACT_BASELINE_BENCH_APPLY = 'u_baseline_bench_apply'
ACT_STEM_SELECT_SETUP = 'u_stem_select_setup'
ACT_STEM_BUILD = 'u_stem_build'
ACT_STEM_BENCH_CLASSIFY = 'u_stem_bench_classify'
ACT_STEM_APPLY_PASS = 'u_stem_apply_pass'
ACT_STEM_RECORD_FAIL = 'u_stem_record_fail'
ACT_STEM_FINALIZE_FAIL = 'u_stem_finalize_fail'
ACT_EDD_SUMMARY = 'u_edd_summary'


@dataclass
class EddWorkflowInput:
    """JSON-serializable input for :class:`orch.edd_workflow.EddWorkflow`."""

    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    action: str = 'resume'  # 'resume' | 'reset' | 'retry' | 'allcpp'
    mode: str = 'debug'
    agent: str = ''
    strategy: str = 'overwrite'
    fix: bool = False
    keep_going: bool = False
    advance: int | None = None
    fresh: bool = False
    dry_run: bool = False
    sweep_benchmark: bool = False
    runtime_mode: str = 'bisect'  # 'bisect' | 'stem'
    bisect_batches: int = 3
    jobs: int = 16
    max_verify_retries: int = 3
    max_fix_attempts: int = 3
    max_tdd_iterations: int = 100
    build_timeout: float = 3600.0
    bench_timeout: float = 1800.0
    verify_timeout: float = 3600.0
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    heartbeat_timeout: float = 300.0
    deterministic_max_attempts: int = 3
    # continue_as_new carry-over fields
    setup_done: bool = False
    n_processed: int = 0
    fix_round_by_key: dict[str, int] = field(default_factory=dict)
    is_baseline: bool = False
    continue_count: int = 0


@dataclass
class EddWorkflowResult:
    """JSON-serializable terminal result returned by :class:`EddWorkflow`."""

    status: str = WorkflowStatus.COMPLETED.value
    exit_code: int = 0
    n_processed: int = 0
    reason: str = ''


# ── Setup units (1–4) ────────────────────────────────────────────────────

@dataclass
class EddPreflightInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    fix: bool = False
    fresh: bool = False
    dry_run: bool = False


@dataclass
class EddPreflightResult:
    ok: bool = False
    corpus: str = ''
    reason: str = ''
    skipped: bool = False


@dataclass
class EddEnsureOriginInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    bench_timeout: float = 1800.0
    dry_run: bool = False


@dataclass
class EddEnsureOriginResult:
    ok: bool = False
    origin_fingerprint: str = ''
    reason: str = ''
    skipped: bool = False


@dataclass
class EddResolvePlanInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'


@dataclass
class EddResolvePlanResult:
    ok: bool = False
    n_sources: int = 0
    reason: str = ''
    skipped: bool = False


@dataclass
class ConvertCandidatesInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    action: str = 'resume'
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    dry_run: bool = False


@dataclass
class ConvertCandidatesResult:
    ok: bool = False
    src_tree_hash: str = ''
    converted: bool = False
    reason: str = ''
    skipped: bool = False
    unit_key: str = ''


# ── Phase ① units (5–6): F2C_FAIL repair ─────────────────────────────────

@dataclass
class F2cPendingStem:
    key: str = ''
    stem: str = ''
    fail_details: str = ''
    log_path: str = ''
    next_fix_round: int = 0


@dataclass
class F2cScanPendingInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    max_fix_attempts: int = 3


@dataclass
class F2cScanPendingResult:
    enabled: bool = True
    pending: list[F2cPendingStem] = field(default_factory=list)
    total_f2c_fail: int = 0
    reason: str = ''


@dataclass
class F2cCheckFatalInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    dry_run: bool = False


@dataclass
class F2cCheckFatalResult:
    ok: bool = True
    failed_keys: list[str] = field(default_factory=list)
    reason: str = ''


# ── Phase ② units (7–8): BUILD_FAIL sweep (in-memory overlay, C8) ───────

@dataclass
class SweepBuildInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    round_no: int = 1
    dry_run: bool = False


@dataclass
class SweepBuildResult:
    enabled: bool = True
    empty: bool = False
    build_ok: bool = False
    fail_status: str = ''
    fail_details: str = ''
    failure_sig: str = ''
    log_path: str = ''
    n_stems: int = 0
    reason: str = ''
    skipped: bool = False
    unit_key: str = ''
    next_fix_round: int = 0
    sweep_benchmark: bool | None = None


@dataclass
class SweepBenchInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    bench_timeout: float = 1800.0
    round_no: int = 1
    dry_run: bool = False


@dataclass
class SweepBenchResult:
    bench_ok: bool = False
    fail_status: str = ''
    fail_details: str = ''
    failure_sig: str = ''
    log_path: str = ''
    reason: str = ''
    skipped: bool = False
    unit_key: str = ''


# ── State load unit (9) ──────────────────────────────────────────────────

@dataclass
class EddLoadStateInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    action: str = 'resume'
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    dry_run: bool = False


@dataclass
class EddLoadStateResult:
    ok: bool = False
    is_baseline: bool = False
    total_stems: int = 0
    done_stems: int = 0
    reason: str = ''
    runtime_mode: str = ''


# ── Baseline branch units (10–11) ────────────────────────────────────────

@dataclass
class BaselineBuildInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    dry_run: bool = False
    action: str = 'resume'


@dataclass
class BaselineBuildResult:
    build_ok: bool = False
    bl_n_pass: int = 0
    fail_details: str = ''
    log_path: str = ''
    output_tail: str = ''
    reason: str = ''


@dataclass
class BaselineBenchApplyInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    advance: int | None = None
    bench_timeout: float = 1800.0
    build_ok: bool = False
    log_path: str = ''
    dry_run: bool = False
    action: str = 'resume'


@dataclass
class BaselineBenchApplyResult:
    bl_status: str = ''
    ok: bool = False
    done: bool = False
    reason: str = ''


# ── Per-stem branch units (12–16 + summary) ──────────────────────────────

@dataclass
class StemSelectSetupInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    advance: int | None = None
    n_processed: int = 0


@dataclass
class StemSelectSetupResult:
    has_stem: bool = False
    key: str = ''
    stem: str = ''
    advance_reached: bool = False
    candidate_fp: str = ''
    reason: str = ''


@dataclass
class StemBuildInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    candidate_fp: str = ''
    fix_round: int = 0
    mode: str = 'debug'
    strategy: str = 'overwrite'
    jobs: int = 16
    dry_run: bool = False


@dataclass
class StemBuildResult:
    build_ok: bool = False
    fail_details: str = ''
    log_path: str = ''
    reason: str = ''
    skipped: bool = False
    unit_key: str = ''


@dataclass
class StemBenchClassifyInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    candidate_fp: str = ''
    fix_round: int = 0
    build_ok: bool = False
    log_path: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    bench_timeout: float = 1800.0
    dry_run: bool = False


@dataclass
class StemBenchClassifyResult:
    stem_result: str = ''
    fail_details: str = ''
    log_path: str = ''
    bench_elapsed: float = 0.0
    reason: str = ''
    skipped: bool = False
    unit_key: str = ''


@dataclass
class StemApplyPassInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    dry_run: bool = False


@dataclass
class StemApplyPassResult:
    ok: bool = True
    stats_line: str = ''
    reason: str = ''


@dataclass
class StemRecordFailInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    stem_result: str = ''
    fail_details: str = ''
    log_path: str = ''
    fix: bool = False
    mode: str = 'debug'
    strategy: str = 'overwrite'


@dataclass
class StemRecordFailResult:
    should_fix: bool = False
    fail_status: str = ''
    fail_details: str = ''
    log_path: str = ''
    reason: str = ''


@dataclass
class StemFinalizeFailInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    fail_status: str = ''
    fix_ran: bool = False
    fix_outcome: str = ''
    keep_going: bool = False
    mode: str = 'debug'
    strategy: str = 'overwrite'


@dataclass
class StemFinalizeFailResult:
    stem_retry: bool = False
    continue_loop: bool = False
    reason: str = ''


@dataclass
class EddSummaryInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    dry_run: bool = False


@dataclass
class EddSummaryResult:
    n_pass: int = 0
    n_fail: int = 0
    total: int = 0
    reason: str = ''
