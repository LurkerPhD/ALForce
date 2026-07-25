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
from typing import Any, Dict, List, Optional, Type

from src.diagnostics import DiagnosticCollector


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
    def success(cls, output: Any) -> 'PassResult':
        return cls(ok=True, output=output)

    @classmethod
    def failure(cls, diagnostics: DiagnosticCollector,
                partial_output: Any = None) -> 'PassResult':
        return cls(ok=False, output=partial_output, diagnostics=diagnostics)


# ═══════════════════════════════════════════════════════════════════
# Pass context
# ═══════════════════════════════════════════════════════════════════

@dataclass
class PassContext:
    """Shared context available to all passes.

    Carries configuration, cross-file information, and the
    global symbol table that accumulates across passes.
    """
    # ── Compiler flags ──
    int_width: int = 4
    real_width: int = 8
    fortran_compiler: str = "gfortran"
    name_suffix: str = "_"
    fno_automatic: bool = False

    # ── Cross-file data ──
    global_symbols: Dict[str, Any] = field(default_factory=dict)
    common_blocks: Dict[str, Any] = field(default_factory=dict)
    call_graph: List[Dict[str, str]] = field(default_factory=list)

    # ── Working directory ──
    work_dir: str = ".f2c_work"
    output_dir: str = ".f2c_output"

    # ── Optional features ──
    enable_o1: bool = False  # O1 optimization pipeline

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
    """

    name: str = ""
    description: str = ""
    input_type: Type = object
    output_type: Type = object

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
    """A linear sequence of passes.

    Executes passes in order.  If a pass fails, subsequent passes
    are skipped (fail-fast by default).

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

    def add(self, p: Pass):
        self.passes.append(p)

    def run(self, ctx: PassContext, initial_input: Any,
            fail_fast: bool = True) -> PassResult:
        """Execute all passes in sequence.

        Args:
            ctx: Shared context.
            initial_input: The initial input for the first pass.
            fail_fast: If True, stop at the first failing pass.

        Returns:
            The final PassResult.
        """
        import json, os, sys
        data = initial_input
        for i, p in enumerate(self.passes):
            if self.debug:
                self._dump_debug_snapshot(p.name, i, ctx, data)
            result = p.run(ctx, data)
            if not result.ok and fail_fast:
                return result
            data = result.output
        return PassResult.success(data)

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
            if key.startswith('_'):
                val = getattr(ctx, key, None)
                if val is None:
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
        except Exception:
            pass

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
