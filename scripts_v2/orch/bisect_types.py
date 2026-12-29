"""Strictly sandbox-safe dataclasses for ``BisectWorkflow`` and its 10 unit activities.

Contains ONLY stdlib ``dataclasses``/``typing`` and ``orch.signals`` — no I/O,
no ``subprocess``, no ``sqlite3``, no ``Path.resolve()`` — so Temporal
workflows can import this module directly inside the workflow sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .signals import ACT_RECONCILE_CRASH, WorkflowStatus  # noqa: F401

# Canonical Temporal activity names (Plan §2.2D)
ACT_BISECT_ENSURE_ORIGIN = 'u_bisect_ensure_origin'
ACT_BISECT_PREPARE = 'u_bisect_prepare'
ACT_BISECT_ALL_CPP_PROBE_BUILD = 'u_bisect_all_cpp_probe_build'
ACT_BISECT_ALL_CPP_PROBE_BENCH = 'u_bisect_all_cpp_probe_bench'
ACT_BISECT_BASELINE = 'u_bisect_baseline'
ACT_BISECT_BATCH_BUILD = 'u_bisect_batch_build'
ACT_BISECT_BATCH_BENCH_CLASSIFY = 'u_bisect_batch_bench_classify'
ACT_BISECT_AFTER_FIX = 'u_bisect_after_fix'
ACT_BISECT_REPORT = 'u_bisect_report'
ACT_BISECT_FINAL_PROBE = 'u_bisect_final_probe'


@dataclass
class BisectReconcileInput:
    """Sandbox-safe mirror of :class:`orch.unit.ReconcileCrashInput`."""

    repo_root: str = ''
    db_path: str = ''
    dry_run: bool = False


@dataclass
class BisectWorkflowInput:
    """JSON-serializable input for :class:`orch.bisect_workflow.BisectWorkflow`."""

    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    agent: str = ''
    fix: bool = False
    resume: bool = False
    all_cpp: bool = False
    target: list[str] = field(default_factory=lambda: ['PASS'])
    batch_size: int = 3
    max_batches: int = 0
    continue_as_new_every: int = 20
    dry_run: bool = False
    jobs: int = 16
    strategy: str = 'overwrite'
    max_verify_retries: int = 3
    max_fix_attempts: int = 3
    max_tdd_iterations: int = 100
    build_timeout: float = 3600.0
    bench_timeout: float = 3600.0
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    heartbeat_timeout: float = 300.0
    deterministic_max_attempts: int = 3
    setup_done: bool = False
    batches_processed: int = 0
    fix_round: int = 0
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectWorkflowResult:
    """JSON-serializable terminal result returned by :class:`BisectWorkflow`."""

    status: str = WorkflowStatus.COMPLETED.value
    exit_code: int = 0
    bad_stems: list[str] = field(default_factory=list)
    clean_count: int = 0
    batches_processed: int = 0
    reason: str = ''


# ── Unit 1: u_bisect_ensure_origin ───────────────────────────────────────

@dataclass
class BisectEnsureOriginInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    jobs: int = 16
    dry_run: bool = False


@dataclass
class BisectEnsureOriginResult:
    ok: bool = False
    origin_fingerprint: str = ''
    reason: str = ''
    skipped: bool = False


# ── Unit 2: u_bisect_prepare ─────────────────────────────────────────────

@dataclass
class BisectPrepareInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    agent: str = ''
    fix: bool = False
    resume: bool = False
    all_cpp: bool = False
    target: list[str] = field(default_factory=lambda: ['PASS'])
    batch_size: int = 3
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectPrepareResult:
    ok: bool = False
    has_work: bool = False
    resume_mode: bool = False
    suspect_count: int = 0
    initial_fix_round: int = 0
    agent_failed: bool = False
    reason: str = ''
    skipped: bool = False


# ── Unit 3: u_bisect_all_cpp_probe_build ─────────────────────────────────

@dataclass
class BisectAllCppProbeBuildInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    all_cpp: bool = False
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectAllCppProbeBuildResult:
    applicable: bool = False
    build_ok: bool = False
    fail_details: str = ''
    log_seq: int = 0
    log_path: str = ''
    reason: str = ''
    skipped: bool = False


# ── Unit 4: u_bisect_all_cpp_probe_bench ─────────────────────────────────

@dataclass
class BisectAllCppProbeBenchInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    all_cpp: bool = False
    build_ok: bool = False
    fail_details: str = ''
    log_path: str = ''
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectAllCppProbeBenchResult:
    applicable: bool = False
    passed: bool = False
    all_cpp_probe_passed: bool = False
    clean_count: int = 0
    suspect_count: int = 0
    reason: str = ''
    skipped: bool = False


# ── Unit 5: u_bisect_baseline ────────────────────────────────────────────

@dataclass
class BisectBaselineInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectBaselineResult:
    ok: bool = False
    clean_count: int = 0
    log_path: str = ''
    reason: str = ''
    skipped: bool = False


# ── Unit 6: u_bisect_batch_build ─────────────────────────────────────────

@dataclass
class BisectBatchBuildInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    batch_size: int = 3
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectBatchBuildResult:
    has_batch: bool = False
    batch: list[str] = field(default_factory=list)
    batch_level: int = 0
    cur_layer: int | None = None
    cur_seq: int = 0
    cur_parent: int | None = None
    build_ok: bool = False
    fail_details: str = ''
    log_path: str = ''
    reason: str = ''
    unit_key: str = ''
    parent_unit_key: str = ''
    retest_anchor_uk: str = ''
    layer_total: int = 0
    slice_start: int = 0
    slice_end: int = 0
    split_depth: int = 0
    is_retest: bool = False
    focus_tests: list[str] = field(default_factory=list)
    skipped: bool = False


# ── Unit 7: u_bisect_batch_bench_classify ────────────────────────────────

@dataclass
class BisectBatchBenchClassifyInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    fix: bool = False
    batch_size: int = 3
    jobs: int = 16
    strategy: str = 'overwrite'
    batch: list[str] = field(default_factory=list)
    batch_level: int = 0
    cur_layer: int | None = None
    cur_seq: int = 0
    cur_parent: int | None = None
    build_ok: bool = False
    fail_details: str = ''
    log_path: str = ''
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False
    build_unit_key: str = ''
    batch_parent_unit_key: str = ''
    retest_anchor_uk: str = ''
    layer_total: int = 0
    slice_start: int = 0
    slice_end: int = 0
    split_depth: int = 0
    is_retest: bool = False
    focus_tests: list[str] = field(default_factory=list)


@dataclass
class BisectBatchBenchClassifyResult:
    # outcome: 'PASS' | 'SPLIT' | 'TIMEOUT_RETRY' | 'FALLBACK' | 'NEEDS_FIX'
    #          | 'GLOBAL_FAIL' | 'FALSE_CLEAN' | 'BAD'
    outcome: str = 'PASS'
    ok: bool = True
    global_fail: bool = False
    agent_failed: bool = False
    needs_fix: bool = False
    key: str = ''
    stem: str = ''
    fail_status: str = ''
    fail_details: str = ''
    log_path: str = ''
    has_more: bool = False
    clean_count: int = 0
    suspect_count: int = 0
    bad_count: int = 0
    reason: str = ''
    unit_key: str = ''
    skipped: bool = False


# ── Unit 8: u_bisect_after_fix ───────────────────────────────────────────

@dataclass
class BisectAfterFixInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    strategy: str = 'overwrite'
    jobs: int = 16
    key: str = ''
    batch_level: int = 0
    cur_layer: int | None = None
    cur_seq: int = 0
    cur_parent: int | None = None
    fix_outcome: str = 'giveup'  # 'done' | 'retry' | 'giveup' | 'agent_failed'
    fail_details: str = ''
    build_unit_key: str = ''
    retest_anchor_uk: str = ''
    layer_total: int = 0
    slice_start: int = 0
    slice_end: int = 0
    split_depth: int = 0


@dataclass
class BisectAfterFixResult:
    ok: bool = True
    has_more: bool = False
    clean_count: int = 0
    suspect_count: int = 0
    bad_count: int = 0
    reason: str = ''
    skipped: bool = False


# ── Unit 9: u_bisect_report ──────────────────────────────────────────────

@dataclass
class BisectReportInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    strategy: str = 'overwrite'
    jobs: int = 16


@dataclass
class BisectReportResult:
    bad_stems: list[str] = field(default_factory=list)
    clean_count: int = 0
    suspect_count: int = 0
    reason: str = ''
    skipped: bool = False


# ── Unit 10: u_bisect_final_probe ────────────────────────────────────────

@dataclass
class BisectFinalProbeInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'release'
    all_cpp: bool = False
    jobs: int = 16
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    embedded_in_edd: bool = False


@dataclass
class BisectFinalProbeResult:
    applicable: bool = False
    ok: bool = True
    reason: str = ''
    skipped: bool = False
