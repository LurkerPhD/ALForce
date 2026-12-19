"""Pass infrastructure for ALForce branch-aware Path A pipeline."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, FrozenSet, Iterable, List, Optional, Set, Tuple, Type

from alforce.compile_commands import FileCompileFlags
from alforce.diagnostics import DiagnosticCollector


def _absorb(dst: DiagnosticCollector, src: DiagnosticCollector) -> None:
    """Copy diagnostic records from ``src`` into ``dst``."""
    if src is None or src is dst:
        return
    for d in list(getattr(src, 'diagnostics', []) or []):
        try:
            dst.emit(d)
        except (TypeError, ValueError, AttributeError):
            import sys
            print(f"[WARN] Failed to absorb diagnostic: {d}", file=sys.stderr)


@dataclass
class PassResult:
    """The result of running a pass."""
    ok: bool = True
    output: Any = None
    diagnostics: DiagnosticCollector = field(default_factory=DiagnosticCollector)
    published_outputs: Optional[FrozenSet[str]] = None
    valid_files: Optional[FrozenSet[str]] = None

    @classmethod
    def success(cls, output: Any,
                diagnostics: Optional[DiagnosticCollector] = None,
                *,
                published_outputs: Optional[Iterable[str]] = None,
                valid_files: Optional[Iterable[str]] = None) -> 'PassResult':
        return cls(
            ok=True,
            output=output,
            diagnostics=diagnostics or DiagnosticCollector(),
            published_outputs=frozenset(published_outputs) if published_outputs is not None else None,
            valid_files=frozenset(valid_files) if valid_files is not None else None,
        )

    @classmethod
    def failure(cls, diagnostics: DiagnosticCollector,
                partial_output: Any = None,
                *,
                published_outputs: Optional[Iterable[str]] = None,
                valid_files: Optional[Iterable[str]] = None) -> 'PassResult':
        return cls(
            ok=False,
            output=partial_output,
            diagnostics=diagnostics,
            published_outputs=frozenset(published_outputs) if published_outputs is not None else None,
            valid_files=frozenset(valid_files) if valid_files is not None else None,
        )


class PassDependencyError(Exception):
    """Raised when a non-optional pass's ``requires`` are not yet produced."""


@dataclass
class PassContext:
    """Shared context available to all passes."""

    # ── Compiler flags ──
    int_width: int = 4
    real_width: int = 8
    fortran_compiler: str = "gfortran"
    name_suffix: str = "_"
    fno_automatic: bool = False
    finit_local_zero: bool = False
    source_map: bool = False
    file_flags: Dict[str, FileCompileFlags] = field(default_factory=dict)
    mixed_build: bool = False

    # ── Working directory & tree roots ──
    work_dir: str = ".f2c_work"
    output_dir: str = ".f2c_output"
    tree_roots: List[str] = field(default_factory=list)
    generated_output_dirs: dict[Path, str] | None = None
    mod_dirs: Tuple[str, ...] = ()
    mod_out_dir: Optional[str] = None
    preloaded_f2cmod_paths: Tuple[str, ...] = ()
    session_has_program_override: Optional[bool] = None
    external_module_loader: Optional[Callable[[str, List[str], str], Any]] = None
    external_module_manifest: Dict[str, str] = field(default_factory=dict)
    allow_heuristic_module_scan: bool = True
    module_scan_excluded_dirs: FrozenSet[str] = field(
        default_factory=lambda: frozenset({
            "e2e_single",
            "e2e_multi",
            "codegen_check",
            "codegen_check_multi",
            "tests",
        })
    )
    _pending_f2cmods: List[Tuple[str, Any]] = field(default_factory=list, repr=False)

    # ── Branch-aware M2 bound pipeline artifacts ──
    source_program: Any = None
    source_programs: List[Any] = field(default_factory=list)
    source_file_paths: Dict[Any, str] = field(default_factory=dict)
    source_file_flag_ids: Dict[Any, str] = field(default_factory=dict)
    source_flag_ids_by_path: Dict[str, str] = field(default_factory=dict)
    external_module_file_ids: frozenset[Any] = frozenset()
    f2cmod_file_headers: Dict[Any, str] = field(default_factory=dict)
    source_validated: Any = None
    guard_domain: Any = None
    abi_target: Any = None
    semantic_builder: Any = None
    scopes_collected: Any = None
    declarations_collected: Any = None
    associations_closed: Any = None
    implicit_entities_collected: Any = None
    reference_inventory: Any = None
    collection_ready: Any = None
    solved_program: Any = None
    operation_plan_index: Dict[Any, Any] = field(default_factory=dict)
    call_plan_store: Dict[Any, Any] = field(default_factory=dict)
    write_plan_index: Dict[Any, Any] = field(default_factory=dict)
    planned_program: Any = None
    storage_lifecycle_ready: Any = None
    export_ready: Any = None
    bound_program: Any = None
    bound_validated: Any = None
    cpp_program: Any = None

    # ── Internal handoff & lowering outputs ──
    _live_source_programs: Dict[str, Any] = field(default_factory=dict)
    _prevalidated_source_programs: Set[int] = field(default_factory=set)
    _cpp_units: List[Any] = field(default_factory=list)
    _shared_headers: Dict[str, str] = field(default_factory=dict)
    _common_blocks: List[Any] = field(default_factory=list)
    _emitted: Dict[str, Dict] = field(default_factory=dict)
    _lower_errors: List[tuple] = field(default_factory=list)
    _bound_stats: tuple[int, int, int] = (0, 0, 0)

    def _purge_ast_after_hir_conversion(self) -> None:
        """Release Phase 1 SourceProgram inputs at the Phase 1 -> Phase 2 gate."""
        self.source_program = None
        self.source_programs.clear()
        self._live_source_programs.clear()
        self._prevalidated_source_programs.clear()

    @classmethod
    def from_config(cls, config: dict) -> 'PassContext':
        """Create a PassContext from a config dict."""
        return cls(
            int_width=config.get("int_width", 4),
            real_width=config.get("real_width", 4),
            fortran_compiler=config.get("fortran_compiler", "gfortran"),
            name_suffix=config.get("name_suffix", "_"),
            fno_automatic=config.get("saveall", False),
            finit_local_zero=config.get("finit_local_zero", False),
            source_map=config.get("source_map", False),
        )


def flags_for_file(ctx: PassContext, file_id: str, source_path: str = "") -> FileCompileFlags:
    """Return effective conversion flags for one parse-result file."""
    f = ctx.file_flags.get(file_id) if file_id else None
    if f is None and source_path:
        f = ctx.file_flags.get(source_path) or ctx.file_flags.get(Path(source_path).stem)
    if f is None:
        return FileCompileFlags(
            compiler=ctx.fortran_compiler,
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            fno_automatic=ctx.fno_automatic,
            finit_local_zero=ctx.finit_local_zero,
        )
    return FileCompileFlags(
        compiler=f.compiler or ctx.fortran_compiler,
        int_width=f.int_width or ctx.int_width,
        real_width=f.real_width or ctx.real_width,
        fno_automatic=(f.fno_automatic if f.fno_automatic is not None
                       else ctx.fno_automatic),
        finit_local_zero=(f.finit_local_zero if f.finit_local_zero is not None
                          else ctx.finit_local_zero),
        fixed_format=f.fixed_format,
        include_dirs=list(f.include_dirs),
        defines=list(f.defines),
        module_dir=f.module_dir,
    )


class Pass(ABC):
    """Base class for all compiler passes."""

    name: str = ""
    description: str = ""
    input_type: Type = object
    output_type: Type = object

    requires: Set[str] = field(default_factory=set)
    produces: Set[str] = field(default_factory=set)
    optional: bool = False

    @abstractmethod
    def run(self, ctx: PassContext, input_data: Any) -> PassResult:
        """Execute this pass."""
        ...

    def __repr__(self) -> str:
        return f"Pass({self.name})"


def _peak_rss_mb() -> float:
    import resource

    return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0


def _current_rss_mb() -> float:
    import os

    try:
        with open("/proc/self/statm", encoding="utf-8") as fh:
            parts = fh.read().split()
        if len(parts) >= 2:
            return int(parts[1]) * os.sysconf("SC_PAGE_SIZE") / (1024 * 1024)
    except OSError:
        return _peak_rss_mb()
    return _peak_rss_mb()


@dataclass
class PassPipeline:
    """A linear sequence of passes with dependency validation."""

    passes: List[Pass] = field(default_factory=list)
    debug: bool = False
    debug_dir: str = "."
    dump_ir: bool = False
    stop_after: Optional[str] = None
    pass_filter: Optional[str] = None
    bisect_limit: Optional[int] = None
    purge_ast_after_n_passes: int = 0
    time_passes: bool = False
    release_intermediate_ir: bool = False
    _pass_times: list = field(default_factory=list, repr=False)
    _completed: set = field(default_factory=set, repr=False)
    _produced: set = field(default_factory=set, repr=False)
    _failed_produces: set = field(default_factory=set, repr=False)

    def add(self, p: Pass) -> None:
        self.passes.append(p)

    def run(self, ctx: PassContext, initial_input: Any,
            fail_fast: bool = True) -> PassResult:
        """Execute all passes in sequence."""
        dep_errors = self._validate_deps()
        if dep_errors:
            dc = DiagnosticCollector()
            for e in dep_errors:
                dc.error("E060", f"PassPipeline dependency issue: {e}")
            return PassResult.failure(dc, partial_output=initial_input)

        self._completed = set()
        self._produced = {"parse_result"}
        self._failed_produces = set()
        agg_valid_files: Optional[FrozenSet[str]] = None
        data = initial_input
        agg_dc = DiagnosticCollector()
        ran = 0
        for i, p in enumerate(self.passes):
            if self.pass_filter and self.pass_filter not in p.name:
                continue
            try:
                if not self._dependency_gate(p):
                    continue
            except PassDependencyError as e:
                agg_dc.error("E060", str(e))
                return PassResult.failure(
                    agg_dc, partial_output=data, valid_files=agg_valid_files
                )
            if self.debug:
                self._dump_debug_snapshot(p.name, i, ctx, data, self.dump_ir)
            if self.time_passes:
                import sys
                import time
                print(f"  [pass] {p.name} ...", file=sys.stderr, flush=True)
                t0 = time.perf_counter()
            result = p.run(ctx, data)
            if self.time_passes:
                dt = time.perf_counter() - t0
                rss_mb = _current_rss_mb()
                peak_mb = _peak_rss_mb()
                self._pass_times.append((p.name, dt, rss_mb))
                print(
                    f"  [pass] {p.name} {dt:.2f}s rss={rss_mb:.0f}MB peak={peak_mb:.0f}MB",
                    file=sys.stderr,
                    flush=True,
                )
            if result.diagnostics is not None:
                _absorb(agg_dc, result.diagnostics)
            if result.valid_files is not None:
                agg_valid_files = (
                    result.valid_files
                    if agg_valid_files is None
                    else (agg_valid_files & result.valid_files)
                )
            published = (
                result.published_outputs
                if result.published_outputs is not None
                else (frozenset(p.produces) if result.ok else frozenset())
            )
            if not result.ok and fail_fast:
                return result
            self._completed.add(p.name)
            self._produced.update(published)
            if not result.ok:
                self._failed_produces.update(set(p.produces) - set(published))
            data = self._maybe_purge_ast(i, ctx, result.output)
            if self.release_intermediate_ir:
                import gc

                if ctx.bound_validated and ctx.semantic_builder is not None:
                    ctx.semantic_builder = None
                    gc.collect()
                if ctx.cpp_program is not None and ctx.bound_program is not None:
                    bp = ctx.bound_program
                    ctx._bound_stats = (len(bp.entities), len(bp.nodes), len(bp.storage))
                    ctx.bound_program = None
                    gc.collect()
            ran += 1
            if self.stop_after and p.name == self.stop_after:
                break
            if self.bisect_limit is not None and ran >= self.bisect_limit:
                break
        if self.time_passes:
            self._report_pass_times()
        if agg_dc.has_errors:
            return PassResult.failure(
                agg_dc, partial_output=data, valid_files=agg_valid_files
            )
        return PassResult.success(
            data, diagnostics=agg_dc, valid_files=agg_valid_files
        )

    def _report_pass_times(self) -> None:
        import sys
        total = sum(dt for _n, dt, _rss in self._pass_times)
        denom = total if total > 0 else 1.0
        print(f"\n  [pass-times] {len(self._pass_times)} passes, "
              f"{total * 1000:.1f} ms total (peak={_peak_rss_mb():.0f}MB)", file=sys.stderr)
        for name, dt, rss_mb in sorted(self._pass_times, key=lambda t: -t[1])[:12]:
            print(f"      {dt * 1000:9.2f} ms  {100 * dt / denom:5.1f}%  rss={rss_mb:7.0f}MB  {name}",
                  file=sys.stderr)
        sys.stderr.flush()

    def _dependency_gate(self, p: Pass) -> bool:
        import sys
        unmet = self._unmet_deps(p)
        if not unmet:
            return True
        if p.optional:
            print(f"[SKIP] {p.name} (unmet deps: {', '.join(sorted(unmet))})",
                  file=sys.stderr)
            return False
        if self.pass_filter:
            print(f"[WARN] {p.name} running with unmet deps (pass-filter "
                  f"active): {', '.join(sorted(unmet))}", file=sys.stderr)
            return True
        if unmet <= self._failed_produces:
            self._failed_produces.update(set(p.produces) - self._produced)
            return False
        raise PassDependencyError(
            f"{p.name} requires ctx fields not produced by any earlier pass: "
            f"{', '.join(sorted(unmet))}")

    def _maybe_purge_ast(self, i: int, ctx: PassContext, data: Any) -> Any:
        if self.purge_ast_after_n_passes \
                and i == self.purge_ast_after_n_passes - 1:
            ctx._purge_ast_after_hir_conversion()
            return None
        return data

    def _unmet_deps(self, p: Pass) -> Set[str]:
        return p.requires - self._produced

    def _validate_deps(self) -> List[str]:
        errors = []
        all_produced: Set[str] = {"parse_result"}
        for p in self.passes:
            all_produced.update(p.produces)

        for p in self.passes:
            missing = p.requires - all_produced
            for _miss in sorted(missing):
                errors.append(
                    f"{p.name}: requires '{_miss}' which no pass produces"
                )

        first_producer: Dict[str, int] = {}
        for i, p in enumerate(self.passes):
            for f in p.produces:
                if f not in first_producer:
                    first_producer[f] = i
        for i, p in enumerate(self.passes):
            for f in p.requires:
                prod_idx = first_producer.get(f)
                if prod_idx is not None and prod_idx > i:
                    errors.append(
                        f"{p.name}: requires '{f}' first produced by pass at index {prod_idx}, "
                        f"but {p.name} runs at index {i} (all producers run AFTER)"
                    )

        return errors

    def _dump_debug_snapshot(self, pass_name: str, idx: int,
                             ctx: PassContext, data: Any,
                             full_ir: bool = False) -> None:
        import json
        import os
        os.makedirs(self.debug_dir, exist_ok=True)
        fname = f"pass_{idx:02d}_{pass_name}.json"
        fpath = os.path.join(self.debug_dir, fname)
        ctx_summary: Dict[str, object] = {}
        for key in sorted(dir(ctx)):
            if key.startswith('__'):
                continue
            val = getattr(ctx, key, None)
            if val is None or callable(val):
                continue
            if isinstance(val, dict):
                ctx_summary[key] = f"<dict len={len(val)}>"
            elif isinstance(val, list):
                ctx_summary[key] = f"<list len={len(val)}>"
            elif isinstance(val, (str, int, float, bool)):
                ctx_summary[key] = val
            else:
                ctx_summary[key] = f"<{type(val).__name__}>"
        bp = ctx.bound_program
        bound_summary: Dict[str, Any] = (
            {
                "entities": len(bp.entities),
                "nodes": len(bp.nodes),
                "operations": len(bp.operations),
                "storage": len(bp.storage),
            }
            if bp is not None
            else {}
        )
        cpp_ir: List[Any]
        if full_ir:
            from alforce.cpp_ir.nodes import _dataclass_to_dict as _cpp_to_dict
            cpp_ir = [_cpp_to_dict(tu) for tu in (ctx._cpp_units or [])]
        else:
            cpp_ir = [repr(u) for u in (ctx._cpp_units or [])]
        dump = {
            "pass": pass_name,
            "index": idx,
            "ctx": ctx_summary,
            "bound_program": bound_summary,
            "cpp_ir": cpp_ir,
        }
        try:
            with open(fpath, 'w') as f:
                json.dump(dump, f, indent=2, default=str)
        except (OSError, TypeError, ValueError) as e:
            import sys
            print(f"[WARN] Failed to write debug snapshot {fpath}: {e}", file=sys.stderr)
