"""Strictly sandbox-safe dataclasses for ``FixWorkflow`` and its 10 unit activities.

Contains ONLY stdlib ``dataclasses``/``typing`` and ``orch.signals`` — no I/O,
no ``subprocess``, no ``sqlite3``, no ``Path.resolve()`` — so Temporal
workflows can import this module directly inside the workflow sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .signals import WorkflowStatus

# Canonical Temporal activity names (Plan §2.2B)
ACT_FIX_BEGIN = 'u_fix_begin'
ACT_ET_AGENT = 'u_et_agent'
ACT_ET_VERIFY_STRUCTURE = 'u_et_verify_structure'
ACT_ET_VERIFY_FORTRAN_SAFE = 'u_et_verify_fortran_safe'
ACT_ET_VERIFY_FAILS = 'u_et_verify_fails'
ACT_ET_COMMIT_GAP = 'u_et_commit_gap'
ACT_ET_CHECK_EXTRACTED = 'u_et_check_extracted'
ACT_ET_VERIFY_TDD = 'u_et_verify_tdd'
ACT_RECONVERT_CANDIDATES = 'u_reconvert_candidates'
ACT_FIX_FINALIZE_STEM = 'u_fix_finalize_stem'


@dataclass
class FixWorkflowInput:
    """JSON-serializable input for :class:`orch.fix_workflow.FixWorkflow`."""

    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    baseline: bool = False
    fail_status: str = ''
    fail_details: str = ''
    log_path: str = ''
    agent: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    max_verify_retries: int = 3
    max_fix_attempts: int = 3
    max_tdd_iterations: int = 100
    fix_round: int = 1
    dry_run: bool = False
    jobs: int = 16
    verify_timeout: float = 3600.0
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    heartbeat_timeout: float = 300.0
    deterministic_max_attempts: int = 3
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''
    supervisor_hint: str = ''


@dataclass
class FixWorkflowResult:
    """JSON-serializable terminal result returned by :class:`FixWorkflow`."""

    status: str = WorkflowStatus.COMPLETED.value
    fix_outcome: str = 'done'  # 'done' | 'stale' | 'retry' | 'giveup' | 'agent_failed' | 'paused' | 'aborted'
    et_entry_id: str = ''
    reconverted: bool = False
    reason: str = ''
    exit_code: int = 0


# ── Activity 1: u_fix_begin ──────────────────────────────────────────────

@dataclass
class FixBeginInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    baseline: bool = False
    fail_status: str = ''
    fail_details: str = ''
    max_fix_attempts: int = 3
    fix_round: int = 1
    mode: str = 'debug'
    strategy: str = 'overwrite'
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class FixBeginResult:
    failure_stale: bool = False
    budget_exhausted: bool = False
    fix_attempt: int = 0
    src_before_hash: str = ''
    head_before: str = ''
    fail_summary: str = ''
    src_file: str = ''
    et_already_committed: bool = False
    et_entry_id: str = ''
    et_entry_ids: list[str] = field(default_factory=list)
    reason: str = ''
    skipped: bool = False
    corpus: str = ''


# ── Activity 2: u_et_agent ───────────────────────────────────────────────

@dataclass
class EtAgentInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    baseline: bool = False
    fail_summary: str = ''
    src_file: str = ''
    log_path: str = ''
    agent: str = ''
    verify_attempt: int = 1
    fix_round: int = 1
    head_before: str = ''
    dry_run: bool = False
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''
    supervisor_hint: str = ''


@dataclass
class EtAgentResult:
    ok: bool = False
    agent_failed: bool = False
    head_before: str = ''
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    preexisting_dirty_src: list[str] = field(default_factory=list)
    preexisting_dirty_tests: list[str] = field(default_factory=list)
    reason: str = ''
    skipped: bool = False


# ── Activity 3: u_et_verify_structure ────────────────────────────────────

@dataclass
class EtVerifyStructureInput:
    fail_status: str = ''
    baseline: bool = False
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    head_before: str = ''
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    preexisting_dirty_src: list[str] = field(default_factory=list)
    preexisting_dirty_tests: list[str] = field(default_factory=list)
    verify_attempt: int = 1
    fix_round: int = 1
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class EtVerifyStructureResult:
    failure_stale: bool = False
    ok: bool = False
    test_names: list[str] = field(default_factory=list)
    et_tests: dict[str, dict[str, str]] = field(default_factory=dict)
    tests_worktree_hash: str = ''
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    reason: str = ''
    skipped: bool = False


# ── Activity 4: u_et_verify_fortran_safe ─────────────────────────────────

@dataclass
class EtVerifyFortranSafeInput:
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    verify_attempt: int = 1
    fix_round: int = 1
    tests_worktree_hash: str = ''
    et_tests: dict[str, dict[str, str]] = field(default_factory=dict)
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


# ── Activity 5: u_et_verify_fails ────────────────────────────────────────

@dataclass
class EtVerifyFailsInput:
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    verify_attempt: int = 1
    fix_round: int = 1
    tests_worktree_hash: str = ''
    et_tests: dict[str, dict[str, str]] = field(default_factory=dict)
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    dry_run: bool = False
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class EtVerifyResult:
    ok: bool = False
    reason: str = ''
    skipped: bool = False


# ── Activity 6: u_et_commit_gap ──────────────────────────────────────────

@dataclass
class EtCommitGapInput:
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    stem: str = ''
    fail_status: str = ''
    agent: str = ''
    fix_round: int = 1
    et_tests: dict[str, dict[str, str]] = field(default_factory=dict)
    preexisting_untracked_tests: list[str] = field(default_factory=list)
    dry_run: bool = False
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class EtCommitGapResult:
    ok: bool = False
    et_done: bool = False
    et_entry_id: str = ''
    et_entry_ids: list[str] = field(default_factory=list)
    git_commit: str = ''
    reason: str = ''
    skipped: bool = False


# ── Activity 7: u_et_check_extracted ─────────────────────────────────────

@dataclass
class EtCheckExtractedInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    fail_status: str = ''
    fix_round: int = 1
    mode: str = 'debug'
    strategy: str = 'overwrite'
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class EtCheckExtractedResult:
    fix_outcome: str = 'giveup'
    landed_status: str = ''
    reason: str = ''
    skipped: bool = False


# ── Activity 8: u_et_verify_tdd ──────────────────────────────────────────

@dataclass
class EtVerifyTddInput:
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    et_entry_id: str = ''
    et_entry_ids: list[str] = field(default_factory=list)
    fix_round: int = 1
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class EtVerifyTddResult:
    ok: bool = False
    fix_outcome: str = 'retry'
    reason: str = ''
    skipped: bool = False


# ── Activity 9: u_reconvert_candidates ───────────────────────────────────

@dataclass
class ReconvertCandidatesInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    src_before_hash: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    dry_run: bool = False
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class ReconvertCandidatesResult:
    reconverted: bool = False
    src_after_hash: str = ''
    reason: str = ''
    skipped: bool = False


# ── Activity 10: u_fix_finalize_stem ─────────────────────────────────────

@dataclass
class FixFinalizeStemInput:
    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    key: str = ''
    fail_status: str = ''
    fix_round: int = 1
    mode: str = 'debug'
    strategy: str = 'overwrite'
    parent_workflow_id: str = ''
    parent_unit_key: str = ''
    stage: str = ''


@dataclass
class FixFinalizeStemResult:
    fix_outcome: str = 'done'
    landed_status: str = ''
    reason: str = ''
    skipped: bool = False
