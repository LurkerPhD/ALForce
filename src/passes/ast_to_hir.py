"""
Fortran AST (dict) → typed HIR conversion pass.

This is the bridge between the parser's dict-based AST and the
type-safe HIR.  After this pass, all downstream passes operate
on typed ``HirUnit`` / ``HirExpr`` / ``HirStmt`` nodes — no more
``dict.get("__type__")`` string matching.

Only structural conversion is done here — semantic analysis
(type resolution, implicit typing, COMMON layout) is left to
subsequent passes that consume the typed HIR.
"""

from __future__ import annotations
import itertools
import os
from typing import Dict, List, Set, Any, Optional, Sequence, Tuple

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.diagnostics import DiagnosticCollector, SourceLocation
from src.pipeline_utils import PipelineError
from src.hir.block_scope import rename_block_locals
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirSymbol, HirParam, HirEntry, HirDim,
    HirStmt, HirAssignment, HirCall, HirCallArg, HirIf, HirElseIf,
    HirArithmeticIf, HirDoLoop, HirGoto, HirReturn, HirStop,
    HirContinue, HirCycle, HirExit, HirSelectCase, HirCase,
    HirBlockEnd,
    HirCaseSelector, HirSelectType, HirTypeBranch, HirIoStmt, HirFormat,
    HirDataStmt, HirDataPair,
    HirAllocate, HirAllocation, HirDeallocate, HirWhere, HirElsewhere,
    HirForall, HirForallIndex,
    HirPointerAssignment, HirNullify,
    HirDeclaration,
    HirExpr, HirLiteral, HirVariable, HirArrayRef, HirSubstringRef,
    HirBinaryOp, HirUnaryOp, HirFunctionCall, HirMemberAccess,
    HirImpliedDo, HirArrayConstructor,
)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppStringType, CppNamedType, CppPointerType,
)
from src.symbol_table import ScopedSymbolTable


# ═══════════════════════════════════════════════════════════════════
# Unit kind mapping
# ═══════════════════════════════════════════════════════════════════

_UNIT_KIND_MAP: Dict[str, HirUnitKind] = {
    "Program":    HirUnitKind.PROGRAM,
    "Subroutine": HirUnitKind.SUBROUTINE,
    "Function":   HirUnitKind.FUNCTION,
    "BlockData":  HirUnitKind.BLOCK_DATA,
    "Module":     HirUnitKind.MODULE,
    "Submodule":  HirUnitKind.SUBMODULE,
}


class FortranASTToHIRPass(Pass):
    """Convert dict-based Fortran AST to typed HIR nodes.

    Input:  parse_result dict (from parse.json)
    Output: same parse_result dict (side effect: ctx.hir_units populated)

    After this pass, ``ctx.hir_units`` contains a flat list of all
    ``HirUnit`` objects across all files.  Subsequent passes should
    consume these instead of the raw dict AST.
    """

    name = "ast-to-hir"
    description = "Decode SourceProgram or convert legacy Fortran dict AST"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {
        "hir_units",
        "source_program",
        "source_programs",
        "source_file_paths",
        "abi_target",
        "mixed_build",
        "external_module_file_ids",
    }

    def __init__(self) -> None:
        self._dc = DiagnosticCollector()
        self._param_values: Dict[str, Any] = {}
        # Declared TYPE PARAMETERS per name in the unit being bridged
        # (``_precollect_param_values``).  The bridge runs before any symbol
        # table exists, so this is where a declaration's own kind/length is
        # still readable by name — the same standing ``_param_values`` has for
        # its values, and filled by the same single traversal.
        self._decl_type_params: Dict[str, Dict[str, Any]] = {}
        # Active ASSOCIATE alias scopes, innermost last.  Each entry maps an
        # associate name (lowercased) to its selector's AST node; references
        # to the name inside the construct resolve through it (F2003 8.1.3).
        self._assoc_scopes: List[Dict[str, Any]] = []
        # Associate names bound as ALIASES by a construct currently being
        # converted (F2018 19.5.1.6: not allocatable, so an assignment through
        # one must not re-establish a deferred length).  Published for the
        # duration of that construct's body and read by _convert_assign_stmt.
        self._assoc_alias_names: set = set()
        # Monotonic counter for the temporaries an expression SELECTOR needs
        # (see ``_convert_associate``).  Per bridge instance, like the
        # lowering side's ``select_counter``: a name reused across two
        # constructs in one unit would collide in ``_dedup_unit_body``.
        self._assoc_temp_counter = 0
        # BLOCK-construct scoping (``hir.block_scope``): a counter, not a
        # name-keyed map, so two constructs in one unit never share a
        # generated spelling.
        self._block_scope_counter = 0
        # The current file's compiled-line set (``None`` = no conditional
        # answer for it); bound per file in ``run``, read by ``_line_compiled``.
        self._compiled_lines: Optional[frozenset] = None
        # The unit whose body is being converted, and whether it is a MODULE.
        # A derived type declared in a module is owned by that module's
        # scoping unit — the module a type-bound binding's target is resolved
        # in (F2018 C774), which no post-lowering table can recover once the
        # type's name is all that is left (``HirStructureDef.module``).
        self._current_unit_name: str = ""
        self._current_unit_is_module: bool = False

    @staticmethod
    def _compute_array_size(dims: list) -> Optional[int]:
        """Compute total element count from a Fortran dimension list.

        Returns None if any dimension is non-constant (symbolic or runtime).
        """
        if not dims:
            return None
        total = 1
        for d in dims:
            if isinstance(d, list):
                if len(d) == 1:
                    # Single extent [N]: array(N)
                    val = d[0]
                    if isinstance(val, (int, float)):
                        total *= int(val)
                    elif isinstance(val, dict) and val.get("__type__") == "Literal":
                        vv = val.get("value", 1)
                        total *= int(vv) if isinstance(vv, (int, float)) else 1
                    else:
                        return None
                elif len(d) == 2:
                    # Explicit bounds [lo, hi]: array(lo:hi)
                    lo = d[0].get("value") if isinstance(d[0], dict) else d[0]
                    hi = d[1].get("value") if isinstance(d[1], dict) else d[1]
                    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                        total *= max(0, int(hi) - int(lo) + 1)
                    else:
                        return None
                else:
                    return None
            elif isinstance(d, (int, float)):
                total *= int(d)
            else:
                return None
        return total

    @staticmethod
    def _array_extents(dims: list) -> Optional[List[int]]:
        """The EXTENT of each dimension of a declared array, or ``None``.

        ``_compute_array_size`` answers the total element count; a DATA
        SECTION target needs the per-dimension extent instead, because an
        open bound (``a(:)``) means "every element of THAT dimension".
        Returns None when any extent is not a constant.
        """
        if not dims:
            return None
        out: List[int] = []
        for d in dims:
            if isinstance(d, list):
                if len(d) == 1:
                    val = d[0]
                    if isinstance(val, (int, float)):
                        out.append(int(val))
                    else:
                        return None
                elif len(d) == 2:
                    lo = d[0].get("value") if isinstance(d[0], dict) else d[0]
                    hi = d[1].get("value") if isinstance(d[1], dict) else d[1]
                    if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                        out.append(max(0, int(hi) - int(lo) + 1))
                    else:
                        return None
                else:
                    return None
            elif isinstance(d, (int, float)):
                out.append(int(d))
            else:
                return None
        return out

    @staticmethod
    def _ast_int_value(expr: Any, param_values: Optional[Dict[str, Any]] = None) -> Optional[int]:
        """Fold a compile-time INTEGER expression from the raw parse tree.

        A DATA implied-DO bound is an arbitrary constant expression, not
        necessarily a literal: `DATA ( NUM(IND), IND = 1, ONE + ONE ) /12,34/`
        is the corpus shape (`tests/e2e_single/data_10.f`).  Reading only a
        `value` key made every non-literal bound fall back to the default 1,
        so the loop ran exactly once and the second value was never stored —
        the generated code held `num(1) = 12` and nothing else.

        Unknown identifiers return None (unknown is not 1): silently guessing
        a bound would turn "cannot fold" into "folded wrong".
        """
        if not isinstance(expr, dict):
            try:
                return int(expr)
            except (TypeError, ValueError):
                return None
        tt = expr.get("__type__", "")
        if tt == "Literal":
            v = expr.get("value")
            return int(v) if isinstance(v, (int, float)) else None
        if tt == "Identifier":
            pv = param_values or {}
            name = (expr.get("name") or "").lower()
            val = pv.get(name)
            if isinstance(val, int):
                return val
            if isinstance(val, float) and val.is_integer():
                return int(val)
            return None
        if tt == "UnaryOp":
            inner = FortranASTToHIRPass._ast_int_value(expr.get("operand"), param_values)
            if inner is None:
                return None
            op = (expr.get("op") or "").strip()
            if op == "-":
                return -inner
            if op in ("", "+"):
                return inner
            return None
        if tt == "BinaryOp":
            left = FortranASTToHIRPass._ast_int_value(expr.get("left"), param_values)
            right = FortranASTToHIRPass._ast_int_value(expr.get("right"), param_values)
            if left is None or right is None:
                return None
            op = (expr.get("op") or "").strip()
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if op == "/":
                return left // right if right else None
            return None
        return None

    @staticmethod
    def _expand_implied_do_target(t: dict, bound_vars: Optional[Dict[str, int]] = None,
                                  param_values: Optional[Dict[str, Any]] = None) -> List[str]:
        """
        Recursively expand a (possibly nested) ImpliedDo into flat target strings.

        For ((nums(i,j),j=1,3),i=1,2) with bound_vars={}:
        Returns ["nums(1,1)", "nums(1,2)", "nums(1,3)", "nums(2,1)", "nums(2,2)", "nums(2,3)"]
        """
        if bound_vars is None:
            bound_vars = {}
        if isinstance(t, list):
            results = []
            for item in t:
                results.extend(FortranASTToHIRPass._expand_implied_do_target(
                    item, bound_vars, param_values))
            return results
        tt = t.get("__type__", "") if isinstance(t, dict) else ""

        if tt == "ImpliedDo":
            # Lower-case the key: `_implied_do_call_arg_str` looks names up
            # lower-cased (Fortran is case-insensitive), so storing the raw
            # `"J"` here made every lookup miss and the bound variable fell
            # through to the generated code as a bare identifier.
            var = (t.get("var", "") or "").lower()
            start_raw = t.get("start", {})
            end_raw = t.get("end", {})
            step_raw = t.get("step")

            # An implied-DO bound may name an ENCLOSING implied-DO's variable
            # (F2018 19.4: the inner construct's scope contains the outer's),
            # so the already-bound values are part of the fold's environment.
            # Without them ``((t(k,j), k=1,j-1), j=1,3)`` folded no bound at
            # all and stored nothing (measured: gap_dg_data_implied_do_1).
            env = dict(param_values or {})
            env.update(bound_vars)
            start = FortranASTToHIRPass._ast_int_value(start_raw, env)
            end = FortranASTToHIRPass._ast_int_value(end_raw, env)
            step = (FortranASTToHIRPass._ast_int_value(step_raw, env)
                    if step_raw is not None else 1)
            if start is None or end is None or step is None:
                # Not foldable — is_constant_expr already rejected it upstream,
                # so this is unreachable for real corpus; return the single
                # target rather than silently running a wrong-length loop.
                return []

            body = t.get("body", {})

            results = []
            val = start
            while val <= end:
                new_vars = dict(bound_vars)
                new_vars[var] = val
                results.extend(FortranASTToHIRPass._expand_implied_do_target(
                    body, new_vars, param_values))
                val += step
            return results

        if tt == "FunctionCall":
            name = t.get("name", "").lower()
            args = t.get("args", [])
            idx_strs = [FortranASTToHIRPass._implied_do_call_arg_str(arg, bound_vars)
                        for arg in args]
            if idx_strs:
                return [f"{name}({', '.join(idx_strs)})"]
            return [name]

        # A CHARACTER SUBSTRING of an element (``DATA (a(i)(k:k),i=1,2)``):
        # the designator is an element with a character window, and both
        # halves are decided by the enclosing implied-DO's binding.  Dropping
        # it fell through to ``return []``, which is SILENT — the whole DATA
        # list then paired nothing and the array kept zeros (measured:
        # gap_dg_data_char_3, ``data ((a(I)(k:k),I=1,2),k=1,2)``).
        if tt == "SubstringRef":
            expanded = FortranASTToHIRPass._expand_implied_do_target(
                t.get("target", {}), bound_vars, param_values)
            _lo_raw, _hi_raw = t.get("start"), t.get("end")
            if not expanded or not isinstance(_lo_raw, dict) \
                    or not isinstance(_hi_raw, dict):
                return []
            _lo_s = FortranASTToHIRPass._implied_do_call_arg_str(
                _lo_raw, bound_vars)
            _hi_s = FortranASTToHIRPass._implied_do_call_arg_str(
                _hi_raw, bound_vars)
            if not _lo_s or not _hi_s or "?" in (_lo_s, _hi_s):
                return []
            return [f"{e}({_lo_s}:{_hi_s})" for e in expanded]

        # An ARRAY element target carries its OWN subscript list, and the

        # An ARRAY element target carries its OWN subscript list, and the
        # bound variables must be substituted INTO it — not replaced by it.
        # `DATA ( MM( 1, J ), J = 1, 4 )` is `MM(1,1) MM(1,2) MM(1,3) MM(1,4)`,
        # not `MM(1) MM(2) MM(3) MM(4)`.  Getting this wrong is silent: the
        # flattened form `mm(k)` on a rank-2 `f2c::arr` is a 0-based FLAT
        # access, so it lands on a real element and compiles.  LAPACK's
        # `slaruv.f` writes its 128x4 multiplier table that way, so all 128
        # rows collapsed onto `MM(1..4, 1)` and only the last row survived —
        # the RNG then produced `ISEED = (0,0,0,0)`, an absorbing state, and
        # `SQRT15`'s rejection loop never terminated (12 LIN testers hung).
        if tt == "ArrayRef":
            name = t.get("name", "").lower()
            indices = t.get("indices", [])
            # A TRIPLET subscript (``A(i:i+2:i+1)``) in a DATA implied-DO
            # target selects SEVERAL elements, which take the group's values in
            # array-element order (F2018 9.5.3.2 — a section's elements are its
            # values).  It expands here, with the DO variable already bound,
            # into one element target per selected index — the same shape every
            # other DATA target has, so the value pairing below needs no
            # second rule.  Left unexpanded the list reached the generated
            # code as its Python repr (measured: gap_dg_impl_do_var_data).
            per_dim: List[List[str]] = []
            for idx in indices:
                if isinstance(idx, list):
                    merged = dict(param_values or {})
                    merged.update(bound_vars)
                    lo = FortranASTToHIRPass._ast_int_value(
                        idx[0] if len(idx) > 0 else None, merged)
                    hi = FortranASTToHIRPass._ast_int_value(
                        idx[1] if len(idx) > 1 else None, merged)
                    st = FortranASTToHIRPass._ast_int_value(idx[2], merged) \
                        if len(idx) > 2 and idx[2] is not None else 1
                    if lo is None or hi is None or not st:
                        return []
                    per_dim.append([str(v) for v in range(
                        lo, hi + (1 if st > 0 else -1), st)])
                else:
                    per_dim.append([FortranASTToHIRPass._implied_do_call_arg_str(
                        idx, bound_vars)])
            if per_dim:
                out: List[str] = []
                for combo in itertools.product(*per_dim):
                    out.append(f"{name}({', '.join(combo)})")
                return out
            return [name]

        return []

    @staticmethod
    def _implied_do_call_arg_str(arg: Any, bound_vars: Dict[str, int]) -> str:
        """Render one ImpliedDo call argument, substituting bound vars."""
        if isinstance(arg, dict):
            arg_tt = arg.get("__type__", "")
            if arg_tt == "Identifier":
                var_name = arg.get("name", "").lower()
                return str(bound_vars.get(var_name, var_name))
            if arg_tt == "Literal":
                return str(arg.get("value", ""))
            return "?"
        return str(arg)

    def _discover_external_module_programs(
        self,
        decoded_programs: Sequence[Any],
        source_file_paths: Dict[Any, str],
        ctx: PassContext,
    ) -> tuple[list[Any], dict[Any, str], set[Any]]:
        """Discover and parse unconverted native Fortran modules referenced via USE."""
        import re
        import tempfile
        from collections import deque
        from pathlib import Path

        _INTRINSIC_MODS = frozenset({
            "iso_c_binding",
            "iso_fortran_env",
            "ieee_arithmetic",
            "ieee_exceptions",
            "ieee_features",
            "omp_lib",
        })
        _TEST_ROOT_BASENAMES = frozenset({
            "e2e_single",
            "e2e_multi",
            "codegen_check",
            "codegen_check_multi",
            "tests",
        })
        _MOD_DEF_RE = re.compile(r"^\s*module\s+([a-zA-Z_]\w*)\b", re.IGNORECASE | re.MULTILINE)
        _FORTRAN_EXTS = frozenset({".f", ".for", ".ftn", ".f90", ".f95", ".f03", ".f08", ".F", ".F90", ".F95", ".F03", ".F08"})
        _SKIP_DIRS = frozenset({"CMakeFiles", "__pycache__", ".git", ".venv", "build", "modules", "ref", "cpp"})

        defined_mods: set[str] = set()
        used_mods: set[str] = set()

        def _scalar_text(node: Any, fname: str) -> str:
            for fld in getattr(node, "fields", ()):
                if getattr(fld.name, "value", fld.name) == fname:
                    for it in fld.items:
                        val = getattr(it, "value", None)
                        if isinstance(val, str):
                            return val
            return ""

        def _collect_from_program(prog: Any) -> None:
            for nd in getattr(prog, "nodes", ()):
                sp: tuple[Any, ...] = getattr(nd.node_id, "structural_path", ())
                tag = str(sp[1]) if len(sp) > 1 else ""
                if tag == "Module":
                    mname = (_scalar_text(nd, "name") or _scalar_text(nd, "base_name")).strip().lower()
                    if mname:
                        defined_mods.add(mname)
                elif tag == "UseStmt":
                    uname = _scalar_text(nd, "module_name").strip().lower()
                    if uname:
                        used_mods.add(uname)

        for prog in decoded_programs:
            _collect_from_program(prog)

        unresolved = [m for m in sorted(used_mods) if m not in defined_mods and m not in _INTRINSIC_MODS]
        if not unresolved:
            return [], {}, set()

        converted_abs = {os.path.abspath(p) for p in source_file_paths.values() if p}
        tier1_dirs = sorted({
            os.path.dirname(p)
            for p in converted_abs
            if os.path.isdir(os.path.dirname(p))
            and os.path.basename(os.path.dirname(p)) not in _TEST_ROOT_BASENAMES
        })
        if not tier1_dirs:
            return [], {}, set()

        mod_index: dict[str, str] = {}

        def _scan_roots(roots: Sequence[str]) -> None:
            for root_dir in roots:
                for dirpath, dirnames, filenames in os.walk(root_dir):
                    dirnames[:] = sorted(
                        d for d in dirnames
                        if not d.startswith(".") and not d.startswith("build") and d not in _SKIP_DIRS
                    )
                    for fname in sorted(filenames):
                        if Path(fname).suffix not in _FORTRAN_EXTS:
                            continue
                        fpath = os.path.abspath(os.path.join(dirpath, fname))
                        if fpath in converted_abs:
                            continue
                        try:
                            text = Path(fpath).read_text(encoding="utf-8", errors="replace")
                        except OSError:
                            continue
                        for m in _MOD_DEF_RE.finditer(text):
                            mname = m.group(1).lower()
                            if mname != "procedure" and mname not in mod_index:
                                mod_index[mname] = fpath

        _scan_roots(tier1_dirs)
        if any(m not in mod_index for m in unresolved):
            home_dir = os.path.expanduser("~")
            tmp_dir = os.path.abspath(tempfile.gettempdir())
            tier2_dirs: list[str] = []
            for d in tier1_dirs:
                parent = os.path.dirname(d)
                if (
                    parent
                    and parent not in ("/", tmp_dir, home_dir)
                    and os.path.basename(parent) not in _TEST_ROOT_BASENAMES
                    and not os.path.exists(os.path.join(parent, ".git"))
                    and os.path.isdir(parent)
                ):
                    tier2_dirs.append(parent)
            if tier2_dirs:
                _scan_roots(sorted(set(tier2_dirs)))

        queue: deque[str] = deque(unresolved)
        parsed_files: set[str] = set()
        ext_programs: list[Any] = []
        ext_paths: dict[Any, str] = {}
        ext_fids: set[Any] = set()

        while queue:
            mname = queue.popleft()
            if mname in defined_mods or mname in _INTRINSIC_MODS:
                continue
            fpath = mod_index.get(mname)
            if not fpath or fpath in parsed_files:
                continue
            parsed_files.add(fpath)
            from src.parser.parser import ParseError
            from src.steps.step3_parse import parse_file_to_source_program

            try:
                ext_prog = parse_file_to_source_program(
                    fpath,
                    [os.path.dirname(fpath)],
                    ctx.fortran_compiler,
                )
            except (OSError, ValueError, RuntimeError, ParseError) as exc:
                self._dc.note("N004", f"Skipped external module {fpath}: {exc}")
                continue
            if ext_prog is None:
                continue
            ext_programs.append(ext_prog)
            for sf in ext_prog.files:
                ext_fids.add(sf.file_id)
                ext_paths[sf.file_id] = fpath
            before_used = set(used_mods)
            _collect_from_program(ext_prog)
            for new_u in sorted(used_mods - before_used):
                if new_u not in defined_mods and new_u not in _INTRINSIC_MODS:
                    queue.append(new_u)

        return ext_programs, ext_paths, ext_fids

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._dc = DiagnosticCollector()
        self._ctx = ctx
        try:
            return self._run_with_ctx(ctx, input_data)
        finally:
            self._ctx = None  # type: ignore[assignment]

    def _run_with_ctx(self, ctx: PassContext, input_data: dict) -> PassResult:
        from src.abi.target import AbiTarget
        from src.hir.source_program_builder import source_program_from_data

        self._assoc_scopes = []
        all_units: List[HirUnit] = []
        decoded_programs: List[Any] = []
        source_file_paths: Dict[Any, str] = {}

        files = input_data.get("files", [])
        for finfo in files:
            # Reset BEFORE the skip: the compiled-line set is per file, and a
            # file skipped for status != 'ok' must not leave the previous
            # file's set bound for whatever is evaluated next.
            self._compiled_lines = None
            if finfo.get("status") != "ok":
                continue
            source_path = finfo.get("source_path", "")
            fid_str = finfo.get("id", "")
            live_prog = ctx._live_source_programs.pop(fid_str, None) if fid_str else None
            if live_prog is not None:
                program = live_prog
                ctx._prevalidated_source_programs.add(id(program))
                decoded_programs.append(program)
                for sf in program.files:
                    source_file_paths[sf.file_id] = source_path or (
                        str(sf.file_id.key[0]) if sf.file_id.key else ""
                    )
                continue
            shard_rel = finfo.get("shard_path")
            if shard_rel and ctx.work_dir:
                from src.pipeline_utils import read_json_gz
                shard_data = read_json_gz(ctx.work_dir, shard_rel)
                program = source_program_from_data(shard_data["source_program"])
                ctx._prevalidated_source_programs.add(id(program))
                decoded_programs.append(program)
                for sf in program.files:
                    source_file_paths[sf.file_id] = source_path or (
                        str(sf.file_id.key[0]) if sf.file_id.key else ""
                    )
                continue
            if "source_program" in finfo:
                program = source_program_from_data(finfo["source_program"])
                ctx._prevalidated_source_programs.add(id(program))
                decoded_programs.append(program)
                for sf in program.files:
                    source_file_paths[sf.file_id] = source_path or (
                        str(sf.file_id.key[0]) if sf.file_id.key else ""
                    )
                continue
            if finfo.get("source_model_required"):
                self._dc.error(
                    "E013",
                    f"{source_path}: parser output is missing required SourceProgram payload",
                )
                continue
            file_id = finfo.get("id", "")
            units = finfo.get("units", [])
            # This file's build's conditional-compilation branch scope, in the
            # line numbers the parsed units were stamped with (see
            # ``_line_compiled``).  Per FILE, not per unit: it is one answer
            # about one source text, and every unit parsed out of it shares it.
            #
            # The set is normally what ``step2_preproc`` computed, carried here
            # by ``step3_parse`` — and it is carried even when that answer was
            # ``None`` ("no conditional group here", or the question could not
            # be put).  The KEY being absent, on the other hand, means the
            # caller lowered HIR from its own parse and never asked: the
            # native-module index does exactly that, and leaving it unasked
            # made the whole branch scope inert on that path while the
            # converted path used it — two answers for one source file.  So it
            # is DERIVED here in that case, from the same authority
            # (``src/hir/branch_scope.py``) and the same source.
            if "compiled_lines" in finfo:
                _cl = finfo["compiled_lines"]
            else:
                _cl = self._branch_scope_of(source_path, ctx)
            self._compiled_lines = None if _cl is None else frozenset(_cl)
            # A unit this build does not compile is dropped (`_convert_unit`),
            # but the cpp directives its body carries are STRUCTURE, not code:
            # they keep the emitted file's `#ifdef`/`#endif` stream balanced,
            # and the C++ compiler needs them even though the unit itself is
            # gone.  They are handed to the next converted unit, exactly as a
            # buffered top-level directive is handed to the unit that follows
            # (`Parser._flush_directives`).  Without this the dead unit's
            # `#ifdef` vanished while the `#endif` flushed into the live unit
            # stayed, so the emitted `.cpp` had an orphan `#endif` and did not
            # compile — a shape the dead unit never reached before the gate
            # existed.
            pending_directives: List[HirStmt] = []
            for unit_dict in units:
                self._current_file_id = file_id
                try:
                    hir_unit = self._convert_unit(unit_dict, source_path, file_id,
                                                  leading=pending_directives)
                except PipelineError as e:
                    self._dc.error(
                        "E013",
                        f"{source_path}: {e}")
                    hir_unit = None
                if hir_unit is None:
                    pending_directives.extend(
                        self._directives_of(unit_dict.get("body", [])))
                    continue
                pending_directives = []
                all_units.append(hir_unit)

        if decoded_programs:
            ext_progs, ext_paths, ext_fids = self._discover_external_module_programs(
                decoded_programs, source_file_paths, ctx
            )
            if ext_progs:
                for ep in ext_progs:
                    ctx._prevalidated_source_programs.add(id(ep))
                decoded_programs = [*ext_progs, *decoded_programs]
                source_file_paths.update(ext_paths)
                ctx.external_module_file_ids = frozenset(ext_fids)
            else:
                ctx.external_module_file_ids = frozenset()
        else:
            ctx.external_module_file_ids = frozenset()

        ctx.source_programs = decoded_programs
        ctx.source_program = decoded_programs[0] if decoded_programs else None
        ctx.source_file_paths = source_file_paths
        ctx.abi_target = AbiTarget(name_suffix=ctx.name_suffix)
        ctx.mixed_build = False
        ctx.hir_units = all_units
        if decoded_programs:
            self._dc.note(
                "N003",
                f"Decoded {len(decoded_programs)} authoritative SourceProgram(s)",
            )
        else:
            self._dc.note("N003", f"Converted {len(all_units)} unit(s) to typed HIR")
        if self._dc.has_errors:
            return PassResult.failure(self._dc, partial_output=input_data)
        return PassResult.success(input_data, diagnostics=self._dc)

    # ═══════════════════════════════════════════════════════════════
    # Unit conversion
    # ═══════════════════════════════════════════════════════════════

    def _directives_of(self, body: Sequence[Any]) -> List[HirStmt]:
        """The cpp-directive HIR statements of *body*, in order.

        Used to rescue the directives a dropped unit carried (see ``run``):
        a directive is structure the emitted file needs whether or not the
        unit around it is part of the program being built.
        """
        from src.hir.nodes import HirCppDirective
        return [HirCppDirective(text=n.get("text", ""))
                for n in body
                if isinstance(n, dict) and n.get("__type__") == "CppDirective"]

    def _resolve_function_return_type(self, unit: Dict[str, Any], hir: HirUnit,
                                      kind: HirUnitKind) -> None:
        """Resolve a FUNCTION unit's return type from its header/declarations."""
        if kind != HirUnitKind.FUNCTION:
            return
        ret_type = unit.get("return_type", "")
        ret_kind = unit.get("return_kind", 0)
        if ret_type in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"):
            hir.return_type = self._scalar_cpp_type(ret_type, ret_kind)
        elif ret_type in ("DOUBLE PRECISION", "DOUBLE", "DOUBLE COMPLEX"):
            # DOUBLE COMPLEX is the type keyword of ``double complex
            # function d()`` (F2018 R703 type-spec, a single KEYWORD the
            # parser keeps whole).  Left out of this list it fell through
            # every arm and the function returned the implicit-REAL answer
            # (``f2c_r4 d()``) — a WRONG ABI for a COMPLEX(8) result
            # (gap_dg_f2c_1).
            hir.return_type = self._scalar_cpp_type(ret_type, 0)
        elif ret_type.upper().startswith("CHARACTER"):
            import re
            if re.match(r'CHARACTER\*\(?\*\)?', ret_type, re.IGNORECASE):
                length = -1
            else:
                m2 = re.match(r'CHARACTER\*(\d+)', ret_type, re.IGNORECASE)
                length = int(m2.group(1)) if m2 \
                    else (ret_kind if ret_kind > 0 else 1)
            hir.return_type = CppStringType(length=length)
        elif ret_type.startswith("TYPE(") and ret_type.endswith(")"):
            hir.return_type = self._type_ref_cpp_type(ret_type)
        elif not ret_type:
            # No explicit return type — scan body declarations for a variable
            # matching the function (or RESULT) name.
            hir.return_type = self._return_type_from_body_decl(unit)

    def _scalar_cpp_type(self, var_type: str, kind: int,
                         length: int = 0,
                         length_specified: bool = False) -> CppType:
        """Map a scalar Fortran declaration to CppType via the type-mapping
        authority (src/type_mapping.py).

        FUNCTION return-type resolution must never hand-build
        CppFundamentalType names: the kind/flag-aware Fortran→C++ table lives
        in src/type_mapping.py (e.g. REAL with kind=8 → ``f2c_r8``, an
        8-byte double).  Hand-built names drift — REAL+kind=8 emitted as
        ``f2c_real`` (4-byte float in the default i4 config) corrupts the ABI
        when a native-Fortran caller reads an 8-byte double return value.

        *length_specified* says the source WROTE a LEN, which is the only way
        to tell ``CHARACTER(0)`` from a bare ``CHARACTER`` (whose default LEN
        is 1, F2018 7.4.4.2) — both arrive as ``length == 0``.  A caller that
        has the declaration in hand passes it; the ones that only have a type
        keyword keep the bare defaults.
        """
        from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
        from src.ast_nodes import FortranType
        file_flags = flags_for_file(self._ctx, getattr(self, '_current_file_id', ''))
        flags = TypeMappingFlags(
            int_width=file_flags.int_width,
            real_width=file_flags.real_width,
            compiler=file_flags.compiler,
        )
        return fortran_to_cpp_type(
            FortranType.from_decl(var_type, kind, length,
                                  length_specified=length_specified), flags)

    def _type_ref_cpp_type(self, var_type: str) -> CppType:
        """Map a ``TYPE(name)`` reference — a return type, a body declaration
        of the result variable — to its C++ type.

        Through the ONE type-mapping authority, never a hand-built
        ``CppNamedType``: an ISO_C_BINDING ``TYPE(C_PTR)`` is the C pointer
        (``void*``), and naming it after its Fortran spelling declared a
        function returning a type that does not exist (``c_ptr kill_c_ptr();``
        — gap_dg_c_ptr_tests_17).  Every OTHER derived type keeps its derived-
        type name, which is what a ``type(A):: f`` result must be: routing it
        through ``fortran_to_cpp_type`` instead answered ``A`` for a type
        declared as ``type A`` (gap_dg_alloc_comp_assign_5).
        """
        from src.abi.mangle import derived_type_name
        from src.type_mapping import (FortranType as _FT,
                                      fortran_to_cpp_type as _f2t,
                                      TypeMappingFlags as _TMF,
                                      ISO_C_POINTER_TYPE_NAMES)
        if var_type[5:-1].strip().upper() in ISO_C_POINTER_TYPE_NAMES:
            return _f2t(
                _FT.from_decl(var_type, 0, 0),
                _TMF(int_width=self._ctx.int_width,
                     real_width=self._ctx.real_width,
                     compiler=getattr(self._ctx, 'fortran_compiler', '')))
        return CppNamedType(
            name=derived_type_name(var_type[5:-1].strip().lower()))

    def _return_type_from_body_decl(self, unit: Dict[str, Any]) -> Optional[CppType]:
        """Resolve a FUNCTION return type from its body declarations."""
        func_name = unit.get("name", "").lower()
        result_name = unit.get("result_name", "").lower()
        for item in unit.get("body", []):
            if not (isinstance(item, dict)
                    and item.get("__type__") == "Declaration"):
                continue
            var_type = item.get("var_type", "")
            for vi in item.get("variables", []):
                vname = vi.get("name", "").lower()
                if vname != func_name and vname != result_name:
                    continue
                if var_type == "PROCEDURE":
                    # ``procedure(integer), pointer :: bar`` as the RESULT
                    # variable: the function RETURNS a procedure pointer, so
                    # its value is a code address — the ABI's opaque
                    # ``void*`` — not the interface's result type
                    # (``procedure_designator_cpp_type``; the assignment
                    # ``bar => iabs`` in the body stores an address into it).
                    from src.type_mapping import procedure_designator_cpp_type
                    return procedure_designator_cpp_type()
                if var_type.startswith("TYPE(") and var_type.endswith(")"):
                    return self._type_ref_cpp_type(var_type)
                if var_type == "CHARACTER":
                    char_len = vi.get("char_len", 1)
                    if char_len == -1 or char_len == "*":
                        char_len = -1
                    elif not char_len or char_len == 0:
                        char_len = 1
                    # The DECLARATION's own deferred marker (``LEN=:``) is not
                    # derivable from ``char_len``: the parser normalizes the
                    # deferred type parameter to 0, which is indistinguishable
                    # from "no length stated", and it is exactly the case that
                    # falls to the ``char_len == 1`` default below — turning
                    # ``character(len=:), allocatable :: r`` into a ONE-BYTE
                    # result.  The result of such a function is the caller's
                    # ``f2c::fortran_char`` descriptor
                    # (``unit_hir.is_deferred_char_return``), so a value type
                    # here silently truncated every assignment the callee made
                    # to it (measured: len=1 where gfortran reports 8).  Both
                    # the marker and the ALLOCATABLE attribute are read from
                    # the declaration — the same places the variable path reads
                    # them — because the descriptor object this ABI is
                    # implemented for is the ALLOCATABLE one.
                    _deferred = bool(item.get("length_deferred")
                                     or vi.get("char_len") == -2)
                    _attrs = [str(a).upper()
                              for a in (item.get("attributes") or [])]
                    _allocatable = "ALLOCATABLE" in _attrs
                    if _deferred:
                        char_len = 0
                    # CHARACTER's KIND type parameter rides along: it selects
                    # the character SET, so a function returning an ISO 10646
                    # (UCS-4) string is a different Fortran type from one
                    # returning the default-kind string — which is what lets a
                    # generic interface tell such specifics apart.
                    return CppStringType(
                        length=char_len,
                        deferred=_deferred,
                        allocatable=_allocatable,
                        char_kind=item.get("kind", 0) or 0)
                if var_type in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"):
                    vkind = item.get("kind", 0) or vi.get("kind", 0)
                    return self._scalar_cpp_type(var_type, vkind)
                if var_type in ("DOUBLE PRECISION", "DOUBLE"):
                    return self._scalar_cpp_type(var_type, 0)
                if var_type.upper() == "PROCEDURE":
                    # ``procedure(iface), pointer :: f`` as a RESULT: the
                    # function returns a CODE ADDRESS, i.e. the ABI's opaque
                    # ``void*`` — never an implicit-typed value.
                    from src.type_mapping import procedure_designator_cpp_type
                    return procedure_designator_cpp_type()
                if var_type.upper() == "CLASS(*)":
                    # ``class(*), pointer :: y`` as a RESULT: the function
                    # returns the tag-carrying descriptor, not a value type.
                    # Without this arm the result fell through to the
                    # IMPLICIT rule (Y → REAL).
                    from src.type_mapping import unlimited_polymorphic_cpp_type
                    return unlimited_polymorphic_cpp_type()
        return None

    def _precollect_param_values(self, body_nodes: List[Any]) -> None:
        """Pre-collect PARAMETER values for dimension/DATA resolution."""
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                var_type = node.get("var_type", "").upper()
                attrs = [a.upper() for a in node.get("attributes", [])]
                is_param = var_type == "PARAMETER" or "PARAMETER" in attrs
                if is_param:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            raw_init = vi.get("initial_value")
                            if raw_init is not None:
                                if isinstance(raw_init, (int, float)):
                                    self._param_values[vname] = raw_init
                                elif isinstance(raw_init, dict) and raw_init.get("__type__") == "Literal":
                                    vv = raw_init.get("value")
                                    if isinstance(vv, (int, float)):
                                        self._param_values[vname] = vv
                # Every declared name of this unit, with the TYPE PARAMETERS
                # its declaration states.  Needed by ``_assoc_inquiry``: an
                # ``associate (z => parm)`` binds ``z`` as an ALIAS of
                # ``parm`` (no temp), and F2018 11.1.3 makes the associate
                # name's kind and length the SELECTOR's — which for an alias
                # is ``parm``'s own declaration (measured:
                # gap_dg_associate_49's ``integer(len(z))`` over a
                # ``character(4), parameter :: parm``, which answered the
                # length as 0 and declared INTEGER*1).
                if var_type not in ("PARAMETER", "COMMON", "NAMELIST",
                                    "DIMENSION", "IMPLICIT", "EXTERNAL", ""):
                    for vi in node.get("variables", []):
                        if not isinstance(vi, dict):
                            continue
                        _vn = (vi.get("name") or "").lower()
                        if not _vn:
                            continue
                        self._decl_type_params.setdefault(_vn, {
                            "var_type": var_type,
                            "kind": int(vi.get("kind") or node.get("kind")
                                        or 0),
                            "length": int(vi.get("char_len")
                                          or node.get("length") or 0),
                            "init": vi.get("initial_value"),
                        })

    def _precollect_array_decls(self, body_nodes: List[Any]) -> None:
        """Record array declarations (with element counts) from the body."""
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") == "Declaration":
                dimensions = node.get("dimensions", None) or node.get("dim", [])
                # Check if this declaration has DIMENSION attribute
                attrs = node.get("attributes", [])
                has_dim_attr = any(a.upper() in ('DIMENSION', 'DIM') for a in attrs)
                for vi in node.get("variables", []):
                    if isinstance(vi, dict):
                        vname = vi.get("name", "").lower()
                        if has_dim_attr or vi.get("dimension", []) or dimensions:
                            self._known_arrays.add(vname)
                            # Track array rank (dimension count) to
                            # disambiguate ``a(1:)`` (1-D slice) from the
                            # parser's ``a(1,:)`` shorthand (2-D: scalar
                            # first index + ``:`` second) in
                            # ``_convert_array_ref_expr``.
                            dims = vi.get("dimension", []) or dimensions
                            self._array_ranks[vname] = len(dims)
                            _flat_dims = self._array_extents(dims)
                            if _flat_dims is not None:
                                self._known_array_dims[vname] = _flat_dims
                            elem_count = self._compute_array_size(dims)
                            if elem_count is None:
                                total = 1
                                all_resolved = True
                                for d in dims:
                                    if isinstance(d, list) and len(d) == 1:
                                        val = d[0]
                                        if isinstance(val, str) and val in self._param_values:
                                            total *= int(self._param_values[val])
                                        else:
                                            all_resolved = False
                                            break
                                    elif isinstance(d, (int, float)):
                                        total *= int(d)
                                    else:
                                        all_resolved = False
                                        break
                                if all_resolved:
                                    elem_count = total
                            if elem_count is not None:
                                self._known_array_sizes[vname] = elem_count

    def _precollect_stmt_funcs(self, body_nodes: List[Any]) -> None:
        """Record DIMENSION statements, Cray pointees, and statement functions."""
        for node in body_nodes:
            # Also handle DIMENSION-only statements
            if isinstance(node, dict) and node.get("__type__") == "Dimension":
                for vi in node.get("variables", []):
                    if isinstance(vi, str):
                        self._known_arrays.add(vi.lower())
            # Cray pointer pointees are array-like ONLY when the POINTER
            # statement subscripted them (``pointer (ptr, arr(*))``).  A
            # pointee written without dims — ``pointer (p, x)`` — is a scalar
            # view, or a PROCEDURE when its declaration says so
            # (``integer, external :: fnpte``), and the call-vs-subscript
            # disambiguation below reads this very set: adding every pointee
            # made ``fnpte(7)`` a SUBSCRIPT of a scalar and lowering emitted
            # ``f2c_i4 fnpte = {0}; tmp = fnpte(7);`` — "'fnpte' cannot be
            # used as a function" (gap_dg_cray_pointers_7).
            if isinstance(node, dict) and node.get("__type__") == "PointerStmt":
                for pair in node.get("pairs", []):
                    pname = pair.get("pointee", "").lower()
                    if pname and pair.get("pointee_dims"):
                        self._known_arrays.add(pname)
            # Statement function definition: name(args) = expr where name is not a known array
            if isinstance(node, dict) and node.get("__type__") == "Assignment":
                target = node.get("target", {})
                if target.get("__type__") == "ArrayRef":
                    name = target.get("name", "").lower()
                    if not name or name in self._known_arrays:
                        continue
                    indices = target.get("indices", [])
                    if indices and all(
                        isinstance(idx, dict) and idx.get("__type__") == "Identifier"
                        for idx in indices
                    ):
                        self._unit_stmt_funcs.add(name)

    def _scan_entry_points(self, body_nodes: List[Any], optional_names: Set[str],
                           value_names: Set[str],
                           polymorphic_names: Optional[Set[str]] = None
                           ) -> Tuple[List[HirEntry], List[Any]]:
        """Split body into statement list and embedded ENTRY points.

        Returns ``(entry_list, body_stmts)``: ENTRY Subroutine/Function
        nodes embedded in a unit body become HirEntry with the body
        position where the entry starts; the nodes themselves are removed
        from the statement body.
        """
        entry_list = []
        body_stmts: List[Any] = []
        for node in body_nodes:
            if isinstance(node, dict) and node.get("__type__") in ("Subroutine", "Function"):
                # This is an ENTRY point embedded in the function body
                ename = node.get("name", "").lower()
                entry_params = self._convert_params(node.get("params", []),
                                                     optional_names, value_names,
                                                     polymorphic_names)
                body_pos = len(body_stmts)  # position in the body where entry starts
                entry_list.append(HirEntry(name=ename, params=entry_params,
                                          body_index=body_pos,
                                          result_name=(node.get("result_name")
                                                       or "").lower()))
                # Don't add the Subroutine node itself — _convert_body will filter it out
                # (Subroutine/Function returns None from _convert_stmt).
                # The body after this point belongs to the entry.
            else:
                body_stmts.append(node)
        return entry_list, body_stmts

    def _collect_parser_entries(self, unit: Dict[str, Any], body_stmts: List[Any],
                                entry_list: List[HirEntry], optional_names: Set[str]) -> None:
        """Read ENTRY points from the parser's ``entries`` field when present.

        Adjusts body positions: the parser sets body_pos on the ORIGINAL
        body (before Subroutine/ENTRY nodes are removed), so the number of
        prior entries is subtracted to get the position in the cleaned body.
        """
        valid_body_len = len(body_stmts)
        parser_entries = unit.get("entries", [])
        for ei, entry in enumerate(parser_entries):
            body_pos = entry.get("body_pos", -1)
            if body_pos < 0 or body_pos >= valid_body_len + len(parser_entries):
                continue  # skip entries with invalid body positions
            # Adjust body_pos: parser sets body_pos on the ORIGINAL body
            # (before Subroutine/ENTRY nodes are removed). Subtract the
            # number of prior entries to get the position in the cleaned body.
            corrected_pos = body_pos - ei
            if corrected_pos < 0 or corrected_pos >= valid_body_len:
                continue
            entry_list.append(HirEntry(
                name=entry.get("name", ""),
                params=self._convert_params(entry.get("params", []),
                                            optional_names),
                body_index=corrected_pos,
                result_name=(entry.get("result_name") or "").lower(),
            ))

    def _build_hir_unit(self, unit: Dict[str, Any], kind: HirUnitKind, source_file: str,
                       file_id: str, body_stmts: List[Any], optional_names: Set[str],
                       value_names: Set[str], entry_list: List[HirEntry],
                       polymorphic_names: Optional[Set[str]] = None,
                       leading: Optional[List[HirStmt]] = None) -> HirUnit:
        """Construct the HirUnit and attach ENTRY points, return type, result_name.

        *leading* is emitted before the unit's own body: it carries the cpp
        directives a dropped sibling unit left behind (``run``), which must
        stay in the file's ``#ifdef``/``#endif`` stream.
        """
        # The unit whose body is converted next: a type defined in it is
        # owned by that scoping unit (see ``_current_unit_name``).
        self._current_unit_name = (unit.get("name", "") or "").lower()
        self._current_unit_is_module = kind in (HirUnitKind.MODULE,
                                                HirUnitKind.SUBMODULE)
        body = list(leading or []) + self._convert_body(body_stmts)
        hir = HirUnit(
            kind=kind,
            name=unit.get("name", ""),
            source_file=source_file,
            file_id=file_id,
            is_elemental=unit.get("is_elemental", False),
            is_pure=unit.get("is_pure", False),
            is_bind_c=unit.get("is_bind_c", False),
            bind_c_name=unit.get("bind_c_name", "") or "",
            private_default=unit.get("private_default", False),
            private_names=[n.lower() for n in unit.get("private_names", [])],
            public_names=[n.lower() for n in unit.get("public_names", [])],
            params=self._convert_params(unit.get("params", []), optional_names,
                                        value_names, polymorphic_names),
            body=body,
            # The scope whose symbol this procedure is emitted under, when the
            # parser found its declaring interface in an ANCESTOR scope
            # (``_parse_module_procedure_body``).  It is the HIR's statement
            # of "this is a module procedure OF that scope", which
            # ``module_proc_map`` is built from.
            module_scope=(unit.get("module_scope", "") or "").lower(),
            # The SUBMODULE header's `parent-identifier` (F2018 R1418): the
            # scopes this unit's specification part extends.  Empty for every
            # other unit kind.
            ancestor_module=(unit.get("ancestor_module", "") or "").lower(),
            parent_submodule=(unit.get("parent_submodule", "") or "").lower(),
        )
        hir.entries = entry_list
        if not entry_list:
            self._collect_parser_entries(unit, body_stmts, entry_list, optional_names)
        self._resolve_function_return_type(unit, hir, kind)

        # Store result_name for RESULT clause handling in lowering
        result_name = unit.get("result_name", "").lower()
        if result_name:
            hir.result_name = result_name
        return hir

    def _convert_contained_units(self, unit: Dict[str, Any], source_file: str,
                                 file_id: str, hir: HirUnit) -> None:
        """Convert CONTAINS children (host association) into ``hir.contains``.

        Children see the host's symbols via host association (arrays, sizes,
        statement functions, PARAMETERs).  The host env is captured once so
        sibling contains units each start from the same baseline;
        inherited_params is copied because _convert_unit clears
        self._param_values in place.
        """
        host_arrays = self._known_arrays
        host_sizes = self._known_array_sizes
        host_ranks = self._array_ranks
        host_dims = self._known_array_dims
        host_stmt_funcs = self._unit_stmt_funcs
        host_params = dict(self._param_values)
        for child in unit.get("contains", []):
            child_hir = self._convert_unit(
                child, source_file, file_id,
                inherited_arrays=host_arrays,
                inherited_sizes=host_sizes,
                inherited_ranks=host_ranks,
                inherited_dims=host_dims,
                inherited_stmt_funcs=host_stmt_funcs,
                inherited_params=host_params,
            )
            if child_hir:
                hir.contains.append(child_hir)

    def _convert_unit(self, unit: dict, source_file: str, file_id: str = "",
                      inherited_arrays: Optional[Set[str]] = None,
                      inherited_sizes: Optional[Dict[str, int]] = None,
                      inherited_ranks: Optional[Dict[str, int]] = None,
                      inherited_dims: Optional[Dict[str, List[int]]] = None,
                      inherited_stmt_funcs: Optional[Set[str]] = None,
                      inherited_params: Optional[Dict[str, Any]] = None,
                      leading: Optional[List[HirStmt]] = None) -> Optional[HirUnit]:
        utype = unit.get("__type__", "")
        kind = _UNIT_KIND_MAP.get(utype)
        if kind is None:
            return None

        # A program unit can itself sit inside a conditional-compilation branch
        # (`#ifdef X` … `CONTAINS` … `#endif`).  Then the SAME branch scope that
        # excludes a dead statement (below, the `s.compiled` stamp) excludes
        # the whole unit: its header line is not one this file's build
        # compiles, so the unit declares nothing of the program being built.
        # Converting it anyway is what left a dead branch's procedure with a
        # converted body but no local declarations — every reference to its
        # locals then resolved to no symbol (H007) and its expressions typed
        # `None` (H008), and the HIR gate failed the unit, so the whole FILE
        # produced no `.cpp` (`gap_preproc_inactive_branch_procedure`).  The
        # branch cut belongs to the C++ compiler, but only for code that IS
        # part of the program; a unit the build does not compile has no C++
        # to keep, exactly as a dead COMMON must not lay out the block
        # (`common_in_a_dead_branch_does_not_lay_out_the_block`).  `False`
        # only: a unit with no line (a synthetic implied program) or a file
        # with no branch answer counts as compiled (`branch_scope.is_compiled`).
        _uline = unit.get("line", 0) or 0
        if self._line_compiled(_uline) is False:
            return None

        self._param_values.clear()
        if inherited_params:
            self._param_values.update(inherited_params)

        # Pre-scan body for array declarations to disambiguate ArrayRef vs
        # FunctionCall AND statement function definitions (so FunctionCall to
        # stmt func names is NOT marked as intrinsic — they shadow the
        # intrinsic).  CONTAINS units start from the host's environment
        # (host association: internal procedures inherit the host unit's
        # variables); their own declarations are added on top below.
        self._known_arrays: set = set(inherited_arrays or ())
        self._known_array_sizes: dict = dict(inherited_sizes or {})
        self._array_ranks: dict = dict(inherited_ranks or {})
        self._known_array_dims: dict = dict(inherited_dims or {})
        self._unit_stmt_funcs: set = set(inherited_stmt_funcs or ())
        body_nodes = unit.get("body", [])

        # Per-unit: a name's declared type parameters belong to the unit that
        # declares it (a host's declaration is a different object).
        self._decl_type_params = {}
        self._precollect_param_values(body_nodes)
        self._precollect_array_decls(body_nodes)
        self._precollect_stmt_funcs(body_nodes)

        # An internal procedure's name is a local entity of its host and
        # shadows a host-associated entity of that name (F2018 19.5.4), so
        # ``x(...)`` written in the host denotes the child even when the host
        # also sees an array ``x`` (module variable, PR30746,
        # gap_dg_host_assoc_function_1).  The parser's array-vs-call
        # disambiguation reads ``_known_arrays``; the shadowed array must not
        # be visible to it.
        for _child in unit.get("contains", []) or []:
            _cname = (_child.get("name", "") or "").lower()
            if _cname:
                self._known_arrays.discard(_cname)
                self._array_ranks.pop(_cname, None)
                self._known_array_sizes.pop(_cname, None)
                self._known_array_dims.pop(_cname, None)

        # Scan body for ENTRY points (Subroutine nodes embedded in body)
        optional_names = self._collect_optional_param_names(body_nodes)
        value_names = self._collect_value_param_names(body_nodes)
        polymorphic_names = self._collect_polymorphic_param_names(body_nodes)
        entry_list, body_stmts = self._scan_entry_points(
            body_nodes, optional_names, value_names, polymorphic_names)

        hir = self._build_hir_unit(
            unit, kind, source_file, file_id, body_stmts,
            optional_names, value_names, entry_list,
            polymorphic_names=polymorphic_names, leading=leading)
        self._convert_contained_units(unit, source_file, file_id, hir)
        return hir

    def _convert_params(self, params: List[Any],
                        optional_names: Optional[Set[str]] = None,
                        value_names: Optional[Set[str]] = None,
                        polymorphic_names: Optional[Set[str]] = None) -> List[HirParam]:
        result = []
        if optional_names is None:
            optional_names = set()
        if value_names is None:
            value_names = set()
        if polymorphic_names is None:
            polymorphic_names = set()
        for p in params:
            if isinstance(p, dict):
                pname = p.get("name", "")
                result.append(HirParam(
                    name=pname,
                    is_alternate_return=(p.get("type") == "alt_return"),
                    is_optional=(pname.lower() in optional_names),
                    is_value=(pname.lower() in value_names),
                    is_polymorphic=(pname.lower() in polymorphic_names),
                ))
            elif isinstance(p, str) and p == "*":
                result.append(HirParam(name="", is_alternate_return=True))
        return result

    def _collect_polymorphic_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for a CLASS(t) (polymorphic) type-spec.

        ``is_polymorphic`` is the declaration's own fact (the parser records
        it before normalizing the type-spec to TYPE(t)); this collects it for
        the params of the unit that owns the body, exactly as
        ``_collect_optional_param_names`` collects OPTIONAL.
        """
        names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") != "Declaration":
                continue
            if not node.get("is_polymorphic", False):
                continue
            for vi in node.get("variables", []):
                if isinstance(vi, dict):
                    vname = vi.get("name", "").lower()
                    if vname:
                        names.add(vname)
        return names

    def _collect_optional_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for OPTIONAL attribute."""
        optional_names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") == "Declaration":
                attrs = [a.upper() for a in node.get("attributes", [])]
                if "OPTIONAL" in attrs:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                optional_names.add(vname)
        return optional_names

    def _collect_value_param_names(self, body: list) -> Set[str]:
        """Scan declaration statements for the VALUE attribute (BIND(C)).

        VALUE parameters are passed by value (C convention) instead of by
        reference, so they must be recorded on the HirParam.
        """
        value_names: Set[str] = set()
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__") == "Declaration":
                attrs = [a.upper() for a in node.get("attributes", [])]
                if "VALUE" in attrs:
                    for vi in node.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                value_names.add(vname)
        return value_names

    # ═══════════════════════════════════════════════════════════════
    # Body / statement conversion
    # ═══════════════════════════════════════════════════════════════

    def _convert_body(self, body: Sequence[Any],
                      direct_decls: Optional[List[HirSymbol]] = None
                      ) -> List[HirStmt]:
        """Convert one construct body's AST nodes to HIR statements.

        *direct_decls*, when given, receives the entities the statements at
        THIS level declare — the ``HirDeclaration`` symbols built by this
        call's own loop, not those of a body the loop recursed into.  A
        BLOCK construct's termination closes exactly that set
        (``HirBlockEnd``), and the recursion is what separates the two: a
        nested construct passes its own fresh list.
        """
        stmts = []
        for node in body:
            if not isinstance(node, dict):
                continue
            if node.get("__type__", "") == "BlockConstruct":
                # BLOCK ... END BLOCK (F2008 8.1.4): the block's inner
                # statements (declarations and executable code) are flattened
                # into the enclosing body.  This is the single expansion point
                # — the parser emits one BlockConstruct node per construct,
                # whatever construct body (program, IF/ELSEIF/ELSE, DO,
                # SELECT, WHERE, FORALL) it appears in.
                # The construct's own declarations must be visible while its
                # body is converted, and only there.  Two facts depend on it:
                # ``_known_arrays`` decides call-vs-subscript (F2018 9.5.2 —
                # ``t(1,1)`` is a subscript when ``t`` is an array of the same
                # rank) and a BLOCK's entities are scoped to the construct
                # (8.1.4 + 19.1), so the host must not learn them.  Without
                # the scoped pre-scan the name was absent, ``t(1,1)%r`` became
                # a CALL and its member access was left untyped (H008,
                # gap_dg_select_rank_1); a unit-wide union instead would leak a
                # block-local array onto a same-spelled host procedure.
                _saved = (set(self._known_arrays), dict(self._array_ranks),
                          dict(self._known_array_sizes),
                          dict(self._known_array_dims),
                          set(self._unit_stmt_funcs))
                self._precollect_array_decls(node.get("body", []))
                self._precollect_stmt_funcs(node.get("body", []))
                try:
                    _direct: List[HirSymbol] = []
                    _inner = self._convert_body(node.get("body", []), _direct)
                finally:
                    (self._known_arrays, self._array_ranks,
                     self._known_array_sizes, self._known_array_dims,
                     self._unit_stmt_funcs) = _saved
                # FLATTENING MUST NOT MERGE two constructs' entities: F2018
                # 8.1.4 with 19.1 makes a BLOCK construct a SCOPING UNIT, so
                # two constructs may each declare a spelling and mean two
                # different entities (19.3.1 then shadows the outer one inside
                # the construct).  With both declarations at the host's level,
                # the symbol table keeps ONE entry per spelling and every
                # reference in both constructs reads it — measured on
                # gap_dg_associate_49, where four constructs each declare
                # ``integer a`` of a different KIND and ``kind(a)`` answered
                # the survivor's kind in all four.  The per-construct rename is
                # ``hir.block_scope``; it runs AFTER the recursion, so a nested
                # construct has already renamed its own entities and this map
                # (keyed on the source spelling) can no longer match them —
                # which is exactly the standard's shadowing, by construction.
                self._block_scope_counter += 1
                rename_block_locals(_inner, _direct, self._block_scope_counter)
                stmts.extend(_inner)
                # The flattening removes the construct BOUNDARY, and
                # F2018 9.7.3.2(3) hangs a finalization on it: a
                # nonpointer nonallocatable local variable of a BLOCK
                # construct is finalized immediately before it would become
                # undefined due to the construct's termination.  The marker
                # states where that point is and which entities it closes;
                # the finalization itself is the lowering's (final_hir),
                # reading the same declaration authority as the unit exit.
                # ``_direct`` is renamed already, so the marker closes the
                # SAME entities the body declares.
                stmts.append(self._block_end_marker(_direct))
                continue
            if node.get("__type__", "") == "AssociateConstruct":
                stmts.extend(self._convert_associate(node))
                continue
            if node.get("__type__", "") == "InterfaceBlock" \
                    and node.get("nested"):
                # An interface block written INSIDE an interface body is a
                # DECLARATION of the dummy procedure it names (F2018
                # 15.4.3.2 — an interface body IS the procedure's
                # declaration), so it enters the unit's declaration set
                # beside the block that contains it.  Every scan that reads
                # interface blocks by procedure name (``iface_return_types``,
                # ``iface_param_types``, TypeDeclPass's interface maps) finds
                # the dummy's signature there; keeping it nested left ``f``
                # with no result type at all, and the call through it was an
                # untyped expression (H008, gap_dg_pure_formal_proc_4).
                s = self._convert_stmt(node)
                if s is not None:
                    s.source_loc = SourceLocation(
                        file=node.get("source_file", "") or "",
                        line=node.get("line", 0) or 0,
                        col=node.get("col", 0) or 0,
                    )
                    s.compiled = self._line_compiled(node.get("line", 0) or 0)
                    stmts.append(s)
                stmts.extend(self._convert_body(node.get("nested") or []))
                continue
            s = self._convert_stmt(node)
            if s is not None:
                # Preserve the source position so diagnostics can render a
                # source-line/caret excerpt (audit finding #6).
                s.source_loc = SourceLocation(
                    file=node.get("source_file", "") or "",
                    line=node.get("line", 0) or 0,
                    col=node.get("col", 0) or 0,
                )
                s.compiled = self._line_compiled(node.get("line", 0) or 0)
                stmts.append(s)
                if direct_decls is not None and isinstance(s, HirDeclaration):
                    direct_decls.extend(s.variables or [])
        return stmts

    @staticmethod
    def _block_end_marker(direct: Sequence[Any]) -> "HirBlockEnd":
        """The ``HirBlockEnd`` closing a BLOCK construct just flattened.

        *direct* is the construct's own declaration entities, as the
        ``direct_decls`` out-parameter of ``_convert_body`` collected them:
        the declarations at THIS level, never those of a construct nested in
        it (each nested construct states its own list on its own marker, and
        its entities' scope ends there, not here).
        """
        return HirBlockEnd(variables=list(direct))

    def _branch_scope_of(self, source_path: str,
                         ctx: Any) -> Optional[List[int]]:
        """The build's branch scope for *source_path*, derived from the file.

        The fallback for a caller that lowers HIR without a ``step2_preproc``
        answer (see ``run``).  Same authority (``src/hir/branch_scope.py``)
        and same source text as the pipeline path; what this site does not
        have is the pipeline's include-dir list, so it offers the per-file
        compile flags' own (``compile_commands.json`` records them per file)
        — and ``branch_scope.compiled_lines`` always adds the source's own
        directory, which is where an ``#include "..."`` of a sibling lives.
        A file whose includes genuinely need another directory, or whose text
        the preprocessor refuses, gets ``None``: every branch is then
        analysed, which is the pre-existing behaviour and the only safe
        answer when the question cannot be put.
        """
        from src.hir import branch_scope
        if not source_path or not os.path.isfile(source_path):
            return None
        try:
            with open(source_path, "r", encoding="utf-8",
                      errors="replace") as f:
                text = f.read()
        except OSError:
            return None
        if not branch_scope.has_conditional_directives(text):
            return None
        _flags = flags_for_file(ctx, getattr(self, "_current_file_id", ""))
        lines = branch_scope.compiled_lines(
            text, source_path, defines=list(_flags.defines or ()),
            include_dirs=list(_flags.include_dirs or ()))
        return None if lines is None else sorted(lines)

    def _line_compiled(self, line: int) -> Optional[bool]:
        """Does this file's build compile source *line*?  See ``HirStmt.compiled``.

        The answer is the one ``step2_preproc`` got from the preprocessor over
        this file's own macro state (``compiled_lines`` on the parse result).
        It is a statement-level property, assigned here because this is the
        only layer that still sees a HIR statement next to its source line —
        the statement is the unit every later consumer works with, and a
        per-name fold downstream has no line to ask about.

        ``None`` when the file carries no conditional-compilation answer at
        all (no group in the file, or it could not be decided), and also for a
        statement the parser stamped with no line (a derived-type block is
        one): the statement is then treated as compiled, exactly as it was
        before this existed.  Only a real line the answer NAMES as uncompiled
        is ``False``.
        """
        if self._compiled_lines is None or line <= 0:
            return None
        return line in self._compiled_lines

    def _convert_associate(self, node: dict) -> List[HirStmt]:
        """Expand an ASSOCIATE construct (F2003 8.1.3) into its body.

        Each associate name denotes its selector inside the block.  When the
        selector is a DESIGNATOR the name is an alias for it: the alias scope
        is pushed while the body converts (``_convert_expr_inner`` resolves
        through it), which also gives the right nesting for ASSOCIATE inside
        ASSOCIATE.

        When the selector is an EXPRESSION (a function reference, an
        arithmetic expression, an array constructor/section, ...), the
        associate name is a NEW VARIABLE whose value is that expression
        (F2018 11.1.3), not an alias: Fortran evaluates the selector once,
        the variable owns its own value, and assigning to the name does not
        touch the selector.  That variable is materialized as a synthetic
        local (``_f2c_assoc_<name>_<n>``, a spelling no Fortran identifier
        can be — a name starts with a letter) initialized with the selector,
        and the associate name is bound to that local.  Its type is the
        expression's own type — including an array's rank/extents and a
        CHARACTER's length, which are carried by the lowering's ``auto``
        declaration — so no type has to be guessed here.
        """
        scope: Dict[str, Any] = {}
        prelude: List[HirStmt] = []
        for assoc in node.get("associations", []):
            if not isinstance(assoc, dict):
                continue
            aname = (assoc.get("name", "") or "").lower()
            target = assoc.get("target")
            if not aname or not isinstance(target, dict):
                continue
            if self._is_alias_designator(target) and not assoc.get(
                    "selector_parenthesized", False):
                scope[aname] = target
                continue
            # The selector is evaluated with the aliases bound SO FAR (the
            # name being defined is not in scope in its own selector).
            init = self._convert_expr(target)
            if init is None:
                raise PipelineError(
                    f"ASSOCIATE selector for '{aname}' could not be "
                    f"converted to a typed expression")
            self._assoc_temp_counter += 1
            temp = f"_f2c_assoc_{aname}_{self._assoc_temp_counter}"
            prelude.append(HirDeclaration(
                var_type="ASSOCIATE_TEMP",
                variables=[HirSymbol(name=temp, cpp_name=temp,
                                     init_value=init)],
                # Not a Fortran declaration of this unit: the type is taken
                # from the selector expression by ExprTypeResolutionPass, and
                # the symbol must not fall through to the IMPLICIT rule.
                is_meta=True,
                # A PARENTHESIZED selector makes the associate name a VALUE
                # rather than a designator, and an array value is 1-based
                # (F2018 11.1.3 + 9.7.1.1).  The parser records the fact
                # because the expression parser drops the parentheses; it
                # rides here so the declaration this temp materializes states
                # the construct's own bounds instead of the selector's
                # (measured: gap_dg_associate_67's ``(p)`` answered LBOUND -3).
                selector_parenthesized=bool(
                    assoc.get("selector_parenthesized", False)),
            ))
            scope[aname] = {
                "__type__": "Identifier",
                "name": temp,
                "is_associate_temp": True,
                # The SELECTOR's Fortran kind, when it is a literal and so
                # known here.  An associate name has the selector's declared
                # type (F2018 11.1.3), so ``integer(kind(z))`` inside
                # ``associate (z => 1_8)`` selects 8 — and this bridge is the
                # only layer that still knows ``z`` denotes that literal: the
                # temp's own type is not resolved until pass 28, long after
                # the kind selector is consumed (pass 8).
                "kind": (int(init.kind or 0)
                         if isinstance(init, HirLiteral) else 0),
                # The selector's LENGTH, for the other inquiry a kind selector
                # may hold: ``integer(len(z))`` takes the selector's length,
                # not its kind (F2018 16.9.100 vs 16.9.40).  Known here for the
                # same reason ``kind`` is — F2018 11.1.3 makes the associate
                # name denote the selector, and this is the last layer that
                # still knows which selector that was.
                "length": (len(str(init.value).strip().strip("'\""))
                           if isinstance(init, HirLiteral)
                           and (init.lit_type or "").upper() == "CHARACTER"
                           else 0),
                "line": target.get("line", 0),
                "col": target.get("col", 0),
                "source_file": target.get("source_file", ""),
                "label": 0,
            }
        self._assoc_scopes.append(scope)
        # Names this construct binds as ALIASES (a designator selector), as
        # opposed to names that got a value temp.  F2018 19.5.1.6 makes such
        # a name non-allocatable, so an assignment written THROUGH it must
        # not re-establish a deferred length.  The alias is resolved away
        # while its body converts, so the set is published for the duration:
        # `_convert_assignment` reads it when it converts the LHS.
        _alias_names = {
            (a.get("name") or "").lower()
            for a in (node.get("associations") or [])
            if isinstance(a, dict) and a.get("name")
            and isinstance(a.get("target"), dict)
            and self._is_alias_designator(a["target"])
            and not a.get("selector_parenthesized", False)}
        _saved_alias = set(self._assoc_alias_names)
        if _alias_names:
            self._assoc_alias_names.update(_alias_names)
        try:
            body = prelude + self._convert_body(node.get("body", []))
            # A LABEL on END ASSOCIATE is a GOTO target denoting the
            # statement just after the construct (F2018 11.1.6.6).  The
            # construct has no HIR node of its own (its body is flattened),
            # so the label rides on a CONTINUE placed after it — the same
            # "label, no code" shape the statement lowers to.
            _end_label = int(node.get("end_label", 0) or 0)
            if _end_label:
                body = body + [HirContinue(label=_end_label)]
            return body
        finally:
            self._assoc_scopes.pop()
            self._assoc_alias_names = _saved_alias

    def _is_alias_designator(self, node: Any) -> bool:
        """Whether an ASSOCIATE selector names a variable the name can alias.

        True for a designator: a variable name, a component chain rooted in
        one, an array ELEMENT (scalar subscripts only), or a character
        substring.  False for anything else — a function reference, an array
        section (a range subscript), or an arbitrary expression.

        ``v(2)`` arrives from the expression parser as a ``FunctionCall``
        (call-vs-array is decided later by ``_known_arrays``), so it counts
        as an element designator only when its name is a known array.
        """
        if not isinstance(node, dict):
            return False
        tt = node.get("__type__", "")
        if tt == "Identifier":
            return True
        if tt == "MemberAccess":
            return self._is_alias_designator(node.get("target"))
        if tt == "MemberArrayRef":
            # A component ELEMENT or SECTION of an array component
            # (``t%a(1,:)``).  Both are designators; the caller's syntax can
            # carry the name, and the lowering spells the value — measured:
            # gap_dg_select_type_42's selector is exactly this shape, and
            # without it the name stayed a re-spelling of the syntax and the
            # branch body called a function named after the associate name.
            return self._is_alias_designator(node.get("target"))
        if tt == "ArrayRef":
            # An ARRAY SECTION (``a(1:2)``) is a variable designator exactly
            # like an element: assignment through the associate name writes
            # the selected elements (F2018 11.1.3 — the associate name is a
            # variable when the selector is one).  A range on a name that is
            # NOT an array is a CHARACTER substring, which is also a
            # designator (F2018 9.4.2).
            idx = node.get("indices", [])
            if all(not isinstance(i, list) for i in idx):
                return True
            # A SECTION of a known ARRAY is a designator at ANY rank: the
            # rank-N spelling is a subscript list, and the parser states a
            # whole dimension as ``[None, None]`` — ``x(:, 1)`` is an
            # ArrayRef with one range and one scalar.  The single-range rule
            # below is the CHARACTER-substring shape (``s(1:3)``), which
            # applies only when the name is not an array.
            if (node.get("name", "") or "").lower() in self._known_arrays:
                return True
            return (len(idx) == 1 and isinstance(idx[0], list))
        if tt == "FunctionCall":
            args = node.get("args", [])
            return (node.get("name", "").lower() in self._known_arrays
                    and all(not isinstance(a, list) for a in args))
        if tt == "SubstringRef":
            return self._is_alias_designator(node.get("target"))
        return False

    def _assoc_alias_name(self, low: str) -> Optional[str]:
        """The variable name an associate name denotes, when it is a name.

        True for both binding shapes that carry a name: a designator
        selector (``associate (s => text)`` → ``text``) and the synthetic
        local an expression selector was materialized into (see
        ``_convert_associate``).  None when *low* is not an associate name,
        or when its selector is a component chain — the caller's syntax can
        only carry a NAME, so those keep their ordinary path and are
        reported (H007) rather than guessed at.
        """
        found = self._resolve_assoc_name(low)
        if found is None:
            return None
        _scope, selector = found
        if isinstance(selector, dict) and selector.get("__type__") == "Identifier":
            alias = (selector.get("name") or "").lower()
            return alias or None
        return None

    def _resolve_assoc_name(self, low: str
                            ) -> Optional[Tuple[Dict[str, Any], Any]]:
        """Innermost ASSOCIATE binding for *low*: ``(scope, selector_ast)``.

        Returns None when the name is not an associate name.  The caller
        removes the binding for the duration of converting the selector, so
        a self-alias (``associate (lexer => lexer)``) resolves to the OUTER
        name rather than recursing forever.
        """
        for scope in reversed(self._assoc_scopes):
            if low in scope:
                return scope, scope[low]
        return None

    def _alloc_bound_name(self, name: str) -> str:
        """*name* as the identifier the construct's BINDING gave it.

        An allocate/deallocate object is a VARIABLE, so its name resolves
        through the same binding every other reference of the construct
        resolves through: inside ``SELECT RANK (x => w)`` the name ``x``
        denotes ``w``, and the binding this build records for it is the
        synthetic designator (``_f2c_selsel_x_1``) that stands for the
        selector's storage.  Taking the spelling from the statement instead
        emitted an identifier no declaration introduces — measured,
        gap_dg_select_rank_1's ``allocate(x(1,1))`` → ``x.resize(1, 1)``
        against a callee that declares no ``x`` ("'x' was not declared in
        this scope").

        A name that is NOT a construct binding keeps its spelling — the
        ordinary ALLOCATE of a declared variable, which is what every
        statement outside a construct is.
        """
        found = self._resolve_assoc_name((name or "").lower())
        if found is None:
            return name
        entry = found[1]
        if isinstance(entry, dict) and entry.get("is_associate_temp") \
                and entry.get("name"):
            return str(entry["name"])
        return name

    def _subscript_selector(self, selector: Any, indices: list,
                            node: dict) -> Optional[dict]:
        """``selector(subscripts)`` as an AST node, or None when the selector
        cannot be an array base.

        An associate name used as an array base (``ngs(1)`` with
        ``ngs => wannier_plot%supercell``) is a subscript of the SELECTOR,
        so the base is replaced by the selector's own base — the variable
        name, or a MemberArrayRef for a component chain.

        None means the associate name is not being used as an array of its
        selector (a scalar selector, or one this path cannot express).  The
        caller then keeps its ordinary behaviour, which reports the
        unresolvable associate name (H007) instead of silently reading it as
        a function or array of a variable that does not exist.
        """
        if not isinstance(selector, dict):
            return None
        base = selector.get("__type__", "")
        loc = {k: node.get(k) for k in ("line", "col", "source_file", "label")}
        if base == "Identifier":
            name = selector.get("name", "")
            # ``is_associate_temp`` marks the synthetic local an expression
            # selector was materialized into (see ``_convert_associate``):
            # it is not in ``_known_arrays`` (its rank lives in the
            # expression's type, resolved later), but a name that is
            # SUBSCRIPTED in the source is an array by that very use.
            if (name.lower() not in self._known_arrays
                    and not selector.get("is_associate_temp")):
                return None
            return {"__type__": "ArrayRef", "name": name,
                    "indices": indices, **loc}
        if base == "MemberAccess":
            return {
                "__type__": "MemberArrayRef",
                "target": selector.get("target"),
                "member": selector.get("member", ""),
                "indices": indices,
                **loc,
            }
        if base == "SubstringRef":
            # The name denotes the SELECTOR (F2018 11.1.3).  Two selector
            # shapes reach here and they index DIFFERENT things:
            #
            #  * the selector is an ARRAY OF CHARACTERS
            #    (``associate (t => x(1:)(:))``): the name is an array, so a
            #    subscript selects ELEMENTS and the selector's own character
            #    window applies to each — ``t(3)`` is ``x(3)(:)``.  The
            #    target is subscripted by the same helper every array
            #    reference uses (so a section offset still shifts), and the
            #    selector's start/end ride along unchanged.
            #  * the selector is a scalar CHARACTER window
            #    (``associate (x => s(1)(1:4))``): a range selects
            #    characters inside that window, which the branch below shifts.
            #
            # Telling them apart by the TYPE of what is being subscripted is
            # the only sound test: an array target takes element/section
            # subscripts, a scalar one cannot (and must keep the character
            # rule).  Without the array case the name fell through to the
            # ordinary path, which reported an undeclared variable (H007) for
            # ``t(3)(3:4)`` (measured: gap_dg_associate_70's tmp3/tmp4).
            _sel_target = selector.get("target")
            if isinstance(_sel_target, dict) and _sel_target.get("__type__") in (
                    "ArrayRef", "MemberArrayRef"):
                _elem = self._subscript_selector(_sel_target, indices, node)
                if _elem is not None:
                    return {
                        "__type__": "SubstringRef",
                        "target": _elem,
                        "name": _sel_target.get("name", ""),
                        "start": selector.get("start"),
                        "end": selector.get("end"),
                        **loc,
                    }
                return None
            if len(indices) != 1 or not isinstance(indices[0], list):
                return None
            _lo = selector.get("start")
            _rng = indices[0]
            _new = [self._shift_char_range(_v, _lo) for _v in
                    (_rng[0], _rng[1] if len(_rng) > 1 else None)]
            if _new[0] is None or _new[1] is None:
                return None
            return {
                "__type__": "SubstringRef",
                "target": selector.get("target"),
                "name": selector.get("name", ""),
                "start": _new[0],
                "end": _new[1],
                **loc,
            }
        if base == "ArrayRef":
            # The selector is itself an ARRAY SECTION
            # (``associate (tmp => x(1:))``), which ``_convert_associate``
            # binds as an alias (a section is a variable).  Subscripting the
            # name indexes INTO THE SECTION (F2018 11.1.3: the name denotes
            # the selector), so each subscript is shifted from the section's
            # lower bound.  The shift is written back as the BASE array's own
            # subscript list: every fixed subscript of the selector rides
            # along unchanged, and the n-th RANGE dimension takes the n-th
            # subscript of the name.  A rank-1 section (``x(1:)``) is the
            # one-range case of that rule; a rank-2 designator with a whole
            # dimension (``x(:, 1)``, one range of two dimensions) shifts
            # only that dimension and keeps ``1`` fixed, so ``i1(1)`` is
            # ``x(1, 1)``.  Anything the shift cannot express (a subscript
            # count that does not match the section's rank, a stepped shape
            # with a symbolic index) keeps the ordinary path and is reported
            # rather than mis-indexed.
            sel_idx = selector.get("indices") or []
            _n_ranges = sum(1 for d in sel_idx if isinstance(d, list))
            if _n_ranges == 0 or len(indices) != _n_ranges:
                return None
            if _n_ranges != 1 and any(isinstance(i, list) for i in indices):
                # A sliced name (``i1(1:2)``) over a rank-N section is a
                # shape this AST cannot state; the scalar shifts below are
                # exact at every rank.
                return None
            _out: List[Any] = []
            _r = 0
            for _d in sel_idx:
                if not isinstance(_d, list):
                    _out.append(_d)      # a fixed subscript is not indexed
                    continue
                if len(_d) < 2:
                    return None
                _dlo = _d[0]
                _dstep = _d[2] if len(_d) > 2 and _d[2] is not None else None
                _idx = indices[_r]
                _r += 1
                if isinstance(_idx, list):
                    # ``name(i:j)`` on the section's ONE range: an OPEN end
                    # keeps the section's own end (``t(:)`` IS the whole
                    # section), a finite one is shifted from its lower bound.
                    _lo_i = _idx[0]
                    _hi_i = _idx[1] if len(_idx) > 1 else None
                    _new_lo = (_d[0] if _lo_i is None
                               else self._shift_section_subscript(
                                   _lo_i, _dlo, _dstep))
                    _new_hi = (_d[1] if _hi_i is None
                               else self._shift_section_subscript(
                                   _hi_i, _dlo, _dstep))
                    if _new_lo is None or _new_hi is None:
                        return None
                    _out.append([_new_lo, _new_hi])
                    continue
                _shifted = self._shift_section_subscript(_idx, _dlo, _dstep)
                if _shifted is None:
                    return None
                _out.append(_shifted)
            return {"__type__": "ArrayRef",
                    "name": selector.get("name", ""),
                    "indices": _out, **loc}
        if base == "MemberArrayRef":
            # The selector is a SECTION OF A COMPONENT
            # (``associate (y => x%d(:))``) — bound as an alias for the same
            # reason a plain section is (``_is_alias_designator``: a range on
            # an array is still a designator, and assignment through the name
            # must reach the elements).  A subscript of the NAME indexes INTO
            # that section, so the base component's subscript list is what it
            # becomes: every fixed subscript rides along and the n-th RANGE
            # dimension takes the n-th subscript of the name — the identical
            # rule the ``ArrayRef`` branch above applies to a plain section.
            #
            # Without this branch ``_subscript_selector`` answered None, the
            # caller kept ``HirArrayRef(name='y')``, and the assignment named
            # a variable no declaration introduces ("'y' cannot be used as a
            # function"; measured: gap_dg_associate_47's
            # ``associate (y => x%d(:))`` then ``y(1) = 'zqrtyd'``).  The
            # READ side of the same name already worked (``HirSubstringRef``
            # via ``_convert_array_ref_expr``'s alias path), so only the
            # write was broken — a shape that silently loses the store rather
            # than failing to build.
            sel_idx = selector.get("indices") or []
            _n_ranges = sum(1 for d in sel_idx if isinstance(d, list))
            if _n_ranges == 0 or len(indices) != _n_ranges:
                return None
            if _n_ranges != 1 and any(isinstance(i, list) for i in indices):
                return None
            _out_m: List[Any] = []
            _rm = 0
            for _dm in sel_idx:
                if not isinstance(_dm, list):
                    _out_m.append(_dm)
                    continue
                if len(_dm) < 2:
                    return None
                _dlo_m = _dm[0]
                _dstep_m = (_dm[2] if len(_dm) > 2 and _dm[2] is not None
                            else None)
                _idx_m = indices[_rm]
                _rm += 1
                if isinstance(_idx_m, list):
                    _lo_m = _idx_m[0]
                    _hi_m = _idx_m[1] if len(_idx_m) > 1 else None
                    _new_lo_m = (_dm[0] if _lo_m is None
                                 else self._shift_section_subscript(
                                     _lo_m, _dlo_m, _dstep_m))
                    _new_hi_m = (_dm[1] if _hi_m is None
                                 else self._shift_section_subscript(
                                     _hi_m, _dlo_m, _dstep_m))
                    if _new_lo_m is None or _new_hi_m is None:
                        return None
                    _out_m.append([_new_lo_m, _new_hi_m])
                    continue
                _shifted_m = self._shift_section_subscript(
                    _idx_m, _dlo_m, _dstep_m)
                if _shifted_m is None:
                    return None
                _out_m.append(_shifted_m)
            return {"__type__": "MemberArrayRef",
                    "target": selector.get("target"),
                    "member": selector.get("member", ""),
                    "indices": _out_m, **loc}
        return None

    def _shift_char_range(self, idx: Any, lo: Any) -> Any:
        """A character position inside an associate name's SUBSTRING selector.

        ``x => s(1)(1:4)`` then ``x(2:3)`` selects characters 2..3 of that
        four-character window, i.e. 2..3 of the base when the window starts
        at 1.  The shift is the section rule (``_shift_section_subscript``):
        the n-th character of the window is ``lo + n - 1`` of the base.  An
        ELIDED end means "to the end of the window", which is the selector's
        own end and needs no shift.
        """
        if idx is None:
            return None
        _lo = lo
        if isinstance(_lo, dict) and _lo.get("__type__") == "Literal":
            _lo = _lo.get("value")
        if isinstance(_lo, int) and _lo == 1:
            return idx          # a 1-based window: the positions coincide
        return self._shift_section_subscript(idx, lo, None)

    def _shift_section_subscript(self, idx: Any, lo: Any, step: Any) -> Any:
        """Map a subscript of a section onto the base array's subscript.

        The section's first element is ``lo`` in the base (a section keeps
        the base's lower bound — F2018 9.5.3), so the *n*-th element of the
        section is ``lo + (n-1)*step``.  A literal index folds here; a
        symbolic one keeps the arithmetic as an expression the emitted C++
        computes.  None means the shape is not expressible this way.
        """
        def _lit(v: Any) -> Optional[int]:
            if isinstance(v, int):
                return v
            if isinstance(v, dict) and v.get("__type__") == "Literal" \
                    and str(v.get("lit_type", "")).upper() == "INTEGER":
                try:
                    return int(v.get("value") or 0)
                except (TypeError, ValueError):
                    return None
            return None

        def _node(v: Any) -> dict:
            if isinstance(v, dict):
                return v
            return {"__type__": "Literal", "node_type": 43, "line": 0,
                    "col": 0, "source_file": "", "label": 0, "value": v,
                    "lit_type": "INTEGER", "kind": 0, "kind_name": ""}

        lo_lit, i_lit = _lit(lo), _lit(idx)
        step_lit = 1 if step is None else _lit(step)
        if lo is None and step is None:
            # An ELIDED lower bound (``x(:)``) keeps the base's own — the
            # section is the whole array, so the n-th element of the name IS
            # the n-th element of the base, exactly as a direct ``x(n)``
            # reference is spelled.  Answering None here left ``associate
            # (t => x(:)) ... t(3)(i:j)`` with no expressible subscript, and
            # the name reached the gate as an undeclared variable (H007;
            # measured: gap_dg_associate_70's tmp4).
            return idx
        if i_lit is None:
            if lo_lit == 1 and step is None:
                return idx
            return None
        if lo_lit is not None and step_lit is not None:
            return _node(lo_lit + (i_lit - 1) * step_lit)
        if lo_lit == 1 and step is None:
            return idx
        if lo is not None and step is None and i_lit >= 1:
            return {"__type__": "BinaryOp", "node_type": 40, "line": 0,
                    "col": 0, "source_file": "", "label": 0, "op": "+",
                    "left": _node(lo), "right": _node(i_lit - 1)}
        return None

    def _convert_io_stmt(self, node: dict, label: int) -> Optional[HirIoStmt]:
        # Detect internal file: unit is a CHARACTER variable
        raw_unit = node.get("unit")
        io_list_raw = node.get("io_list", [])
        io_type = node.get("io_type", "")
        if io_type in ("READ", "WRITE"):
            # READ/WRITE carry the full unit expression in the internal_file
            # slot (parser disambiguation for CHARACTER internal files);
            # keep the existing internal-file detection path.
            internal_file = self._resolve_io_internal_file(
                node, raw_unit, node.get("internal_file", None))
            # An expression unit — ``write(2_8*int(huge(0_4),kind=8)+9_8,
            # ...)`` — is NOT an internal file.  The parser records no
            # internal_file slot for it, so the conversion above produced the
            # unit expression itself; keep it in the unit slot instead of
            # leaving the raw AST dict there (which lowering rendered
            # verbatim as the call's first argument).
            if node.get("internal_file", None) is None \
                    and isinstance(raw_unit, dict) and internal_file is not None:
                raw_unit = internal_file
        else:
            # OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE/INQUIRE: the unit slot may
            # hold a full expression (array element, function call — parsed
            # by _parse_open_close_stmt / _parse_file_position_stmt).  Convert
            # it to HIR here; it must never be mis-routed through the
            # READ/WRITE internal-file detection.
            internal_file = None
            if isinstance(raw_unit, dict):
                converted = self._convert_expr(raw_unit)
                # Keep the raw dict on conversion failure — never silently
                # fall back to a default unit.
                if converted is not None:
                    raw_unit = converted

        raw_file = node.get("file", "") or ""
        raw_file, file_expr = self._resolve_io_file_expr(raw_file)

        def _split_char_spec(key: str) -> tuple:
            """Split a char-expr I/O specifier into (literal, expression).

            The parser records a bare-identifier specifier value (e.g.
            FORM=FORMAT, ACTION=ACTION — F2018 R1209 scalar-default-char-expr)
            as an Identifier dict; a quoted value stays a plain string.
            """
            raw = node.get(key, "") or ""
            expr = self._convert_expr(raw) if isinstance(raw, dict) else None
            return ("" if expr is not None else raw), expr

        def _as_input_ref(key: str) -> Any:
            """Convert a scalar-int-expr INPUT specifier (POS=/REC=/RECL=).

            An expression-dict value (array element ``rec(i)`` or derived-type
            component ``r%ipos``) becomes typed HIR so lowering renders the
            full designator; a bare integer/name stays as-is.  This is the same
            one-field-two-shapes contract ``iostat_var`` already uses.
            """
            raw = node.get(key)
            if isinstance(raw, dict):
                converted = self._convert_expr(raw)
                if converted is not None:
                    return converted
            return raw

        status, status_expr = _split_char_spec("status")
        access, access_expr = _split_char_spec("access")
        form, form_expr = _split_char_spec("form")
        action, action_expr = _split_char_spec("action")
        position, position_expr = _split_char_spec("position")
        delim, delim_expr = _split_char_spec("delim")
        sign, sign_expr = _split_char_spec("sign")
        decimal, decimal_expr = _split_char_spec("decimal")
        pad, pad_expr = _split_char_spec("pad")
        blank, blank_expr = _split_char_spec("blank")

        fmt_expr_raw = node.get("fmt_expr")
        fmt_expr = self._convert_expr(fmt_expr_raw) if isinstance(fmt_expr_raw, dict) else None
        # ``FMT =`` may be an EXPRESSION — a character array element holding a
        # Hollerith format, an assumed-length dummy (F2018 R1209: fmt is a
        # character expression).  The parser records that expression in the
        # ``fmt`` slot itself (leaving ``fmt_expr`` unset), so a dict there is
        # converted here; otherwise it reached lowering as text and was
        # rendered into the generated call (measured: gap_dg_hollerith6's
        # "empty character constant" from the dict's own quotes).
        _fmt_raw = node.get("fmt", "")
        if fmt_expr is None and isinstance(_fmt_raw, dict):
            fmt_expr = self._convert_expr(_fmt_raw)
        raw_iostat_var = node.get("iostat_var", "")
        iostat_var = self._convert_expr(raw_iostat_var) \
            if isinstance(raw_iostat_var, dict) else raw_iostat_var
        # IOMSG= is the CHARACTER counterpart of IOSTAT=: a message the
        # runtime states through the variable, so it is a designator the same
        # way — a bare name stays a string, an expression-dict value (array
        # element, substring, component) becomes HIR.

        raw_iomsg_var = node.get("iomsg_var", "")
        iomsg_var = self._convert_expr(raw_iomsg_var) \
            if isinstance(raw_iomsg_var, dict) else raw_iomsg_var
        # SIZE= (non-advancing input) is a scalar-int-variable output — the
        # same two shapes IOSTAT= carries.
        raw_size_out = node.get("size_out_var", "")
        size_out_var = self._convert_expr(raw_size_out) \
            if isinstance(raw_size_out, dict) else raw_size_out
        # INQUIRE value specifiers are assigned after construction (not
        # splatted, so the kwargs stay type-checkable): an expression-dict
        # value becomes HIR so lowering renders the full designator
        # (``x%filesize``); a bare name stays a string.
        stmt = HirIoStmt(
            io_type=node.get("io_type", ""),
            unit=raw_unit,
            fmt="" if isinstance(_fmt_raw, dict) else str(_fmt_raw),
            fmt_label=node.get("fmt_label", 0),
            fmt_expr=fmt_expr,
            rec=_as_input_ref("rec"),
            internal_file=internal_file,
            io_list=[self._convert_expr(i) for i in io_list_raw
                     if isinstance(i, dict)],
            file=raw_file,
            file_expr=file_expr,
            status=status,
            status_expr=status_expr,
            access=access,
            access_expr=access_expr,
            form=form,
            form_expr=form_expr,
            # RECL= and POS= are scalar-int-expressions (F2018 R1209), the
            # same shape REC=/POS= carry on READ/WRITE, so they read the
            # specifier value the same way: an expression-dict value becomes
            # typed HIR.  A literal integer stays as it is.
            recl=_as_input_ref("recl"),
            action=action,
            action_expr=action_expr,
            position=position,
            position_expr=position_expr,
            delim=delim,
            delim_expr=delim_expr,
            sign=sign,
            sign_expr=sign_expr,
            decimal=decimal,
            decimal_expr=decimal_expr,
            pad=pad,
            pad_expr=pad_expr,
            blank=blank,
            blank_expr=blank_expr,
            pos=_as_input_ref("pos"),
            err_label=node.get("err_label", 0),
            end_label=node.get("end_label", 0),
            iostat_var=iostat_var,
            iomsg_var=iomsg_var,
            eor_label=node.get("eor_label", 0) or 0,
            size_out_var=size_out_var,
            advance=node.get("advance", "") or "",
            newunit=node.get("newunit", "") or "",
            nml_group=node.get("nml_group", "") or "",
            namelist_vars=node.get("namelist_vars", []) or [],
            label=label,
        )
        for _k, _v in _io_inquire_specs(node).items():
            if isinstance(_v, dict):
                _v = self._convert_expr(_v)
            setattr(stmt, _k, _v)
        return stmt

    def _resolve_io_internal_file(self, node: Dict[str, Any], raw_unit: Any,
                                  internal_file: Any) -> Optional[HirExpr]:
        """Convert an internal-file unit to typed HIR (never raw AST dict)."""
        # A UNIT= that is an expression — not only a bare name or a call, but
        # also a SECTION of a CHARACTER variable (``read(unit=str(1:4))``,
        # F2018 R1203: any character scalar expression is an internal file).
        # Leaving such a unit in the raw dict slot sent it down the external
        # unit path, which rendered the DICT itself into the generated call
        # (measured: gap_dg_read_3's "empty character constant", from the
        # repr's own quotes).
        if not internal_file and isinstance(raw_unit, dict):
            internal_file = raw_unit
        if not isinstance(internal_file, dict):
            return internal_file
        # Every expression shape the parser can produce here converts via
        # _convert_expr; a None result means an unrecognized node (a
        # conversion gap).
        converted = self._convert_expr(internal_file)
        if converted is None:
            self._dc.warning(
                "W004",
                f"Unsupported internal-file expression "
                f"({node.get('__type__', '?')} io unit) — treating as "
                "external unit")
        return converted

    def _resolve_io_file_expr(self, raw_file: Any) -> Tuple[str, Optional[HirExpr]]:
        """Convert a FILE= expression; returns (raw_file, file_expr)."""
        if isinstance(raw_file, dict):
            return "", self._convert_expr(raw_file)
        if not raw_file:
            return raw_file, None
        # Strip Fortran string delimiters ('...' or "...") — the parser keeps
        # them for FILE/name attributes to distinguish strings from variables.
        if (raw_file[0] == "'" and raw_file[-1] == "'") or \
           (raw_file[0] == '"' and raw_file[-1] == '"'):
            return (raw_file[1:-1] if len(raw_file) >= 2 else raw_file), None
        # Bare string without Fortran quotes = variable reference.
        return "", self._convert_expr(
            {"__type__": "Identifier", "name": raw_file})


    def _convert_data_stmt(self, node: dict, label: int) -> Optional[HirDataStmt]:
        from src.hir.nodes import HirDataStmt
        targets = node.get("targets", [])
        values = node.get("values", [])

        pairs: List[HirDataPair] = []
        vi = 0
        # Use target_groups/value_groups from parser to determine grouping
        target_groups = node.get("target_groups", [])
        value_groups = node.get("value_groups", [])

        # Expand DataRepeatCount values using known PARAMETER values
        if any(isinstance(v, dict) and v.get("__type__") == "DataRepeatCount" for v in values):
            new_values = []
            new_value_groups = []
            vi_exp = 0
            for vg in value_groups:
                cnt_in_group = 0
                for _ in range(vg):
                    if vi_exp < len(values):
                        v = values[vi_exp]
                        if isinstance(v, dict) and v.get("__type__") == "DataRepeatCount":
                            cnt_name = v.get("count_name", "")
                            cnt_val = self._param_values.get(cnt_name, 1)
                            if isinstance(cnt_val, str) and cnt_val.strip().lstrip('-').isdigit():
                                cnt_val = int(cnt_val.strip())
                            elif not isinstance(cnt_val, int):
                                cnt_val = 1
                            inner_v = v.get("value")
                            for _ in range(cnt_val):
                                new_values.append(inner_v)
                            cnt_in_group += cnt_val
                        else:
                            new_values.append(v)
                            cnt_in_group += 1
                        vi_exp += 1
                new_value_groups.append(cnt_in_group)
            values = new_values
            value_groups = new_value_groups

        if target_groups and value_groups and len(target_groups) == len(value_groups):
            vi = self._pair_data_grouped(targets, values, target_groups, value_groups, pairs, vi)
        else:
            vi = self._pair_data_sequential(targets, values, pairs, vi)
        if pairs:
            return HirDataStmt(pairs=pairs, label=label)
        return None

    def _pair_data_grouped(self, targets: List[Any], values: List[Any],
                           target_groups: List[int], value_groups: List[int],
                           pairs: List[HirDataPair], vi: int) -> int:
        """Pair DATA targets/values using the parser's target_groups/value_groups."""
        group_target_start = 0
        for gi in range(len(target_groups)):
            nt = target_groups[gi]
            nv = value_groups[gi]
            # Track how many values have been consumed in this group
            group_values_consumed = 0
            for ti_in_group in range(nt):
                target_idx = group_target_start + ti_in_group
                if target_idx >= len(targets) or vi >= len(values):
                    break
                t = targets[target_idx]
                tname = self._data_target_name(t)
                t_lo, t_hi = self._data_get_substring_bounds(t)
                t_win = self._data_bounds_are_window(t)
                if not tname:
                    # A component designator consumes the group's values the
                    # way a name target does; the nameless implied-DO is the
                    # other shapeless target.
                    _n = nv - group_values_consumed \
                        if ti_in_group == nt - 1 \
                        else min(self._data_target_value_count(t),
                                 nv - group_values_consumed)
                    _new_vi = self._pair_data_member(t, values, vi, _n, pairs)
                    if _new_vi is not None:
                        group_values_consumed += _new_vi - vi
                        vi = _new_vi
                        continue
                    r = self._pair_data_nameless_implied(
                        t, ti_in_group, nt, nv, group_values_consumed,
                        values, vi, pairs)
                    if r is not None:
                        vi, group_values_consumed = r
                    else:
                        vi += 1
                        group_values_consumed += 1
                    continue
                # Determine how many values this target needs
                vcount = self._data_target_value_count(t)
                # A SECTION target (``b(:)(1:4)``) denotes several elements,
                # each taking one value in array-element order.
                _section = self._expand_data_section_target(t)
                if _section:
                    _n = nv - group_values_consumed \
                        if ti_in_group == nt - 1 \
                        else min(len(_section), nv - group_values_consumed)
                    for _j in range(max(0, _n)):
                        if vi + _j >= len(values):
                            break
                        _ve = self._convert_expr(values[vi + _j]) \
                            if isinstance(values[vi + _j], dict) else None
                        if _ve is not None:
                            pairs.append(HirDataPair(target=_section[_j],
                                                     value=_ve))
                    vi += max(0, _n)
                    group_values_consumed += max(0, _n)
                    continue
                r = self._pair_data_named_implied(
                    t, ti_in_group, nt, nv, vcount, group_values_consumed,
                    values, vi, pairs)
                if r is not None:
                    vi, group_values_consumed = r
                    continue
                # Non-ImpliedDo targets
                n_consume = nv - group_values_consumed \
                    if ti_in_group == nt - 1 \
                    else min(vcount, nv - group_values_consumed)
                if n_consume > 0:
                    consumed = self._convert_data_values(values, vi, n_consume)
                    if len(consumed) > 1:
                        pairs.append(HirDataPair(target=tname, value=consumed[0],
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi,
                                                 target_substr_is_window=t_win,
                                                 array_values=consumed))
                    elif len(consumed) == 1:
                        pairs.append(HirDataPair(target=tname, value=consumed[0],
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi,
                                                 target_substr_is_window=t_win))
                vi += n_consume
                group_values_consumed += n_consume
            group_target_start += nt
        return vi

    def _pair_data_nameless_implied(self, t: Any, ti_in_group: int, nt: int, nv: int,
                                    group_values_consumed: int, values: List[Any],
                                    vi: int, pairs: List[HirDataPair]
                                    ) -> Optional[Tuple[int, int]]:
        """Pair a nameless ImpliedDo DATA target; returns (vi, consumed)."""
        if not (isinstance(t, dict) and t.get("__type__") == "ImpliedDo"
                and (isinstance(t.get("body"), list)
                     or (isinstance(t.get("body"), dict)
                         and t["body"].get("__type__")
                         in ("ImpliedDo", "FunctionCall")))):
            return None
        expanded = self._expand_implied_do_target(t, None, self._param_values)
        n_consume = len(expanded)
        if ti_in_group != nt - 1:
            n_consume = min(n_consume, nv - group_values_consumed)
        if n_consume > 0:
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if vi + j < len(values) \
                    and isinstance(values[vi + j], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume, group_values_consumed + n_consume

    def _pair_data_named_implied(self, t: Any, ti_in_group: int, nt: int, nv: int,
                                 vcount: int, group_values_consumed: int,
                                 values: List[Any], vi: int,
                                 pairs: List[HirDataPair]) -> Optional[Tuple[int, int]]:
        """Pair a named ImpliedDo DATA target; returns (vi, consumed).

        Same expansion as ``_pair_implied_do_array`` — the targets come from
        ``_expand_implied_do_target`` so the DO variable lands in the body's
        own subscripts.  This was a second copy of the counter-as-only-
        subscript logic; two copies of a wrong rule is one too many (R61).
        """
        if not (isinstance(t, dict) and t.get("__type__") == "ImpliedDo"):
            return None
        n_consume = nv - group_values_consumed \
            if ti_in_group == nt - 1 \
            else min(vcount, nv - group_values_consumed)
        if n_consume > 0:
            expanded = self._expand_implied_do_target(t, None, self._param_values)
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if vi + j < len(values) \
                    and isinstance(values[vi + j], dict) else None
                if ve is not None and j < len(expanded):
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume, group_values_consumed + n_consume

    def _convert_data_values(self, values: List[Any], vi: int,
                             n_consume: int) -> List[HirExpr]:
        """Convert *n_consume* values starting at *vi*; drops None results."""
        converted = []
        for j in range(n_consume):
            if vi + j >= len(values) or not isinstance(values[vi + j], dict):
                continue
            ve = self._convert_expr(values[vi + j])
            if ve is not None:
                converted.append(ve)
        return converted

    def _pair_data_sequential(self, targets: List[Any], values: List[Any],
                              pairs: List[HirDataPair], vi: int) -> int:
        """Pair DATA targets/values sequentially (no group info)."""
        for ti, t in enumerate(targets):
            tname = self._data_target_name(t)
            t_lo, t_hi = self._data_get_substring_bounds(t)
            t_win = self._data_bounds_are_window(t)
            vcount = self._data_target_value_count(t)
            if not tname:
                _member = self._pair_data_member(t, values, vi, 1, pairs)
                if _member is not None:
                    vi = _member
                    continue
                new_vi = self._pair_implied_do_no_name(t, values, pairs, vi)
                if new_vi is not None:
                    vi = new_vi
                    continue
                vi += vcount
                continue
            if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
                new_vi = self._pair_implied_do_array(t, values, pairs, vi, vcount)
                if new_vi is not None:
                    vi = new_vi
                    continue
            _section = self._expand_data_section_target(t)
            if _section:
                for _j, _designator in enumerate(_section):
                    if vi + _j >= len(values):
                        break
                    _ve = self._convert_expr(values[vi + _j]) \
                        if isinstance(values[vi + _j], dict) else None
                    if _ve is not None:
                        pairs.append(HirDataPair(target=_designator, value=_ve))
                vi += len(_section)
                continue
            # Single target — consume 1 value, or all remaining for last bare identifier
            if ti == len(targets) - 1 and vi < len(values):
                remaining = []
                for v in values[vi:]:
                    if not isinstance(v, dict):
                        continue
                    conv = self._convert_expr(v)
                    if conv is not None:
                        remaining.append(conv)
                is_bare_ident = not (isinstance(t, dict) and t.get("__type__") in ("ArrayRef",))
                if len(remaining) > 1 and is_bare_ident:
                    ve: Optional[HirExpr] = remaining[0]
                    pairs.append(HirDataPair(target=tname, value=ve,
                                             target_substr_lo=t_lo, target_substr_hi=t_hi,
                                             target_substr_is_window=t_win,
                                             array_values=remaining))
                else:
                    ve = self._convert_expr(values[vi]) if isinstance(values[vi], dict) else None
                    if ve is not None:
                        pairs.append(HirDataPair(target=tname, value=ve,
                                                 target_substr_lo=t_lo, target_substr_hi=t_hi,
                                                 target_substr_is_window=t_win))
            elif vi < len(values):
                ve = self._convert_expr(values[vi]) if isinstance(values[vi], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=tname, value=ve,
                                             target_substr_lo=t_lo, target_substr_hi=t_hi,
                                             target_substr_is_window=t_win))
            vi += 1
        return vi

    def _pair_implied_do_no_name(self, t: Any, values: List[Any],
                                 pairs: List[HirDataPair], vi: int) -> Optional[int]:
        """Expand a nameless ImpliedDo DATA target; returns new ``vi`` or None."""
        if not isinstance(t, dict) or t.get("__type__") != "ImpliedDo":
            return None
        body = t.get("body")
        if not (isinstance(body, list)
                or (isinstance(body, dict)
                    and body.get("__type__") in ("ImpliedDo", "FunctionCall"))):
            return None
        expanded = self._expand_implied_do_target(t)
        n_consume = len(expanded)
        if n_consume > 0 and vi + n_consume <= len(values):
            for j in range(n_consume):
                ve = self._convert_expr(values[vi + j]) \
                    if isinstance(values[vi + j], dict) else None
                if ve is not None:
                    pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + n_consume

    def _pair_implied_do_array(self, t: Any, values: List[Any],
                               pairs: List[HirDataPair], vi: int,
                               vcount: int) -> Optional[int]:
        """Expand a named ImpliedDo DATA target; returns new ``vi`` or None.

        The expansion comes from ``_expand_implied_do_target``, which
        substitutes the DO variable into the body's own subscript list.  This
        method used to build ``f"{arr_name}({counter})"`` instead — dropping
        the body's subscripts entirely and renumbering from 1 on every DATA
        statement (see the ArrayRef note in ``_expand_implied_do_target``).
        """
        if not isinstance(t, dict) or t.get("__type__") != "ImpliedDo":
            return None
        expanded = self._expand_implied_do_target(t)
        if not (expanded and vcount > 1 and vi + vcount <= len(values)):
            return None
        for j in range(vcount):
            ve = self._convert_expr(values[vi + j]) \
                if isinstance(values[vi + j], dict) else None
            if ve is not None and j < len(expanded):
                pairs.append(HirDataPair(target=expanded[j], value=ve))
        return vi + vcount

    def _expand_data_section_target(self, t: Any) -> Optional[List[str]]:
        """The ordered element targets of a DATA SECTION target, or ``None``.

        ``data b(:)(1:4) / ... /`` names a SECTION: its elements take the
        group's values in array-element order (F2018 9.5.3.2/R765), so the
        target is the list of its element designators — each carrying the
        substring window the section was written with.  ``None`` means the
        target denotes a single object (no triplet in its subscript list), so
        the ordinary one-value paths handle it.

        An OPEN bound (``:``) means the whole dimension, and its extent is the
        DECLARATION's — the same table ``_compute_array_size`` reads.
        """
        base = t
        lo = hi = None
        if isinstance(t, dict) and t.get("__type__") == "SubstringRef":
            base = t.get("target")
            lo, hi = t.get("start"), t.get("end")
        if not (isinstance(base, dict) and base.get("__type__") == "ArrayRef"):
            return None
        indices = base.get("indices", [])
        if not any(isinstance(idx, list) for idx in indices):
            return None
        name = (base.get("name", "") or "").lower()
        # A range on a SCALAR is not a section: on a CHARACTER scalar it is a
        # SUBSTRING (``s4(1:2)`` is its first two characters, one value), and
        # expanding it into ``s4(1)``/``s4(2)`` replaced the window with an
        # array element.  Only an ARRAY's range selects elements.
        if name not in self._known_arrays:
            return None
        extents = self._known_array_dims.get(name) or []
        per_dim: List[List[str]] = []
        for d, idx in enumerate(indices):
            if not isinstance(idx, list):
                per_dim.append([self._implied_do_call_arg_str(idx, {})])
                continue
            lo_v = self._ast_int_value(idx[0], self._param_values) \
                if len(idx) > 0 and idx[0] is not None else 1
            hi_v = self._ast_int_value(idx[1], self._param_values) \
                if len(idx) > 1 and idx[1] is not None else None
            if hi_v is None:
                hi_v = extents[d] if d < len(extents) else None
            if lo_v is None or hi_v is None:
                return None
            per_dim.append([str(v) for v in range(lo_v, hi_v + 1)])
        out: List[str] = []
        for combo in itertools.product(*per_dim):
            designator = f"{name}({', '.join(combo)})"
            if lo is not None and hi is not None:
                lo_s = self._implied_do_call_arg_str(lo, {})
                hi_s = self._implied_do_call_arg_str(hi, {})
                designator += f"({lo_s}:{hi_s})"
            out.append(designator)
        return out or None

    def _pair_data_member(self, t: Any, values: List[Any], vi: int,
                          n_consume: int, pairs: List[HirDataPair]
                          ) -> Optional[int]:
        """Pair a DATA target that is a structure COMPONENT designator.

        ``data a%p / i /`` names a component, not a variable: the target is a
        data-ref (F2018 R765), and only the expression layer can say what its
        type is — a POINTER component associates with the value (which names a
        target), any other component is assigned it.  So the designator is
        converted as an expression and carried on the pair; the string target
        stays empty (no symbol table entry is called ``a%p``).

        Returns the new ``vi``, or ``None`` when *t* is not such a designator.
        """
        node = t.get("target") if isinstance(t, dict) \
            and t.get("__type__") == "SubstringRef" else t
        if not (isinstance(node, dict)
                and node.get("__type__") == "MemberAccess"):
            return None
        designator = self._convert_expr(t) if isinstance(t, dict) else None
        if designator is None:
            return None
        n_consume = max(0, min(n_consume, len(values) - vi))
        if n_consume <= 0:
            return vi
        ve = self._convert_expr(values[vi]) \
            if isinstance(values[vi], dict) else None
        if ve is not None:
            pairs.append(HirDataPair(target="", target_designator=designator,
                                     value=ve))
        return vi + n_consume

    def _data_target_name(self, t: dict) -> str:
        tname = t.get("name", "").lower() if isinstance(t, dict) else str(t).lower()
        if isinstance(t, dict) and t.get("__type__") == "ArrayRef":
            idx_strs = []
            for idx in t.get("indices", []):
                if isinstance(idx, list):
                    # Range index (substring lo:hi) — skip, handled separately
                    continue
                if isinstance(idx, dict) and idx.get("__type__") == "Literal":
                    idx_strs.append(str(idx.get("value", 1)))
                elif isinstance(idx, dict):
                    e = self._convert_expr(idx)
                    if e and hasattr(e, 'value'):
                        idx_strs.append(str(e.value))
                    else:
                        idx_strs.append("?")
                else:
                    idx_strs.append(str(idx))
            if idx_strs:
                tname = f"{tname}({', '.join(idx_strs)})"
        elif isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
            body = t.get("body", {})
            tname = body.get("name", "").lower() if isinstance(body, dict) else ""
        elif isinstance(t, dict) and t.get("__type__") == "SubstringRef":
            # s(lo:hi) or arr(i)(lo:hi) — extract base name from inner target
            inner = t.get("target", {})
            if isinstance(inner, dict) and inner.get("__type__") == "ArrayRef":
                tname = self._data_target_name(inner)
            elif isinstance(inner, dict):
                tname = inner.get("name", "").lower()
        return tname

    def _data_get_substring_bounds(self, t: dict) -> tuple:
        """Extract (lo, hi) HirExpr from substring range, or (None, None)."""
        if not isinstance(t, dict):
            return None, None
        if t.get("__type__") == "ArrayRef":
            for idx in t.get("indices", []):
                if isinstance(idx, list) and len(idx) == 2:
                    lo = self._convert_expr(idx[0]) if isinstance(idx[0], dict) else None
                    hi = self._convert_expr(idx[1]) if isinstance(idx[1], dict) else None
                    return lo, hi
        elif t.get("__type__") == "SubstringRef":
            lo = self._convert_expr(t.get("start")) if isinstance(t.get("start"), dict) else None
            hi = self._convert_expr(t.get("end")) if isinstance(t.get("end"), dict) else None
            return lo, hi
        return None, None

    @staticmethod
    def _data_bounds_are_window(t: Any) -> bool:
        """Whether a DATA target's bounds are a CHARACTER SUBSTRING window.

        ``_data_get_substring_bounds`` reads both spellings of a parenthesised
        range: a ``SubstringRef`` node is a byte window of ONE CHARACTER
        object, while a triplet in an ``ArrayRef``'s subscript list is an
        ARRAY SECTION (one value per element, F2018 9.5.3.3).  The consumers
        lower different statements for the two, so the distinction travels
        with the pair.
        """
        return isinstance(t, dict) and t.get("__type__") == "SubstringRef"

    def _data_target_value_count(self, t: dict) -> int:
        """Number of values this target consumes."""
        if isinstance(t, dict) and t.get("__type__") == "ImpliedDo":
            start_n = t.get("start", {})
            end_n = t.get("end", {})
            if isinstance(start_n, dict) and isinstance(end_n, dict):
                sv = start_n.get("value", 1) if start_n.get("__type__") == "Literal" else 1
                ev = end_n.get("value", 1) if end_n.get("__type__") == "Literal" else 1
                if isinstance(sv, (int, float)) and isinstance(ev, (int, float)):
                    step_n = t.get("step", {})
                    step_v = step_n.get("value", 1) if isinstance(step_n, dict) else 1
                    return (int(ev) - int(sv)) // int(step_v) + 1
            return 1
        # Bare array identifier (e.g. DATA a /1,2,3/ where a is dimension(3))
        if isinstance(t, dict) and t.get("__type__") == "Identifier":
            name = t.get("name", "").lower()
            if name in self._known_array_sizes:
                return self._known_array_sizes[name]
        return 1

    def _convert_select_case(self, node: dict, label: int) -> HirSelectCase:
        sc = HirSelectCase(
            expression=self._convert_expr(node.get("expression")),
            label=label,
            end_label=node.get("end_label", 0),
        )
        for case_pair in node.get("cases", []):
            if isinstance(case_pair, (list, tuple)) and len(case_pair) == 2:
                selectors, body = case_pair
                sc.cases.append(HirCase(
                    selectors=self._convert_selectors(selectors),
                    body=self._convert_body(body),
                ))
        sc.default_body = self._convert_body(node.get("default_body", []))
        return sc

    def _convert_select_type(self, node: dict, label: int) -> HirSelectType:
        """Convert SELECT TYPE / SELECT RANK (F2018 11.1.3).

        The associate name is a VARIABLE distinct from the selector: the
        selector is evaluated once on entry, and inside a branch the name
        has the GUARD's declared type — which differs from the selector's
        own type whenever the guard is `TYPE IS` of an extension.  It is
        therefore bound to a synthetic designator that denotes the
        selector's VALUE (the same "expression selector" shape ASSOCIATE
        uses), never to the selector's syntax: binding the syntax made every
        reference in the body re-spell the selector, so a branch's typed
        view had no name to shadow and the body compared/assigned through
        the polymorphic descriptor (measured: gap_dg_unlimited_polymorphic_26
        emitted `t.key != "foo"`).  The SELECTOR is converted BEFORE the
        binding exists: a name is not in scope in its own selector.
        """
        selector_ast = node.get("selector")
        name = (node.get("name") or "").lower()
        if not name and isinstance(selector_ast, dict) \
                and selector_ast.get("__type__") == "Identifier":
            name = (selector_ast.get("name") or "").lower()
        selector = self._convert_expr(selector_ast)
        scope: Dict[str, Any] = {}
        bind_name = ""
        if name and isinstance(selector_ast, dict):
            if self._is_alias_designator(selector_ast):
                self._assoc_temp_counter += 1
                bind_name = f"_f2c_selsel_{name}_{self._assoc_temp_counter}"
                scope[name] = {
                    "__type__": "Identifier",
                    "name": bind_name,
                    "is_associate_temp": True,
                    "line": selector_ast.get("line", 0),
                    "col": selector_ast.get("col", 0),
                    "source_file": selector_ast.get("source_file", ""),
                    "label": 0,
                }
            else:
                # Not a designator this build can alias: keep the selector's
                # own syntax so the reference reports its usual diagnostic
                # instead of silently reading a name that is never declared.
                scope[name] = selector_ast
        self._assoc_scopes.append(scope)
        try:
            st = HirSelectType(selector=selector, name=name,
                               bind_name=bind_name,
                               is_rank=bool(node.get("is_rank", False)),
                               label=label)
            for br in node.get("branches", []):
                if not isinstance(br, dict):
                    continue
                guard = br.get("guard") or {}
                st.branches.append(HirTypeBranch(
                    kind=(guard.get("kind") or "").lower(),
                    spec=(guard.get("spec") or "").lower(),
                    rank=guard.get("rank"),
                    body=self._convert_body(br.get("body", [])),
                ))
            st.default_body = self._convert_body(node.get("default_body", []))
            return st
        finally:
            self._assoc_scopes.pop()

    def _convert_allocate(self, node: dict, label: int) -> HirAllocate:
        allocs = []
        for a in node.get("allocations", []):
            allocs.append(HirAllocation(
                name=self._alloc_bound_name(a.get("name", "")),
                # The shape is a subscript-triplet list ([[lo, hi(, step)], ...]),
                # so it goes through the same converter array subscripts use.
                # A bare _convert_expr per element returns None for the list
                # form — the "already a literal value" branch has no case for
                # it — which lowered ALLOCATE(v(lo:hi)) to a ZERO-size resize
                # (round-20 audit E1).
                shape=self._convert_mixed_indices(a.get("shape", [])),
                target=self._convert_expr(a.get("target"))
                if a.get("target") else None,
                char_len=self._convert_expr(a.get("char_len"))
                if a.get("char_len") else None,
                alloc_type=(a.get("alloc_type") or "").lower(),
            ))
        return HirAllocate(
            allocations=allocs,
            stat_var=node.get("stat_var", ""),
            # R928 SOURCE=/MOLD=: statement-level like stat_var (the
            # alloc-opt-list is a sibling of the allocation list).  Each is an
            # expression, so it goes through the ordinary expression converter
            # — that is what puts its names in front of every HIR walker.
            source=self._convert_expr(node.get("source"))
            if node.get("source") else None,
            mold=self._convert_expr(node.get("mold"))
            if node.get("mold") else None,
            errmsg=self._convert_expr(node.get("errmsg"))
            if node.get("errmsg") else None,
            label=label)

    def _convert_deallocate(self, node: dict, label: int) -> HirDeallocate:
        names, targets = [], []
        for a in node.get("allocations", []):
            if isinstance(a, dict):
                names.append(self._alloc_bound_name(str(a.get("name", ""))))
                tgt = a.get("target")
                targets.append(self._convert_expr(tgt) if tgt is not None else None)
            else:
                names.append(self._alloc_bound_name(str(a)))
                targets.append(None)
        return HirDeallocate(
            names=names, targets=targets,
            stat_var=str(node.get("stat_var", "")),
            errmsg=self._convert_expr(node.get("errmsg"))
            if node.get("errmsg") else None,
            label=label)

    def _convert_where(self, node: dict, label: int) -> HirWhere:
        elsewhere_list = []
        for eb in node.get("elsewhere_body", []):
            if isinstance(eb, dict):
                else_mask = self._convert_expr(eb.get("mask_expr"))
                else_body = self._convert_body(eb.get("body", []))
            elif isinstance(eb, (list, tuple)) and len(eb) == 2:
                # Parser produces [mask_expr_or_null, [stmts]] tuples
                else_mask = self._convert_expr(eb[0]) if eb[0] is not None else None
                if isinstance(eb[1], (list, tuple)):
                    # ``_convert_body`` declares ``list`` but only iterates,
                    # so the parser's tuple form is equally valid at runtime.
                    # Widen the parameter below rather than copying here.
                    else_body = self._convert_body(eb[1])
                else:
                    else_body = []
            else:
                else_mask = None
                else_body = []
            elsewhere_list.append(HirElsewhere(mask=else_mask, body=else_body))
        return HirWhere(
            mask=self._convert_expr(node.get("mask_expr")),
            body=self._convert_body(node.get("body", [])),
            elsewhere=elsewhere_list,
            label=label,
        )

    def _convert_forall(self, node: dict, label: int) -> HirForall:
        indices: List[Any] = []
        for idx_spec in node.get("indices", []):
            if isinstance(idx_spec, (list, tuple)) and len(idx_spec) >= 3:
                indices.append(HirForallIndex(
                    var=idx_spec[0].lower() if isinstance(idx_spec[0], str) else str(idx_spec[0]),
                    start=self._convert_expr(idx_spec[1]),
                    end=self._convert_expr(idx_spec[2]),
                    step=self._convert_expr(idx_spec[3]) if len(idx_spec) > 3 and idx_spec[3] is not None else None,
                ))
        return HirForall(
            indices=indices,
            mask=self._convert_expr(node.get("mask")),
            body=self._convert_body(node.get("body", [])),
            label=label,
        )

    def _convert_pointer_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        from src.hir.nodes import HirCrayPointerStmt, HirCrayPointerPair
        pairs = []
        for pair in node.get("pairs", []):
            if isinstance(pair, dict):
                pairs.append(HirCrayPointerPair(
                    pointer_name=pair.get("pointer", "").lower(),
                    pointee_name=pair.get("pointee", "").lower(),
                    pointee_dims=pair.get("dims", []),
                ))
        if pairs:
            return HirCrayPointerStmt(pairs=pairs, label=label)
        return None

    def _convert_assign_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert an Assignment or CALL statement node into HIR."""
        tt = node.get("__type__", "")
        if tt == "Assignment":
            # F2018 19.5.1.6: an ASSOCIATE name has no ALLOCATABLE attribute,
            # so an assignment written THROUGH it must not re-establish a
            # deferred CHARACTER length the way 10.2.1.3 lets the selector's
            # own name do (measured on gfortran: `associate (y => x);
            # y = ['abc']` keeps LEN(x)=4, while `x = ['abc']` makes it 3).
            # The target is still the AST here, so the spelling that names the
            # alias is readable; after this conversion it reads the selector.
            _tgt_ast = node.get("target")
            _via_alias = bool(
                isinstance(_tgt_ast, dict)
                and (_tgt_ast.get("name") or "").lower()
                in getattr(self, '_assoc_alias_names', ()))
            return HirAssignment(
                target=self._convert_expr(_tgt_ast),
                value=self._convert_expr(node.get("value")),
                label=label,
                is_assign_stmt=node.get("is_assign_stmt", False),
                via_associate_alias=_via_alias,
            )

        if tt == "Call":
            # The keyword->argument binding is resolved by NAME, not carried
            # as an index: the comprehension below drops non-dict entries, so a
            # positional index into the AST list would drift from the HIR list
            # (round-25 audit, F5).
            _ast_args = node.get("args", [])
            _kw_names = {i: n for n, i in (node.get("keyword_args") or [])}
            _paren_ast = set(node.get("paren_args") or [])
            _by_val = set(node.get("by_val_args") or ())
            _hir_args: List[HirCallArg] = []
            _reorder: List[Any] = []
            for _i, _a in enumerate(_ast_args):
                if not isinstance(_a, dict):
                    continue
                _name = _kw_names.get(_i)
                if _name is not None:
                    _reorder.append((_name.lower(), len(_hir_args)))
                _hir_args.append(HirCallArg(
                    expr=self._convert_expr(_a),
                    parenthesized=_i in _paren_ast,
                    by_val=_i in _by_val))
            return HirCall(
                name=node.get("name", "").lower(),
                args=_hir_args,
                alt_return_labels=node.get("alternate_return_labels", []),
                keyword_args=_reorder,
                called_via=self._convert_expr(node.get("called_via")),
                label=label,
            )
        return None

    def _convert_if_block(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a structured IF-block node into HIR."""
        tt = node.get("__type__", "")
        if tt == "IfBlock":
            hir_if = HirIf(
                condition=self._convert_expr(node.get("condition")),
                label=label,
            )
            hir_if.then_body = self._convert_body(node.get("then_body", []))
            for eb in node.get("else_if_blocks", []):
                hir_if.else_if_blocks.append(HirElseIf(
                    condition=self._convert_expr(eb.get("condition")),
                    body=self._convert_body(eb.get("then_body", [])),
                ))
            hir_if.else_body = self._convert_body(node.get("else_body", []))
            hir_if.endif_label = node.get("endif_label", 0)
            return hir_if
        return None

    def _convert_arithmetic_if(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert an arithmetic IF node into HIR."""
        tt = node.get("__type__", "")
        if tt == "ArithmeticIf":
            return HirArithmeticIf(
                condition=self._convert_expr(node.get("expression")),
                neg_label=node.get("neg_label", 0),
                zero_label=node.get("zero_label", 0),
                pos_label=node.get("pos_label", 0),
                label=label,
            )
        return None

    def _convert_do_loop(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a DO-loop node into HIR."""
        tt = node.get("__type__", "")
        if tt == "DoLoop":
            return HirDoLoop(
                var_name=node.get("var_name", ""),
                start=self._convert_expr(node.get("start")),
                end=self._convert_expr(node.get("end")),
                step=self._convert_expr(node.get("step")),
                body=self._convert_body(node.get("body", [])),
                is_do_while=node.get("is_do_while", False),
                while_condition=self._convert_expr(node.get("while_condition")),
                terminal_label=label,
                label=node.get("stmt_label", 0),   # statement label (restart target)
                construct_name=node.get("construct_name", ""),
            )
        return None

    def _convert_goto_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a GOTO / computed-GOTO node into HIR."""
        tt = node.get("__type__", "")
        if tt in ("Goto", "ComputedGoto"):
            # Goto stores label list in "allowed_labels" (parser field);
            # ComputedGoto stores them in "labels".  Unify into computed_labels.
            labels = node.get("labels", []) or node.get("allowed_labels", [])
            return HirGoto(
                target_label=node.get("target_label", 0),
                is_computed=(tt == "ComputedGoto"),
                computed_labels=labels,
                computed_expr=self._convert_expr(node.get("expression")),
                is_assigned=node.get("is_assigned", False),
                label_variable=node.get("label_variable", ""),
                label=label,
            )
        return None

    def _convert_return_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert a RETURN statement node into HIR."""
        tt = node.get("__type__", "")
        if tt == "Return":
            return HirReturn(
                alternate_index=node.get("alternate_index", 0),
                alternate_var=node.get("alternate_var", ""),
                label=label,
            )
        return None

    def _convert_stop_continue(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert STOP / CONTINUE / CYCLE / EXIT / ASTNode nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "Stop":
            return HirStop(message=str(node.get("message", "")),
                           code_expr=self._convert_expr(node.get("code_expr")),
                           label=label)

        if tt in ("Continue", "CONTINUE"):
            return HirContinue(label=label)

        if tt == "Cycle":
            return HirCycle(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)

        if tt == "Exit":
            return HirExit(
                construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)

        if tt == "ASTNode":
            nt = node.get("node_type", 0)
            # Node type 19 = CONTINUE, 20 = CYCLE, 21 = EXIT
            if nt == 19:
                return HirContinue(label=label)
            if nt == 20:
                return HirCycle(
                    construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
            if nt == 21:
                return HirExit(
                    construct_name=node.get("construct_name", "") or node.get("loop_name", ""), label=label)
        return None

    def _convert_io_format_data(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert I/O, FORMAT, DATA, and EQUIVALENCE statement nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "IoStatement":
            return self._convert_io_stmt(node, label)

        if tt == "Format":
            return HirFormat(
                format_string=node.get("format_string", ""),
                label=label,
                string_lits=node.get("_string_lits"),
            )

        if tt == "DataStmt":
            return self._convert_data_stmt(node, label)

        if tt == "Equivalence":
            from src.hir.nodes import HirEquivStmt, HirEquivMember
            groups = []
            for raw_group in node.get("groups", []):
                members = []
                for m in raw_group:
                    if isinstance(m, dict):
                        members.append(HirEquivMember(
                            name=m.get("name", "").lower(),
                            indices=m.get("indices", []),
                            offset=m.get("offset", 0),
                            substr_start=m.get("substr_start"),
                            substr_end=m.get("substr_end"),
                        ))
                if len(members) >= 2:
                    groups.append(members)
            if groups:
                return HirEquivStmt(groups=groups, label=label)
            return None
        return None

    def _convert_alloc_dealloc(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert ALLOCATE / DEALLOCATE / pointer-assignment / NULLIFY / Cray-pointer nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "Allocate":
            return self._convert_allocate(node, label)

        if tt == "Deallocate":
            return self._convert_deallocate(node, label)

        if tt == "PointerAssignment":
            raw_target = node.get("target", {})
            pointer_name = raw_target.get("name", "").lower()
            # ``obj%comp => ...``: the target is a data-ref, not a bare name,
            # so the member chain is carried as an expression (a
            # MemberAccess has no ``name`` and the statement used to be
            # dropped whole).
            pointer_target = None
            if isinstance(raw_target, dict) \
                    and raw_target.get("__type__") in ("MemberAccess",
                                                       "MemberArrayRef"):
                pointer_target = self._convert_expr(raw_target)
            # ``u(0:) => target`` — the pointer's OWN lower bound
            # (F2018 9.7.1.1).  A ranged LHS subscript states it; the upper
            # bound of that range is not part of the statement's meaning.
            pointer_lb = None
            if isinstance(raw_target, dict) \
                    and raw_target.get("__type__") == "ArrayRef":
                _lt = raw_target.get("indices") or []
                if _lt and isinstance(_lt[0], list) and _lt[0] \
                        and isinstance(_lt[0][0], dict):
                    pointer_lb = self._convert_expr(_lt[0][0])
            value = node.get("value", {})
            # Detect array section target: p => a(lo:hi)
            if isinstance(value, dict) and value.get("__type__", "") == "ArrayRef":
                raw_indices = value.get("indices", [])
                if raw_indices and isinstance(raw_indices[0], list) and len(raw_indices) == 1 \
                        and value.get("name", "").lower() in self._known_arrays:
                    # Only an ARRAY's range subscript is a section.  The same
                    # syntax on a scalar CHARACTER object is a SUBSTRING
                    # (F2018 9.4.2), and folding it to the bare name made
                    # ``textp2 => textt(1:5)`` associate the pointer with the
                    # WHOLE seven-character object (measured:
                    # gap_dg_char_pointer_assign_3).  The converted
                    # expression already states which it is
                    # (``_convert_array_ref_expr`` answers HirSubstringRef
                    # for the one-dimensional range), so anything else goes
                    # there unchanged.
                    range_pair = raw_indices[0]
                    tgt_name = value.get("name", "").lower()
                    lo_expr = self._convert_expr(range_pair[0]) if len(range_pair) > 0 and isinstance(range_pair[0], dict) else None
                    hi_expr = self._convert_expr(range_pair[1]) if len(range_pair) > 1 and isinstance(range_pair[1], dict) else None
                    # A TRIPLET's stride is part of the section (F2018
                    # 9.5.3.2): ``p => a(1:9:2)`` designates every SECOND
                    # element.  Dropping it bound the pointer to the dense
                    # run, so every later subscript through the pointer read
                    # the wrong element (measured: gap_dg_internal_pack_8's
                    # ``d%data => scratch(1:9:2)``).
                    step_expr = self._convert_expr(range_pair[2]) \
                        if len(range_pair) > 2 \
                        and isinstance(range_pair[2], dict) else None
                    return HirPointerAssignment(
                        pointer_name=pointer_name,
                        target=HirVariable(name=tgt_name),
                        is_array=True,
                        array_bounds=[lo_expr, hi_expr, step_expr],
                        pointer_lower_bound=pointer_lb,
                        pointer_target=pointer_target,
                        label=label,
                    )
            return HirPointerAssignment(
                pointer_name=pointer_name,
                target=self._convert_expr(value),
                is_array=False,
                pointer_lower_bound=pointer_lb,
                pointer_target=pointer_target,
                label=label,
            )

        if tt == "NullifyStmt":
            targets = [self._convert_expr(t)
                       for t in node.get("targets", [])]
            return HirNullify(targets=[t for t in targets if t is not None],
                              label=label)

        if tt == "PointerStmt":
            return self._convert_pointer_stmt(node, label)
        return None

    def _convert_where_forall(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert WHERE / FORALL construct nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "WhereConstruct":
            return self._convert_where(node, label)

        if tt == "ForallConstruct":
            return self._convert_forall(node, label)
        return None

    def _convert_decl_stmt(self, node: dict, label: int) -> Optional[HirStmt]:
        """Convert USE / declaration / structure / interface-block nodes into HIR."""
        tt = node.get("__type__", "")
        if tt == "UseStmt":
            from src.hir.nodes import HirUseStmt
            module_name = node.get("module_name", "").lower()
            only_flag = node.get("only_flag", False)
            raw_pairs = node.get("rename_pairs", [])
            pairs = []
            for p in raw_pairs:
                if isinstance(p, (list, tuple)) and len(p) >= 2:
                    pairs.append((p[0].lower(), p[1].lower()))
                elif isinstance(p, str):
                    pairs.append((p.lower(), p.lower()))
            return HirUseStmt(module_name=module_name, only_flag=only_flag,
                              rename_pairs=pairs, label=label)

        if tt == "Declaration":
            return self._convert_declaration(node, label)

        if tt in ("TypeDeclaration", "StructureDeclaration"):
            from src.hir.nodes import (HirStructureDef, HirStructureMember,
                                       HirStructureBinding)
            from src.abi.mangle import derived_type_name
            # The C++ name this type is emitted under, resolved through the
            # ABI authority so the definition and every TYPE(x) reference
            # escape identically (a libc struct tag like ``file_handle`` must
            # not be redefined — see AbiTarget.derived_type_name).
            name = derived_type_name(node.get("name", "").lower())
            members = []
            for m in node.get("members", []):
                if isinstance(m, dict):
                    raw_len_expr = m.get("length_expr")
                    members.append(HirStructureMember(
                        name=m.get("name", "").lower(),
                        var_type=m.get("var_type", "INTEGER"),
                        kind=m.get("kind", 0),
                        kind_name=(m.get("kind_name", "") or "").lower(),
                        char_len=m.get("char_len", 0),
                        length_name=(m.get("length_name", "") or "").lower(),
                        length_inquiry=bool(m.get("length_inquiry", False)),
                        length_expr=self._convert_expr(raw_len_expr)
                        if raw_len_expr else None,
                        dimension=m.get("dimension", []),
                        # The component's default initializer (F2018 R742
                        # ``component-init``) is an EXPRESSION, so it is
                        # converted like every other expression position —
                        # exactly as ``length_expr`` two lines above is.
                        # Carrying the raw parse dict here left the HIR
                        # holding a serialized AST fragment, so the one
                        # constant-expression authority (``src/param_expr``,
                        # which reads HIR nodes) could not be asked about it
                        # and the member mapping had to re-derive a
                        # literal-only rule of its own — which silently
                        # dropped every initializer that was not a bare
                        # literal (``integer :: f = -1``, ``= 2*3``, ``= n``).
                        initial_value=self._convert_expr(
                            m.get("initial_value")),
                        is_pointer=m.get("is_pointer", False),
                        is_allocatable=m.get("is_allocatable", False),
                        is_polymorphic=bool(m.get("is_polymorphic", False)),
                        nopass=bool(m.get("nopass", False)),
                        pass_arg=(m.get("pass_arg", "") or "").lower(),
                    ))
            bindings = [
                HirStructureBinding(
                    name=(b.get("name", "") or "").lower(),
                    target=(b.get("target", "") or "").lower(),
                    nopass=bool(b.get("nopass", False)),
                    pass_arg=(b.get("pass_arg", "") or "").lower(),
                    iface=(b.get("iface", "") or "").lower(),
                    deferred=bool(b.get("deferred", False)),
                    generics=[str(g).lower()
                              for g in (b.get("generics", []) or [])],
                )
                for b in node.get("bindings", []) if isinstance(b, dict)
            ]
            return HirStructureDef(name=name, members=members,
                                   bindings=bindings, label=label,
                                   finals=[str(f).lower()
                                           for f in
                                           (node.get("finals", []) or [])],
                                   extends=derived_type_name(
                                       (node.get("extends") or "").lower()),
                                   # The type statement's own access-spec
                                   # (F2018 8.4.1.2) — the entity's access
                                   # attribute when the module's default
                                   # ``private`` is what would otherwise
                                   # decide.
                                   access=(node.get("access") or "").lower(),
                                   # The scoping unit that declares the type
                                   # — a binding's target is resolved in it
                                   # (F2018 C774).  A local type has none.
                                   module=(self._current_unit_name
                                           if self._current_unit_is_module
                                           else ""))

        if tt == "InterfaceBlock":
            from src.hir.nodes import HirInterfaceBlock
            name = node.get("name", "").lower()
            procs = [p.lower() for p in node.get("procedures", [])]
            mod_procs = [p.lower()
                         for p in node.get("module_procedures", [])]
            bind_c = {k.lower(): v
                      for k, v in (node.get("bind_c_names", {}) or {}).items()}
            bind_c_params = {
                k.lower(): v
                for k, v in (node.get("bind_c_params", {}) or {}).items()}
            proc_ret = {
                k.lower(): v
                for k, v in (node.get("proc_return_types", {}) or {}).items()}
            bind_c_result = {
                k.lower(): v
                for k, v in (node.get("bind_c_result", {}) or {}).items()}
            proc_ptypes = {
                k.lower(): {str(n).lower(): str(t)
                            for n, t in (v or {}).items()}
                for k, v in (node.get("proc_param_types", {}) or {}).items()}
            proc_pranks = {
                k.lower(): {str(n).lower(): int(r)
                            for n, r in (v or {}).items()}
                for k, v in (node.get("proc_param_ranks", {}) or {}).items()}
            proc_plens = {
                k.lower(): {str(n).lower(): int(r)
                            for n, r in (v or {}).items()}
                for k, v in (node.get("proc_param_lengths", {}) or {}).items()}
            proc_pdims = {
                k.lower(): {str(n).lower(): list(d or [])
                            for n, d in (v or {}).items()}
                for k, v in (node.get("proc_param_dims", {}) or {}).items()}
            # The interface procedure's dummy list, in dummy-argument order:
            # each entry is ``[name, [attrs...]]`` (the AST serializes the
            # parser's tuples as lists), kept as ``(name, tuple(attrs))``.
            proc_params = {
                k.lower(): [(str(e[0]).lower(), tuple(str(a).upper()
                                                      for a in (e[1] or ())))
                            for e in (v or [])]
                for k, v in (node.get("proc_params", {}) or {}).items()}
            return HirInterfaceBlock(name=name, procedures=procs,
                                     module_procedures=mod_procs,
                                     bind_c_names=bind_c,
                                     bind_c_params=bind_c_params,
                                     bind_c_result=bind_c_result,
                                     proc_return_types=proc_ret,
                                     proc_result_dims={
                                         k.lower(): {
                                             str(n).lower():
                                                 self._convert_decl_dimensions(
                                                     {"dimension": list(d or [])})
                                             for n, d in (v or {}).items()}
                                         for k, v in (node.get(
                                             "proc_param_dims", {}) or {}
                                         ).items()},
                                     proc_param_types=proc_ptypes,
                                     proc_param_ranks=proc_pranks,
                                     proc_param_lengths=proc_plens,
                                     proc_param_dims=proc_pdims,
                                     proc_params=proc_params, label=label)
        return None

    def _convert_stmt(self, node: dict) -> Optional[HirStmt]:
        tt = node.get("__type__", "")
        label = node.get("label", 0)

        if tt in ("Assignment", "Call"):
            return self._convert_assign_stmt(node, label)
        if tt == "IfBlock":
            return self._convert_if_block(node, label)
        if tt == "ArithmeticIf":
            return self._convert_arithmetic_if(node, label)
        if tt == "DoLoop":
            return self._convert_do_loop(node, label)
        if tt in ("Goto", "ComputedGoto"):
            return self._convert_goto_stmt(node, label)
        if tt == "Return":
            return self._convert_return_stmt(node, label)
        if tt in ("Stop", "Continue", "CONTINUE", "Cycle", "Exit", "ASTNode"):
            return self._convert_stop_continue(node, label)
        if tt in ("IoStatement", "Format", "DataStmt", "Equivalence"):
            return self._convert_io_format_data(node, label)
        if tt == "SelectCase":
            return self._convert_select_case(node, label)
        if tt == "SelectType":
            return self._convert_select_type(node, label)
        if tt in ("Allocate", "Deallocate", "PointerAssignment",
                  "NullifyStmt", "PointerStmt"):
            return self._convert_alloc_dealloc(node, label)
        if tt in ("WhereConstruct", "ForallConstruct"):
            return self._convert_where_forall(node, label)
        if tt == "CppDirective":
            from src.hir.nodes import HirCppDirective
            return HirCppDirective(text=node.get("text", ""))
        if tt == "OmpDirective":
            from src.hir.nodes import HirOmpDirective
            return HirOmpDirective(payload=node.get("payload", ""))
        if tt in ("Declaration", "TypeDeclaration", "StructureDeclaration",
                  "UseStmt", "InterfaceBlock"):
            return self._convert_decl_stmt(node, label)

        # ── Unsupported / pass-through ──
        return None

    def _kind_of_selector(self, node: dict) -> int:
        """The integer KIND a declaration's selector states, or 0 (default).

        The parser folds a selector it can (a literal, a PARAMETER, a KIND
        inquiry over one) and records the unresolved SYMBOL in ``kind_name``
        for the semantic passes.  One selector neither layer can answer alone
        is a KIND inquiry over an ASSOCIATE NAME — ``integer(kind(z))`` where
        ``z`` is the associate name of a literal selector.  The parser has the
        syntax but not the binding; the passes that resolve ``kind_name`` run
        against the symbol table, and an associate name is not a symbol (its
        binding lives only in this bridge's ``_assoc_scopes``).

        This bridge is where the two meet, so it is where the question is
        answered: F2018 11.1.3 makes the associate name denote the SELECTOR,
        whose literal type fixes the kind.  A selector the bridge had to
        materialize into a temp is a VALUE rather than a designator, and its
        kind is likewise the initializer's.

        Anything else keeps ``node['kind']``: an unresolved selector that is
        a genuine named constant resolves in the passes, which must see it
        unchanged.

        WHICH inquiry the selector holds is part of the answer.  A kind
        selector may be ``type(KIND(x))`` or ``type(LEN(x))`` (F2018 R704
        admits any constant expression), and for the same ``x`` the two are
        different numbers: KIND is the declared kind, LEN is the CHARACTER
        length.  Both are constants of the build, so both are answered here
        for the one operand this bridge knows the binding of.  Measured on
        gap_dg_associate_49: under ``-fdefault-integer-8``,
        ``integer(len(z))`` over a length-4 selector must be kind 4, while
        ``integer(kind(z))`` over a ``1_8`` selector is 8.

        An EXPRESSION selector (``integer(len(z)+1)``) arrives in
        ``kind_expr`` rather than ``kind_name``, and is folded by the same
        rule applied to every name in it: each associate-name leaf is
        replaced by its bound selector's LEN value (for a LEN inquiry) or its
        kind, then the arithmetic is evaluated.  That is what
        ``length_expr`` already does for CHARACTER; the kind selector is the
        same construction applied to a different type parameter, so it reads
        the same bindings rather than a second copy of them.
        """
        kind = int(node.get("kind", 0) or 0)
        _raw_kind_expr = node.get("kind_expr")
        if _raw_kind_expr is not None and self._assoc_scopes:
            _folded = self._fold_kind_expr(_raw_kind_expr)
            if _folded is not None:
                return _folded
        name = (node.get("kind_name", "") or "").lower()
        if kind or not name:
            return kind
        _inquiry = (node.get("kind_inquiry", "") or "").upper()
        # A BARE name is answered by the same helper the expression form uses
        # (``_assoc_inquiry``), so a temp-bound and an alias-bound selector
        # cannot disagree about what an associate name's LEN or KIND is.
        for scope in reversed(self._assoc_scopes):
            if isinstance(scope.get(name), dict):
                _answered = self._assoc_inquiry({"__type__": "Identifier",
                                                 "name": name}, _inquiry)
                return _answered if _answered is not None else kind
            # Not in this scope: keep looking outward (host association).
        return kind

    def _fold_kind_expr(self, expr: Any) -> Optional[int]:
        """Evaluate a kind selector over ASSOCIATE-NAME bindings, or ``None``.

        The one rule ``_kind_of_selector`` applies to a bare name, applied to
        every leaf of the expression: an associate name bound to a
        materialized selector stands for that selector's VALUE, so a ``LEN``
        inquiry over it is the selector's length and a bare reference is its
        kind.  A leaf this bridge cannot answer makes the whole expression
        unanswered (``None``) — a partial fold is a wrong number, not a
        partial one.

        *expr* is the declaration's ``kind_expr`` as it reaches this layer:
        the AST->dict node, not a ``src.ast_nodes`` object (``_convert_declaration``
        reads the same dict for every other field).  The two are dispatched on
        ``__type__`` rather than by importing the node classes a second time.
        """
        def leaf(n: Any) -> Optional[int]:
            if not isinstance(n, dict):
                return None
            kind_name = n.get("__type__", "")
            if kind_name == "Literal":
                if (n.get("lit_type") or "") != "INTEGER":
                    return None
                _raw_val = n.get("value")
                if _raw_val is None:
                    return None
                try:
                    return int(_raw_val)
                except (TypeError, ValueError):
                    return None
            if kind_name == "UnaryOp":
                v = leaf(n.get("operand"))
                if v is None:
                    return None
                return -v if n.get("op") == '-' else v
            if kind_name == "BinaryOp":
                _lhs = leaf(n.get("left"))
                _rhs = leaf(n.get("right"))
                if _lhs is None or _rhs is None:
                    return None
                op = n.get("op")
                if op == '+':
                    return _lhs + _rhs
                if op == '-':
                    return _lhs - _rhs
                if op == '*':
                    return _lhs * _rhs
                if op == '/':
                    return int(_lhs / _rhs) if _rhs else None
                return None
            if kind_name == "FunctionCall":
                _nm = (n.get("name") or '').upper()
                _args = n.get("args") or []
                if _nm in ('KIND', 'LEN') and len(_args) == 1:
                    return self._assoc_inquiry(_args[0], _nm)
                return None
            if kind_name == "Identifier":
                return self._assoc_inquiry(n, '')
            return None

        return leaf(expr)

    def _assoc_inquiry(self, operand: Any, inquiry: str) -> Optional[int]:
        """One associate-name leaf: its bound selector's LEN or KIND.

        An ALIAS binding (``associate (z => parm)``, where the selector is a
        designator the construct can alias rather than a value it must
        materialize) stands for that designator's own declaration — F2018
        11.1.3 makes the associate name's type the selector's, and for an
        alias the selector IS the aliased entity.  Its kind/length therefore
        come from the declaration table the unit's own declarations filled.
        """
        if not isinstance(operand, dict) or operand.get("__type__") != "Identifier":
            return None
        name = (operand.get("name") or '').lower()
        for scope in reversed(self._assoc_scopes):
            bound = scope.get(name)
            if not isinstance(bound, dict):
                continue
            if bound.get("is_associate_temp"):
                if inquiry == 'LEN':
                    return int(bound.get("length", 0) or 0)
                return int(bound.get("kind", 0) or 0)
            # An ALIAS: answer from the aliased entity's own declaration.
            _alias = (bound.get("name") or '').lower()
            if not _alias:
                return None
            return self._declared_inquiry(_alias, inquiry)
        return None

    def _declared_inquiry(self, name: str, inquiry: str) -> Optional[int]:
        """A declared entity's LEN (CHARACTER length) or KIND, or ``None``.

        Read from ``_decl_type_params``, the bridge's own record of what each
        declaration of the CURRENT unit states.  A CHARACTER selector answers
        LEN with its length and KIND with its character kind; anything else
        answers KIND with its declared kind and has no meaningful LEN, which
        is why the two inquiries are not interchangeable.
        """
        entry = self._decl_type_params.get(name)
        if entry is None:
            return None
        if inquiry == 'LEN':
            if entry.get("var_type") != "CHARACTER":
                return None
            return int(entry.get("length") or 0) or None
        return int(entry.get("kind") or 0) or None

    def _convert_declaration(self, node: dict, label: int) -> Optional[HirDeclaration]:
        """Convert a Declaration dict node to HirDeclaration."""
        from src.hir.nodes import HirDeclaration
        var_type, raw_length = self._normalize_decl_header(node)
        if var_type is None:
            return None

        # Meta statements (PARAMETER / COMMON / DIMENSION / SAVE / EXTERNAL /
        # NAMELIST / IMPLICIT) carry a keyword, not a Fortran type — classify
        # ONCE here; both the HirDeclaration and its HirSymbols read it
        # (flang R802: these are attr-spec statements).
        vt_upper = var_type.upper()
        is_meta = vt_upper in (
            "DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER",
            "COMMON", "IMPLICIT", "PROCEDURE", "INTRINSIC", "",
        )

        raw_len_expr = node.get("length_expr")
        length_expr = self._convert_expr(raw_len_expr) if raw_len_expr else None
        raw_kind_expr = node.get("kind_expr")
        kind_expr = self._convert_expr(raw_kind_expr) if raw_kind_expr else None

        decl = HirDeclaration(
            var_type=var_type,
            kind=self._kind_of_selector(node),
            kind_name=node.get("kind_name", ""),
            kind_inquiry=node.get("kind_inquiry", ""),
            kind_expr=kind_expr,
            length=raw_length,
            length_name=node.get("length_name", ""),
            length_inquiry=bool(node.get("length_inquiry", False)),
            length_expr=length_expr,
            length_deferred=bool(node.get("length_deferred", False)),
            common_name=node.get("common_name", ""),
            implicit_rules=dict(node.get("implicit_rules", {})),
            attributes=list(node.get("attributes", [])),
            label=label,
            is_meta=is_meta,
        )

        # Convert variables to HirSymbol
        for vi in node.get("variables", []):
            if not isinstance(vi, dict):
                continue
            vname = vi.get("name", "").lower()
            if not vname:
                continue
            dims = self._convert_decl_dimensions(vi)
            raw_init = vi.get("initial_value")
            init_val = self._convert_expr(raw_init) if raw_init is not None else None
            cpp_type = self._convert_decl_cpp_type(
                var_type, is_meta, node, vi, dims)
            decl.variables.append(self._make_decl_symbol(
                vname, vi, dims, init_val, cpp_type, is_meta, var_type,
                is_polymorphic=bool(node.get("is_polymorphic", False)),
                attributes=node.get("attributes", [])))

        return decl

    def _make_decl_symbol(self, vname: str, vi: Dict[str, Any], dims: List[HirDim],
                          init_val: Optional[HirExpr], cpp_type: Optional[CppType],
                          is_meta: bool, var_type: str,
                          is_polymorphic: bool = False,
                          attributes: Optional[Sequence[Any]] = None) -> HirSymbol:
        """Build one HirSymbol from a declaration variable.

        The statement's own ATTRIBUTES are recorded on the snapshot.  A
        declaration variable is an ENTITY declaration — ``character(len=n),
        allocatable :: a(:)`` says what ``a`` is — and a reader asking the
        declaration (rather than the merged symbol table) must get the same
        answer: ``_is_deferred_char_object`` keys the "this length is set at
        ALLOCATE" rule on ``is_allocatable``/``is_f90_pointer``, and with the
        snapshot bare it classified an ALLOCATABLE array as an
        automatic-length one and applied the length to elements that do not
        exist yet (measured: gap_dg_allocate_with_source_31's SIGSEGV inside
        ``resize_each`` on an unallocated descriptor).
        """
        attrs = {str(a).upper() for a in (attributes or [])}
        return HirSymbol(
            name=vname,
            cpp_name=vname,
            cpp_type=cpp_type,
            fortran_type="" if is_meta else vi.get("type", var_type),
            is_array=len(dims) > 0,
            dimensions=dims,
            init_value=init_val,
            is_common=var_type.upper() == "COMMON",
            is_polymorphic=is_polymorphic,
            is_allocatable="ALLOCATABLE" in attrs,
            is_f90_pointer="POINTER" in attrs,
        )

    def _normalize_decl_header(self, node: dict) -> tuple:
        """Normalize declaration var_type and CHARACTER length.

        Skips standalone empty-type/DIMENSION declarations that carry no
        dimensions (handled by SymbolCollectorPass) unless the variables have
        dimensions, so downstream passes see array declarations like
        SUBR(2), AIJ(4).  Normalizes ``CHARACTER*(*)`` length ``*`` → -1.
        """
        var_type = node.get("var_type", "")
        if not var_type:
            has_dims = any(
                vi.get("dimension", []) if isinstance(vi, dict) else False
                for vi in node.get("variables", []))
            if not has_dims:
                # An ATTRIBUTE statement (``pointer :: sp``, ``target :: t``)
                # is typeless but still DECLARES its entities' attributes —
                # it is not an empty declaration to drop.  F2018 8.5.16 makes
                # ``pointer :: sp`` the declaration that gives ``sp`` a code
                # address (when an interface body states its interface), and
                # dropping it here left that fact nowhere: the collector
                # reads HIR, so the attribute never reached the symbol and
                # ``sp => e2`` was lowered as a data-pointer assignment
                # (measured: gap_dg_proc_ptr_3).
                if not node.get("attributes"):
                    return None, None
            else:
                var_type = "DIMENSION"
        raw_length = node.get("length", 0)
        if var_type.upper() == "CHARACTER" and raw_length == "*":
            raw_length = -1
        # Variable-level char_len: CHARACTER s*(*) sets char_len=-1 on each
        # variable while the declaration length may stay 0.
        if raw_length != -1 and var_type.upper() == "CHARACTER":
            for vi in node.get("variables", []):
                if isinstance(vi, dict) and vi.get("char_len", 0) == -1:
                    raw_length = -1
                    break
        return var_type, raw_length

    def _convert_decl_dimensions(self, vi: dict) -> list:
        """Convert a variable's raw dimension list to a HirDim list."""
        dims = []
        for d in vi.get("dimension", []):
            if isinstance(d, list):
                if len(d) == 1 and d[0] == "..":
                    # ``a(..)`` — ASSUMED RANK (F2018 R825).  The parser
                    # spells it as the rank-erased marker; HIR records that
                    # the rank is the ACTUAL's, not this declaration's.
                    dims.append(HirDim(dim_expr=":", assumed_rank=True))
                    continue
                dims.append(self._convert_dim_pair(d))
            elif isinstance(d, int):
                dims.append(HirDim(lower=None, upper=d))
            else:
                raw_dim = str(d).lower() if isinstance(d, str) else ""
                if raw_dim and raw_dim in self._param_values:
                    dims.append(HirDim(
                        lower=None, upper=int(self._param_values[raw_dim])))
                else:
                    dims.append(HirDim(dim_expr=raw_dim))
        return dims

    def _convert_dim_pair(self, d: list) -> HirDim:
        """Convert one raw dimension pair to HirDim (resolving PARAMETERs)."""
        if len(d) == 1 and d[0] == "..":
            # Assumed-rank marker (R825) — see HirDim.assumed_rank.
            return HirDim(assumed_rank=True)
        lo = None
        hi = None
        raw = ""
        lo_expr = None
        hi_expr = None
        if len(d) == 1:
            # A(N) or A(*) — single extent or assumed-size.
            hi = d[0] if isinstance(d[0], int) else None
            if isinstance(d[0], dict):
                # Expression extent (e.g. A(MAX(2*2+6,25))): keep the parsed
                # expression — it is not a symbolic string.
                hi_expr = self._convert_expr(d[0])
            raw = str(d[0]).lower() if isinstance(d[0], str) and hi is None else ""
            if hi is None and raw and raw in self._param_values:
                hi = int(self._param_values[raw])
                raw = ""
        else:
            # A(lo:hi) — explicit bounds.
            lo = d[0] if isinstance(d[0], int) else None
            hi = d[-1] if isinstance(d[-1], int) else None
            if isinstance(d[0], dict):
                lo_expr = self._convert_expr(d[0])
            if isinstance(d[-1], dict):
                hi_expr = self._convert_expr(d[-1])
            # A SYMBOLIC upper bound goes to ``dim_expr`` (the field
            # ``dim_expr.array_layout`` reads as "this dimension's upper is
            # this name").  A symbolic LOWER bound had no home at all, so it
            # was dropped: ``integer :: soda(b:c)`` declared its extent as
            # ``c`` instead of ``c-b+1`` — a negative extent at run time and
            # a huge allocation (measured: gap_dg_bound_7's jackal).  It
            # belongs in ``lower_expr``, the lower bound's expression field,
            # as the reference the source wrote.
            if lo is None and isinstance(d[0], str) \
                    and d[0].lower() not in self._param_values:
                lo_expr = HirVariable(name=d[0].lower())
            raw = d[-1] if isinstance(d[-1], str) and hi is None else ""
            if lo is None and isinstance(d[0], str) \
                    and d[0].lower() in self._param_values:
                lo = int(self._param_values[d[0].lower()])
            if hi is None and raw and raw in self._param_values:
                hi = int(self._param_values[raw])
                raw = ""
        if lo is None and hi is None and raw:
            # Symbolic upper bound.  A symbolic LOWER bound beside it is
            # part of the same declaration (``A(b:c)``) and is carried in
            # ``lower_expr`` — dropping it here declared the extent as the
            # upper bound alone (measured: gap_dg_bound_7).
            return HirDim(dim_expr=raw.lower(), lower_expr=lo_expr,
                          upper_expr=hi_expr)
        return HirDim(lower=lo, upper=hi,
                      dim_expr=raw.lower() if raw else "",
                      lower_expr=lo_expr, upper_expr=hi_expr)

    def _const_char_shape(self, raw_init: Any) -> Optional[int]:
        """The LENGTH a constant CHARACTER initializer fixes, or None.

        F2018 7.4.4.2: a named constant whose length is assumed
        (``CHARACTER(LEN=*), PARAMETER``) takes the length of its value, and
        that value is a constant expression — a literal, a concatenation of
        them, a reference to a sibling constant, or a one-character intrinsic
        call.  The characters come from ``hir.const_expr``'s CHARACTER
        channel, the ONE authority that also answers "what is this constant's
        value" for the PARAMETER renderers, so the length this declaration
        takes and the value the constant is emitted with cannot disagree.

        This runs at the AST→HIR bridge, where the scoped symbol table is not
        populated yet, so only a SELF-CONTAINED value resolves here (literal
        / concatenation / ``ACHAR``); a value that names a sibling constant
        is the later pass's job (``CharLenResolutionPass``, which reads the
        same authority against the populated table).

        An EMPTY value answers None: a zero-length constant is the shape the
        caller's untyped fallback would silently mis-size, and its historical
        behaviour is to leave the declaration for the later passes.
        """
        init = self._convert_expr(raw_init)
        if init is None:
            return None
        from src.hir.const_expr import character_constant_value
        value = character_constant_value(init)
        return len(value) if value else None

    def _convert_decl_cpp_type(self, var_type: str, is_meta: bool,
                               node: dict, vi: dict,
                               dims: Optional[List[HirDim]] = None) -> Optional[CppType]:
        """Resolve the CppType for one declared variable."""
        vt_upper = var_type.upper()
        if vt_upper.startswith("TYPE(") and vt_upper.endswith(")"):
            # Derived-type reference: the C++ struct name comes from the ABI
            # authority (see the HirStructureDef conversion below), so the
            # reference matches the definition — Fortran type names are
            # case-insensitive.
            _tname = var_type[5:-1].strip().lower()
            from src.type_mapping import ISO_C_POINTER_TYPE_NAMES as _ISO_C_PTRS
            if _tname.upper() in _ISO_C_PTRS:
                # ISO_C_BINDING C_PTR / C_FUNPTR → void* (the runtime ABI
                # passes dummy args as void*); same mapping as type_mapping,
                # and the SAME recognition list — C_FUNPTR was missed here
                # while type_mapping mapped it, so a declaration kept the
                # named type and nothing defined it (gap_dg_c_ptr_tests_16,
                # gap_dg_c_ptr_tests_17).
                from src.cpp_ir.cpp_types import CppPointerType
                return CppPointerType(
                    pointee_type=CppFundamentalType("void", 0))
            if _tname == "*":
                # TYPE(*) — the ASSUMED-TYPE spec.  The element is the
                # type-mapping authority's placeholder byte (see
                # ``type_mapping._map_type``); the descriptor's runtime span,
                # not this type, is the element stride.
                return self._scalar_cpp_type("TYPE(*)", 0, 0)
            from src.abi.mangle import derived_type_name
            return CppNamedType(name=derived_type_name(_tname))
        if vt_upper == "PROCEDURE":
            # ``PROCEDURE(iface) :: name`` — the result type lives in the
            # named abstract interface, which is only reachable once a whole
            # UNIT has been scanned.  TypeDeclPass resolves it there
            # (``_procedure_decl_type``); resolving it here would have to
            # guess, and a guess here is exactly the implicit-REAL fallback
            # this declaration must not get.
            return None
        if not vt_upper or is_meta:
            return None
        from src.type_mapping import (
            fortran_to_cpp_type, TypeMappingFlags,
        )
        from src.ast_nodes import FortranType
        file_flags = flags_for_file(self._ctx, getattr(self, '_current_file_id', ''))
        flags = TypeMappingFlags(
            int_width=file_flags.int_width,
            real_width=file_flags.real_width,
            compiler=file_flags.compiler,
        )
        # The selector's KIND, through the ONE resolver.  ``node['kind']`` is
        # only what the PARSER could fold; a selector naming an ASSOCIATE NAME
        # (``integer(kind(z))`` where ``z`` is an associate name) is answered
        # by ``_kind_of_selector``, which has the bridge's own binding scopes.
        # Reading the raw node here — while ``_convert_declaration`` reads the
        # resolved value — gave ONE declaration two answers, and the snapshot's
        # (default-kind) one then outranked the declaration's resolved kind in
        # SymbolCollectorPass, which takes an already-typed ``sym.cpp_type``
        # over remapping (measured: gap_dg_associate_49's ``integer(kind(z))``
        # with a kind-8 associate name emitted ``f2c_i4``).
        kind = self._kind_of_selector(node) or vi.get("kind", 0)
        raw_length = node.get("length", 0)
        raw_dims = vi.get("dimension", [])
        if vt_upper == "CHARACTER":
            # Variable-level char_len is authoritative (CHARACTER s*8 /
            # CHARACTER*8 s).  Assumed-length (char_len < 0) has no concrete
            # cpp_type here — downstream passes resolve it.  Route through the
            # shared fortran_to_cpp_type mapping (never hand-build CppStringType)
            # so a CHARACTER array keeps its rank/extents — the same authority
            # INTEGER/REAL arrays use (gap_module_char_array_index).
            cl = vi.get("char_len", 0) or node.get("length", 0)
            if node.get("length_deferred") or cl == -2:
                # CHARACTER(LEN=:) — deferred-length allocatable/pointer
                # string.  The length is set at ALLOCATE time, so the type
                # carries the deferred marker (f2c::fstring_dyn) instead of a
                # compile-time width.  Route through the shared
                # fortran_to_cpp_type mapping so a CHARACTER array keeps its
                # rank/extents with a deferred element type.
                raw_length = 0
                ft_obj = FortranType.from_decl(
                    var_type, kind, raw_length, raw_dims, deferred=True)
                return fortran_to_cpp_type(ft_obj, flags)
            if cl < 0:
                # CHARACTER(LEN=*): assumed length.  A named constant is not
                # dynamic — ``character(len=*),parameter :: s = 'abc'`` takes
                # the length of its value (F2018 7.4.4.2), and that value sits
                # on this same declaration.  Resolving it HERE, where the
                # declaration's type is decided once for every consumer (the
                # pipeline's SymbolCollectorPass copies ``sym.cpp_type`` when
                # it is set, and the native-module derivation reads the same
                # field), is what keeps the constant from being typed
                # ``f2c::fstring<0>`` — which stores and prints nothing
                # (json_parameters' space/slash/tilde, json_string_utilities'
                # slash/tilde).
                # A dummy argument or function result keeps None (and its
                # -1 marker): its length arrives as the hidden length
                # parameter.
                # NOTE: the *value* is read from the CONVERTED initializer
                # expression, not from the raw AST literal — a constant
                # initializer is not always a literal (``'ab'//'cd'``,
                # ``achar(47)``), and the HIR constant evaluator is the one
                # authority for its characters (``hir.const_expr``).
                _payload = self._const_char_shape(vi.get("initial_value"))
                if _payload is not None:
                    _ft_obj = FortranType.from_decl(
                        var_type, kind, _payload, raw_dims)
                    return fortran_to_cpp_type(_ft_obj, flags)
                return None
            raw_length = (cl if cl >= 0 else 1) if node.get(
                "length_specified", False) else (cl if cl > 0 else 1)
        # Array dimensions: use the RESOLVED dims (PARAMETER names inlined,
        # e.g. ``REAL :: arr(n)`` with ``n=3`` PARAMETER → extent ``3``),
        # never the raw symbolic dimension list — a non-constexpr extent
        # reference breaks the C++ array declaration (MYSTRAN PARAMS.f90
        # ``EPSIL(MEPSIL)``).
        if dims and len(dims) == len(raw_dims):
            # dims are HirDim nodes — convert to the raw-list shape
            # (int, symbolic string, ":" or [lo, hi] range) that
            # fortran_to_cpp_type expects.  An explicit (lo:hi) range must
            # stay a two-element list: flattening it to the bare upper
            # expression drops the lower bound, and the extent rule
            # (upper)-(lower)+1 (F2018 8.5.8.3) then computes a wrong,
            # too-small array (e.g. A(0:meldts-1) → 15 elements instead of
            # 16, an out-of-bounds write).
            resolved_dims: List[Any] = []
            for d in dims:
                # A dimension upper bound is one of three shapes, and the
                # raw-list encoding below distinguishes them by Python type:
                # an int (resolved constant), a str (symbolic expression,
                # the "0"/":" placeholders), or a [lo, hi] list.  The
                # variable is therefore genuinely mixed-type; declaring it
                # ``int`` was simply wrong (it was inferred from the first
                # branch and contradicted by the other two).
                _upper: Any
                if d.upper is not None:
                    _upper = int(d.upper)
                elif d.dim_expr:
                    _upper = d.dim_expr
                elif d.upper_expr is not None:
                    # Expression bound (e.g. MAX(2*2+6,25)): not
                    # representable as a raw dim at the type-mapping layer —
                    # placeholder "0" (unknown extent).  The authoritative
                    # extent is recomputed by DeclResolutionPass
                    # (_array_layout) from the HIR expression.
                    _upper = "0"
                else:
                    _upper = ":"
                if d.lower is not None and d.lower != 1:
                    resolved_dims.append([d.lower, _upper])
                else:
                    resolved_dims.append(_upper)
            raw_dims = resolved_dims
        ft_obj = FortranType.from_decl(
            var_type, kind, raw_length, raw_dims,
            length_specified=bool(node.get("length_specified", False)))
        return fortran_to_cpp_type(ft_obj, flags)

    def _convert_selectors(self, selectors: list) -> List[HirCaseSelector]:
        result = []
        for sel in selectors:
            if isinstance(sel, dict):
                result.append(HirCaseSelector(
                    is_default=sel.get("is_default", False),
                    low=self._convert_expr(sel.get("low")),
                    high=self._convert_expr(sel.get("high")),
                ))
        return result

    # ═══════════════════════════════════════════════════════════════
    # Expression conversion
    # ═══════════════════════════════════════════════════════════════

    def _convert_expr(self, node: Any) -> Optional[HirExpr]:
        """Convert a dict-AST expression node to HIR, preserving its source
        position for diagnostics and the source-mapping table (audit A1)."""
        result = self._convert_expr_inner(node)
        if result is not None and isinstance(node, dict):
            result.source_loc = SourceLocation(
                file=node.get("source_file", "") or "",
                line=node.get("line", 0) or 0,
                col=node.get("col", 0) or 0,
            )
            # A parenthesized primary denotes an EXPRESSION, not the
            # designator it encloses (the parser records this; see
            # ``_parse_expression_primary``).  It rides on the HIR node so a
            # consumer that must tell a whole array from an expression —
            # the shape inquiries, whose answer is 1 for anything that is not
            # one (F2018 16.9.109) — can ask instead of re-reading the AST.
            if node.get("parenthesized"):
                result.parenthesized = True
        return result

    def _convert_expr_inner(self, node: Any) -> Optional[HirExpr]:
        if node is None:
            return None
        if not isinstance(node, dict):
            # Already a literal value
            if isinstance(node, int):
                return HirLiteral(value=node, lit_type="INTEGER")
            if isinstance(node, float):
                return HirLiteral(value=node, lit_type="REAL")
            if isinstance(node, str):
                return HirLiteral(value=node, lit_type="CHARACTER")
            return None

        tt = node.get("__type__", "")

        if tt == "Literal":
            return self._convert_literal_expr(node)
        if tt == "Identifier":
            low = node.get("name", "").lower()
            # An ASSOCIATE name denotes its selector: resolve the reference
            # to the selector's AST and convert THAT (see _resolve_assoc_name
            # for the self-alias guard).
            found = self._resolve_assoc_name(low)
            if found is not None:
                scope, target = found
                del scope[low]
                try:
                    # The reference resolves to the SELECTOR's AST, but it was
                    # written through an ASSOCIATE name, and F2018 11.1.3.2
                    # gives that name no ALLOCATABLE attribute however the
                    # selector is declared.  The difference is observable: an
                    # intrinsic assignment to an allocatable variable
                    # RE-ESTABLISHES its shape and length (10.2.1.3), while one
                    # to the associate name must conform to the object it is
                    # associated with.  Measured against both reference
                    # compilers: ``associate (y => x); y = ['abcd']`` on a
                    # len-3 ``x`` leaves LEN(x) 3 and the value 'abc'
                    # (gap_dg_deferred_character_21), where we re-lengthed it.
                    # Carried on the node because this is the last layer that
                    # knows the name came from the construct.
                    _conv = self._convert_expr(target)
                    if isinstance(_conv, HirVariable):
                        _conv.via_assoc = low
                    return _conv
                finally:
                    scope[low] = target
            return HirVariable(name=low)
        if tt == "BinaryOp":
            return HirBinaryOp(
                op=node.get("op", ""),
                left=self._convert_expr(node.get("left")),
                right=self._convert_expr(node.get("right")),
            )
        if tt == "UnaryOp":
            return HirUnaryOp(
                op=node.get("op", ""),
                operand=self._convert_expr(node.get("operand")),
            )
        if tt == "ArrayRef":
            return self._convert_array_ref_expr(node)
        if tt == "FunctionCall":
            return self._convert_call_expr(node)
        if tt == "MemberAccess":
            return HirMemberAccess(
                target=self._convert_expr(node.get("target")),
                member=node.get("member", "").lower(),
            )
        if tt == "MemberArrayRef":
            return self._convert_member_array_ref(node)
        if tt == "ImpliedDo":
            return self._convert_implied_do_expr(node)
        if tt == "ArrayConstructor":
            return self._convert_array_constructor(node)
        if tt == "SubstringRef":
            return self._convert_substring_ref_expr(node)
        return None

    def _convert_literal_expr(self, node: Dict[str, Any]) -> HirLiteral:
        lit_type = node.get("lit_type", "INTEGER")
        value = node.get("value")
        kind = node.get("kind", 0) or 0
        kind_name = node.get("kind_name", "") or ""
        # ``raw`` is set ONLY for a radix (BOZ) literal — its source form
        if lit_type in ("COMPLEX", "DOUBLE_COMPLEX") and isinstance(value, list):
            # The result lands in ``HirLiteral.value`` (declared ``Any``: the
            # complex form is a two-element component list, every other form
            # is a scalar).  An element is a HirVariable when the parser gave
            # a bare component name and a literal otherwise.
            #
            # WHICH one is a SYNTACTIC question, and the parser's channel
            # states it as text: a component it could not fold is the token
            # as written, so an IDENTIFIER is a named constant and anything
            # else is a numeric literal — ``(0.0_4, 1.0_4)`` carries literal
            # text whose kind suffix no identifier may contain.  Testing
            # ``isinstance(v, str)`` alone made every such literal a variable
            # reference to a name like ``0.0_4``, which resolves to no symbol
            # and reached the gate untyped (measured: gap_dg_equiv_7's
            # ``data a /(0.0_4,1.0_4),.../``).
            from src.type_mapping import split_literal_kind_suffix as _slks
            converted: List[Any] = []
            for v in value:
                if isinstance(v, str):
                    if v.isidentifier():
                        converted.append(HirVariable(name=v.lower()))
                        continue
                    _text, _kind = _slks(v)
                    _lt = ("REAL" if ("." in _text or "e" in _text.lower())
                           else "INTEGER")
                    converted.append(HirLiteral(
                        value=_text, lit_type=_lt, kind=_kind or 0))
                else:
                    converted.append(self._convert_expr(v))
            value = converted
        return HirLiteral(value=value, lit_type=lit_type, kind=kind,
                          kind_name=kind_name,
                          boz=bool(node.get("raw", ""))
                          and str(node.get("raw", ""))[:2] in ("0x", "0o", "0b")
                          and lit_type == "INTEGER")

    def _convert_array_ref_expr(self, node: Dict[str, Any]) -> HirExpr:
        raw_indices = node.get("indices", [])
        # ``name(subscripts)`` where name is an ASSOCIATE name is a subscript
        # of the selector, not of a variable called ``name``.
        found = self._resolve_assoc_name(node.get("name", "").lower())
        if found is not None:
            scope, selector = found
            low = node.get("name", "").lower()
            del scope[low]
            try:
                sub = self._subscript_selector(
                    selector, node.get("indices", []), node)
                if sub is not None:
                    converted = self._convert_expr(sub)
                    if converted is not None:
                        return converted
            finally:
                scope[low] = selector
        # Detect range/slice: indices[i] is a list → a(1:2) style
        if raw_indices and isinstance(raw_indices[0], list):
            # Single range with 1D array or CHARACTER var → substring/slice
            if len(raw_indices) == 1:
                range_pair = raw_indices[0]
                name = node.get("name", "").lower()
                # An associate name sliced as ``s(lo:hi)`` is a substring of
                # its selector's variable, exactly like a bare reference —
                # the parser cannot know that (it has no declarations in an
                # ASSOCIATE block), so translate the name here.
                name = self._assoc_alias_name(name) or name
                # Fortran section shorthand: a(1,:) → parser emits [[Literal(1), None]]
                # (single range with start=scalar, end=None).  For known arrays, expand
                # to proper multi-dim HirArrayRef: [scalar, [None, None]].
                # A rank-1 array's a(1:) / a(:) is a plain 1-D slice and must
                # NOT be expanded (it would become a 2-arg .slice({1,1},{1,1})
                # on a 1-D runtime array — gap_matvec).  rank unknown → keep
                # the historical expansion.
                if (name in self._known_arrays
                        and range_pair[0] is not None
                        and range_pair[1] is None
                        and self._array_ranks.get(name, 2) > 1):
                    # a(scalar, :) → HirArrayRef(name, [scalar, [None, None]])
                    first_idx = self._convert_expr(range_pair[0])
                    return HirArrayRef(
                        name=name,
                        indices=[first_idx, [None, None]],
                    )
                # 1D slice: a(1:2) → HirSubstringRef (used for both strings and array slices)
                start = self._convert_expr(range_pair[0]) if len(range_pair) > 0 else None
                end = self._convert_expr(range_pair[1]) if len(range_pair) > 1 else None
                step = self._convert_expr(range_pair[2]) if len(range_pair) > 2 and range_pair[2] is not None else None
                return HirSubstringRef(
                    name=name,
                    start=start, end=end, step=step,
                )
            # Multi-dimensional slice: a(1:2, 3) → HirArrayRef with mixed indices
            conv_indices = self._convert_mixed_indices(raw_indices)
            return HirArrayRef(
                name=node.get("name", "").lower(),
                indices=conv_indices,
            )
        # Mixed scalar + range: e.g. a(1, 1:36) where indices = [1, [1, 36]]
        # raw_indices[0] is a scalar, but some raw_indices[i] is a list (range)
        has_any_range = any(isinstance(i, list) for i in raw_indices)
        if has_any_range:
            conv_indices = self._convert_mixed_indices(raw_indices)
            return HirArrayRef(
                name=node.get("name", "").lower(),
                indices=conv_indices,
            )
        return HirArrayRef(
            name=node.get("name", "").lower(),
            indices=[self._convert_expr(i) for i in raw_indices],
        )

    def _convert_mixed_indices(self, raw_indices: List[Any]) -> List[Any]:
        """Convert raw array indices (scalars and ranges) to HirExpr lists."""
        # Element type is ``Any`` because a range index contributes a nested
        # ``List[Optional[HirExpr]]`` while a scalar contributes a bare
        # ``Optional[HirExpr]`` — the mixed shape the callers' HirArrayRef
        # indices are built to accept.
        conv: List[Any] = []
        for idx in raw_indices:
            if isinstance(idx, list):
                conv.append([self._convert_expr(i) for i in idx])
            else:
                conv.append(self._convert_expr(idx))
        return conv

    def _convert_call_expr(self, node: Dict[str, Any]) -> HirExpr:
        raw_name = node.get("name", "")
        # ``name(args)`` where name is an ASSOCIATE name: call-vs-array is
        # decided by the SELECTOR's symbol, not by one called ``name``, and
        # neither a scalar selector nor an unknown call may be read as a
        # function reference.  Resolve it as a subscript of the selector so
        # a section/element selector lowers correctly; when the selector is
        # not an array the ordinary path below reports the unresolvable name.
        found = self._resolve_assoc_name(raw_name.lower())
        if found is not None:
            scope, selector = found
            del scope[raw_name.lower()]
            try:
                sub = self._subscript_selector(
                    selector, node.get("args", []), node)
                if sub is not None:
                    converted = self._convert_expr(sub)
                    if converted is not None:
                        return converted
            finally:
                scope[raw_name.lower()] = selector
        # Check if this is actually an array reference (not a function call)
        if raw_name.lower() in self._known_arrays:
            raw_indices = node.get("args", [])
            return HirArrayRef(
                name=raw_name.lower(),
                indices=[self._convert_expr(a) for a in raw_indices],
            )
        from src.intrinsics import INTRINSIC_NAMES
        # If the name shadows an intrinsic via a statement function definition,
        # do NOT mark it as intrinsic — the statement function takes precedence.
        is_intrin = node.get("is_intrinsic", False)
        if raw_name.lower() not in self._unit_stmt_funcs:
            is_intrin = is_intrin or raw_name.upper() in INTRINSIC_NAMES
        # The HIR argument list is built from the dict entries only (a
        # non-dict entry converts to nothing), so a keyword's AST index is
        # remapped onto the HIR list — the same reason the CALL statement
        # branch above carries the binding by NAME (round-25 audit, F5).
        raw_args = node.get("args", [])
        _paren_ast = set(node.get("paren_args") or [])
        hir_args: List[HirCallArg] = [
            HirCallArg(expr=self._convert_expr(a), parenthesized=i in _paren_ast)
            for i, a in enumerate(raw_args) if isinstance(a, dict)]
        return HirFunctionCall(
            name=raw_name.lower(),
            args=hir_args,
            is_intrinsic=is_intrin,
            keyword_args=self._remap_keyword_pairs(
                node.get("keyword_args"), raw_args),
        )

    def _convert_member_array_ref(self, node: Dict[str, Any]) -> HirExpr:
        # Derived type member + array subscript: s%flags(1) → s.flags[0]
        target_node = node.get("target")
        member = node.get("member", "").lower()
        raw_indices = node.get("indices", [])
        # The member's own subscripts stay on the member-access chain
        # (``arr(i)%member(j)`` → HirMemberAccess(target=arr(i), member,
        # indices=[j])).
        conv_target = self._convert_expr(target_node) \
            if isinstance(target_node, dict) else None
        # The RANGE test is "does ANY subscript carry a triplet", not "is the
        # first one a list": a member section's dimension order is arbitrary
        # (``a(1,:)``, ``a(:,2:n)``, ``a(k,1:m)``), and reading only the
        # first spelled a trailing triplet through ``_convert_expr``, which
        # answers nothing for a bound list — the subscript then vanished and
        # the member came out as the WHOLE array (measured: ``sum(bag%a(1,:))``
        # emitted ``f2c::sum(bag.a)``).
        _any_range = any(isinstance(i, (list, tuple)) for i in raw_indices)
        if raw_indices and _any_range:
            # A single 1-D range is a slice of the member array (kept as
            # HirSubstringRef so reads/writes lower through the slice paths,
            # including the f2c::ido member projection); multi-dimensional
            # ranges stay on the member-access chain (HirMemberAccess.indices
            # elements may be [lo, hi] pairs, lowered to .slice(...)).
            if len(raw_indices) == 1 and all(
                    isinstance(i, (list, tuple)) for i in raw_indices):
                range_pair = raw_indices[0]
                start = self._convert_expr(range_pair[0]) \
                    if len(range_pair) > 0 and isinstance(range_pair[0], dict) else None
                end = self._convert_expr(range_pair[1]) \
                    if len(range_pair) > 1 and isinstance(range_pair[1], dict) else None
                # The STRIDE is part of the section (F2018 R918
                # ``subscript-triplet``: ``a(lo:hi:stride)``).  Dropping it
                # made the emitted section contiguous, so a DESCENDING
                # member section (``u(1)%ia(9:1:-1)``) became an empty one
                # and every element of the statement was wrong
                # (measured: gap_dg_dependency_22).
                step = self._convert_expr(range_pair[2]) \
                    if len(range_pair) > 2 and isinstance(range_pair[2], dict) else None
                return HirSubstringRef(
                    name=member,
                    start=start, end=end, step=step,
                    indices=list(getattr(conv_target, 'indices', [])),
                    target=conv_target,
                )
            return HirMemberAccess(
                target=conv_target,
                member=member,
                indices=[self._convert_expr(i) if not isinstance(i, list)
                         else [self._convert_expr(x) for x in i]
                         for i in raw_indices],
                has_subscript=True,
            )
        return HirMemberAccess(
            target=conv_target,
            member=member,
            indices=[self._convert_expr(i) for i in raw_indices],
            has_subscript=True,
            # ``o%binding(dummy=value)`` — the expression spelling of a
            # type-bound reference — carries the same association a call
            # does; remapped onto the HIR index list (see
            # ``_convert_call_expr``), so the recorded index addresses the
            # actual it was written at.
            keyword_args=self._remap_keyword_pairs(
                node.get("keyword_args"), raw_indices),
        )

    @staticmethod
    def _remap_keyword_pairs(pairs: Any, raw_args: Any) -> List[Any]:
        """``(name_lower, hir_index)`` from an AST keyword binding, dropping
        an entry whose index addresses an argument that does not survive
        conversion (a non-dict element of the AST list)."""
        out: List[Any] = []
        for _n, _i in (pairs or []):
            if not isinstance(_i, int) or not (0 <= _i < len(raw_args)):
                continue
            if not isinstance(raw_args[_i], dict):
                continue
            out.append((str(_n).lower(),
                        sum(1 for _a in raw_args[:_i] if isinstance(_a, dict))))
        return out

    def _convert_implied_do_expr(self, node: Dict[str, Any]) -> HirImpliedDo:
        raw_body = node.get("body", [])
        if isinstance(raw_body, dict):
            raw_body = [raw_body]
        return HirImpliedDo(
            body=[self._convert_expr(b) for b in raw_body
                  if isinstance(b, (dict, list))],
            var=node.get("var", "").lower(),
            start=self._convert_expr(node.get("start")),
            end=self._convert_expr(node.get("end")),
            step=self._convert_expr(node.get("step")),
        )

    def _convert_array_constructor(self, node: Dict[str, Any]) -> HirArrayConstructor:
        raw_spec = node.get("type_spec")
        type_spec: Optional[CppType] = None
        type_spec_len: Optional[Any] = None
        if isinstance(raw_spec, dict):
            # F2018 R770: the stated element type.  Mapped by the SAME
            # authority every declaration uses (``_scalar_cpp_type``, which
            # routes through src/type_mapping.py), never hand-built — the
            # element type has to agree with what a variable of that
            # declaration is emitted as.
            ft = str(raw_spec.get("var_type", "") or "")
            if ft.upper().startswith("TYPE(") and ft.upper().endswith(")"):
                from src.abi.mangle import derived_type_name
                type_spec = CppNamedType(name=derived_type_name(
                    ft[5:-1].strip().lower()))
            elif ft:
                type_spec = self._scalar_cpp_type(
                    ft, raw_spec.get("kind", 0) or 0,
                    raw_spec.get("length", 0) or 0,
                    length_specified=bool(
                        raw_spec.get("length_specified", False)))
                # A CHARACTER type-spec whose length is a NAME (or an
                # expression) rather than a literal states a RUN-TIME length:
                # ``[character(len=ii) :: cten, ctwenty]`` has the length of
                # ``ii`` at that moment (F2018 7.4.4.2 reads the spec's type
                # parameters, evaluated at execution).  The scalar mapping
                # above can only answer a constant, and it answered the
                # DEFAULT width — every ac-value then had to fit a width the
                # source never stated.  The marker for "length fixed at run
                # time" is the assumed-length CppStringType, exactly as a
                # declaration of the same specifier is typed.
                if (ft.strip().upper().startswith("CHARACTER")
                        and not raw_spec.get("length_deferred", False)
                        and (raw_spec.get("length_name")
                             or raw_spec.get("length_expr")
                             or raw_spec.get("length_inquiry"))):
                    type_spec = CppStringType(length=0, deferred=True,
                                              char_kind=getattr(
                                                  type_spec, 'char_kind', 0))
                    _len_node = None
                    if raw_spec.get("length_expr"):
                        _len_node = self._convert_expr(raw_spec.get("length_expr"))
                    elif isinstance(raw_spec.get("length_name"), str) \
                            and raw_spec.get("length_name"):
                        from src.hir.nodes import HirVariable as _HirVar
                        _len_node = _HirVar(
                            name=str(raw_spec["length_name"]).lower())
                    if _len_node is not None:
                        type_spec_len = _len_node
        return HirArrayConstructor(
            elements=[self._convert_expr(e) for e in node.get("values", [])],
            type_spec=type_spec,
            type_spec_len=type_spec_len,
        )

    def _convert_substring_ref_expr(self, node: Dict[str, Any]) -> HirSubstringRef:
        name = node.get("name", "").lower()
        indices: List[Any] = []
        value_parent = None
        target = node.get("target")
        if isinstance(target, dict):
            t_tt = target.get("__type__", "")
            if t_tt in ("ArrayRef", "FunctionCall"):
                # The sliced name may be an ASSOCIATE name.  A bare one is
                # rewritten to the selector (see _assoc_alias_name); a
                # SUBSCRIPTED one is a subscript of the SELECTOR, so the
                # designator is rebuilt through the same helper a plain
                # ``name(i)`` reference uses — including the section-offset
                # rule (``associate (t => x(1:)); t(2)(1:2)``).
                bname = target.get("name", name).lower()
                raw_idx = (target.get("indices", []) if t_tt == "ArrayRef"
                           else target.get("args", []))
                found = self._resolve_assoc_name(bname)
                # Whether the selector expansion already produced this
                # node's designator: the fallback below re-spells the name
                # and its subscripts, and running it after a successful
                # expansion appended the raw subscript a SECOND time and
                # overwrote the resolved name (``tmp2`` stayed unresolved
                # with indices [2, 2] — gap_dg_associate_70).
                _expanded = False
                if found is not None:
                    scope, selector = found
                    del scope[bname]
                    try:
                        sub = self._subscript_selector(selector, raw_idx, target)
                        if sub is not None and sub.get("__type__") == "ArrayRef":
                            # An ELEMENT of the selector's array is a
                            # DESIGNATOR, and this node's own shape for one is
                            # ``name`` + element ``indices`` (the
                            # ``arr(i)(start:end)`` form its lowering already
                            # handles).  Keeping it as a VALUE (``target``)
                            # made the write path lose the assignment's
                            # left-hand side entirely — measured:
                            # gap_dg_associate_70 emitted ``({3, 4}) = "12"``.
                            # A RANGE subscript stays a range entry, exactly as
                            # the plain path below records it.
                            _sub_name = (sub.get("name") or "").lower()
                            _sub_idx: List[Any] = []
                            for _i in sub.get("indices", []) or []:
                                if isinstance(_i, list):
                                    _sub_idx.append([
                                        self._convert_expr(x)
                                        if isinstance(x, dict) else None
                                        for x in _i])
                                else:
                                    _c = self._convert_expr(_i)
                                    if _c is not None:
                                        _sub_idx.append(_c)
                            name = _sub_name
                            indices = _sub_idx
                            _expanded = True
                        elif (sub is not None
                              and sub.get("__type__") == "SubstringRef"
                              and isinstance(sub.get("target"), dict)
                              and sub["target"].get("__type__") == "ArrayRef"):
                            # The selector applies a character WINDOW to an
                            # array (``associate (t => x(1:)(:))``): the name
                            # denotes that window of the ELEMENT the subscript
                            # selects, so this node's designator is a substring
                            # of the base array's element — name + indices +
                            # window, exactly the ``arr(i)(lo:hi)`` shape the
                            # write path needs.  Keeping it a VALUE lost the
                            # assignment's left-hand side (measured:
                            # gap_dg_associate_70's tmp3/tmp4 writes emitted
                            # ``({3, 4}) = "56"``).
                            _tgt = sub["target"]
                            _sub_name = (_tgt.get("name") or "").lower()
                            _sub_idx = []
                            for _i in _tgt.get("indices", []) or []:
                                if isinstance(_i, list):
                                    _sub_idx.append([
                                        self._convert_expr(x)
                                        if isinstance(x, dict) else None
                                        for x in _i])
                                else:
                                    _c = self._convert_expr(_i)
                                    if _c is not None:
                                        _sub_idx.append(_c)
                            name = _sub_name
                            indices = _sub_idx
                            _expanded = True
                            # The selector's window shifts this node's own
                            # range, exactly as a substring of a substring
                            # does: position n of the window is window_lo+n-1
                            # of the element.  An elided node end keeps the
                            # window's end, which is the whole element when
                            # the selector elided it too.
                            _w_lo = sub.get("start")
                            _w_hi = sub.get("end")
                            if _w_lo is not None or _w_hi is not None:
                                _s = node.get("start")
                                _e = node.get("end")
                                _node_start = (_s if _s is not None
                                               else _w_lo)
                                _node_end = (_e if _e is not None
                                             else _w_hi)
                                _new_start = self._shift_char_range(
                                    _node_start, _w_lo)
                                _new_end = self._shift_char_range(
                                    _node_end, _w_lo)
                                if _new_start is not None:
                                    node = dict(node, start=_new_start,
                                                end=_new_end)
                        elif sub is not None:
                            conv = self._convert_expr(sub)
                            if isinstance(conv, HirExpr):
                                value_parent = conv
                                name = ""
                    finally:
                        scope[bname] = selector
                if value_parent is None and not _expanded:
                    name = self._assoc_alias_name(bname) or bname
                    for idx in raw_idx:
                        # A RANGE subscript (`r(:)(i:i)`, `r(1:3)(i:i)`) is
                        # the ELEMENT designator the substring applies to,
                        # and it stays a range: dropping it (a list lowers
                        # to nothing here) left the node looking like a
                        # plain substring of the whole array, which the
                        # write path then took for an array SECTION write.
                        if isinstance(idx, list):
                            indices.append([
                                self._convert_expr(x)
                                if isinstance(x, dict) else None
                                for x in idx])
                            continue
                        conv = self._convert_expr(idx)
                        if conv is not None:
                            indices.append(conv)
            elif t_tt == "MemberArrayRef":
                # ``o%s(:)(i:j)`` — the member is itself a DESIGNATOR (a
                # component array), so the range subscripts select its
                # elements and this node's own range applies to each of
                # them (F2018 R918: ``data-ref ( substring-range )``).  The
                # member chain stays the target, and the element range is
                # the ``indices`` entry — dropping it into ``target`` (as if
                # the member were a VALUE) turned the whole reference into a
                # scalar substring of one string.
                name = target.get("member", name).lower()
                value_parent = self._convert_expr(target.get("target"))
                for idx in target.get("indices", []) or []:
                    if isinstance(idx, list):
                        indices.append([
                            self._convert_expr(x)
                            if isinstance(x, dict) else None
                            for x in idx])
                        continue
                    conv = self._convert_expr(idx)
                    if conv is not None:
                        indices.append(conv)
            else:
                # A substring whose parent is NOT a designator — a literal
                # (``'abcdef'(i:i)``), a concatenation, another substring.
                # F2018 9.4.2 makes the result a CHARACTER VALUE; there is
                # no name to slice, so the parent expression itself is what
                # ``target`` must carry (otherwise the suffix used to be
                # dropped silently, and now the parse would leave it
                # untyped — H008).
                value_parent = self._convert_expr(target)
        return HirSubstringRef(
            name=name,
            start=self._convert_expr(node.get("start")),
            end=self._convert_expr(node.get("end")),
            indices=indices,
            target=value_parent,
        )


def _io_inquire_specs(node: dict) -> dict:
    """Extract INQUIRE specifier values from an I/O node.

    A value the parser kept as an expression DICT (an array element, a
    function call, or a derived-type component designator like
    ``x%filesize``) is left as a dict here; the statement builder converts it
    to HIR (it has the pass's ``_convert_expr``).  A bare name stays a string.
    """
    return {
        "exist_var": node.get("exist_var"),
        "opened_var": node.get("opened_var"),
        "named_var": node.get("named_var"),
        "number_var": node.get("number_var"),
        "recl_var": node.get("recl_var"),
        "nextrec_var": node.get("nextrec_var"),
        "name_var": node.get("name_var"),
        "sequential_var": node.get("sequential_var"),
        "direct_var": node.get("direct_var"),
        "access_var": node.get("access_var"),
        "blank_var": node.get("blank_var"),
        "formatted_var": node.get("formatted_var"),
        "form_var": node.get("form_var"),
        # POS=/SIZE= (round-24 audit, F-8): SIZE was dropped entirely here,
        # and POS only survived because it shares a name with the READ/WRITE
        # input field.
        "pos_var": node.get("pos_var"),
        "size_var": node.get("size_var"),
        # Round-25 audit, F4/F6: ACTION/POSITION/DELIM/PAD, the four
        # CHARACTER-valued queries.  Note this list and the parser's
        # ``_assign_inquire_spec`` map are the SAME set maintained twice; they
        # had drifted, so a specifier could be parsed and then dropped here.
        # ``tests/unit/test_inquire_char_specifiers.py`` pins them: it runs a
        # program using every value specifier and asserts each one reaches the
        # emitted call, so the next drift fails a test instead of a corpus run.
        # (Round-26 audit R26-5: this comment used to name a file that was
        # never created — the guard is real, only the path was wrong.)
        "action_var": node.get("action_var"),
        "unformatted_var": node.get("unformatted_var"),
        "stream_var": node.get("stream_var"),
        "position_var": node.get("position_var"),
        "delim_var": node.get("delim_var"),
        "pad_var": node.get("pad_var"),
        # IOLENGTH= (R1216): its variable is an ordinary INQUIRE result slot;
        # the list whose length it receives is the statement's io_list.
        "iolength_var": node.get("iolength_expr"),
    }
