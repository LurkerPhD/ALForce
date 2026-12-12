"""Serializable workflow configuration and activity-side ``CtxShim``.

Implements Lane B's recommendations from ``docs/ignore/ctx-migration-table.md``
(conflicts C5 and C7):
- ``WorkflowConfig`` holds strictly JSON-serializable primitives only (NO
  ``Path``, ``cfg`` dict, ``GenericBuilder``, ``ModuleDependencies``, or
  ``argparse.Namespace``).
- ``CtxShim.from_config(wf_cfg, ...)`` reconstructs an ``EddContext`` (when
  ``config_path`` is set) or ``FlowCtx`` (for TDD flows) inside an activity,
  loading ``stem_status`` / ``fix_attempts`` / ``entry`` from ``state.db``
  and optionally rebuilding ``deps`` / ``dep_order`` / ``stem_line_counts``.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from pathlib import Path
from types import SimpleNamespace
from typing import Any

_JSON_PRIMITIVES = (str, int, float, bool, type(None))


def _assert_json_safe(value: Any, path: str = 'WorkflowConfig') -> None:
    """Reject non-JSON-serializable values (Path, Namespace, custom objects)."""
    if isinstance(value, _JSON_PRIMITIVES):
        return
    if isinstance(value, list):
        for i, item in enumerate(value):
            _assert_json_safe(item, f'{path}[{i}]')
        return
    if isinstance(value, dict):
        for k, v in value.items():
            if not isinstance(k, str):
                raise TypeError(f'{path}: dict key must be str, got {type(k).__name__}')
            _assert_json_safe(v, f'{path}.{k}')
        return
    raise TypeError(
        f'{path}: non-JSON-serializable value of type {type(value).__name__} '
        f'(WorkflowConfig allows JSON primitives, lists, and str-keyed dicts only)'
    )


@dataclass
class WorkflowConfig:
    """Strictly JSON-serializable workflow input shared across Temporal boundaries."""

    config_path: str = ''
    repo_root: str = ''
    db_path: str = ''
    corpus: str = ''
    mode: str = 'debug'
    strategy: str = 'overwrite'
    agent: str = ''
    dry_run: bool = False
    fix: bool = False
    keep_going: bool = False
    advance: int | None = None
    max_iter: int = 10
    jobs: int = 4
    build_dir_override: str | None = None
    entry_id: str | None = None
    extra_args: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        for fname in (
            'config_path',
            'repo_root',
            'db_path',
            'corpus',
            'mode',
            'strategy',
            'agent',
            'dry_run',
            'fix',
            'keep_going',
            'advance',
            'max_iter',
            'jobs',
            'build_dir_override',
            'entry_id',
            'extra_args',
        ):
            _assert_json_safe(getattr(self, fname), f'WorkflowConfig.{fname}')

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> 'WorkflowConfig':
        return cls(**data)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), sort_keys=True)

    @classmethod
    def from_json(cls, raw: str) -> 'WorkflowConfig':
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('WorkflowConfig JSON must decode to an object')
        return cls.from_dict(data)


def _import_edd():
    try:
        from edd import config as edd_config
        from edd import context as edd_context
        from edd import mod as edd_mod
        from edd import store as edd_store
        return edd_config, edd_context, edd_mod, edd_store
    except ImportError:
        from scripts_v2.edd import config as edd_config  # type: ignore[no-redef]
        from scripts_v2.edd import context as edd_context  # type: ignore[no-redef]
        from scripts_v2.edd import mod as edd_mod  # type: ignore[no-redef]
        from scripts_v2.edd import store as edd_store  # type: ignore[no-redef]
        return edd_config, edd_context, edd_mod, edd_store


class CtxShim:
    """Reconstructs legacy ``EddContext`` or ``FlowCtx`` inside an activity."""

    @staticmethod
    def build_args(wf_cfg: WorkflowConfig) -> SimpleNamespace:
        """Synthesize an argparse-compatible ``SimpleNamespace`` from *wf_cfg*."""
        ns_data: dict[str, Any] = {
            'config': wf_cfg.config_path or None,
            'mode': wf_cfg.mode,
            'strategy': wf_cfg.strategy,
            'agent': wf_cfg.agent or None,
            'dry_run': wf_cfg.dry_run,
            'fix': wf_cfg.fix,
            'keep_going': wf_cfg.keep_going,
            'advance': wf_cfg.advance,
            'max_iterations': wf_cfg.max_iter,
            'jobs': wf_cfg.jobs,
            'entry': wf_cfg.entry_id,
            'resume': False,
            'retry': False,
            'reset': False,
            'all_cpp': False,
            'benchmark': False,
            'batches': 4,
            'pause_request': None,
        }
        ns_data.update(wf_cfg.extra_args)
        return SimpleNamespace(**ns_data)

    @classmethod
    def from_config(
        cls,
        wf_cfg: WorkflowConfig,
        *,
        resolve_plan: bool = True,
        load_deps: bool = False,
        store_inst: Any = None,
    ) -> Any:
        """Reconstruct ``EddContext`` (if ``config_path`` is set) or ``FlowCtx``.

        - Loads ``cfg`` via ``edd.config.load_config(..., resolve_plan_now=resolve_plan)``
          (Conflict C5).
        - Populates ``stem_status`` and ``fix_attempts`` from ``state.db``.
        - Sets ``ctx.pause = None`` (obsolete file-flag pause controller).
        - Reconstructs ``deps`` / ``dep_order`` / ``stem_line_counts`` on demand
          when *load_deps* is True (Conflict C7).
        """
        edd_config, edd_context, edd_mod, edd_store = _import_edd()
        args = cls.build_args(wf_cfg)

        # TDD / FlowCtx mode (no corpus config_path)
        if not wf_cfg.config_path:
            root = Path(wf_cfg.repo_root).resolve() if wf_cfg.repo_root else edd_config.PROJECT_ROOT
            todo_path = root / 'todo_v2.yml'
            ctx = edd_mod.FlowCtx(
                args=args,
                root=root,
                todo_path=todo_path,
            )
            if wf_cfg.entry_id:
                db_p = Path(wf_cfg.db_path) if wf_cfg.db_path else edd_store.db_path_for_artifact(todo_path)
                if store_inst is not None:
                    ctx.entry = store_inst.todo.get(wf_cfg.entry_id)
                elif db_p.exists():
                    with edd_store.Store(db_p) as s:
                        ctx.entry = s.todo.get(wf_cfg.entry_id)
            return ctx

        # EDD / Fix / Sweep / Bisect mode (EddContext)
        cfg = edd_config.load_config(
            Path(wf_cfg.config_path), resolve_plan_now=resolve_plan
        )
        ctx = edd_context.EddContext(cfg, args)

        if wf_cfg.build_dir_override:
            ctx.build_curr = Path(wf_cfg.build_dir_override)
            ctx.use_latest = False

        # Legacy file-based PauseControl is obsolete under Temporal signals.
        ctx.pause = None

        db_p = (
            Path(wf_cfg.db_path)
            if wf_cfg.db_path
            else edd_store.db_path_for_artifact(ctx.state_path)
        )
        corpus = wf_cfg.corpus or edd_store.corpus_name_for_state_path(ctx.state_path)

        def _hydrate_from_store(s: Any) -> None:
            stems = s.stems.get_all(corpus)
            if stems:
                ctx.stem_status = dict(stems)
            attempts = s.stems.get_fix_attempts(corpus)
            if attempts:
                # Populate in-memory dict without triggering redundant DB writes.
                dict.update(ctx.fix_attempts, attempts)

        if store_inst is not None:
            _hydrate_from_store(store_inst)
        elif db_p.exists():
            with edd_store.Store(db_p) as s:
                _hydrate_from_store(s)

        if load_deps:
            cls._load_dependencies(ctx)

        return ctx

    @staticmethod
    def _load_dependencies(ctx: Any) -> None:
        """Reconstruct ``deps``, ``dep_order``, and ``stem_line_counts`` (C7)."""
        parse_json = ctx.cpp_candidates / '.f2c_work' / 'parse.json'
        if not parse_json.is_file():
            return
        try:
            from edd import dependency
            from edd.modules import edd_mods
        except ImportError:
            from scripts_v2.edd import dependency  # type: ignore[no-redef]
            from scripts_v2.edd.modules import edd_mods  # type: ignore[no-redef]
        all_sources, stem_to_subdir = edd_mods.build_dependency_index(ctx)
        if all_sources:
            ctx.stem_line_counts = dependency.build_line_counts(
                all_sources, stem_to_subdir
            )
            if ctx.deps is not None:
                ctx.dep_order = [
                    k
                    for _layer, keys in dependency.layered_groups(
                        ctx.deps, None, ctx.stem_line_counts
                    )
                    for k in keys
                ]
