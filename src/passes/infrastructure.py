"""
Pass infrastructure for deepf2c.

Each pass is a self-contained transformation that consumes a
specific input representation and produces a specific output.
Passes are composed into a lowering pipeline:

    Fortran AST (dict) → [HIR passes] → HIR → [Lowering passes] → CppIR → emit

Pass design rules:
  1. Stateless: a pass may cache computations internally but MUST NOT
     rely on mutable state persisting across invocations.
  2. Single responsibility: each pass does ONE thing.
  3. Explicit I/O: input and output types are declared.
  4. Idempotent: running the same pass twice on the same input produces
     the same output.
  5. Diagnostics: errors/warnings go to a ``DiagnosticCollector``.

Usage::

    from src.passes import Pass, PassContext, PassResult

    class MyPass(Pass):
        name = "my-pass"
        input_type = dict   # Fortran AST (parse.json format)
        output_type = HirUnit

        def run(self, ctx: PassContext, input_data: dict) -> PassResult:
            ...
"""

from __future__ import annotations
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Set, Tuple, Type, TYPE_CHECKING

from src.diagnostics import DiagnosticCollector, Diagnostic


def _absorb(dst: DiagnosticCollector, src: DiagnosticCollector) -> None:
    """Copy diagnostic records from ``src`` into ``dst``.

    Uses the public ``emit`` interface on ``DiagnosticCollector`` so that
    internal storage representation changes do not break this.
    """
    if src is None or src is dst:
        return
    for d in list(getattr(src, 'diagnostics', []) or []):
        try:
            dst.emit(d)
        except (TypeError, ValueError, AttributeError):
            import sys
            print(f"[WARN] Failed to absorb diagnostic: {d}", file=sys.stderr)

if TYPE_CHECKING:
    from src.hir.nodes import HirUnit, HirSymbol
    from src.cpp_ir.nodes import CppCommonBlock, CppTranslationUnit
    from src.passes.flow_analysis import FlowUnitInfo


# ═══════════════════════════════════════════════════════════════════
# Utility
# ═══════════════════════════════════════════════════════════════════

def is_void_cpp_type(t) -> bool:
    """Check if a CppType is void/None.

    CppArrayType, CppStringType etc. do NOT have a ``.name`` attribute.
    Only CppFundamentalType has ``.name``.  This helper handles both cases.
    """
    if t is None:
        return True
    if hasattr(t, 'name') and t.name in (None, 'void', ''):
        return True
    return False


# ═══════════════════════════════════════════════════════════════════
# Pass result
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassResult:
    """The result of running a pass.

    ``ok`` indicates whether the pass completed successfully.
    On failure, ``diagnostics`` contains error details and
    ``output`` is the best-effort partial result (may be None).
    """
    ok: bool = True
    output: Any = None
    diagnostics: DiagnosticCollector = field(default_factory=DiagnosticCollector)

    @classmethod
    def success(cls, output: Any,
                diagnostics: Optional[DiagnosticCollector] = None) -> 'PassResult':
        return cls(ok=True, output=output,
                   diagnostics=diagnostics or DiagnosticCollector())

    @classmethod
    def failure(cls, diagnostics: DiagnosticCollector,
                partial_output: Any = None) -> 'PassResult':
        return cls(ok=False, output=partial_output, diagnostics=diagnostics)

    def diagnostics_nonempty(self) -> bool:
        """True if this result carries any diagnostic records."""
        d = self.diagnostics
        return bool(getattr(d, 'diagnostics', None))


# ═══════════════════════════════════════════════════════════════════
# Pass context
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassContext:
    """Shared context available to all passes.

    Carries configuration, cross-file information, and the
    global symbol table that accumulates across passes.

    All fields are explicitly declared — no dynamic ``ctx.xxx = ...``.
    Passes read/write these fields directly; no ``getattr`` needed.
    """

    # ── Compiler flags ──
    int_width: int = 4
    real_width: int = 8
    fortran_compiler: str = "gfortran"
    name_suffix: str = "_"
    fno_automatic: bool = False

    # ── Working directory ──
    work_dir: str = ".f2c_work"
    output_dir: str = ".f2c_output"

    # ── Optional features ──
    enable_o1: bool = False  # O1 optimization pipeline

    # ── Cross-file data (populated by passes) ──
    global_symbols: Dict[str, Any] = field(default_factory=dict)
    common_blocks: Dict[str, Any] = field(default_factory=dict)
    call_graph: List[Dict[str, str]] = field(default_factory=list)

    # ── Phase 1: AST → HIR ──
    hir_units: List[Any] = field(default_factory=list)  # List[HirUnit]

    # ── Phase 2: Cross-unit analysis ──
    implicit_types: Dict[tuple, Dict[str, Any]] = field(default_factory=dict)
    common_layouts: Dict[str, Dict] = field(default_factory=dict)
    common_blocks_ir: List[Any] = field(default_factory=list)  # List[CppCommonBlock]
    equiv_groups: Dict[tuple, list] = field(default_factory=dict)
    blockdata_inits: List[dict] = field(default_factory=list)
    type_decls: Dict[tuple, Dict] = field(default_factory=dict)
    struct_defs: Dict[str, list] = field(default_factory=dict)
    interface_map: Dict[str, Any] = field(default_factory=dict)
    entry_info: Dict[tuple, list] = field(default_factory=dict)
    format_labels: Dict[str, Dict[int, str]] = field(default_factory=dict)
    assumed_char_params: Dict[str, list] = field(default_factory=dict)
    assumed_char_returns: Set[str] = field(default_factory=set)
    array_result_functions: Set[str] = field(default_factory=set)
    call_arg_counts: Dict[str, int] = field(default_factory=dict)
    func_def_file: Dict[str, str] = field(default_factory=dict)
    file_id_to_header: Dict[str, str] = field(default_factory=dict)
    file_includes: Dict[str, Dict] = field(default_factory=dict)

    # ── Phase 3: Flow & ABI analysis ──
    flow_info: Dict[str, Any] = field(default_factory=dict)  # Dict[str, FlowUnitInfo]

    # ── Phase 4: Storage & lowering ──
    param_globals: List[tuple] = field(default_factory=list)
    blockdata_constructors: list = field(default_factory=list)
    stmt_func_names: set = field(default_factory=set)
    module_vars: Dict[str, Any] = field(default_factory=dict)
    module_use_map: Dict[str, Any] = field(default_factory=dict)
    module_proc_map: Dict[str, str] = field(default_factory=dict)  # proc_name_lower → module_name_lower
    module_rename_map: Dict[Tuple[str, str], Dict[str, str]] = field(default_factory=dict)  # (file_id, unit) → {local: original}
    callee_signatures: Dict[str, Any] = field(default_factory=dict)  # callee_name_lower → {params, ...}
    entry_names: Set[str] = field(default_factory=set)  # subroutine ENTRY point names
    param_assumed_size: Dict[tuple, dict] = field(default_factory=dict)  # (unit_name, param_name) → {is_assumed_size, extents}

    # ── Internal fields (_ prefix: implementation detail) ──
    _cray_pointer_map: Dict[str, str] = field(default_factory=dict)
    _cpp_units: List[Any] = field(default_factory=list)  # List[CppTranslationUnit]
    _shared_headers: Dict[str, str] = field(default_factory=dict)
    _emitted: Dict[str, Dict] = field(default_factory=dict)
    _lower_errors: List[tuple] = field(default_factory=list)
    _external_fwd_decls: Dict[str, list] = field(default_factory=dict)
    _common_data_init: Any = None
    _local_data_inits: Dict[str, Any] = field(default_factory=dict)

    # ── AST lifecycle — once HIR is ready, the raw dict AST must die ──
    _purged: bool = False                   # True after _purge_ast_after_hir_conversion()

    def _purge_ast_after_hir_conversion(self) -> None:
        """Destroy the raw AST dict after HIR is complete.

        ╔══════════════════════════════════════════════════════════════════════╗
        ║  Once HIR (ctx.hir_units) is populated, the raw dict AST must be   ║
        ║  discarded.  ALL subsequent analysis must operate on HIR or the    ║
        ║  context fields derived from it.  Keeping the AST alive creates    ║
        ║  a dual-representation anti-pattern where passes can silently      ║
        ║  bypass HIR, leading to inconsistencies when the two              ║
        ║  representations drift.                                           ║
        ║                                                                    ║
        ║  This method bears an intentionally verbose, self-documenting     ║
        ║  name so that any future agent or developer encountering the      ║
        ║  purge understands WHY the AST was removed — and does NOT         ║
        ║  attempt to restore it without first migrating the consumer       ║
        ║  to HIR.                                                          ║
        ╚══════════════════════════════════════════════════════════════════════╝
        """
        self._purged = True

    @classmethod
    def from_config(cls, config: dict) -> 'PassContext':
        """Create a PassContext from a config dict."""
        return cls(
            int_width=config.get("int_width", 4),
            real_width=config.get("real_width", 4),
            fortran_compiler=config.get("fortran_compiler", "gfortran"),
            name_suffix=config.get("name_suffix", "_"),
            fno_automatic=config.get("saveall", False),
        )


# ═══════════════════════════════════════════════════════════════════
# Base pass class
# ═══════════════════════════════════════════════════════════════════

class Pass(ABC):
    """Base class for all compiler passes.

    Subclasses must set ``name`` and implement ``run()``.
    ``input_type`` and ``output_type`` are for documentation
    and pipeline validation.

    Dependency metadata (LLVM-style)::

        class MyPass(Pass):
            name = "my-pass"
            requires = {"hir_units", "global_symbols"}     # ctx fields I read
            produces = {"entry_info"}                       # ctx fields I write
            preserves = {"format_labels"}                   # I don't invalidate these
            optional = False                                # skip if deps unmet?
    """

    name: str = ""
    description: str = ""
    input_type: Type = object
    output_type: Type = object

    # ── Dependency metadata (LLVM-style) ──
    requires: Set[str] = field(default_factory=set)   # ctx fields this pass reads
    produces: Set[str] = field(default_factory=set)   # ctx fields this pass writes
    preserves: Set[str] = field(default_factory=set)  # ctx fields this pass does NOT invalidate
    optional: bool = False      # If True, skip when dependencies are unmet

    @abstractmethod
    def run(self, ctx: PassContext, input_data: Any) -> PassResult:
        """Execute this pass.

        Args:
            ctx: Shared pass context (flags, symbols, etc.)
            input_data: The input to transform.

        Returns:
            PassResult with the transformed output and diagnostics.
        """
        ...

    def __repr__(self) -> str:
        return f"Pass({self.name})"


# ═══════════════════════════════════════════════════════════════════
# Pass pipeline (sequencer)
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassPipeline:
    """A linear sequence of passes with dependency validation.

    Executes passes in order.  If a pass fails, subsequent passes
    are skipped (fail-fast by default).

    Dependency validation (LLVM-style):
      - Passes declare ``requires`` (names of passes that must run before).
      - ``validate()`` checks that all dependencies are satisfied.
      - ``run()`` warns if a pass with unmet ``requires`` is encountered
        and skips it if ``optional=True``.

    Usage::

        pipeline = PassPipeline([
            SymbolCollectorPass(),
            ImplicitResolverPass(),
            CommonLayoutPass(),
            LowerToCppIRPass(),
        ])
        result = pipeline.run(ctx, ast_dict)
    """

    passes: List[Pass] = field(default_factory=list)
    debug: bool = False
    debug_dir: str = "."

    # ── AST lifecycle ──
    # After Phase 1 (AST→HIR) completes, the raw AST dict must be destroyed.
    # Set this to the number of Phase 1 passes (currently 7) to enable.
    purge_ast_after_n_passes: int = 0  # 0 = disabled

    # ── Internal tracking ──
    _completed: set = field(default_factory=set, repr=False)
    _produced: set = field(default_factory=set, repr=False)  # ctx fields produced so far

    def add(self, p: Pass):
        self.passes.append(p)

    def run(self, ctx: PassContext, initial_input: Any,
            fail_fast: bool = True) -> PassResult:
        """Execute all passes in sequence.

        Before running, validates dependency declarations.
        During execution, tracks produced ctx fields and warns/skips
        when dependencies are unmet.

        Args:
            ctx: Shared context.
            initial_input: The initial input for the first pass.
            fail_fast: If True, stop at the first failing pass.

        Returns:
            The final PassResult.
        """
        import sys

        # ── Validate dependencies before running ──
        dep_errors = self._validate_deps()
        if dep_errors:
            print("[WARN] PassPipeline dependency issues:", file=sys.stderr)
            for e in dep_errors:
                print(f"  • {e}", file=sys.stderr)

        self._completed = set()
        self._produced = {"parse_result"}  # initial input is always available
        data = initial_input
        agg_dc = DiagnosticCollector()
        for i, p in enumerate(self.passes):
            # Check dependencies
            unmet = self._unmet_deps(p)
            if unmet:
                if p.optional:
                    print(f"[SKIP] {p.name} (unmet deps: {', '.join(sorted(unmet))})",
                          file=sys.stderr)
                    continue
                else:
                    print(f"[WARN] {p.name} running with unmet deps: "
                          f"{', '.join(sorted(unmet))}", file=sys.stderr)

            if self.debug:
                self._dump_debug_snapshot(p.name, i, ctx, data)
            result = p.run(ctx, data)
            if result.diagnostics is not None:
                _absorb(agg_dc, result.diagnostics)
            if not result.ok and fail_fast:
                return result
            self._completed.add(p.name)
            self._produced.update(p.produces)
            data = result.output

            # ── Phase boundary: destroy raw AST after HIR is ready ──
            if self.purge_ast_after_n_passes and i == self.purge_ast_after_n_passes - 1:
                ctx._purge_ast_after_hir_conversion()
                data = None  # AST consumed; Phase 2+ passes MUST use ctx.hir_units
        return PassResult.success(data, diagnostics=agg_dc)

    def _unmet_deps(self, p: Pass) -> Set[str]:
        """Return set of required ctx fields that have not yet been produced."""
        return p.requires - self._produced

    def _validate_deps(self) -> List[str]:
        """Check that all declared dependencies are produced by some pass.

        Returns a list of error messages (empty = valid).
        """
        errors = []
        # Collect all fields produced by any pass in the pipeline
        all_produced: Set[str] = {"parse_result"}  # initial input
        pass_names = {p.name for p in self.passes}
        for p in self.passes:
            all_produced.update(p.produces)

        for p in self.passes:
            missing = p.requires - all_produced
            for field in sorted(missing):
                errors.append(
                    f"{p.name}: requires '{field}' which no pass produces"
                )

        # ── Check topological ordering: at least one producer must run before consumer ──
        # Build index map: field → first index that produces it (satisfies dependency)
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
                             ctx: PassContext, data: Any):
        """Dump intermediate JSON snapshot for debugging."""
        import json, os
        os.makedirs(self.debug_dir, exist_ok=True)
        fname = f"pass_{idx:02d}_{pass_name}.json"
        fpath = os.path.join(self.debug_dir, fname)
        # Collect dumpable ctx attributes (summary counts, not full data)
        ctx_summary = {}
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
        dump = {
            "pass": pass_name,
            "index": idx,
            "ctx": ctx_summary,
        }
        try:
            with open(fpath, 'w') as f:
                json.dump(dump, f, indent=2, default=str)
        except (OSError, TypeError, ValueError) as e:
            import sys
            print(f"[WARN] Failed to write debug snapshot {fpath}: {e}", file=sys.stderr)

    def validate(self) -> List[str]:
        """Check that pass input/output types are compatible.

        Returns a list of validation error messages (empty = valid).
        """
        errors = []
        for i in range(len(self.passes) - 1):
            curr_out = self.passes[i].output_type
            next_in = self.passes[i + 1].input_type
            if curr_out is not object and next_in is not object:
                if not issubclass(curr_out, next_in) and not issubclass(next_in, curr_out):
                    errors.append(
                        f"Pass '{self.passes[i].name}' outputs {curr_out.__name__} "
                        f"but '{self.passes[i+1].name}' expects {next_in.__name__}"
                    )
        return errors
