"""Fine-grained 10-unit Temporal activities for ``FixWorkflow`` (Plan §2.2B).

Resolves conflicts C1, C2, C3, and C9 from ``docs/ignore/ctx-migration-table.md``:
1. ``u_fix_begin``: runs once per fix cycle (outside ``extract_loop`` — C3);
   checks/increments ``stems.fix_attempts[key]`` in ``Store``, snapshots
   ``src_tree_hash`` (C2) and ``head_before`` (C1), derives ``fail_summary``
   and ``src_file``, and detects if ``u_et_commit_gap`` already completed.
2. ``u_et_agent`` *(agent, max_attempts=1)*: runs error-to-test extraction
   with explicit 1-based ``verify_attempt`` (C3), emits ``EventSink`` events,
   and bridges ``on_heartbeat`` to ``activity.heartbeat``.
3. ``u_et_verify_structure``: runs HEAD/protected-path guard with explicit
   ``head_before`` (C1), collects untracked gap tests, validates structure,
   and cleans up invalid candidates on failure.
4. ``u_et_verify_fortran_safe``: rejects ``/*`` sequences that break
   ``gfortran -cpp`` preprocessing; cleans up on failure.
5. ``u_et_verify_fails``: confirms gap test fails on alforce and (for e2e)
   passes Fortran reference; cleans up on failure.
6. ``u_et_commit_gap``: commits gap test(s) with ``ALForce-Unit: <unit_key>``
   trailer + single ``Store.tx()`` registering ``todo`` entry + marking
   ``units`` completed. Handles crash
   backfill from ``u_reconcile_crash`` without duplicating commits.
7. ``u_et_check_extracted``: on ``extract_loop`` exhaustion, cleans up
   leftover gap files, lands ``_landing_status`` in ``Store``, returns
   ``fix_outcome='giveup'``.
8. ``u_et_verify_tdd``: verifies ``tests/`` clean and ``et_entry_id`` is
   ``done`` in ``Store``.
9. ``u_reconvert_candidates``: compares ``src_tree_hash`` against
   ``src_before_hash`` (C2); runs ``reconcile`` / ``f2c`` reconversion if
   changed or ``_pipeline_done`` missing, requiring ``_pipeline_done``.
10. ``u_fix_finalize_stem``: runs ``stem_keep_wip`` landing logic
    (never leaving runtime WIP on ``F2C_FAIL``) and returns ``fix_outcome='done'``.
"""

from __future__ import annotations

import inspect

import json
import shutil
import subprocess
from dataclasses import asdict
from pathlib import Path
from types import SimpleNamespace
from typing import Any

from temporalio import activity

from alcorpora.verify import log
from alcorpora.verify.log import Action
from git_utils import (
    git,
    git_checkout,
    git_commit,
    git_config_user_name,
    git_head,
    git_is_ancestor,
    git_log_authors,
    git_reset_mixed,
)

from edd import agent as agent_mod
from edd import config as edd_config
from edd import events
from edd import f2c as f2c_mod
from edd.decision import _remove_stem_objects
from edd import fix as fix_mod
from edd import gap as gap_mod
from edd import reconcile as reconcile_mod
from edd import state as st
from edd import store as store_mod
from edd.store import resolve_corpus as _resolve_corpus
from edd import todo_v2
from edd import verify as verify_mod
from edd.gitguard import corpus_guard_paths, git_status_all, remove_untracked, verify as gverify
from edd.modules import error_to_test_mods as et_mods
from edd.modules import tdd_mods

from .ctx_shim import CtxShim, WorkflowConfig
from .fix_types import (
    ACT_ET_AGENT,
    ACT_ET_CHECK_EXTRACTED,
    ACT_ET_COMMIT_GAP,
    ACT_ET_VERIFY_FAILS,
    ACT_ET_VERIFY_FORTRAN_SAFE,
    ACT_ET_VERIFY_STRUCTURE,
    ACT_ET_VERIFY_TDD,
    ACT_FIX_BEGIN,
    ACT_FIX_FINALIZE_STEM,
    ACT_RECONVERT_CANDIDATES,
    EtAgentInput,
    EtAgentResult,
    EtCheckExtractedInput,
    EtCheckExtractedResult,
    EtCommitGapInput,
    EtCommitGapResult,
    EtVerifyFailsInput,
    EtVerifyFortranSafeInput,
    EtVerifyResult,
    EtVerifyStructureInput,
    EtVerifyStructureResult,
    EtVerifyTddInput,
    EtVerifyTddResult,
    FixBeginInput,
    FixBeginResult,
    FixFinalizeStemInput,
    FixFinalizeStemResult,
    ReconvertCandidatesInput,
    ReconvertCandidatesResult,
)
from .signals import UnitStatus
from .unit import (
    UnitHandle,
    UnitResult,
    _activity_meta,
    append_unit_trailer,
    run_unit,
    src_tree_hash,
    worktree_hash,
)

_FORTRAN_EXTS = frozenset({'.f', '.f90'})


# ── Helpers ──────────────────────────────────────────────────────────────

def _resolve_paths(
    repo_root: str,
    db_path: str = '',
) -> tuple[Path, Path]:
    root = Path(repo_root).resolve() if repo_root else edd_config.PROJECT_ROOT
    dpath = Path(db_path).resolve() if db_path else store_mod.db_path_for_repo(root)
    return root, dpath


def _safe_git_head(root: Path) -> str:
    if not (root / '.git').exists():
        return ''
    try:
        return git_head(root)
    except Exception:
        return ''


def _make_sink(s: store_mod.Store, unit_key: str) -> events.EventSink:
    wf_id, run_id, _attempt = _activity_meta()
    return events.EventSink(
        store=s,
        run_id=run_id,
        workflow_id=wf_id,
        unit_key=unit_key,
    )


def _make_hb_bridge(handle: UnitHandle):
    """Bridge ``agent_runner.HeartbeatInfo`` to ``activity.heartbeat``."""
    def _on_hb(hb: Any) -> None:
        handle.heartbeat({
            'elapsed_s': round(float(getattr(hb, 'elapsed_s', 0.0)), 3),
            'last_tool_call': getattr(hb, 'last_tool_call', None),
            'output_lines': int(getattr(hb, 'output_lines', 0)),
            'output_bytes': int(getattr(hb, 'output_bytes', 0)),
            'idle_s': round(float(getattr(hb, 'idle_s', 0.0)), 3),
            'in_flight_tool': getattr(hb, 'in_flight_tool', None),
            'tool_calls': int(getattr(hb, 'tool_calls', 0)),
            'state': str(getattr(hb, 'state', 'waiting_model') or 'waiting_model'),
        })
    return _on_hb


def _safe_agent_name(agent: str, *, role: str | None = None, repo_root: Path | None = None) -> str:
    try:
        fn = agent_mod.agent_name
        params = inspect.signature(fn).parameters
        kwargs: dict[str, Any] = {}
        if role is not None and 'role' in params:
            kwargs['role'] = role
        if repo_root is not None and 'repo_root' in params:
            kwargs['repo_root'] = repo_root
        return fn(agent or None, **kwargs)
    except Exception:
        return agent or 'agent'


def _landing_status_for(fail_status: str) -> str | None:
    """Mirror ``error_to_test_mods._landing_status``: F2C_FAIL keeps no state."""
    return None if fail_status == st.STATE_F2C_FAIL else st.STATE_WIP


def _cleanup_untracked_tests(
    root: Path,
    paths: set[str] | list[str],
    *,
    store: store_mod.Store | None = None,
    preserve: set[str] | frozenset[str] = frozenset(),
) -> None:
    """Remove invalid untracked test files/dirs under *root*/tests without deleting *preserve*."""
    tests_dir = root / 'tests'
    preserve_norm = {p.rstrip('/') for p in preserve if p}
    for rel in sorted(set(paths), reverse=True):
        sub = rel[len('tests/'):] if rel.startswith('tests/') else rel
        p = tests_dir / sub
        try:
            if p.is_dir() and not p.is_symlink():
                for child in sorted(p.rglob('*'), reverse=True):
                    child_rel = f"tests/{child.relative_to(tests_dir).as_posix()}"
                    if child.is_dir() and not child.is_symlink():
                        try:
                            child.rmdir()
                            log.raw(f'    cleaned empty dir: {child_rel}/')
                        except OSError:
                            pass
                    elif child.exists() or child.is_symlink():
                        if child_rel in preserve_norm:
                            continue
                        child.unlink(missing_ok=True)
                        log.raw(f'    cleaned: {child_rel}')
                if not any(p.iterdir()):
                    p.rmdir()
                    log.raw(f'    cleaned: {sub}/')
            elif p.exists() or p.is_symlink():
                p_rel = f"tests/{p.relative_to(tests_dir).as_posix()}"
                if p_rel not in preserve_norm:
                    p.unlink(missing_ok=True)
                    log.raw(f'    cleaned: {sub}')
        except OSError as exc:
            log.action(f'Could not remove {sub}: {exc}', action=Action.WARN)
        if store is not None and not p.exists():
            tests_rel = f"tests/{sub.lstrip('/')}"
            _fmt, tname, _cpath = gap_mod.classify_gap_test_path(tests_rel, 'gap_')
            if tname:
                store.todo.delete(tname)


def _cleanup_et_tests(
    root: Path,
    et_tests: dict[str, dict[str, str]],
    *,
    store: store_mod.Store | None = None,
    preexisting_untracked: set[str] | list[str] | tuple[str, ...] = (),
) -> None:
    """Remove candidate untracked test files/dirs under *root*/tests without touching tracked or pre-existing files."""
    pre = set(preexisting_untracked)
    paths: set[str] = set()
    for mapping in et_tests.values():
        for cpath in mapping.values():
            norm_cp = cpath.rstrip('/')
            if norm_cp not in pre and cpath not in pre:
                paths.add(norm_cp)
    tracked: set[str] = set()
    if (root / '.git').exists():
        gs = git_status_all(root)
        for rel in gs['by_type']['untracked']['tests']['all']:
            if rel in pre:
                continue
            if gap_mod.is_gap_test_path(rel, 'gap_'):
                paths.add(rel)
        tracked = {
            p.strip()
            for p in git(root, 'ls-files', 'tests/').stdout.splitlines()
            if p.strip()
        }
    safe_paths = {
        rel for rel in paths
        if not any(t == rel or t.startswith(f'{rel}/') for t in tracked)
    }
    _cleanup_untracked_tests(root, safe_paths, store=store, preserve=pre | tracked)
    if store is not None:
        for mapping in et_tests.values():
            for tn, cpath in mapping.items():
                if tn and not (root / cpath.rstrip('/')).exists():
                    store.todo.delete(tn)


def _gap_test_fortran_files_in(root: Path, fmt: str, cpath: str) -> list[Path]:
    """Return all .f/.f90 sources and companion headers for one extracted gap test under *root*."""
    if fmt == 'e2e_multi':
        d = root / cpath.rstrip('/')
        if not d.is_dir():
            return []
        exts = _FORTRAN_EXTS | gap_mod.GAP_COMPANION_EXTS
        return sorted(p for p in d.rglob('*') if p.suffix.lower() in exts)
    p = root / cpath
    files = [p] if p.exists() and p.suffix.lower() in _FORTRAN_EXTS else []
    if p.parent.is_dir():
        for comp in sorted(p.parent.iterdir()):
            if comp.is_file() and comp.suffix.lower() in gap_mod.GAP_COMPANION_EXTS \
                    and comp.stem.startswith(p.stem):
                files.append(comp)
    return files


def _load_cfg_safe(config_path: str) -> dict[str, Any] | None:
    if not config_path:
        return None
    p = Path(config_path)
    if not p.is_file():
        return None
    try:
        return edd_config.load_config(p, resolve_plan_now=False)
    except Exception:
        try:
            raw = json.loads(p.read_text(encoding='utf-8'))
            return raw if isinstance(raw, dict) else None
        except Exception:
            return None


def _build_et_prompt(
    root: Path,
    *,
    stem: str,
    subdir: str,
    fail_summary: str,
    src_file: str,
    build_log: str,
    baseline: bool,
    verify_attempt: int,
    supervisor_hint: str = '',
) -> str:
    """Assemble error-to-test prompt using *root*/config.json or PROJECT_ROOT."""
    key = 'error_to_test_baseline' if baseline else 'error_to_test'
    kwargs = dict(
        stem=stem,
        subdir=subdir,
        fail_summary=fail_summary[:1200],
        src_file=src_file,
        build_log=build_log,
    )
    prompt_text = ''
    for candidate_root in (root, edd_config.PROJECT_ROOT):
        cfg = edd_config.load_root_config(candidate_root, missing_ok=True)
        lines = (cfg.get('prompt') or {}).get(key)
        if lines:
            seq = lines if isinstance(lines, list) else [lines]
            prompt_text = '\n'.join(seq).format(**kwargs)
            break
    if not prompt_text:
        prompt_text = fix_mod.et_task_prompt(
            stem=stem,
            subdir=subdir,
            fail_summary=fail_summary[:1200],
            src_file=src_file,
            build_log=build_log,
            baseline=baseline,
        )
    if verify_attempt > 1 and not baseline:
        prompt_text = (
            f'**注意:这是你第{verify_attempt}次尝试,前面的案例已被弃用,'
            f'请换一种思路重新生成。**\n\n' + prompt_text
        )
    hint = supervisor_hint.strip()
    if hint:
        prompt_text = f'## Supervisor 干预与定位提示\n{hint}\n\n{prompt_text}'
    return prompt_text


def _extract_et_tests_from_commit(
    root: Path,
    commit_sha: str,
) -> dict[str, dict[str, str]]:
    """Inspect *commit_sha* in *root* and classify committed gap test paths."""
    if not commit_sha or not (root / '.git').exists():
        return {}
    proc = subprocess.run(
        ['git', '-C', str(root), 'show', '--name-only', '--pretty=format:', commit_sha],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        return {}
    et_tests: dict[str, dict[str, str]] = {}
    for line in sorted(raw.strip() for raw in proc.stdout.splitlines() if raw.strip()):
        fmt, tname, cpath = gap_mod.classify_gap_test_path(line, 'gap_')
        if fmt and tname:
            et_tests.setdefault(fmt, {})[tname] = cpath
    return et_tests


def _stale_failure_reason(
    store: store_mod.Store, corpus: str, key: str, fail_status: str,
    baseline: bool, config_path: str,
) -> str:
    """Recheck conversion evidence; other stages require their own build/run gate.

    Store status alone cannot invalidate a failure: sweep and bisect failures
    may exist only in the caller's in-memory overlay. A non-stub conversion
    product is the same evidence used by the pending-conversion scan.
    """
    if baseline or key == st.BASELINE_KEY or fail_status != st.STATE_F2C_FAIL:
        return ''
    row = store.stems.get(corpus, key)
    cfg = _load_cfg_safe(config_path)
    if not cfg or not cfg.get('target_dir'):
        return ''
    if not f2c_mod.converted(Path(cfg['target_dir']) / 'cpp_candidates', key):
        return ''
    status = str(row['status']) if row else 'unrecorded'
    return f'conversion already present for {key} (current stored status: {status}); rescan required'


# ── Activity 1: u_fix_begin ──────────────────────────────────────────────

@activity.defn(name=ACT_FIX_BEGIN)
def u_fix_begin(inp: FixBeginInput) -> FixBeginResult:
    """Once-per-fix-cycle entry unit (outside ``extract_loop``, resolves C2/C3)."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    unit_key = f'fix:begin:{corpus}:{inp.key}:{inp.fix_round}'
    commit_unit_key = f'fix:et_commit:{corpus}:{inp.key}:{inp.fix_round}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='fix_begin', attempt=1)

        n_attempts = s.stems.get_fix_attempt(corpus, inp.key)
        stale_reason = _stale_failure_reason(
            s, corpus, inp.key, inp.fail_status, inp.baseline, inp.config_path,
        )
        if stale_reason:
            out = asdict(FixBeginResult(
                failure_stale=True, fix_attempt=n_attempts,
                reason=stale_reason, corpus=corpus,
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        if n_attempts >= inp.max_fix_attempts:
            res = FixBeginResult(
                budget_exhausted=True,
                fix_attempt=n_attempts,
                reason=f'auto-fix gave up after {inp.max_fix_attempts} attempts',
                corpus=corpus,
            )
            out = asdict(res)
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        fix_attempt = s.stems.bump_fix_attempt(corpus, inp.key)
        src_before_hash = src_tree_hash(root, 'src') if (root / '.git').exists() else ''
        head_before = _safe_git_head(root)
        fail_summary = inp.fail_details if inp.fail_details else inp.fail_status

        src_file = ''
        if not inp.baseline and inp.config_path:
            cfg = _load_cfg_safe(inp.config_path)
            if cfg is not None:
                src_file = fix_mod._find_src_file(cfg, inp.stem)

        log.action(f'{inp.key} ({inp.fail_status}) attempt {fix_attempt}', action=Action.INFO)
        res = FixBeginResult(
            budget_exhausted=False,
            fix_attempt=fix_attempt,
            src_before_hash=src_before_hash,
            head_before=head_before,
            fail_summary=fail_summary,
            src_file=src_file,
            corpus=corpus,
        )
        out = asdict(res)
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    # A stale or budget-exhausted request consumed no attempt. Re-evaluate it if
    # the same round is resumed after another conversion or raised budget, while
    # preserving charged attempts.
    with store_mod.Store(dpath) as s:
        prior = s.units.get(unit_key)
        prior_res = (prior.get('result') or {}) if prior else {}
        retry_stale = bool(prior_res.get('failure_stale') or prior_res.get('budget_exhausted'))

    unit_res = run_unit(
        unit_key,
        _body,
        kind='fix_begin',
        skip_if_completed=not retry_stale,
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)

    # Dynamically check whether u_et_commit_gap is already completed in Store
    # (from a prior paused run or from u_reconcile_crash trailer backfill).
    with store_mod.Store(dpath) as s:
        if unit_res.skipped:
            reason = _stale_failure_reason(
                s, corpus, inp.key, inp.fail_status, inp.baseline, inp.config_path,
            )
            if reason:
                data.update(failure_stale=True, reason=reason)
        commit_row = s.units.get_completed(commit_unit_key)
        if commit_row is not None:
            commit_data = dict(commit_row.get('result') or {})
            eid = str(commit_data.get('et_entry_id') or '')
            eids = [str(x) for x in (commit_data.get('et_entry_ids') or []) if x]
            eids = eids or ([eid] if eid else [])
            missing = [x for x in eids if s.todo.get(x) is None] if eids else []
            if missing:
                all_committed = all(s.units.has_completed_tdd_commit(x) for x in missing)
                data['et_already_committed'] = False
                data['failure_stale'] = True
                if all_committed:
                    data['reason'] = (
                        f'cached et_commit {commit_unit_key} references todo '
                        f'entry/entries already settled via tdd:commit: {", ".join(missing)}'
                    )
                else:
                    data['reason'] = (
                        f'orphaned et_commit {commit_unit_key} references missing '
                        f'todo entry/entries: {", ".join(missing)}'
                    )
            else:
                data['et_already_committed'] = True
                data['et_entry_id'] = eid
                data['et_entry_ids'] = eids

    return FixBeginResult(**{k: v for k, v in data.items() if k in FixBeginResult.__dataclass_fields__})


# ── Activity 2: u_et_agent ───────────────────────────────────────────────

@activity.defn(name=ACT_ET_AGENT)
def u_et_agent(inp: EtAgentInput) -> EtAgentResult:
    """Run error-to-test extraction agent with explicit ``verify_attempt`` (C3)."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    unit_key = f'fix:et_agent:{corpus}:{inp.key}:{inp.fix_round}:{inp.verify_attempt}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_agent', attempt=inp.verify_attempt)

        head_before = _safe_git_head(root) or inp.head_before
        pre_untracked_tests: list[str] = []
        pre_dirty_tests: list[str] = []
        pre_dirty_src: list[str] = []
        if (root / '.git').exists():
            gs0 = git_status_all(root)['by_type']
            pre_untracked_tests = sorted(gs0['untracked']['tests']['all'])
            pre_dirty_tests = sorted(set(
                gs0['modified']['tests']['all']
                + gs0['deleted']['tests']['all']
            ))
            pre_dirty_src = sorted(set(
                gs0['modified']['src']['all']
                + gs0['deleted']['src']['all']
                + gs0['untracked']['src']['all']
                + gs0['staged']['src']['all']
            ))
        subdir = inp.key.split('/', 1)[0] if '/' in inp.key else inp.key
        stem = inp.stem or inp.key
        prompt = _build_et_prompt(
            root,
            stem=stem,
            subdir=subdir,
            fail_summary=inp.fail_summary,
            src_file=inp.src_file,
            build_log=inp.log_path,
            baseline=bool(inp.baseline),
            verify_attempt=int(inp.verify_attempt),
            supervisor_hint=inp.supervisor_hint,
        )

        hb_bridge = _make_hb_bridge(handle)
        handle.heartbeat({'phase': 'et_agent_start', 'key': inp.key, 'verify_attempt': inp.verify_attempt})
        log_file = root / 'edd_log' / f'edd_{log.file_ts()}_{stem}.log'

        if inp.dry_run:
            rc = 0
        else:
            with events.use_sink(sink):
                try:
                    run_kwargs: dict[str, Any] = {
                        'agent': inp.agent or None,
                        'continue_session': False,
                        'log_path': log_file,
                        'timeout': inp.agent_timeout if inp.agent_timeout > 0 else None,
                        'on_heartbeat': hb_bridge,
                        'heartbeat_interval': inp.heartbeat_interval,
                        'event_sink': sink,
                    }
                    if 'role' in inspect.signature(agent_mod.run).parameters:
                        run_kwargs['role'] = 'error_to_test'
                    rc = agent_mod.run(
                        prompt,
                        f'error-to-test for {inp.key}',
                        root,
                        **run_kwargs,
                    )
                except agent_mod.AgentCallFailed as exc:
                    log.action(f'agent call failed for {inp.key}: {exc}', action=Action.FAIL)
                    out = asdict(EtAgentResult(
                        ok=False,
                        agent_failed=True,
                        head_before=head_before,
                        reason=str(exc),
                    ))
                    events.emit_unit_finish(sink, unit_key, status='failed', result=out)
                    return UnitResult(
                        unit_key=unit_key,
                        status=UnitStatus.FAILED.value,
                        data=out,
                    )

        if rc != 0:
            log.action(f'agent call failed for {inp.key}: rc={rc}', action=Action.FAIL)
            out = asdict(EtAgentResult(
                ok=False,
                agent_failed=True,
                head_before=head_before,
                reason=f'rc={rc}',
            ))
            events.emit_unit_finish(sink, unit_key, status='failed', result=out)
            return UnitResult(
                unit_key=unit_key,
                status=UnitStatus.FAILED.value,
                data=out,
            )

        out = asdict(EtAgentResult(
            ok=True,
            agent_failed=False,
            head_before=head_before,
            preexisting_untracked_tests=pre_untracked_tests,
            preexisting_dirty_src=pre_dirty_src,
            preexisting_dirty_tests=pre_dirty_tests,
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_agent',
        db_path=dpath,
        repo_root=root,
        heartbeat_interval_s=0,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtAgentResult(**{k: v for k, v in data.items() if k in EtAgentResult.__dataclass_fields__})


# ── Activity 3: u_et_verify_structure ────────────────────────────────────

@activity.defn(name=ACT_ET_VERIFY_STRUCTURE)
def u_et_verify_structure(inp: EtVerifyStructureInput) -> EtVerifyStructureResult:
    """Run ``et_verify_a`` (explicit ``head_before`` — C1) + collect + structure check."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    unit_key = f'fix:et_struct:{corpus}:{inp.key}:{inp.fix_round}:{inp.verify_attempt}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_verify_structure', attempt=inp.verify_attempt)

        # 1. HEAD guard (exact logic of error_to_test_mods.et_verify_a,
        #    while never resetting across script-authored or harness commits)
        cfg = _load_cfg_safe(inp.config_path)
        corpus_src, corpus_build = corpus_guard_paths(cfg, root)
        head_now = _safe_git_head(root)
        if inp.head_before and head_now and head_now != inp.head_before:
            if not git_is_ancestor(root, inp.head_before, head_now):
                log.action(
                    f'HEAD moved but {inp.head_before[:8]} is not an ancestor '
                    f'of {head_now[:8]} — leaving HEAD untouched',
                    action=Action.FAIL,
                )
            else:
                authors = git_log_authors(root, inp.head_before, head_now)
                if authors and all('/' in a for a in authors):
                    log.action(
                        f'HEAD advanced by script-authored commit(s) '
                        f'({", ".join(authors)}) — leaving HEAD untouched',
                        action=Action.WARN,
                    )
                elif any('/' in a for a in authors):
                    log.action(
                        f'HEAD includes script-authored commit(s) '
                        f'({", ".join(authors)}) — leaving HEAD untouched',
                        action=Action.WARN,
                    )
                else:
                    changed_files = [
                        p.strip()
                        for p in git(root, 'diff', '--name-only', inp.head_before, head_now).stdout.splitlines()
                        if p.strip()
                    ]
                    protected = ('tests/', 'src/') + tuple(
                        f"{p.rstrip('/')}/" for p in (corpus_src, corpus_build) if p
                    )
                    touches_protected = any(
                        p == pref.rstrip('/') or p.startswith(pref)
                        for p in changed_files
                        for pref in protected
                    )
                    if touches_protected:
                        log.action(
                            f'agent moved git HEAD during extraction '
                            f'({head_now[:8]} -> reset to {inp.head_before[:8]})',
                            action=Action.FAIL,
                        )
                        git_reset_mixed(root, inp.head_before)
                    else:
                        log.action(
                            f'HEAD moved on non-protected paths ({", ".join(changed_files[:4])}) '
                            f'— leaving HEAD untouched',
                            action=Action.WARN,
                        )

        # 2. Protected-path guard (scoped against pre-existing dirty files — H01)
        pre_untracked_tests = set(inp.preexisting_untracked_tests)
        pre_dirty_src = set(inp.preexisting_dirty_src)
        pre_dirty_tests = set(inp.preexisting_dirty_tests)

        gs = git_status_all(root, source_prefix=corpus_src, build_prefix=corpus_build)
        t = gs['by_type']
        ok = True
        reasons: list[str] = []

        old_test_mods = [
            p for p in (t['modified']['tests']['all'] + t['deleted']['tests']['all'])
            if p not in pre_dirty_tests
        ]
        if not gverify(
            not old_test_mods,
            f'Agent modified existing test files: {old_test_mods}',
            root,
            '',
            ok_msg='Agent did not modify existing test files',
        ):
            ok = False
            reasons.append(f'modified existing tests: {old_test_mods}')
            git_checkout(root, old_test_mods)

        src_mods = [
            p for p in (t['modified']['src']['all'] + t['untracked']['src']['all'])
            if p not in pre_dirty_src
        ]
        if not gverify(
            not src_mods,
            f'Agent modified src/: {src_mods}',
            root,
            '',
            ok_msg='Agent did not modify src/',
        ):
            ok = False
            reasons.append(f'modified src/: {src_mods}')

        corpus_mods = t['modified']['corpus'] + t['untracked']['corpus']
        if not gverify(
            not corpus_mods,
            f'Agent modified the corpus source/build: {corpus_mods}',
            root,
            corpus_src,
            ok_msg='Agent did not modify the corpus source/build',
        ):
            ok = False
            reasons.append(f'modified corpus: {corpus_mods}')

        src_bad = [
            p for p in (t['deleted']['src']['all'] + t['staged']['src']['all'])
            if p not in pre_dirty_src
        ]
        if not gverify(
            not src_bad,
            f'Agent changed src/ (deleted/staged): {src_bad}',
            root,
            '',
            ok_msg='Agent did not change src/ (deleted/staged)',
        ):
            ok = False
            reasons.append(f'changed src/ (deleted/staged): {src_bad}')

        if not ok:
            owned_untracked_tests = (
                set(git_status_all(root)['by_type']['untracked']['tests']['all'])
                - pre_untracked_tests
            )
            _cleanup_untracked_tests(root, owned_untracked_tests, store=s)
            tracked_new_src = sorted({
                p for p in (
                    t['modified']['src']['all']
                    + t['deleted']['src']['all']
                    + t['staged']['src']['all']
                )
                if p not in pre_dirty_src
            })
            if tracked_new_src:
                git_checkout(root, tracked_new_src)
            untracked_new_src = [
                p for p in t['untracked']['src']['all']
                if p not in pre_dirty_src
            ]
            if untracked_new_src:
                remove_untracked(root, untracked_new_src, 'src')
            out = asdict(EtVerifyStructureResult(ok=False, reason='; '.join(reasons)))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        # 3. Collect untracked gap tests (owned by this extraction run only)
        gs2 = git_status_all(root)
        changed = set(gs2['by_type']['untracked']['tests']['all']) - pre_untracked_tests
        et_tests: dict[str, dict[str, str]] = {}
        for rel in sorted(changed):
            fmt, tname, cpath = gap_mod.classify_gap_test_path(rel, 'gap_')
            if fmt and tname:
                et_tests.setdefault(fmt, {})[tname] = cpath

        if not et_tests:
            log.action('No gap test files found under tests/', action=Action.WARN)
            _cleanup_untracked_tests(root, changed, store=s)
            stale_reason = _stale_failure_reason(
                s, corpus, inp.key, inp.fail_status, inp.baseline, inp.config_path,
            )
            out = asdict(EtVerifyStructureResult(
                ok=False, failure_stale=bool(stale_reason),
                reason=stale_reason or 'no gap test files found under tests/',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        unaccounted = gap_mod.find_unaccounted_test_paths(et_tests, changed, 'gap_')
        if unaccounted:
            msg = (
                f'Unclassified untracked test files: {unaccounted[:10]} — '
                f'name companion headers gap_<name>.inc/.h or use tests/e2e_multi/gap_<name>/'
            )
            log.action(msg, action=Action.FAIL)
            _cleanup_untracked_tests(root, changed, store=s)
            out = asdict(EtVerifyStructureResult(ok=False, reason=msg))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        # 4. Structural check (e2e_multi requires CMakeLists.txt + f2c_convert.txt;
        #    unit gap tests must pass ruff check so pre-commit will not reject commit)
        struct_ok = True
        struct_reasons: list[str] = []
        ruff_bin = shutil.which('ruff')
        for fmt in sorted(et_tests):
            for _tn, cp in sorted(et_tests[fmt].items()):
                if fmt == 'e2e_multi':
                    test_dir = root / cp.rstrip('/')
                    missing = [
                        n for n in ('CMakeLists.txt', 'f2c_convert.txt')
                        if not (test_dir / n).exists()
                    ]
                    if missing:
                        msg = f'{cp} missing: {", ".join(missing)}'
                        log.action(msg, action=Action.FAIL)
                        struct_ok = False
                        struct_reasons.append(msg)
                elif fmt == 'unit' and ruff_bin:
                    rp = subprocess.run(
                        [ruff_bin, 'check', str(root / cp)],
                        capture_output=True, text=True, check=False,
                    )
                    if rp.returncode != 0:
                        detail = (rp.stdout + rp.stderr).strip().splitlines()[:5]
                        msg = f'{cp} failed ruff check: {" | ".join(detail)}'
                        log.action(msg, action=Action.FAIL)
                        struct_ok = False
                        struct_reasons.append(msg)

        if not struct_ok:
            _cleanup_et_tests(
                root,
                et_tests,
                store=s,
                preexisting_untracked=pre_untracked_tests,
            )
            out = asdict(EtVerifyStructureResult(ok=False, reason='; '.join(struct_reasons)))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        test_names = sorted(tn for m in et_tests.values() for tn in m.keys())
        tests_wh = worktree_hash(root, 'tests') if (root / '.git').exists() else ''
        out = asdict(EtVerifyStructureResult(
            ok=True,
            test_names=test_names,
            et_tests=et_tests,
            tests_worktree_hash=tests_wh,
            preexisting_untracked_tests=sorted(pre_untracked_tests),
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_verify_structure',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtVerifyStructureResult(
        **{k: v for k, v in data.items() if k in EtVerifyStructureResult.__dataclass_fields__}
    )


# ── Activity 4: u_et_verify_fortran_safe ─────────────────────────────────

@activity.defn(name=ACT_ET_VERIFY_FORTRAN_SAFE)
def u_et_verify_fortran_safe(inp: EtVerifyFortranSafeInput) -> EtVerifyResult:
    """Reject ``/*`` byte sequences that break ``gfortran -cpp`` preprocessing."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, '')
    unit_key = (
        f'fix:et_fsafe:{corpus}:{inp.key}:{inp.fix_round}:'
        f'{inp.verify_attempt}:{inp.tests_worktree_hash}'
    )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_verify_fortran_safe', attempt=inp.verify_attempt)

        ok = True
        reasons: list[str] = []
        for fmt in sorted(inp.et_tests):
            for _tn, cp in sorted(inp.et_tests[fmt].items()):
                for fpath in _gap_test_fortran_files_in(root, fmt, cp):
                    data = fpath.read_bytes()
                    for bad in et_mods._FORTRAN_CPP_UNSAFE:
                        if bad in data:
                            msg = (
                                f'{fpath}: contains {bad.decode()} — '
                                f'breaks gfortran -cpp preprocessing'
                            )
                            log.action(msg, action=Action.FAIL)
                            ok = False
                            reasons.append(msg)

        if not ok:
            _cleanup_et_tests(
                root,
                inp.et_tests,
                store=s,
                preexisting_untracked=inp.preexisting_untracked_tests,
            )

        out = asdict(EtVerifyResult(ok=ok, reason='; '.join(reasons)))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_verify_fortran_safe',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtVerifyResult(**{k: v for k, v in data.items() if k in EtVerifyResult.__dataclass_fields__})


# ── Activity 5: u_et_verify_fails ────────────────────────────────────────

@activity.defn(name=ACT_ET_VERIFY_FAILS)
def u_et_verify_fails(inp: EtVerifyFailsInput) -> EtVerifyResult:
    """Confirm the gap test reproduces the bug on alforce (and passes Fortran)."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, '')
    unit_key = (
        f'fix:et_fails:{corpus}:{inp.key}:{inp.fix_round}:'
        f'{inp.verify_attempt}:{inp.tests_worktree_hash}'
    )

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_verify_fails', attempt=inp.verify_attempt)
        handle.heartbeat({'phase': 'et_verify_fails', 'key': inp.key})

        if inp.dry_run:
            out = asdict(EtVerifyResult(ok=True, reason='dry_run'))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        ok = True
        reason = ''
        for fmt in sorted(inp.et_tests):
            for tn, cp in sorted(inp.et_tests[fmt].items()):
                log.action(f'    Verifying {tn} ({fmt}) ...', action=Action.INFO)
                failed_cfgs: list[tuple[str, bool]] = []
                if fmt == 'unit':
                    fails = verify_mod.verify_unit_test_fails(root / cp)
                else:
                    if 'failed_configs' in inspect.signature(verify_mod.verify_test_fails).parameters:
                        fails = verify_mod.verify_test_fails(tn, failed_configs=failed_cfgs)
                    else:
                        fails = verify_mod.verify_test_fails(tn)
                if not gverify(
                    fails,
                    f'{fmt} test {tn} does not FAIL — invalid test case',
                    root,
                    ok_msg=f'{fmt} test {tn} FAILs on alforce (expected) — valid gap test',
                ):
                    ok = False
                    reason = f'{fmt} test {tn} does not FAIL'
                    break
                if fmt in ('e2e_single', 'e2e_multi'):
                    pt_sig = inspect.signature(verify_mod.verify_test_passes_fortran).parameters
                    if failed_cfgs and 'fc' in pt_sig and 'int8' in pt_sig:
                        fortran_ok = any(
                            verify_mod.verify_test_passes_fortran(tn, fc=fc, int8=4 if not i8 else 8)
                            for fc, i8 in failed_cfgs
                        )
                    else:
                        fortran_ok = verify_mod.verify_test_passes_fortran(tn)
                    if not gverify(
                        fortran_ok,
                        f'Fortran binary not found for {tn}',
                        root,
                        ok_msg=f'Fortran binary found for {tn}',
                    ):
                        ok = False
                        reason = f'Fortran binary not found for {tn}'
                        break
            if not ok:
                break

        if not ok:
            _cleanup_et_tests(
                root,
                inp.et_tests,
                store=s,
                preexisting_untracked=inp.preexisting_untracked_tests,
            )

        out = asdict(EtVerifyResult(ok=ok, reason=reason))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_verify_fails',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtVerifyResult(**{k: v for k, v in data.items() if k in EtVerifyResult.__dataclass_fields__})


# ── Activity 6: u_et_commit_gap ──────────────────────────────────────────

@activity.defn(name=ACT_ET_COMMIT_GAP)
def u_et_commit_gap(inp: EtCommitGapInput) -> EtCommitGapResult:
    """Commit gap test(s) with ``ALForce-Unit`` trailer + atomic ``Store.tx()``.

    Handles the crash window "gap committed before todo registered": if
    ``u_reconcile_crash`` already backfilled ``units[unit_key]`` from the
    git trailer, skips ``git commit`` and recovers ``et_entry_id`` + registers
    the ``todo`` entry atomically in ``Store``.
    """
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, '')
    unit_key = f'fix:et_commit:{corpus}:{inp.key}:{inp.fix_round}'

    with store_mod.Store(dpath) as s:
        existing = s.units.get(unit_key)
        if existing is not None and existing.get('status') == UnitStatus.COMPLETED.value:
            prev_data = dict(existing.get('result') or {})
            prev_entry_id = str(prev_data.get('et_entry_id') or '')
            prev_entry_ids = [str(x) for x in (prev_data.get('et_entry_ids') or []) if x]
            prev_commit = str(existing.get('git_commit') or prev_data.get('git_commit') or '')
            if prev_entry_id:
                prev_data['skipped'] = True
                prev_data.setdefault('ok', True)
                prev_data.setdefault('et_done', True)
                prev_data.setdefault('git_commit', prev_commit)
                prev_data['et_entry_ids'] = prev_entry_ids or [prev_entry_id]
                return EtCommitGapResult(
                    **{k: v for k, v in prev_data.items() if k in EtCommitGapResult.__dataclass_fields__}
                )

            # Backfilled from git trailer by u_reconcile_crash before Store.tx() ran:
            # skip git commit, derive entry_id(s) from the committed files, register todo.
            et_tests = inp.et_tests or _extract_et_tests_from_commit(root, prev_commit)
            if et_tests:
                all_entries = [
                    (fmt, tn)
                    for fmt in sorted(et_tests)
                    for tn in sorted(et_tests[fmt])
                ]
                entry_id = all_entries[0][1]
                entry_ids = [tn for _, tn in all_entries]
                res = EtCommitGapResult(
                    ok=True,
                    et_done=True,
                    et_entry_id=entry_id,
                    et_entry_ids=entry_ids,
                    git_commit=prev_commit,
                    reason='recovered from git trailer backfill',
                    skipped=True,
                )
                with s.tx():
                    for fmt, tn in all_entries:
                        if s.todo.get(tn) is None:
                            s.todo.upsert(todo_v2.Entry(
                                id=tn,
                                status='open',
                                kind=fmt,
                                stem=inp.stem or inp.key,
                                test='',
                                fail_type=inp.fail_status or 'OTHER',
                                configs=[],
                                created=log.now_str(),
                                corpus=corpus,
                                stage=inp.stage or '',
                            ))
                    s.units.finish(
                        unit_key,
                        status=UnitStatus.COMPLETED.value,
                        result=asdict(res),
                        git_commit=prev_commit,
                        finished=str(existing.get('finished') or existing.get('started') or '') or None,
                        corpus=corpus,
                        stage=inp.stage,
                        parent_workflow_id=inp.parent_workflow_id,
                        parent_unit_key=inp.parent_unit_key,
                    )
                gap_mod.archive_et_reports(root, entry_id)
                return res

        wf_id, run_id, attempt_no = _activity_meta()
        s.units.start(
            unit_key,
            workflow_id=wf_id,
            run_id=run_id,
            kind='et_commit_gap',
            attempt=attempt_no,
            corpus=corpus,
            stage=inp.stage,
            parent_workflow_id=inp.parent_workflow_id,
            parent_unit_key=inp.parent_unit_key,
        )
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_commit_gap', attempt=attempt_no)

        try:
            if not inp.et_tests:
                res = EtCommitGapResult(
                    ok=False,
                    et_done=False,
                    reason='no gap tests supplied to u_et_commit_gap',
                )
                s.units.finish(
                    unit_key,
                    status=UnitStatus.FAILED.value,
                    result=asdict(res),
                    corpus=corpus,
                    stage=inp.stage,
                    parent_workflow_id=inp.parent_workflow_id,
                    parent_unit_key=inp.parent_unit_key,
                )
                events.emit_unit_finish(sink, unit_key, status='failed', result=asdict(res))
                return res

            untracked_tests = (
                [
                    p for p in git_status_all(root)['by_type']['untracked']['tests']['all']
                    if p not in set(inp.preexisting_untracked_tests)
                ]
                if (root / '.git').exists()
                else []
            )
            commit_paths = gap_mod.collect_gap_commit_paths(inp.et_tests, untracked_tests, 'gap_')
            all_entries = [
                (fmt, tn)
                for fmt in sorted(inp.et_tests)
                for tn in sorted(inp.et_tests[fmt])
            ]
            first_fmt, first_test = all_entries[0]
            entry_ids = [tn for _, tn in all_entries]
            base_msg = et_mods.gap_commit_message(first_test)
            msg = append_unit_trailer(base_msg, unit_key)

            commit_sha = ''
            if not inp.dry_run:
                me = git_config_user_name(root)
                aname = _safe_agent_name(inp.agent, role='error_to_test', repo_root=root)
                author = f'{me}/{aname}' if me else aname
                rc, out_msg = git_commit(root, commit_paths, msg, author=author)
                if rc != 0:
                    log.action(f'git commit gap failed: {out_msg[-200:]}', action=Action.WARN)
                    _cleanup_et_tests(
                        root,
                        inp.et_tests,
                        store=s,
                        preexisting_untracked=inp.preexisting_untracked_tests,
                    )
                    _cleanup_untracked_tests(
                        root,
                        [p for p in commit_paths if p.startswith('tests/')],
                        store=s,
                    )
                    res = EtCommitGapResult(
                        ok=False,
                        et_done=False,
                        reason=f'git commit failed (rc={rc}): {out_msg[-200:]}',
                    )
                    s.units.finish(
                        unit_key,
                        status=UnitStatus.FAILED.value,
                        result=asdict(res),
                        corpus=corpus,
                        stage=inp.stage,
                        parent_workflow_id=inp.parent_workflow_id,
                        parent_unit_key=inp.parent_unit_key,
                    )
                    events.emit_unit_finish(sink, unit_key, status='failed', result=asdict(res))
                    return res
                commit_sha = _safe_git_head(root)
                log.action(f'git commit gap test: {base_msg}', action=Action.COMMIT)

            entry_id = first_test
            res = EtCommitGapResult(
                ok=True,
                et_done=True,
                et_entry_id=entry_id,
                et_entry_ids=entry_ids,
                git_commit=commit_sha,
                skipped=False,
            )

            # Single atomic transaction: register all extracted todo entries + mark unit completed
            with s.tx():
                for fmt, tn in all_entries:
                    prev_entry = s.todo.get(tn)
                    kept_configs = list(prev_entry.configs) if prev_entry is not None and prev_entry.configs else []
                    kept_ft = (
                        prev_entry.fail_type
                        if prev_entry is not None and prev_entry.fail_type and prev_entry.fail_type != 'OTHER'
                        else (inp.fail_status or 'OTHER')
                    )
                    s.todo.upsert(todo_v2.Entry(
                        id=tn,
                        status='open',
                        kind=fmt,
                        stem=inp.stem or inp.key,
                        test='',
                        fail_type=kept_ft,
                        configs=kept_configs,
                        created=(prev_entry.created if prev_entry is not None and prev_entry.created else log.now_str()),
                        corpus=corpus,
                        stage=inp.stage or '',
                    ))
                s.units.finish(
                    unit_key,
                    status=UnitStatus.COMPLETED.value,
                    result=asdict(res),
                    git_commit=commit_sha,
                    corpus=corpus,
                    stage=inp.stage,
                    parent_workflow_id=inp.parent_workflow_id,
                    parent_unit_key=inp.parent_unit_key,
                )

            gap_mod.archive_et_reports(root, entry_id)
            log.action(f'registered todo entry {", ".join(entry_ids)} ({first_fmt})', action=Action.INFO)
            events.emit_unit_finish(
                sink,
                unit_key,
                status='completed',
                git_commit=commit_sha,
                result=asdict(res),
            )
            return res
        except Exception as exc:
            s.units.finish(
                unit_key,
                status=UnitStatus.FAILED.value,
                result={'error': str(exc)},
                corpus=corpus,
                stage=inp.stage,
                parent_workflow_id=inp.parent_workflow_id,
                parent_unit_key=inp.parent_unit_key,
            )
            events.emit_unit_finish(
                sink,
                unit_key,
                status='failed',
                result={'error': str(exc)},
            )
            raise


# ── Activity 7: u_et_check_extracted ─────────────────────────────────────

@activity.defn(name=ACT_ET_CHECK_EXTRACTED)
def u_et_check_extracted(inp: EtCheckExtractedInput) -> EtCheckExtractedResult:
    """Extraction exhausted: clean up, land ``_landing_status`` in Store, return ``giveup``."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    unit_key = f'fix:et_exhausted:{corpus}:{inp.key}:{inp.fix_round}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_check_extracted', attempt=1)

        if (root / '.git').exists():
            gs = git_status_all(root)
            files = {
                f for f in gs['by_type']['untracked']['tests']['all']
                if gap_mod.is_gap_test_path(f, 'gap_')
            }
            _cleanup_untracked_tests(root, files, store=s)

        status = _landing_status_for(inp.fail_status)
        if status is None:
            log.action(
                'error-to-test extraction failed — F2C phase keeps no state',
                action=Action.FAIL,
            )
        elif inp.key and inp.key != st.BASELINE_KEY:
            s.stems.set_status(corpus, inp.key, status)
            log.action(
                f'error-to-test extraction failed — stem stays {st.color_status(status)}',
                action=Action.FAIL,
            )

        res = EtCheckExtractedResult(
            fix_outcome='giveup',
            landed_status=status or '',
            reason='extraction exhausted all verify retries',
        )
        out = asdict(res)
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_check_extracted',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtCheckExtractedResult(
        **{k: v for k, v in data.items() if k in EtCheckExtractedResult.__dataclass_fields__}
    )


# ── Activity 8: u_et_verify_tdd ──────────────────────────────────────────

@activity.defn(name=ACT_ET_VERIFY_TDD)
def u_et_verify_tdd(inp: EtVerifyTddInput) -> EtVerifyTddResult:
    """Verify ``tests/`` clean and ``et_entry_id`` marked ``done`` in ``Store``."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, '')
    unit_key = f'fix:et_verify_tdd:{corpus}:{inp.key}:{inp.fix_round}:{inp.et_entry_id}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='et_verify_tdd', attempt=1)

        if (root / '.git').exists():
            gs = git_status_all(root)
            tests_dirty = (
                gs['by_type']['modified']['tests']['all']
                + gs['by_type']['untracked']['tests']['all']
                + gs['by_type']['deleted']['tests']['all']
            )
            if not gverify(
                not tests_dirty,
                f'tdd_loop modified tests/: {tests_dirty[:10]}',
                root,
                'tests',
                ok_msg='tdd_loop did not modify tests/',
            ):
                out = asdict(EtVerifyTddResult(
                    ok=False,
                    fix_outcome='retry',
                    reason=f'tests/ dirty after TDD: {tests_dirty[:10]}',
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out

        check_ids = list(inp.et_entry_ids) or ([inp.et_entry_id] if inp.et_entry_id else [])
        for eid in check_ids:
            entry = s.todo.get(eid)
            done = entry is not None and entry.status == 'done'
            if not done:
                st_val = entry.status if entry is not None else 'missing'
                out = asdict(EtVerifyTddResult(
                    ok=False,
                    fix_outcome='retry',
                    reason=f'todo entry {eid} not marked done (status={st_val})',
                ))
                events.emit_unit_finish(sink, unit_key, status='completed', result=out)
                return out

        tests_root = (root / 'tests') if (root / 'tests').is_dir() else None
        all_entries = s.todo.list_all()
        remaining_open = [
            e.id
            for e in tdd_mods.dispatchable_open_entries(all_entries, tests_root=tests_root)
            if e.kind != 'requirement'
        ]
        if remaining_open:
            out = asdict(EtVerifyTddResult(
                ok=False,
                fix_outcome='retry',
                reason=f'remaining open todo entries not drained: {", ".join(remaining_open[:5])}',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        remaining_pending = [e.id for e in all_entries if e.status == 'pending']
        if remaining_pending:
            out = asdict(EtVerifyTddResult(
                ok=False,
                fix_outcome='retry',
                reason=f'remaining pending todo entries: {", ".join(remaining_pending[:5])}',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        out = asdict(EtVerifyTddResult(ok=True, fix_outcome='done'))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='et_verify_tdd',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
        skip_if_completed=False,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return EtVerifyTddResult(
        **{k: v for k, v in data.items() if k in EtVerifyTddResult.__dataclass_fields__}
    )


# ── Activity 9: u_reconvert_candidates ───────────────────────────────────

@activity.defn(name=ACT_RECONVERT_CANDIDATES)
def u_reconvert_candidates(inp: ReconvertCandidatesInput) -> ReconvertCandidatesResult:
    """Reconvert ``cpp_candidates`` if ``src_tree_hash`` changed or ``_pipeline_done`` missing."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    src_after_hash = src_tree_hash(root, 'src') if (root / '.git').exists() else ''
    unit_key = f'fix:reconvert:{corpus}:{src_after_hash}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='reconvert_candidates', attempt=1)
        handle.heartbeat({'phase': 'reconvert_candidates', 'corpus': corpus})

        # Determine whether _pipeline_done exists when config_path is configured
        pipeline_done_present = True
        ctx: Any = None
        if inp.config_path:
            wf_cfg = WorkflowConfig(
                config_path=inp.config_path,
                repo_root=str(root),
                db_path=str(dpath),
                corpus=corpus,
                mode=inp.mode,
                strategy=inp.strategy,
                dry_run=inp.dry_run,
            )
            try:
                ctx = CtxShim.from_config(wf_cfg, resolve_plan=True, store_inst=s)
            except (Exception, SystemExit):
                try:
                    ctx = CtxShim.from_config(wf_cfg, resolve_plan=False, store_inst=s)
                except (Exception, SystemExit):
                    raw_cfg = _load_cfg_safe(inp.config_path)
                    if raw_cfg and raw_cfg.get('target_dir'):
                        tdir = Path(raw_cfg['target_dir'])
                        ctx = SimpleNamespace(
                            cfg=raw_cfg,
                            target_dir=tdir,
                            cpp_candidates=tdir / 'cpp_candidates',
                            build_curr=tdir / 'curr',
                            state_path=tdir / 'f2c_state.json',
                            builder=None,
                            pass_wip_set=lambda: set(),
                        )
            if ctx is not None:
                pipeline_done_present = (
                    ctx.cpp_candidates.exists()
                    and (ctx.cpp_candidates / '_pipeline_done').exists()
                )

        src_unchanged = bool(inp.src_before_hash) and (src_after_hash == inp.src_before_hash)
        if src_unchanged and pipeline_done_present:
            log.action('    src/ unchanged — skipping reconvert', action=Action.INFO)
            out = asdict(ReconvertCandidatesResult(
                reconverted=False,
                src_after_hash=src_after_hash,
                reason='src/ unchanged',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        if inp.dry_run:
            out = asdict(ReconvertCandidatesResult(
                reconverted=False,
                src_after_hash=src_after_hash,
                reason='dry_run',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        if ctx is None:
            # No corpus config supplied (e.g., standalone unit/workflow test without corpus)
            out = asdict(ReconvertCandidatesResult(
                reconverted=False,
                src_after_hash=src_after_hash,
                reason='no config_path supplied',
            ))
            events.emit_unit_finish(sink, unit_key, status='completed', result=out)
            return out

        triggered = bool(reconcile_mod.ensure_current(ctx))
        if not triggered and not src_unchanged:
            # src_tree_hash changed even if mtimes tied — force reconversion.
            reconcile_mod._reconvert(
                ctx,
                'src/ tree hash changed — purging & reconverting ...',
                reset=False,
                regenerate=True,
            )
            triggered = True

        if not (ctx.cpp_candidates / '_pipeline_done').exists():
            raise RuntimeError(
                f'reconversion for {corpus} finished without _pipeline_done sentinel '
                f'at {ctx.cpp_candidates}'
            )

        out = asdict(ReconvertCandidatesResult(
            reconverted=triggered,
            src_after_hash=src_after_hash,
            reason='reconverted' if triggered else 'up to date',
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='reconvert_candidates',
        db_path=dpath,
        repo_root=root,
        rollback_on_cancel=False,  # writes only untracked build_<corpus>/cpp_candidates/
        corpus=corpus,
        stage=inp.stage or 'convert',
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return ReconvertCandidatesResult(
        **{k: v for k, v in data.items() if k in ReconvertCandidatesResult.__dataclass_fields__}
    )


# ── Activity 10: u_fix_finalize_stem ─────────────────────────────────────

@activity.defn(name=ACT_FIX_FINALIZE_STEM)
def u_fix_finalize_stem(inp: FixFinalizeStemInput) -> FixFinalizeStemResult:
    """Land stem state via ``_landing_status`` (never WIP on ``F2C_FAIL``)."""
    root, dpath = _resolve_paths(inp.repo_root, inp.db_path)
    corpus = _resolve_corpus(inp.corpus, inp.config_path)
    unit_key = f'fix:finalize:{corpus}:{inp.key}:{inp.fix_round}'

    def _body(handle: UnitHandle) -> dict[str, Any]:
        s = handle.store
        sink = _make_sink(s, unit_key)
        events.emit_unit_start(sink, unit_key, kind='fix_finalize_stem', attempt=1)

        # Remove stale .o in build_curr when config_path is present
        if inp.config_path and inp.key and inp.key != st.BASELINE_KEY:
            cfg = _load_cfg_safe(inp.config_path)
            if cfg and cfg.get('target_dir'):
                _remove_stem_objects(Path(cfg['target_dir']) / 'curr', inp.key)

        status = _landing_status_for(inp.fail_status)
        if status is None:
            log.action(
                f'Stem {inp.key}: F2C phase keeps no state (conversion judgment marks it)',
                action=Action.INFO,
            )
        elif inp.key and inp.key != st.BASELINE_KEY:
            s.stems.set_status(corpus, inp.key, status)
            log.action(f'Stem {inp.key} kept as WIP for re-verification', action=Action.OK)

        out = asdict(FixFinalizeStemResult(
            fix_outcome='done',
            landed_status=status or '',
        ))
        events.emit_unit_finish(sink, unit_key, status='completed', result=out)
        return out

    unit_res = run_unit(
        unit_key,
        _body,
        kind='fix_finalize_stem',
        db_path=dpath,
        repo_root=root,
        corpus=corpus,
        stage=inp.stage,
        parent_workflow_id=inp.parent_workflow_id,
        parent_unit_key=inp.parent_unit_key,
    )
    data = dict(unit_res.data)
    data['skipped'] = unit_res.skipped
    data.setdefault('corpus', corpus)
    return FixFinalizeStemResult(
        **{k: v for k, v in data.items() if k in FixFinalizeStemResult.__dataclass_fields__}
    )


FIX_ACTIVITIES = [
    u_fix_begin,
    u_et_agent,
    u_et_verify_structure,
    u_et_verify_fortran_safe,
    u_et_verify_fails,
    u_et_commit_gap,
    u_et_check_extracted,
    u_et_verify_tdd,
    u_reconvert_candidates,
    u_fix_finalize_stem,
]
