"""Strictly sandbox-safe dataclasses for ``TddWorkflow`` and its 7 unit activities.

Contains ONLY stdlib ``dataclasses``/``typing`` and ``orch.signals`` — no I/O,
no ``subprocess``, no ``sqlite3``, no ``Path.resolve()`` — so Temporal
workflows can import this module directly inside the workflow sandbox.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .signals import ACT_RECONCILE_CRASH, WorkflowStatus  # noqa: F401

# Canonical Temporal activity names (Plan §2.2A)
ACT_TDD_SELECT_ENTRY = 'u_tdd_select_entry'
ACT_TDD_AGENT_FIX = 'u_tdd_agent_fix'
ACT_TDD_REPAIR_TEST = 'u_tdd_repair_test'
ACT_TDD_GIT_GUARD = 'u_tdd_git_guard'
ACT_TDD_TARGETED_VERIFY = 'u_tdd_targeted_verify'
ACT_TDD_CODE_REVIEW = 'u_tdd_code_review'
ACT_TDD_FULL_REGRESSION = 'u_tdd_full_regression'
ACT_TDD_COMMIT_SRC = 'u_tdd_commit_src'


@dataclass
class TddWorkflowInput:
    """JSON-serializable input for :class:`orch.tdd_workflow.TddWorkflow`."""

    repo_root: str = ''
    db_path: str = ''
    agent: str = ''
    max_iterations: int = 100
    focus_entry_id: str | None = None
    dry_run: bool = False
    jobs: int = 16
    verify_timeout: float = 3600.0
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    heartbeat_timeout: float = 300.0
    deterministic_max_attempts: int = 3
    attempt_offset: int = 0
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''
    supervisor_hint: str = ''
    ignored_open_ids: list[str] = field(default_factory=list)
    baseline_open: dict[str, list[Any]] | None = None


@dataclass
class TddWorkflowResult:
    """JSON-serializable terminal result returned by :class:`TddWorkflow`."""

    status: str = WorkflowStatus.COMPLETED.value
    exit_code: int = 0
    iterations: int = 0
    completed_entries: list[str] = field(default_factory=list)
    last_entry_id: str = ''
    reason: str = ''
    max_iterations_reached: bool = False


# ── Activity 1: u_tdd_select_entry ───────────────────────────────────────

@dataclass
class TddSelectInput:
    repo_root: str
    db_path: str = ''
    focus_entry_id: str | None = None
    iteration: int = 1
    run_key: str = ''
    prefer_entry_id: str = ''


@dataclass
class TddSelectResult:
    has_entry: bool = False
    outcome: str = 'exit'  # 'next' | 'exit' | 'abort'
    entry_id: str = ''
    entry_kind: str = 'default'  # 'unit' | 'default'
    test_name: str = ''
    fail_type: str = 'OTHER'
    configs: list[str] = field(default_factory=list)
    head_before: str = ''
    reason: str = ''
    codereview_enabled: bool = False
    codereview_max_rejects: int = 2
    repair_test_case_enabled: bool = True
    baseline_open: dict[str, list[Any]] = field(default_factory=dict)
    baseline_open_captured: bool = False


# ── Activity 2: u_tdd_agent_fix ──────────────────────────────────────────

@dataclass
class TddFixInput:
    repo_root: str
    entry_id: str
    attempt: int
    head_before: str = ''
    db_path: str = ''
    agent: str = ''
    dry_run: bool = False
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''
    supervisor_hint: str = ''


@dataclass
class TddFixResult:
    outcome: str = 'next'  # 'next' | 'need_help' | 'retry' | 'exit' | 'agent_failed'
    conclusion: str = ''
    head_before: str = ''
    report: dict[str, Any] | None = None
    verify_only: bool = False
    need_help_src_fixed: bool = False
    src_worktree_hash: str = ''
    tests_worktree_hash: str = ''
    preexisting_dirty_tests: list[str] = field(default_factory=list)
    reason: str = ''
    skipped: bool = False


# ── Activity 3: u_tdd_repair_test ────────────────────────────────────────

@dataclass
class TddRepairInput:
    repo_root: str
    entry_id: str
    attempt: int
    need_help_src_fixed: bool = False
    report: dict[str, Any] | None = None
    preexisting_dirty_tests: list[str] = field(default_factory=list)
    db_path: str = ''
    agent: str = ''
    dry_run: bool = False
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''


@dataclass
class TddRepairResult:
    outcome: str = 'retry'  # 'next' | 'retry' | 'exit' | 'agent_failed'
    src_committed: bool = False
    git_commit: str = ''
    src_worktree_hash: str = ''
    tests_worktree_hash: str = ''
    head_after: str = ''
    reason: str = ''
    skipped: bool = False


# ── Activity 4: u_tdd_git_guard ──────────────────────────────────────────

@dataclass
class TddGitGuardInput:
    repo_root: str
    entry_id: str
    attempt: int
    head_before: str
    src_worktree_hash: str
    verify_only: bool = False
    need_help_src_fixed: bool = False
    report: dict[str, Any] | None = None
    preexisting_dirty_tests: list[str] = field(default_factory=list)
    db_path: str = ''
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''


@dataclass
class TddGitGuardResult:
    passed: bool = False
    outcome: str = 'retry'  # 'next' | 'retry' | 'exit' | 'abort'
    reason: str = ''
    skipped: bool = False


# ── Activity 5: u_tdd_targeted_verify ────────────────────────────────────

@dataclass
class TddTargetedVerifyInput:
    repo_root: str
    entry_id: str
    entry_kind: str  # 'unit' | 'default'
    test_name: str
    src_worktree_hash: str
    tests_worktree_hash: str
    db_path: str = ''
    jobs: int = 16
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''


# ── Optional checkpoint Activity: u_tdd_code_review ──────────────────────

@dataclass
class TddCodeReviewInput:
    repo_root: str
    entry_id: str
    attempt: int
    src_worktree_hash: str
    report: dict[str, Any] | None = None
    agent: str = ''
    db_path: str = ''
    dry_run: bool = False
    agent_timeout: float = 7200.0
    heartbeat_interval: float = 15.0
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''


@dataclass
class TddCodeReviewResult:
    approved: bool = False
    outcome: str = 'retry'  # 'next' | 'retry' | 'agent_failed'
    verdict: str = ''
    agent: str = ''
    blocking_issues: list[str] = field(default_factory=list)
    summary: str = ''
    reason: str = ''
    skipped: bool = False


# ── Activity 6: u_tdd_full_regression ────────────────────────────────────

@dataclass
class TddFullRegInput:
    repo_root: str
    entry_id: str
    entry_kind: str
    src_worktree_hash: str
    tests_worktree_hash: str
    db_path: str = ''
    jobs: int = 16
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''
    ignored_open_ids: list[str] = field(default_factory=list)
    baseline_open: dict[str, list[Any]] | None = None


@dataclass
class TddVerifyResult:
    passed: bool = False
    outcome: str = 'retry'  # 'next' | 'retry'
    reason: str = ''
    skipped: bool = False
    n_total: int | None = None
    n_pass: int | None = None
    n_fail: int | None = None
    n_skip: int | None = None
    n_cases: int | None = None


# ── Activity 7: u_tdd_commit_src ─────────────────────────────────────────

@dataclass
class TddCommitInput:
    repo_root: str
    entry_id: str
    attempt: int
    report: dict[str, Any] | None = None
    verify_only: bool = False
    need_help_src_fixed: bool = False
    agent: str = ''
    db_path: str = ''
    dry_run: bool = False
    parent_workflow_id: str = ''
    corpus: str = ''
    stage: str = ''
    src_worktree_hash: str = ''


@dataclass
class TddCommitResult:
    committed: bool = False
    marked_done: bool = False
    git_commit: str = ''
    report_removed: bool = False
    reason: str = ''
    skipped: bool = False
