"""
C++ code generator.

Converts the internal AST (from semantic analysis) into C++ source code
with proper ABI-compatible function signatures, type mappings, and
COMMON block declarations.
"""

import re
from typing import Dict, List, Optional, Set, Tuple
from src.ast_nodes import (
    ASTNode, NodeType, Program, Subroutine, Function,
    Declaration, Assignment, PointerAssignment, Call, IfBlock, DoLoop,
    Goto, ComputedGoto, Return, Stop,
    IoStatement, Literal, Identifier, ArrayRef, SubstringRef,
    FunctionCall, VariableInfo, Allocate, Deallocate, NullifyStmt, ArrayConstructor,
    FORTRAN_TO_C_TYPE, FORTRAN_INTRINSIC_TO_C
)
from src.codegen.runtime_symbols import RTS
from src.codegen.intrinsic_handler import create_default_registry

# ── Regex patterns for fallback scanning of unparsed files ──
_RE_FALLBACK_SUB = re.compile(r'^\s*subroutine\s+(\w+)', re.I | re.M)
_RE_FALLBACK_FUNC = re.compile(
    r'^\s*(?:.*?\bfunction\b\s+)?(\w+)\s*\(', re.I | re.M)
_RE_FALLBACK_FUNC_TYPED = re.compile(
    r'^\s*(?:integer|real|double\s*precision|complex|logical|character)'
    r'(?:\s*\*?\s*\d+)?\s+\w+\s*function\s+(\w+)\s*\(', re.I | re.M)
_RE_FALLBACK_BLOCK = re.compile(r'^\s*block\s*data', re.I | re.M)
_RE_FALLBACK_PROG = re.compile(r'^\s*program\s+', re.I | re.M)
_RE_FALLBACK_END = re.compile(r'^\s*end\b', re.I | re.M)

# C++ reserved keywords — any Fortran variable matching one of these
# must be renamed to avoid compilation errors.
CXX_KEYWORDS: Set[str] = {
    "alignas", "alignof", "and", "and_eq", "asm", "auto", "bitand", "bitor",
    "bool", "break", "case", "catch", "char", "class", "compl", "const",
    "constexpr", "const_cast", "continue", "decltype", "default", "delete",
    "do", "double", "dynamic_cast", "else", "enum", "explicit", "export",
    "extern", "false", "float", "for", "friend", "goto", "if", "inline",
    "int", "long", "mutable", "namespace", "new", "noexcept", "not",
    "not_eq", "nullptr", "operator", "or", "or_eq", "override", "private",
    "protected", "public", "register", "reinterpret_cast", "return",
    "short", "signed", "sizeof", "static", "static_assert", "static_cast",
    "struct", "switch", "template", "this", "throw", "true", "try",
    "typedef", "typeid", "typename", "union", "unsigned", "using",
    "virtual", "void", "volatile", "wchar_t", "while", "xor", "xor_eq",
    # System macro names that conflict with Fortran variables (e.g. errno in <errno.h>)
    "errno",
}


def _safe_ident(name: str) -> str:
    """Sanitize a Fortran identifier for use as a C++ identifier.
    Fortran ignores spaces within names (e.g., "CNT 1" → "cnt1").
    Also handles C++ keyword collisions by appending underscore."""
    name = name.replace(' ', '')
    return name + "_" if name in CXX_KEYWORDS else name


def _collect_cross_file_refs(stmt: dict, current_file_id: str,
                              func_def_file: dict, file_id_to_header: dict,
                              external_headers: set):
    """Recursively scan a statement for FunctionCall/Call targets and collect
    headers from files that define them (for cross-file includes)."""
    if not isinstance(stmt, dict):
        return
    t = stmt.get("__type__", "")
    if t in ("FunctionCall", "Call"):
        cname = stmt.get("name", "").lower()
        if cname in func_def_file and func_def_file[cname] != current_file_id:
            _other = file_id_to_header.get(func_def_file[cname], "")
            if _other:
                external_headers.add(_other)
    # Recurse into all dict/list values
    for _key, _val in stmt.items():
        if _key == "__type__":
            continue
        if isinstance(_val, dict):
            _collect_cross_file_refs(_val, current_file_id, func_def_file, file_id_to_header, external_headers)
        elif isinstance(_val, list):
            for _item in _val:
                if isinstance(_item, dict):
                    _collect_cross_file_refs(_item, current_file_id, func_def_file, file_id_to_header, external_headers)


def _scan_function_body_return_type(func: dict, name: str) -> str:
    """Scan function body for an explicit return type declaration.

    In Fortran, a function's return type can be declared via:
    1. A RESULT() clause with a declaration for the result variable
    2. A declaration using the function name itself (e.g., ``character fun*1``)

    Returns the return type string if found, or an empty string otherwise.
    """
    ret_type = ""
    result_name = (func.get("result_name", "") or "").lower()
    name_lower = name.lower()

    for _s in func.get("body", []):
        if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
            if _s.get("var_type") not in ("", "IMPLICIT", "SAVE"):
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        vn = _vi.get("name", "").lower()
                        if vn == result_name or vn == name_lower:
                            ret_type = _s.get("var_type", "REAL")
                            break
                if ret_type:
                    break
    return ret_type


class CppGenerator:
    """Generate C++ code from Fortran AST."""

    def __init__(self, config: dict = None):
        self.config = config or {}
        self.platform = self.config.get("platform", "linux")
        self.fortran_compiler = self.config.get("fortran_compiler", "gfortran")
        self.name_case = self.config.get("name_case", "lower")
        self.name_suffix = self.config.get("name_suffix", "")  # "_" for gfortran, "" for cross-platform
        # Format configuration (matches Fortran compiler flags like -i8, -r8)
        self.int_width = self.config.get("int_width", 4)    # 4 or 8
        self.real_width = self.config.get("real_width", 4)  # 4 or 8
        self.output_lines: List[str] = []
        self.indent_level = 0
        self.current_function: str = ""
        self.current_result_name: str = ""  # RESULT variable name for the current function
        self._is_char_star_return: bool = False  # Current function returns CHARACTER*(*)
        self._current_param_names: set = set()
        self._param_void_ptrs: dict = {}  # {lowercase_name: "_p_OriginalName"}
        self._tmp_counter: int = 0
        self._pending_merge_decls: dict = {}  # name→ctype for merged decl+assignment
        self._static_arr_inits: list = []  # init stmts for SAVE'd arrays (one-time guard)
        self._pending_extern_decls: set = set()  # extern func/sub forward decls
        self._known_subroutines: set = set()  # track defined subroutine/function names
        self._elemental_funcs: set = set()  # track ELEMENTAL function names
        self._optional_params: Set[str] = set()  # param names OPTIONAL in current scope
        self._optional_param_ptrs: dict = {}  # param_name -> pointer_name for optional params
        self._func_ret_types: dict = {}  # function name -> C++ return type
        self._array_return_funcs: set = set()  # function names whose result is an array
        self._declared_dims: dict[str, list] = {}  # name -> dimensions for declared variables
        self._has_explicit_lb: set = set()  # variables where set_lbound() was emitted
        self._equiv_write_sizes: dict[str, int] = {}  # equiv base -> original element count (before group expansion)
        self._equiv_expanded_sizes: dict[str, int] = {}  # var -> expanded element count for EQUIVALENCE groups
        self._equiv_orig_dims: dict[str, list] = {}  # var -> original multi-D dims before expansion flattened to 1D
        self._format_labels: dict[int, str] = {}
        # Format strings with embedded continuation breaks (fixed-format padding).
        # Maps label → list of STRING_LIT values that were split across lines.
        self._format_lits: dict[int, list[str]] = {}
        self._emitted_vars: set = set()  # track variable names already emitted to avoid duplicates
        self._char_star_params: dict[str, set] = {}  # sub_name → set of param indices that are CHARACTER*(*)
        self._char_star_array_params: set = set()  # param names that are CHARACTER*(*) arrays
        self._char_star_returns: set = set()  # function names returning CHARACTER*(*)
        self._vector_vars: Set[str] = set()  # variables using std::vector (heap) instead of stack arrays
        self._subroutine_decl_types: dict[str, dict[int, str]] = {}  # sub_name → {param_idx: cpp_type_str}
        self._local_var_types: dict[str, str] = {}  # var_name → cpp_type_str for the current scope
        self._stmt_funcs: dict[str, tuple] = {}  # name → (param_names_list, expr_node)
        self._where_depth = 0  # nesting depth of WHERE constructs (for nested WHERE handling)
        self._where_idx_var = "_f2c_wi"  # current WHERE loop index variable name
        self._do_vars: set = set()  # do-loop variables (declared inline in for-init)
        self._hoisted_do_vars: set = set()  # do-loop variables already hoisted to function scope
        self._do_loop_labels: set = set()  # labels of enclosing DO loops (for goto→continue conversion)
        self._do_non_continue_labels: set = set()  # subset of _do_loop_labels whose terminal is NOT CONTINUE
        self._current_do_label: int = 0  # label of the innermost (current) DO loop
        self._all_do_loop_labels: set = set()  # ALL DO loop terminal labels (persists across function scope)
        self._used_labels: set = set()  # labels already emitted in current function scope
        self._emitted_cont_labels: set = set()  # _cont labels already emitted in current function scope
        self._goto_target_labels: set = set()  # labels referenced by GOTO/IF/IO (only these need C++ labels)
        self._pointee_map: dict[str, str] = {}  # pointee_name → pointer_name (cray pointer)
        self._pointee_dims: dict[str, list] = {}  # pointee_name → dimension list
        self._common_var_names: set = set()  # names in COMMON blocks (current scope)
        self._external_func_params: dict[str, dict] = {}  # scope_name -> {param_name: {void_ptr, ret_type, n_args}}
        self._current_func_call_names: set = set()  # names used as FunctionCall/Call in current scope
        self._external_names: set = set()  # names declared EXTERNAL in the current scope
        self._known_func_declared_types: dict = {}  # known func names → declared type before EXTERNAL overwrite
        self._contained_lambda_names: set = set()  # names of subprograms emitted as lambdas in the current scope
        self._pointer_vars: set = set()  # Fortran 90 POINTER variable names in current scope
        self._target_vars: set = set()  # Fortran 90 TARGET variable names in current scope
        self._parameter_vars: set = set()  # Fortran PARAMETER variable names in current scope
        self._non_constexpr_params: set = set()  # PARAMETER names emitted without constexpr
        self._pending_implied_bodies: list[list] = []  # trailing label bodies from implied_program
        self._current_module: str = ""  # module name when emitting module-contained subprograms
        self._module_proc_map: dict[str, str] = {}  # procname.lower() → module_name.lower()
        self._namelist_groups: dict[str, list] = {}  # nml_group.lower() → [var_names]
        self._diagnostics: List[str] = []  # Accumulated warnings/errors during code generation
        self._intrinsic_registry = create_default_registry()  # Pluggable intrinsic handlers

    def flush_diagnostics(self) -> List[str]:
        """Return accumulated diagnostics and clear the buffer.

        Call this after generation completes. If diagnostics are non-empty,
        the caller should log/report them. An empty return means no issues.
        """
        diags = self._diagnostics.copy()
        self._diagnostics.clear()
        return diags

    def _collect_func_call_names(self, body: list) -> set:
        """Collect names used as FunctionCall or Call targets and return them."""
        names = set()
        for stmt in body if isinstance(body, list) else []:
            if isinstance(stmt, dict):
                tt = stmt.get("__type__", "")
                if tt in ("FunctionCall", "Call"):
                    n = stmt.get("name", "").lower()
                    if n:
                        names.add(n)
                # Recurse into nested structures
                for key in ("value", "target", "body", "args", "io_list", "else_body"):
                    val = stmt.get(key)
                    if isinstance(val, dict):
                        sub = self._collect_func_call_names([val])
                        names.update(sub)
                    elif isinstance(val, list):
                        sub = self._collect_func_call_names(val)
                        names.update(sub)
                # Check Assignment value (expression)
                if tt == "Assignment":
                    val = stmt.get("value")
                    if isinstance(val, dict):
                        names.update(self._collect_func_call_names([val]))
        return names

    def _is_stmt_func_def(self, stmt: dict, declared_vars: set = None) -> bool:
        """Check if an assignment statement is a Fortran statement function definition.
        declared_vars: set of explicitly declared variable names (lowered).
        """
        if not isinstance(stmt, dict) or stmt.get("__type__") != "Assignment":
            return False
        if stmt.get("is_assign_stmt"):
            return False
        target = stmt.get("target", {})
        if not isinstance(target, dict) or target.get("__type__") != "ArrayRef":
            return False
        tgt_name = target.get("name", "").lower()
        if not tgt_name or self._get_var_dim(tgt_name):
            return False
        # Reject if the name is explicitly declared in the body.
        # _get_var_dim checks _declared_dims which may not be populated yet
        # when this method is called early in _emit_program.
        if declared_vars and tgt_name in declared_vars:
            return False
        indices = target.get("indices", [])
        if not indices:
            return False
        return all(isinstance(i, dict) and i.get("__type__") == "Identifier" for i in indices)

    def _collect_stmt_func_info(self, body: list, declared: set = None) -> Tuple[set, set]:
        """Scan body for statement function definitions.
        declared: set of explicitly declared variable names (lowered) to exclude.
        Returns: (func_names, param_names) as sets of lowercased names.
        """
        func_names = set()
        param_names = set()
        for stmt in body:
            if self._is_stmt_func_def(stmt, declared):
                target = stmt.get("target", {})
                tgt_name = target.get("name", "").lower()
                func_names.add(tgt_name)
                for idx in target.get("indices", []):
                    pname = idx.get("name", "").lower()
                    if pname:
                        param_names.add(pname)
        return func_names, param_names

    def _array_dim_size(self, dim_info, name: str) -> str:
        """Compute the size of a single dimension as a string expression."""
        if isinstance(dim_info, list) and len(dim_info) >= 2:
            lo = dim_info[0]
            hi = dim_info[1]
            if hi == ":" or hi == "*" or hi is None:
                return "1"
            if isinstance(hi, (int, str)) and str(hi).isdigit():
                return str(int(hi) - int(lo) + 1)
            elif isinstance(hi, str):
                return f"({hi} - {lo} + 1)"
            return str(hi)
        if isinstance(dim_info, list) and len(dim_info) == 1:
            val = dim_info[0]
            if isinstance(val, str) and val in (":", "*"):
                return "1"
            if isinstance(val, (int, str)):
                return str(val)
        return "1"

    def _compute_total_size(self, dims: list) -> int:
        """Compute the total number of elements from dimension info."""
        total = 1
        param_vals = getattr(self, '_param_values', {})
        for d in dims:
            if isinstance(d, list) and len(d) > 0:
                if len(d) >= 2 and d[1] not in (":", "*", None):
                    lo = self._resolve_dim_bound(d[0], param_vals)
                    hi = self._resolve_dim_bound(d[1], param_vals)
                    if lo[0] and hi[0]:
                        sz = hi[1] - lo[1] + 1
                    else:
                        sz = 1
                elif d[0] in (":", "*"):
                    sz = 1
                else:
                    resolved = self._resolve_dim_bound(d[0], param_vals)
                    sz = resolved[1] if resolved[0] else 1
                total *= sz
        return total

    def _fort_string_to_cpp(self, fort_str: str) -> str:
        """Convert a Fortran string literal (with single quotes) to a C++ string literal."""
        import re as _re
        inner = fort_str[1:-1]  # strip outer quotes
        # Handle doubled single quotes: '' → '
        inner = inner.replace("''", "'")
        # Escape backslashes
        inner = inner.replace("\\", "\\\\")
        # Escape double quotes
        inner = inner.replace('"', '\\"')
        return f'"{inner}"'

    def _c_type(self, fort_type: str) -> str:
        """Map Fortran type to C++ type, respecting int_width/real_width flags."""
        # Handle TYPE(name) → return the struct name
        if fort_type.upper().startswith("TYPE("):
            # Extract the type name from TYPE(name)
            import re
            m = re.match(r'TYPE\((\w+)\)', fort_type, re.IGNORECASE)
            if m:
                return m.group(1)
            return "f2c_integer"  # fallback
        # Handle CHARACTER*N (e.g., CHARACTER*4 → f2c::fstring<4>)
        if fort_type.upper().startswith("CHARACTER"):
            import re
            m = re.match(r'CHARACTER\*(\d+)', fort_type.upper())
            if m:
                return f"f2c::fstring<{m.group(1)}>"
            # CHARACTER*(*) or bare CHARACTER (no length spec)
            return FORTRAN_TO_C_TYPE.get("CHARACTER", "char")
        # With --real8, bare COMPLEX (no kind) is promoted to COMPLEX*16 by gfortran
        if self.real_width == 8 and fort_type == "COMPLEX":
            return FORTRAN_TO_C_TYPE.get("COMPLEX*16", "f2c_dcomplex")
        return FORTRAN_TO_C_TYPE.get(fort_type, "f2c_real")

    def _get_var_dim(self, name: str) -> list:
        """Return the declared dimensions for a variable name.
        Also checks _param_dims for parameters with assumed-size or
        explicit dimensions that are tracked separately from _declared_dims."""
        result = self._declared_dims.get(name.lower(), [])
        if not result:
            result = getattr(self, '_param_dims', {}).get(name.lower(), [])
        return result

    def _dim_lower_bound(self, dim_idx: int, name: str) -> int:
        """Extract the Fortran lower bound for dimension dim_idx of variable name.
        Returns 1 by default (standard Fortran 1-based indexing)."""
        dims = self._get_var_dim(name)
        if dim_idx < len(dims):
            d = dims[dim_idx]
            if isinstance(d, list) and len(d) >= 2:
                try:
                    return int(d[0])
                except (ValueError, TypeError):
                    pass
        return 1  # default Fortran lower bound

    def _is_ptr_based_array(self, name: str) -> bool:
        """Check if a variable is a pointer-based array (parameter or * dim).
        Pointer-based arrays are passed as raw pointers, not stack arrays.
        Cray pointer pointees are also pointer-based."""
        if name.lower() in self._pointee_map:
            return True
        dims = self._get_var_dim(name)
        if not dims:
            return False
        for d in dims:
            if isinstance(d, list) and len(d) > 0:
                val = d[0]
                if isinstance(val, str) and val in ("*", ":"):
                    return True
                if isinstance(val, str) and not val.lstrip('-').isdigit():
                    return True
                if len(d) >= 2:
                    hi = d[1]
                    if isinstance(hi, str) and hi in ("*", ":"):
                        return True
        return False

    # ── Assumed-shape dimension helpers ─────────────────────────
    _assumed_shape_params: dict = {}  # {pname_low: [shape_param_name_1, ...]}
                                      # Set during function/subroutine emission.
    _callee_assumed_shape_map: dict = {}  # {callee_name_low: [(param_idx, [shape_names]), ...]}
                                          # Set during generation prep.

    # Fortran character intrinsics handled inline by the codegen expression
    # layer (e.g. TRIM → str.trim().to_string()).  These are NOT external
    # function calls and must never reach _add_extern_forward_decl.
    _CHAR_INTRINSICS = frozenset({
        "TRIM", "ADJUSTL", "ADJUSTR", "LEN_TRIM", "SCAN", "VERIFY",
        "INDEX", "REPEAT",
    })

    @staticmethod
    def _is_assumed_shape_dim(dim) -> bool:
        """Check if a single dimension represents assumed-shape (:).
        Examples:
          [':']       → True (1D assumed-shape)
          [0, ':']    → True (assumed-shape with lower bound)
          [5]         → False (explicit size)
          [0, 3]      → False (explicit range)
        """
        if isinstance(dim, list) and len(dim) >= 1:
            if len(dim) == 1 and dim[0] == ':':
                return True
            if len(dim) == 2 and dim[1] == ':':
                return True
        return False

    def _get_assumed_shape_param_names(self, pname: str) -> list:
        """Get shape parameter names for an assumed-shape parameter.
        Returns list like ['_shape_a_1'] for a(:) or ['_shape_mat_1', '_shape_mat_2'] for mat(:,:)
        """
        pname_low = pname.lower()
        dims = self._get_var_dim(pname_low)
        if not dims:
            return []
        result = []
        for dim_idx, dim in enumerate(dims):
            if self._is_assumed_shape_dim(dim):
                result.append(f"_shape_{pname}_{dim_idx + 1}")
        return result

    def _compute_array_size_expr(self, var_name: str, dim_idx: int) -> str:
        """Compute size expression for dimension dim_idx of variable var_name.
        Returns a string expression for the size.
        For explicit dims: returns the size expression.
        For assumed-shape params of current function: returns the shape param name.
        """
        var_low = var_name.lower()
        dims = self._get_var_dim(var_low)
        if not dims or dim_idx >= len(dims):
            return "1"
        dim = dims[dim_idx]
        if self._is_assumed_shape_dim(dim):
            # If this variable is an assumed-shape param of the current function,
            # use its stored shape param name.
            if var_low in self._assumed_shape_params:
                sp = self._assumed_shape_params[var_low]
                if dim_idx < len(sp):
                    return sp[dim_idx]
            return "1"
        # Explicit dimension: compute size expression
        if isinstance(dim, list) and len(dim) >= 2:
            lo = dim[0]
            hi = dim[1]
            lo_s = str(lo).lower()
            hi_s = str(hi).lower()
            try:
                return str(int(hi) - int(lo) + 1)
            except (ValueError, TypeError):
                return f"({hi_s} - {lo_s} + 1)"
        if isinstance(dim, list) and len(dim) == 1:
            val = dim[0]
            try:
                return str(int(val))
            except (ValueError, TypeError):
                return str(val).lower()
        return "1"

    def _dim_stride_str(self, dim_info, name: str = "") -> str:
        """Return a string expression for the size of one Fortran dimension.
        Handles both numeric dimensions and parameter-based symbolic dimensions.
        For assumed-shape dims (:), uses the hidden shape parameter if available."""
        if isinstance(dim_info, list) and len(dim_info) >= 2:
            lo = dim_info[0]
            hi = dim_info[1]
            if hi == ":" or hi == "*" or hi is None:
                # For assumed-shape dims, try to use the shape param
                if name and hi == ":" and name.lower() in self._assumed_shape_params:
                    # Determine which dim index this is by scanning dims
                    all_dims = self._get_var_dim(name)
                    if all_dims:
                        dim_idx = all_dims.index(dim_info) if dim_info in all_dims else -1
                        if dim_idx >= 0:
                            sp = self._assumed_shape_params.get(name.lower(), [])
                            if dim_idx < len(sp):
                                return sp[dim_idx]
                return "1"
            lo_s = str(lo).lower()
            hi_s = str(hi).lower()
            try:
                return str(int(hi) - int(lo) + 1)
            except (ValueError, TypeError):
                return f"({hi_s} - {lo_s} + 1)"
        if isinstance(dim_info, list) and len(dim_info) == 1:
            val = dim_info[0]
            if val == "*" or val == ":":
                if name and val == ":" and name.lower() in self._assumed_shape_params:
                    sp = self._assumed_shape_params.get(name.lower(), [])
                    if sp:
                        return sp[0]
                return "1"
            s = str(val).lower()
            try:
                int(s)
                return s
            except ValueError:
                return s
            return "1"
        return "1"

    def _array_size_expr(self, dims: list) -> str:
        """Compute total element count expression from dimension info.
        dims: [["m"], ["n"]] or [[6]] or [["lo", "hi"]]
        Returns a string expression like "(m) * (n)" or "6".
        """
        parts = []
        for d in dims:
            if isinstance(d, list) and len(d) >= 1:
                if len(d) == 1:
                    # Simple upper bound: size = upper (Fortran is 1-based)
                    parts.append(f"({self._expr_str(d[0])})")
                elif len(d) >= 2 and d[1] not in (":", "*", None):
                    # Range [lo, hi]: size = hi - lo + 1
                    lo = self._expr_str(d[0])
                    hi = self._expr_str(d[1])
                    parts.append(f"({hi} - {lo} + 1)")
        if not parts:
            return "1"
        return " * ".join(parts)

    def _write_item_expr(self, node) -> str:
        """Convert a write/print io_list item to C++ expression string.
        Expands bare array identifiers to f2c::ido loops for pointer-based arrays
        or declared-dimension arrays."""
        # HOLLERITH literal in write context: output characters directly
        if isinstance(node, dict) and node.get("__type__") == "Literal" and node.get("lit_type") == "HOLLERITH":
            h_str = str(node.get("value", "0"))
            chars = CppGenerator._hollerith_to_chars(h_str)
            return f'"{chars}"'
        expr = self._expr_str(node)
        if isinstance(node, dict) and node.get("__type__") == "Identifier":
            iname = node.get("name", "").lower()
            safe_iname = _safe_ident(iname)
            dims = self._get_var_dim(iname)
            if dims:
                # Check for deferred-shape dims ([:]) — use .size() for std::vector
                is_deferred = any(
                    isinstance(d, list) and len(d) == 1 and d[0] == ":"
                    for d in dims
                )
                if is_deferred:
                    # std::vector has its own operator, overload in write.h — pass directly
                    if iname in self._vector_vars:
                        return safe_iname
                    size_expr = f"{safe_iname}.size()"
                    return f"f2c::ido(1, {size_expr}, [&](f2c_integer _f2c_fi) {{ return {safe_iname}[(_f2c_fi - 1)]; }})"
                # Pass arr_view / fixed-size C arrays directly — write.h iterates.
                # For pointer-based arrays (EQUIVALENCE aliases, Cray pointers,
                # deferred-shape non-vector), wrap in ido since write.h can't iterate
                # a bare pointer.
                _cxx_type = self._local_var_types.get(iname, "")
                _is_ptr = (_cxx_type.endswith("*") or iname in self._pointee_map
                           or iname in getattr(self, '_pointer_vars', set())
                           or iname in getattr(self, '_param_dims', {}))
                # EQUIVALENCE-expanded arrays: use ido with expanded size
                if iname in self._equiv_write_sizes:
                    size_expr = str(self._equiv_write_sizes[iname])
                    return f"f2c::ido(1, {size_expr}, [&](f2c_integer _f2c_fi) {{ return {safe_iname}[(_f2c_fi - 1)]; }})"
                if _is_ptr:
                    size_expr = self._array_size_expr(dims)
                    return f"f2c::ido(1, {size_expr}, [&](f2c_integer _f2c_fi) {{ return {safe_iname}[(_f2c_fi - 1)]; }})"
                return safe_iname
        # Handle array slice on member access: o%items(1:3)%value → f2c::ido loop
        if isinstance(node, dict) and node.get("__type__") == "MemberAccess":
            target = node.get("target", {})
            member = node.get("member", "")
            if isinstance(target, dict) and target.get("__type__") == "MemberArrayRef":
                indices = target.get("indices", [])
                if indices and isinstance(indices[0], list) and len(indices[0]) >= 2:
                    lo = indices[0][0]
                    hi = indices[0][1]
                    if lo is not None and hi is not None:
                        lo_str = self._expr_str(lo)
                        hi_str = self._expr_str(hi)
                        target_name = target.get("target_name", "")
                        arr_member = target.get("member", "")
                        return (f"f2c::ido({lo_str}, {hi_str}, [&](f2c_integer _f2c_fi) {{ "
                                f"return {target_name}.{arr_member}[(_f2c_fi - 1)].{member}; }})")
        # Handle ArrayRef with range indices (array section I/O)
        if isinstance(node, dict) and node.get("__type__") == "ArrayRef":
            name = node.get("name", "").lower()
            safe_name = _safe_ident(name)
            indices = node.get("indices", [])
            dims = self._get_var_dim(name)
            if dims and any(isinstance(idx, list) and len(idx) >= 2 for idx in indices):
                # Determine which dimensions have ranges
                range_dims = [i for i, idx in enumerate(indices)
                              if isinstance(idx, list) and len(idx) >= 2]
                if range_dims:
                    # Assign lambda parameter names: 'i', 'j', 'k', ... for each range dim
                    # in dimension order (0, 1, 2, ...)
                    range_params = {}
                    param_letter = ord('i')
                    for dim_idx in range_dims:
                        range_params[dim_idx] = f"_f2c_f{chr(param_letter)}"
                        param_letter += 1
                    # Build column-major offset expression using dim strides
                    idx_strs = []
                    for i, idx in enumerate(indices):
                        if idx is not None:
                            lb = self._dim_lower_bound(i, name)
                            if i in range_params:
                                idx_strs.append(f"({range_params[i]} - {lb})")
                            else:
                                idx_strs.append(f"({self._expr_str(idx)} - {lb})")
                    # Flatten to column-major (same logic as _expr_str)
                    _is_arr = ("arr<" in self._local_var_types.get(name, "") or "arr_view" in self._local_var_types.get(name, ""))
                    if _is_arr:
                        _adj_strs = []
                        for _ai in sorted(range_params.keys()):
                            _adj_strs.append(range_params[_ai])
                        for _aj, _idx in enumerate(indices):
                            if _aj not in range_params and _idx is not None:
                                _adj_strs.append(self._expr_str(_idx[0] if isinstance(_idx, list) else _idx))
                        if len(_adj_strs) == 1:
                            inner_expr = f"{safe_name}({_adj_strs[0]})"
                        else:
                            inner_expr = f"{safe_name}({', '.join(_adj_strs)})"
                    else:
                        if len(idx_strs) > 1:
                            flat_parts = []
                            stride_parts = []
                            for i, idx in enumerate(idx_strs):
                                if not stride_parts:
                                    flat_parts.append(f"({idx})")
                                else:
                                    stride_expr = " * ".join(stride_parts)
                                    flat_parts.append(f"({idx}) * ({stride_expr})")
                                if i < len(dims):
                                    sz_str = self._dim_stride_str(dims[i], name)
                                    if sz_str != "1":
                                        stride_parts.append(sz_str)
                            inner_expr = f"{safe_name}[{' + '.join(flat_parts)}]"
                        else:
                            inner_expr = f"{safe_name}[{idx_strs[0]}]"
                    # Build flattened f2c::ido for array sections.
                    # For multi-range (e.g. smat(1:2, 1:36)), compute total
                    # element count and use a single flat ido that indexes
                    # in column-major order (first dim varies fastest).
                    # This avoids nested f2c::ido which has runtime issues.
                    #
                    # For 2D arr with a single range: attempt row()/col() detection.
                    _vtype = self._local_var_types.get(name, "")
                    if _is_arr and len(dims) == 2 and len(range_dims) == 1:
                        # Row access: dim 0 is scalar, dim 1 is range
                        if range_dims[0] == 1:
                            _raw0 = indices[0]
                            if isinstance(_raw0, list) and len(_raw0) >= 2:
                                _row_safe_idx = self._expr_str(_raw0[0]) if _raw0[0] is not None else "1"
                            else:
                                _row_safe_idx = self._expr_str(_raw0)
                            _lb0 = self._dim_lower_bound(0, name)
                            _row_adj = self._fmt_1based(_row_safe_idx, _lb0, name)
                            return f"{safe_name}.row({_row_adj})"
                        # Column access: dim 0 is range, dim 1 is scalar
                        elif range_dims[0] == 0 and len(indices) > 1 and indices[1] is not None:
                            _raw1 = indices[1]
                            if isinstance(_raw1, list) and len(_raw1) >= 2:
                                _col_safe_idx = self._expr_str(_raw1[0]) if _raw1[0] is not None else "1"
                            else:
                                _col_safe_idx = self._expr_str(_raw1)
                            _lb1 = self._dim_lower_bound(1, name)
                            _col_adj = self._fmt_1based(_col_safe_idx, _lb1, name)
                            return f"{safe_name}.col({_col_adj})"
                    flat_param = "_f2c_fi"
                    total_elements = 1
                    range_sizes = []
                    range_strides = []  # stride per ido iteration for column-major
                    for dim_idx in range_dims:
                        idx_range = indices[dim_idx]
                        lo = idx_range[0]
                        hi = idx_range[1]
                        lo_val = self._expr_str(lo)
                        hi_val = self._expr_str(hi)
                        # Compute range size: hi - lo + 1
                        # Try numeric, fall back to expression
                        try:
                            sz = int(hi_val) - int(lo_val) + 1
                        except (ValueError, TypeError):
                            sz = f"({hi_val}) - ({lo_val}) + 1"
                        range_sizes.append(sz)
                    # Compute total elements (product of all range sizes)
                    total_elements = 1
                    for sz in range_sizes:
                        if isinstance(sz, int):
                            total_elements *= sz
                        else:
                            total_elements = None  # symbolic size
                    if total_elements is None:
                        total_str = " * ".join(str(s) if isinstance(s, int) else s for s in range_sizes)
                    else:
                        total_str = str(total_elements)
                    # Compute strides: stride[i] = product of sizes of dimensions 0..i-1
                    range_strides = []
                    accum = 1
                    for sz in range_sizes:
                        range_strides.append(accum)
                        if isinstance(sz, int):
                            accum *= sz
                        else:
                            accum = f"({accum}) * ({sz})" if isinstance(accum, int) else f"({accum}) * ({sz})"
                    # Build the column-major index expressions (0-based).
                    # For the first range dim (fastest varying): (param - 1) % size
                    # For subsequent: ((param - 1) / stride) % size
                    # Non-range dims: index - lb (standard _expr_str result).
                    range_idx_offset = 0
                    idx_exprs = []
                    for i, idx in enumerate(indices):
                        lb = self._dim_lower_bound(i, name)
                        if i in range_dims:
                            size_val = range_sizes[range_idx_offset]
                            # Compute the range-lower-bound offset: (range_lb - lb)
                            # so that flat index maps into the correct Fortran range,
                            # not starting from 1.
                            range_lb = indices[i][0]
                            range_lb_off = ""
                            if range_lb is not None:
                                range_lb_str = self._expr_str(range_lb)
                                if range_lb_str != str(lb):
                                    range_lb_off = f" + ({range_lb_str} - {lb})"
                            if len(range_dims) == 1:
                                # Single range: param is the Fortran index, subtract lb
                                idx_exprs.append(f"({flat_param} - {lb})")
                            elif range_idx_offset == 0:
                                idx_exprs.append(f"(({flat_param} - 1) % {size_val}){range_lb_off}")
                            else:
                                stride_val = range_strides[range_idx_offset]
                                idx_exprs.append(f"((({flat_param} - 1) / {stride_val}) % {size_val}){range_lb_off}")
                            range_idx_offset += 1
                        elif idx is not None:
                            idx_exprs.append(f"({self._expr_str(idx)} - {lb})")
                    # Flatten to column-major
                    if len(idx_exprs) > 1:
                        flat_parts = []
                        stride_parts = []
                        for i, idx in enumerate(idx_exprs):
                            if not stride_parts:
                                flat_parts.append(f"({idx})")
                            else:
                                stride_expr = " * ".join(stride_parts)
                                flat_parts.append(f"({idx}) * ({stride_expr})")
                            if i < len(dims):
                                sz_str = self._dim_stride_str(dims[i], name)
                                if sz_str != "1":
                                    stride_parts.append(sz_str)
                        inner_expr = f"{safe_name}[{' + '.join(flat_parts)}]"
                    else:
                        inner_expr = f"{safe_name}[{idx_exprs[0]}]"
                    # Generate single flat f2c::ido
                    if len(range_dims) == 1:
                        # Single range: use lo..hi (not total count)
                        dim_idx = range_dims[0]
                        idx_range = indices[dim_idx]
                        # For bare ':' ([null, null]), use the dimension's bounds
                        if idx_range[0] is None:
                            lo_str = str(self._dim_lower_bound(dim_idx, name))
                        else:
                            lo_str = self._expr_str(idx_range[0])
                        if idx_range[1] is None:
                            dim_sz = self._array_dim_size(dims[dim_idx], safe_name) if (dims and dim_idx < len(dims)) else "1"
                            lb = self._dim_lower_bound(dim_idx, name)
                            hi_str = f"({lb} + {dim_sz} - 1)"
                        else:
                            hi_str = self._expr_str(idx_range[1])
                        # Handle stride (triplet notation: lo:hi:stride)
                        if len(idx_range) >= 3:
                            stride_str = self._expr_str(idx_range[2])
                            result = f"f2c::ido({lo_str}, {hi_str}, {stride_str}, [&](f2c_integer {flat_param}) {{ return {inner_expr}; }})"
                        else:
                            result = f"f2c::ido({lo_str}, {hi_str}, [&](f2c_integer {flat_param}) {{ return {inner_expr}; }})"
                    else:
                        # Multi-range: use flat index 1..total
                        lo = indices[range_dims[0]][0]
                        lo_str = self._expr_str(lo)
                        result = f"f2c::ido({lo_str}, {total_str}, [&](f2c_integer {flat_param}) {{ return {inner_expr}; }})"
                    return result
        # Handle vector subscript: FunctionCall representing arr(vec_idx) where vec_idx is
        # an array variable (e.g., integer :: idx(3); a(idx) in a WRITE statement).
        if isinstance(node, dict) and node.get("__type__") == "FunctionCall":
            name = node.get("name", "").lower()
            safe_name = _safe_ident(name)
            args = node.get("args", [])
            arr_dims = self._get_var_dim(name)
            if arr_dims:
                # Check if any argument is an array variable (vector subscript)
                has_vector = False
                for arg in args:
                    if isinstance(arg, dict) and arg.get("__type__") == "Identifier":
                        if self._get_var_dim(arg.get("name", "").lower()):
                            has_vector = True
                            break
                if has_vector:
                    # Build inner index expression with indirection
                    idx_strs = []
                    vector_size = None
                    for i, arg in enumerate(args):
                        lb = self._dim_lower_bound(i, name)
                        if isinstance(arg, dict) and arg.get("__type__") == "Identifier":
                            aname = arg.get("name", "").lower()
                            adims = self._get_var_dim(aname)
                            if adims:
                                safe_aname = _safe_ident(aname)
                                idx_strs.append(f"({safe_aname}[_f2c_fi - 1] - {lb})")
                                if vector_size is None:
                                    vector_size = self._array_size_expr(adims)
                            else:
                                idx_strs.append(f"({self._expr_str(arg)} - {lb})")
                        else:
                            idx_strs.append(f"({self._expr_str(arg)} - {lb})")
                    # Flatten for column-major (multi-D support)
                    if len(idx_strs) > 1:
                        flat_parts = []
                        stride_parts = []
                        for i, idx in enumerate(idx_strs):
                            if not stride_parts:
                                flat_parts.append(f"({idx})")
                            else:
                                stride_expr = " * ".join(stride_parts)
                                flat_parts.append(f"({idx}) * ({stride_expr})")
                            if i < len(arr_dims):
                                sz_str = self._dim_stride_str(arr_dims[i], name)
                                if sz_str != "1":
                                    stride_parts.append(sz_str)
                        inner_expr = f"{safe_name}[{' + '.join(flat_parts)}]"
                    else:
                        inner_expr = f"{safe_name}[{idx_strs[0]}]"
                    return (f"f2c::ido(1, {vector_size}, "
                            f"[&](f2c_integer _f2c_fi) {{ return {inner_expr}; }})")
        return expr

    def _scan_array_refs(self, stmt: dict, result_set: set, char_set: set = None):
        """Recursively scan a statement for ArrayRef usages, adding variable names to result_set.
        If char_set is provided, ArrayRef with range indices (indicating substring) are added to it."""
        if not isinstance(stmt, dict):
            return
        if stmt.get("__type__") == "ArrayRef":
            name = stmt.get("name", "").lower()
            if name:
                result_set.add(name)
                # If any index is a range [lo, hi], it's a substring → CHARACTER
                if char_set is not None:
                    for idx in stmt.get("indices", []):
                        if isinstance(idx, list) and len(idx) >= 2:
                            char_set.add(name)
                            break
        # Recurse into nested structures
        for key, val in stmt.items():
            if key == "__type__":
                continue
            if isinstance(val, dict):
                self._scan_array_refs(val, result_set, char_set)
            elif isinstance(val, list):
                for item in val:
                    if isinstance(item, dict):
                        self._scan_array_refs(item, result_set, char_set)

    def _count_call_args(self, body: list, result: dict):
        """Count actual arguments at each call site to determine param counts."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") == "Call":
                callee = stmt.get("name", "").lower()
                nargs = len(stmt.get("args", []))
                if callee and (callee not in result or nargs > result[callee]):
                    result[callee] = nargs
            # Recurse into nested bodies — handles body, then_body, else_body, etc.
            for val in stmt.values():
                if isinstance(val, list):
                    self._count_call_args(val, result)
                elif isinstance(val, dict) and "body" in val:
                    body2 = val["body"]
                    self._count_call_args(body2 if isinstance(body2, list) else [], result)

    def _get_parent_declared_vars(self, parent: dict) -> dict:
        """Collect variable declarations from a parent UNIT (name -> (c_type, is_array, char_len))."""
        parent_vars = {}
        for stmt in parent.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                if vt in ("COMMON", "PARAMETER", ""):
                    continue
                kind = stmt.get("kind", 0)
                if kind:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn:
                            dim = vi.get("dimension", [])
                            char_len = vi.get("char_len", 0) or stmt.get("length", 0)
                            is_array = bool(dim)
                            ctype = self._c_type(vt) if vt else ""
                            if vt == "CHARACTER":
                                if char_len:
                                    ctype = f"f2c::fstring<{char_len}>"
                                else:
                                    ctype = "f2c::fstring<1>"
                            parent_vars[vn] = (ctype, is_array, char_len)
        return parent_vars

    def _get_parent_host_vars_for_contained(self, contained: dict, parent: dict) -> list:
        """Find which parent host variables are referenced in a contained subprogram.

        Returns list of (varname, ctype, is_array) tuples for parent variables
        that are used by the contained subprogram but not declared locally.
        """
        # Collect parent's local variable declarations
        parent_vars = self._get_parent_declared_vars(parent)

        # Collect parameter names and local declaration names of contained sub
        contained_param_names = set()
        for p in contained.get("params", []):
            pname = p.get("name", "").lower()
            if pname:
                contained_param_names.add(pname)
        contained_declared = set(contained_param_names)
        for stmt in contained.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn:
                            contained_declared.add(vn)

        # Scan body for references to parent vars
        referenced = set()
        self._collect_contained_refs(contained.get("body", []), referenced, contained_declared)

        # Intersect with parent vars
        result = []
        for vn in referenced:
            if vn in parent_vars:
                ctype, is_array, char_len = parent_vars[vn]
                result.append((vn, ctype, is_array))
        return result

    def _collect_contained_refs(self, body: list, refs: set, declared: set):
        """Collect all variable names referenced in a body (recursive)."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            self._collect_expr_refs(stmt, refs, declared)

    def _collect_expr_refs(self, node, refs: set, declared: set):
        """Recursively collect variable names from an expression tree."""
        if not isinstance(node, dict):
            return
        t = node.get("__type__", "")
        if t == "Identifier":
            n = node.get("name", "").lower()
            if n and n not in declared:
                refs.add(n)
        elif t == "ArrayRef":
            n = node.get("name", "").lower()
            if n and n not in declared:
                refs.add(n)
            for idx in node.get("indices", []):
                self._collect_expr_refs(idx, refs, declared)
        elif t == "BinaryOp":
            self._collect_expr_refs(node.get("left"), refs, declared)
            self._collect_expr_refs(node.get("right"), refs, declared)
        elif t == "UnaryOp":
            self._collect_expr_refs(node.get("operand"), refs, declared)
        elif t == "FunctionCall":
            n = node.get("name", "").lower()
            if n and n not in declared:
                refs.add(n)
            for a in node.get("args", []):
                self._collect_expr_refs(a, refs, declared)
        elif t == "SubstringRef":
            self._collect_expr_refs(node.get("target"), refs, declared)
        elif t == "Assignment":
            self._collect_expr_refs(node.get("target"), refs, declared)
            self._collect_expr_refs(node.get("value"), refs, declared)
        elif t == "Call":
            for a in node.get("args", []):
                self._collect_expr_refs(a, refs, declared)
        elif t == "DoLoop":
            for s in node.get("body", []):
                self._collect_expr_refs(s, refs, declared)
        elif t == "IfBlock":
            self._collect_expr_refs(node.get("condition"), refs, declared)
            for s in node.get("then_body", []):
                self._collect_expr_refs(s, refs, declared)
            for eb in node.get("else_if_blocks", []):
                for s in eb.get("body", []):
                    self._collect_expr_refs(s, refs, declared)
            for s in node.get("else_body", []):
                self._collect_expr_refs(s, refs, declared)
        elif "io_list" in t or t == "IoStatement" or "io_type" in node:
            for item in node.get("io_list", []):
                self._collect_expr_refs(item, refs, declared)

    def generate(self, parse_result: dict, analyze_result: dict) -> dict:
        """Generate C++ source files from parsed and analyzed AST."""
        files_output = []

        # Load analysis data
        self._elemental_funcs = set()
        global_syms = analyze_result.get("global_symbols", {})
        for f in global_syms.get("functions", []):
            if f.get("is_elemental"):
                self._elemental_funcs.add(f["name"].lower())
        for s in global_syms.get("subroutines", []):
            if s.get("is_elemental"):
                self._elemental_funcs.add(s["name"].lower())

        # Phase 0: Global pre-scan — collect subroutine/function names across ALL files
        # so that calls in one file can resolve subroutines defined in other files.
        self._global_subroutines = set()
        for _file_info in parse_result.get("files", []):
            for _unit in _file_info.get("units", []):
                _utype = _unit.get("__type__", "")
                _uname = _unit.get("name", "")
                if _utype in ("Subroutine", "Function") and _uname:
                    self._global_subroutines.add(_uname.upper())
                # Contained subprograms
                for _sub in _unit.get("contains", []):
                    _sname = _sub.get("name", "")
                    if _sname:
                        self._global_subroutines.add(_sname.upper())
                # Module-contained subprograms
                if _utype == "Module":
                    for _sub in _unit.get("contains", []):
                        _sname = _sub.get("name", "")
                        if _sname:
                            self._global_subroutines.add(_sname.upper())
                # Entry points (declared via ENTRY statement)
                for _entry in _unit.get("entries", []):
                    _ename = _entry.get("name", "")
                    if _ename:
                        self._global_subroutines.add(_ename.upper())

        # Phase 0.5: Global pre-scan — collect function return types across ALL files
        # so that calls in one file can resolve function return types defined in other files.
        self._global_func_ret_types = {}
        self._func_def_file = {}  # funcname.lower() → file_id
        self._file_id_to_header = {}  # file_id → header filename
        for _file_info in parse_result.get("files", []):
            _fid = _file_info["id"]
            _src_path = _file_info.get("source_path", _file_info.get("path", ""))
            self._file_id_to_header[_fid] = self._output_filename(_src_path, ".h")
            for _unit in _file_info.get("units", []):
                _utype = _unit.get("__type__", "")
                _uname = _unit.get("name", "")
                if _utype in ("Subroutine", "Function") and _uname:
                    self._func_def_file[_uname.lower()] = _fid
                # Track ENTRY point names for cross-file #include resolution
                # (without this, generator falls back to inline extern declarations)
                for _entry in _unit.get("entries", []):
                    _ename = _entry.get("name", "")
                    if _ename:
                        self._func_def_file[_ename.lower()] = _fid
                # Track contained subprograms for cross-file #include resolution
                for _sub in _unit.get("contains", []):
                    _sname = _sub.get("name", "")
                    if _sname:
                        self._func_def_file[_sname.lower()] = _fid
                if _utype == "Function" and _uname:
                    _rt = _unit.get("return_type", "")
                    if not _rt:
                        _rt = _scan_function_body_return_type(_unit, _uname)
                    if not _rt:
                        _first = _uname[0].lower() if _uname else ''
                        _rt = "INTEGER" if _first in 'ijklmn' else "REAL"
                    _c_rt = self._c_type(_rt)
                    self._global_func_ret_types[_uname.lower()] = _c_rt
                    if _rt.upper().startswith("CHARACTER") and "*" in _rt:
                        self._char_star_returns.add(_uname.lower())
                    # ENTRY points inherit the parent function's return type
                    for _entry in _unit.get("entries", []):
                        _ename = _entry.get("name", "").lower()
                        if _ename:
                            self._global_func_ret_types[_ename] = _c_rt

        # Phase 0.75: Global pre-scan — collect module procedure names across ALL files
        # so that _abi_name() can resolve module-qualified symbols (F2C_ABI_MODULE)
        # even when the calling file doesn't contain the module definition.
        self._global_module_proc_map: dict[str, str] = {}
        for _file_info in parse_result.get("files", []):
            for _unit in _file_info.get("units", []):
                if _unit.get("__type__") == "Module":
                    _mod_name = _unit.get("name", "").lower()
                    for _sub in _unit.get("contains", []):
                        _sname = _sub.get("name", "").lower()
                        if _sname:
                            self._global_module_proc_map[_sname] = _mod_name

        # Store parse_result on instance for access from _emit_call et al.
        self._parse_result = parse_result

        # Phase 0.8: Global pre-scan — collect CHARACTER*(*) parameter info across ALL files
        # so that calls in one file can correctly emit hidden f2c_len arguments for
        # subroutines/functions defined in other files.
        for _file_info in parse_result.get("files", []):
            for _unit in _file_info.get("units", []):
                if _unit.get("__type__") in ("Subroutine", "Function"):
                    self._prescan_char_star_params(_unit)
                for _sub in _unit.get("contains", []):
                    if _sub.get("__type__") in ("Subroutine", "Function"):
                        self._prescan_char_star_params(_sub)
                if _unit.get("__type__") == "Module":
                    for _sub in _unit.get("contains", []):
                        if _sub.get("__type__") in ("Subroutine", "Function"):
                            self._prescan_char_star_params(_sub)

        # Pre-initialize accumulated COMMON block sizes (merged across ALL files).
        self._accumulated_common_sizes: dict[str, int] = {}

        for file_info in parse_result.get("files", []):
            file_id = file_info["id"]
            source_path = file_info.get("source_path", file_info.get("path", ""))
            self._current_file_id = file_id

            self.output_lines = []
            self.indent_level = 0
            self._emit_header_comment(source_path)

            # Parse error — use fallback scanning of source file
            is_error = file_info.get("status") == "error"
            if is_error:
                self._fallback_for_error_file(file_info, source_path)
                cpp_source = "\n".join(self.output_lines)
                header_source = self._generate_header(file_info, analyze_result)
                cpp_filename = self._output_filename(source_path, ".cpp")
                hdr_filename = self._output_filename(source_path, ".h")
                files_output.append({
                    "file": cpp_filename, "header": hdr_filename,
                    "cpp_source": cpp_source, "header_source": header_source,
                })
                self._current_file_id = ""
                continue

            # Pre-scan: collect all subroutine/function names and return types.
            # Initialize from the global set so cross-file subroutines & return types are known.
            self._known_subroutines = set(self._global_subroutines)
            self._func_ret_types = dict(self._global_func_ret_types)
            self._stmt_funcs = {}  # statement functions are file-local in Fortran
            units = file_info.get("units", [])
            self._file_units = units  # Store for _get_shape_args_for_call
            file_local_subs = set()  # subs defined in THIS file
            self._file_local_subs = file_local_subs
            for unit in units:
                utype = unit.get("__type__", "")
                uname = unit.get("name", "")
                if utype in ("Subroutine", "Function") and uname:
                    self._known_subroutines.add(uname.upper())
                    file_local_subs.add(uname.upper())
                    if utype == "Function":
                        rt = unit.get("return_type", "")
                        if not rt:
                            rt = _scan_function_body_return_type(unit, uname)
                        if not rt:
                            first = uname[0].lower() if uname else ''
                            rt = "INTEGER" if first in 'ijklmn' else "REAL"
                        self._func_ret_types[uname.lower()] = self._c_type(rt)
                        if rt.upper().startswith("CHARACTER") and "*" in rt:
                            self._char_star_returns.add(uname.lower())
                    # Pre-scan params for CHARACTER*(*) declarations
                    self._prescan_char_star_params(unit)
                    # Also register contained subprograms
                    for sub in unit.get("contains", []):
                        sname = sub.get("name", "")
                        if sname:
                            self._known_subroutines.add(sname.upper())
                            if sub.get("__type__") == "Function":
                                rt = sub.get("return_type", "")
                                if not rt:
                                    rt = _scan_function_body_return_type(sub, sname)
                                if not rt:
                                    first = sname[0].lower() if sname else ''
                                    rt = "INTEGER" if first in 'ijklmn' else "REAL"
                                self._func_ret_types[sname.lower()] = self._c_type(rt)
                                if rt.upper().startswith("CHARACTER") and "*" in rt:
                                    self._char_star_returns.add(sname.lower())
                            self._prescan_char_star_params(sub)
                # Also scan module-contained subprograms
                if utype == "Module":
                    for sub in unit.get("contains", []):
                        sname = sub.get("name", "")
                        if sname:
                            self._known_subroutines.add(sname.upper())
                            file_local_subs.add(sname.upper())
                            if sub.get("__type__") == "Function":
                                rt = sub.get("return_type", "")
                                if not rt:
                                    rt = _scan_function_body_return_type(sub, sname)
                                if not rt:
                                    first = sname[0].lower() if sname else ''
                                    rt = "INTEGER" if first in 'ijklmn' else "REAL"
                                self._func_ret_types[sname.lower()] = self._c_type(rt)
                                if rt.upper().startswith("CHARACTER") and "*" in rt:
                                    self._char_star_returns.add(sname.lower())
                            self._prescan_char_star_params(sub)

            # Build file-level module variable names so program units know
            # which names refer to module-level variables (not local implicits).
            self._module_var_names = set()
            self._module_var_types = {}  # name.lower() -> (c_type, is_parameter)
            self._interface_map = {}  # generic_name.upper() -> [specific_procedure_names]
            self._derived_type_names = set()  # lowercase derived type names
            self._derived_type_defs = {}  # name.lower() -> TypeDeclaration/StructureDeclaration dict
            for unit in units:
                # Collect derived type definitions (TYPE and DEC STRUCTURE)
                for stmt in unit.get("body", []):
                    if isinstance(stmt, dict) and stmt.get("__type__") in ("TypeDeclaration", "StructureDeclaration"):
                        tn = stmt.get("name", "").lower()
                        if tn:
                            self._derived_type_names.add(tn)
                            self._derived_type_defs[tn] = stmt
                if unit.get("__type__") == "Module":
                    # Extract interface blocks
                    for stmt in unit.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "InterfaceBlock":
                            gen_name = stmt.get("name", "")
                            procs = stmt.get("procedures", [])
                            if gen_name:
                                self._interface_map[gen_name.upper()] = procs
                    for stmt in unit.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                            vt = stmt.get("var_type", "")
                            for vi in stmt.get("variables", []):
                                if isinstance(vi, dict):
                                    vn = vi.get("name", "").lower()
                                    if vn:
                                        self._module_var_names.add(vn)
                                        is_param = (vt == "PARAMETER")
                                        # Determine C type
                                        vi_type = vi.get("var_type", "") or vt
                                        if vi_type in ("", "PARAMETER", "INTEGER"):
                                            c_type = "f2c_integer"
                                        elif vi_type in ("REAL", "DOUBLE PRECISION", "DOUBLE"):
                                            c_type = self._c_type("REAL")
                                        elif vi_type == "LOGICAL":
                                            c_type = "f2c_logical"
                                        elif vi_type == "CHARACTER":
                                            c_type = "f2c_string"
                                        else:
                                            c_type = self._c_type(vi_type) if vi_type else "f2c_integer"
                                        self._module_var_types[vn] = (c_type, is_param)

            # Build module procedure map: procname.lower() → module_name.lower()
            # Seed from global map so calls across files resolve module-qualified names.
            self._module_proc_map = dict(self._global_module_proc_map)
            for unit in units:
                if unit.get("__type__") == "Module":
                    mod_name = unit.get("name", "").lower()
                    for sub in unit.get("contains", []):
                        sname = sub.get("name", "").lower()
                        if sname:
                            self._module_proc_map[sname] = mod_name

            # Build USE rename map: local_alias -> original_module_name
            # Scan all non-Module units for UseStmt nodes in their bodies
            self._use_rename_map = {}  # local_alias.lower() -> original_name.lower()
            self._use_call_rename_map = {}  # local_alias.upper() -> original_name.upper()
            for unit in units:
                if unit.get("__type__") in ("Program", "Subroutine", "Function"):
                    body = unit.get("body", [])
                    for stmt in body:
                        if isinstance(stmt, dict) and stmt.get("__type__") == "UseStmt":
                            for pair in stmt.get("rename_pairs", []):
                                if len(pair) >= 2 and pair[0] != pair[1]:
                                    local_name = pair[0].lower()
                                    orig_name = pair[1].lower()
                                    self._use_rename_map[local_name] = orig_name
                                    self._use_call_rename_map[local_name.upper()] = orig_name.upper()
                                    # Also add the local alias to module_var_names so it's recognized
                                    # as a module-level symbol (not a local implicit)
                                    if orig_name in self._module_var_names:
                                        self._module_var_names.add(local_name)
                                        if orig_name in self._module_var_types:
                                            self._module_var_types[local_name] = self._module_var_types[orig_name]

            # Build COMMON block info early (needed for includes)
            self._build_common_block_info(units)

            # Note: parent host variables for contained subprograms are no longer
            # pre-computed here because contained subprograms are now emitted as
            # lambdas with [&] capture — host variables are automatically accessible.

            hdr_name = self._output_filename(source_path, ".h")

            # Pre-scan: collect headers for cross-file subroutines called from this file.
            # Also scan FunctionCall nodes (EXTERNAL may cause parser to emit FunctionCall
            # instead of IoStatement, e.g. EXTERNAL WRITE + WRITE(OUT,110)...).
            _cf_headers = set()
            _current_file_id = parse_result.get("current_file_id", "")
            for _unit in units:
                for _s in _unit.get("body", []):
                    if isinstance(_s, dict) and _s.get("__type__") in ("Call", "FunctionCall"):
                        _callee = _s.get("name", "").lower()
                        if _callee and _callee.upper() in self._global_subroutines:
                            _fid = self._func_def_file.get(_callee)
                            if _fid and _fid != _current_file_id:
                                _hdr = self._file_id_to_header.get(_fid)
                                if _hdr:
                                    _cf_headers.add(_hdr)
            self._emit_includes(hdr_name, _cf_headers)

            # Build file-level data_map by scanning all units for DataStmt
            # (used for COMMON variable DATA initialization and also passed to units)
            file_data_map = self._build_data_map(units)
            self._file_data_map = file_data_map

            # Emit COMMON block variables at FILE SCOPE so all functions
            # in this translation unit share the same instance.
            self._emit_common_scope_vars(units, data_map=file_data_map)

            # Emit file-scope static flag for COMMON block DATA initialization.
            # Use a single shared flag instead of per-function flags so that
            # COMMON block data is initialized exactly once, matching Fortran's
            # program-wide DATA initialization semantics.
            _has_common_data = False
            if getattr(self, '_common_block_info', None) and file_data_map:
                # Collect all COMMON variable names from all units
                _common_vars = set()
                for _unit in units:
                    for _stmt in _unit.get("body", []):
                        if isinstance(_stmt, dict) and _stmt.get("var_type") == "COMMON":
                            for _vi in _stmt.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    if _vn:
                                        _common_vars.add(_vn)
                # Also collect all EQUIVALENCE aliases of COMMON variables
                _common_equiv_aliases = set()
                for _unit in units:
                    _body = _unit.get("body", [])
                    _eq_map = self._collect_equivalence_info(_body, _common_vars)
                    for _aname, (_bname, _bindices, _aindices) in _eq_map.items():
                        if _bname in _common_vars:
                            _common_equiv_aliases.add(_aname)
                # Check if any COMMON variable or its equiv alias has DATA
                for _vn in _common_vars | _common_equiv_aliases:
                    if _vn in file_data_map:
                        _has_common_data = True
                        break
            if _has_common_data:
                self._emit("static bool _f2c_comdata_init = false;")
                self._emit()

            # Emit forward declarations for all subroutines/functions
            # so they can be called before their definitions.
            # First, collect all call sites to determine actual param counts
            call_arg_counts: dict[str, int] = {}
            self._call_arg_counts = call_arg_counts  # store for later use in _emit_subroutine
            self._subroutine_params: dict[str, list] = {}  # for _emit_call arg ordering
            for unit in units:
                self._count_call_args(unit.get("body", []), call_arg_counts)
                # Also count call args in contained subprograms
                if unit.get("__type__") in ("Module", "Subroutine", "Function"):
                    for sub in unit.get("contains", []):
                        self._count_call_args(sub.get("body", []), call_arg_counts)
            for unit in units:
                utype = unit.get("__type__", "")
                uname = unit.get("name", "")
                if utype == "Subroutine":
                    params = unit.get("params", [])
                    self._subroutine_params[uname.lower()] = params
                    # Extract parameter types from body declarations
                    param_type_map: dict[str, str] = {}
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    for stmt in unit.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                            vt = stmt.get("var_type", "")
                            kind = stmt.get("kind", 0)
                            mapped = _kind_map.get(vt, {}).get(kind)
                            if mapped:
                                vt = mapped
                            # Check for OPTIONAL attribute
                            is_optional_decl = "OPTIONAL" in stmt.get("attributes", [])
                            if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                                for vi in stmt.get("variables", []):
                                    if isinstance(vi, dict):
                                        vn = vi.get("name", "").lower()
                                        # Check if variable is a subroutine parameter
                                        for pi, p in enumerate(params):
                                            if p.get("name", "").lower() == vn and p.get("type") != "alt_return":
                                                # Include character length in type for proper mismatch detection
                                                _vt_full = vt
                                                if vt == "CHARACTER":
                                                    _cl = stmt.get("length", 0)
                                                    if _cl > 0:
                                                        _vt_full = f"CHARACTER*{_cl}"
                                                cpp_type = self._c_type(_vt_full)
                                                self._subroutine_decl_types.setdefault(uname.lower(), {})[pi] = cpp_type
                                                if is_optional_decl:
                                                    p["is_optional"] = True
                                                break
                    # Register entry points
                    for entry in unit.get("entries", []):
                        ename = entry.get("name", "")
                        if ename:
                            self._known_subroutines.add(ename.upper())
                            ep = entry.get("params", [])
                            self._subroutine_params[ename.lower()] = ep
                    # Also register entry points embedded as Subroutine nodes in Function body
                    if utype == "Function":
                        for stmt in unit.get("body", []):
                            if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                                ename = stmt.get("name", "")
                                if ename:
                                    self._known_subroutines.add(ename.upper())
                                    ep = stmt.get("params", [])
                                    self._subroutine_params[ename.lower()] = ep
                    alt_returns = unit.get("alternate_returns", 0)
                    # Use actual call arg count if larger than declared params
                    actual_param_count = len(params)
                    for p in params:
                        if p.get("type") == "alt_return":
                            actual_param_count -= 1
                    uname_lower = uname.lower()
                    if uname_lower in call_arg_counts:
                        actual_param_count = max(actual_param_count, call_arg_counts[uname_lower])
                    param_strs = []
                    alt_count = 0
                    p_idx = 0
                    hidden_fwd_params = []
                    for p in params:
                        if p.get("type") == "alt_return":
                            alt_count += 1
                            # Alt-return uses RAX return value, not hidden int* params
                        else:
                            p_idx += 1
                            pname = p.get("name", "x")
                            param_strs.append(f"void* _p_{pname}")
                            # Check for CHARACTER*(*) param
                            for _s in unit.get("body", []):
                                if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                                    for _vi in _s.get("variables", []):
                                        if isinstance(_vi, dict) and _vi.get("name", "").lower() == pname.lower():
                                            _cl = _vi.get("char_len", 0) or _s.get("length", 0)
                                            # Only add hidden len for assumed-length (*), not bare CHARACTER (CHARACTER*1 implied)
                                            if _cl < 0:
                                                hidden_fwd_params.append(f"f2c_len _f2c_len_{pname}")
                    # Add extra params if calls pass more args than declared
                    while p_idx + alt_count < actual_param_count:
                        p_idx += 1
                        param_strs.append(f"void* _p_extra_{p_idx}")
                    fwd_params = ", ".join(param_strs + hidden_fwd_params)
                    fwd_ret = "f2c_integer" if alt_count > 0 else "void"
                    self._emit(f"{fwd_ret} {self._abi_name(uname)}({fwd_params});")
                elif utype == "Function":
                    # Register params for padding logic (fewer call args than declared)
                    fparams = unit.get("params", [])
                    self._subroutine_params[uname.lower()] = fparams
                    # Collect for emission after extern "C" block
                    if not hasattr(self, '_func_fwd_decls'):
                        self._func_fwd_decls = []
                    fwd_ps = []
                    for p in fparams:
                        if p.get("type") == "alt_return":
                            continue
                        pname = p.get("name", "x")
                        ptype = self._get_implicit_type(unit, pname)
                        fwd_ps.append(f"{ptype} {pname}")
                    fwd_pstr = ", ".join(fwd_ps)
                    ret_type = unit.get("return_type", "")
                    if not ret_type:
                        ret_type = _scan_function_body_return_type(unit, uname)
                    if not ret_type:
                        first = uname[0].lower() if uname else ''
                        ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
                    c_ret = self._c_type(ret_type)
                    # Handle CHARACTER*N return for forward decls
                    char_ret_len = 0
                    if ret_type.upper().startswith("CHARACTER"):
                        import re as _re
                        m = _re.match(r'CHARACTER\*\(?\*\)?', ret_type.upper())
                        if m:
                            # CHARACTER*(*) assumed-length: ABI entry returns void
                            # Skip forward decl — handled externally
                            c_ret = None
                        else:
                            m2 = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                            if m2:
                                c_ret = f"f2c::fstring<{m2.group(1)}>"
                            else:
                                c_ret = "char"
                    if c_ret is not None:
                        # Skip forward declaration for non-module functions:
                        # the header already provides an inline C++ wrapper,
                        # and a duplicate declaration causes return-type conflicts.
                        if not uname.lower() in self._module_proc_map:
                            pass
                        else:
                            self._func_fwd_decls.append(f"{c_ret} {self._mangle_name(uname)}({fwd_pstr});")
            # Forward declarations for module-contained subprograms only
            # (subroutine/function contained subprograms are now lambdas)
            for unit in units:
                if unit.get("__type__") in ("Module",):
                    for sub in unit.get("contains", []):
                        stype = sub.get("__type__")
                        sname = sub.get("name", "")
                        if not sname:
                            continue
                        if stype == "Subroutine":
                            params = sub.get("params", [])
                            self._subroutine_params[sname.lower()] = params
                            # Extract parameter types from body declarations
                            _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                         "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                         "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                         "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                            for stmt in sub.get("body", []):
                                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                                    vt = stmt.get("var_type", "")
                                    kind = stmt.get("kind", 0)
                                    mapped = _kind_map.get(vt, {}).get(kind)
                                    if mapped:
                                        vt = mapped
                                    is_optional_decl = "OPTIONAL" in stmt.get("attributes", [])
                                    if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                                        for vi in stmt.get("variables", []):
                                            if isinstance(vi, dict):
                                                vn = vi.get("name", "").lower()
                                                for pi, p in enumerate(params):
                                                    if p.get("name", "").lower() == vn and p.get("type") != "alt_return":
                                                        # Include character length in type for proper mismatch detection
                                                        _vt_full = vt
                                                        if vt == "CHARACTER":
                                                            _cl = stmt.get("length", 0)
                                                            if _cl > 0:
                                                                _vt_full = f"CHARACTER*{_cl}"
                                                        cpp_type = self._c_type(_vt_full)
                                                        self._subroutine_decl_types.setdefault(sname.lower(), {})[pi] = cpp_type
                                                        if is_optional_decl:
                                                            p["is_optional"] = True
                                                        break
                            alt_returns = sub.get("alternate_returns", 0)
                            actual_param_count = len(params)
                            for p in params:
                                if p.get("type") == "alt_return":
                                    actual_param_count -= 1
                            sname_lower = sname.lower()
                            if sname_lower in call_arg_counts:
                                actual_param_count = max(actual_param_count, call_arg_counts[sname_lower])
                            param_strs = []
                            alt_count = 0
                            p_idx = 0
                            # Collect dimension info from body declarations for assumed-shape detection
                            _fwd_param_dims: dict[str, list] = {}
                            for _s in sub.get("body", []):
                                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                                    for _vi in _s.get("variables", []):
                                        if isinstance(_vi, dict):
                                            _vn = _vi.get("name", "").lower()
                                            _dd = _vi.get("dimension", [])
                                            if _vn and _dd:
                                                _fwd_param_dims[_vn] = _dd
                            for p in params:
                                if p.get("type") == "alt_return":
                                    alt_count += 1
                                    # Alt-return uses RAX return value
                                else:
                                    p_idx += 1
                                    pname = p.get('name', 'x')
                                    param_strs.append(f"void* _p_{pname}")
                                    # Add shape params for assumed-shape dimensions
                                    pname_low = pname.lower()
                                    pdims = _fwd_param_dims.get(pname_low, [])
                                    for di, d in enumerate(pdims):
                                        if self._is_assumed_shape_dim(d):
                                            param_strs.append(f"f2c_integer _shape_{pname}_{di + 1}")
                            while p_idx + alt_count < actual_param_count:
                                p_idx += 1
                                param_strs.append(f"void* _p_extra_{p_idx}")
                            fwd_params = ", ".join(param_strs)
                            # Forward declaration is omitted here because .h is included
                            # in .cpp and already provides the declaration.
                        elif stype == "Function":
                            if not hasattr(self, '_func_fwd_decls'):
                                self._func_fwd_decls = []
                            # Skip ELEMENTAL functions — they are called via ABI entry directly
                            if sub.get("is_elemental", False) or sname.lower() in self._elemental_funcs:
                                continue
                            fparams = sub.get("params", [])
                            # Register function params for generic interface resolution
                            self._subroutine_params[sname.lower()] = fparams
                            # Extract parameter types from body declarations
                            _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                         "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                         "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                         "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                            for stmt in sub.get("body", []):
                                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                                    vt = stmt.get("var_type", "")
                                    kind = stmt.get("kind", 0)
                                    mapped = _kind_map.get(vt, {}).get(kind)
                                    if mapped:
                                        vt = mapped
                                    if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                                        for vi in stmt.get("variables", []):
                                            if isinstance(vi, dict):
                                                vn = vi.get("name", "").lower()
                                                for pi, p in enumerate(fparams):
                                                    if p.get("name", "").lower() == vn and p.get("type") != "alt_return":
                                                        # Include character length in type for proper mismatch detection
                                                        _vt_full = vt
                                                        if vt == "CHARACTER":
                                                            _cl = stmt.get("length", 0)
                                                            if _cl > 0:
                                                                _vt_full = f"CHARACTER*{_cl}"
                                                        cpp_type = self._c_type(_vt_full)
                                                        self._subroutine_decl_types.setdefault(sname.lower(), {})[pi] = cpp_type
                                                        break
                            fwd_ps = []
                            for p in fparams:
                                if p.get("type") == "alt_return":
                                    continue
                                pname = p.get("name", "x")
                                ptype = self._get_implicit_type(sub, pname)
                                fwd_ps.append(f"{ptype} {pname}")
                            fwd_pstr = ", ".join(fwd_ps)
                            ret_type = sub.get("return_type", "")
                            # If return_type is empty, try to infer from result variable declaration
                            if not ret_type:
                                ret_type = _scan_function_body_return_type(sub, sname)
                            if not ret_type:
                                ret_type = "REAL"
                            c_ret = self._c_type(ret_type)
                            if ret_type.upper().startswith("CHARACTER"):
                                import re as _re
                                m = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                                if m:
                                    c_ret = f"f2c::fstring<{m.group(1)}>"
                                else:
                                    c_ret = "char"
                            self._func_fwd_decls.append(f"{c_ret} {self._abi_name(sname)}({fwd_pstr});")
            # Forward declarations for entry points
            for unit in units:
                utype = unit.get("__type__", "")
                for entry in unit.get("entries", []):
                    ename = entry.get("name", "")
                    if not ename:
                        continue
                    eparams = entry.get("params", [])
                    # Determine return type: Function entries use the function return type,
                    # Subroutine entries use void
                    if utype == "Function":
                        _e_ret_type = unit.get("return_type", "")
                        # Check for per-entry explicit type declaration in parent body
                        _e_entry_explicit = ""
                        for _s in unit.get("body", []):
                            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                                _vt = _s.get("var_type", "")
                                if _vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA"):
                                    continue
                                for _vi in _s.get("variables", []):
                                    if isinstance(_vi, dict) and _vi.get("name", "").lower() == ename.lower():
                                        _e_entry_explicit = _vt
                                        break
                        if _e_entry_explicit:
                            _e_ret_type = _e_entry_explicit
                        if not _e_ret_type:
                            _e_ret_type = "INTEGER" if ename and ename[0].lower() in 'ijklmn' else "REAL"
                        _e_c_ret = self._c_type(_e_ret_type)
                        if _e_ret_type.upper().startswith("CHARACTER"):
                            import re as _re
                            _m = _re.match(r'CHARACTER\*(\d+)', _e_ret_type.upper())
                            if _m:
                                _e_c_ret = f"f2c::fstring<{_m.group(1)}>"
                            else:
                                _e_c_ret = "char"
                    else:
                        # Subroutine ENTRY points may be called as functions
                        # (e.g., I = FACSF(UNIVC) in ffread.f).  Use f2c_integer
                        # as the default return type to support both subroutine
                        # and function calling conventions.
                        _e_c_ret = "f2c_integer"
                    # Register the return type so EXTERNAL processing can find it
                    self._func_ret_types[ename.lower()] = _e_c_ret
                    has_params = bool(eparams and any(p.get("type") != "alt_return" for p in eparams))
                    if not has_params:
                        self._emit(f"{_e_c_ret} {self._abi_name(ename)}();")
                        continue
                    ealt_returns = entry.get("alternate_returns", 0)
                    e_actual_count = len(eparams)
                    for p in eparams:
                        if p.get("type") == "alt_return":
                            e_actual_count -= 1
                    ename_lower = ename.lower()
                    if ename_lower in call_arg_counts:
                        e_actual_count = max(e_actual_count, call_arg_counts[ename_lower])
                    eparam_strs = []
                    e_alt_count = 0
                    e_p_idx = 0
                    for p in eparams:
                        if p.get("type") == "alt_return":
                            e_alt_count += 1
                            # Alt-return uses RAX return value
                        else:
                            e_p_idx += 1
                            eparam_strs.append(f"void* _p_{p.get('name', 'x')}")
                    while e_p_idx + e_alt_count < e_actual_count:
                        e_p_idx += 1
                        eparam_strs.append(f"void* _p_extra_{e_p_idx}")
                    e_fwd_params = ", ".join(eparam_strs)
                    _e_fwd_ret = "f2c_integer" if (_e_c_ret == "void" and ealt_returns > 0) else _e_c_ret
                    self._emit(f"{_e_fwd_ret} {self._abi_name(ename)}({e_fwd_params});")
            # Forward declarations for entry Subroutine nodes inside Function body
            for unit in units:
                if unit.get("__type__") == "Function":
                    _f_uname = unit.get("name", "unknown")
                    # Determine return type for function entries
                    _f_ret_type = unit.get("return_type", "")
                    if not _f_ret_type:
                        _f_ret_type = _scan_function_body_return_type(unit, _f_uname)
                    if not _f_ret_type:
                        _f_ret_type = "REAL"
                    _f_c_ret = self._c_type(_f_ret_type)
                    if _f_ret_type.upper().startswith("CHARACTER"):
                        import re as _re
                        _m = _re.match(r'CHARACTER\*(\d+)', _f_ret_type.upper())
                        if _m:
                            _f_c_ret = f"f2c::fstring<{_m.group(1)}>"
                        else:
                            _f_c_ret = "char"
                    # Build parent explicit type maps
                    _f_parent_types = {}  # varname → char_len for CHARACTER detection
                    _f_parent_ret_types = {}  # varname → fort_type for per-entry return types
                    for _s in unit.get("body", []):
                        if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                            vt = _s.get("var_type", "")
                            if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA", ""):
                                continue
                            _decl_cl = _s.get("length", 0)
                            for _vi in _s.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    if _vn:
                                        _cl = _vi.get("char_len", _decl_cl)
                                        if vt == "CHARACTER":
                                            _f_parent_types[_vn] = _cl
                                        _f_parent_ret_types[_vn] = vt
                    for stmt in unit.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                            ename = stmt.get("name", "")
                            if not ename:
                                continue
                            _e_ret = _f_c_ret
                            if ename.lower() in _f_parent_ret_types:
                                _ft = _f_parent_ret_types[ename.lower()]
                                if _ft not in ("", "IMPLICIT", "SAVE"):
                                    if _ft == "CHARACTER":
                                        _cl = _f_parent_types.get(ename.lower(), 0)
                                        _e_ret = f"f2c::fstring<{max(_cl, 1)}>" if _cl > 0 else "char"
                                    else:
                                        _e_ret = self._c_type(_ft)
                            # Register entry point as a known subroutine for this file
                            self._known_subroutines.add(ename.upper())
                            self._func_ret_types[ename.lower()] = _e_ret
                            eparams = stmt.get("params", [])
                            has_params = bool(eparams and any(p.get("type") != "alt_return" for p in eparams))
                            if not has_params:
                                self._emit(f"{_e_ret} {self._abi_name(ename)}();")
                                continue
                            eparam_strs = [f"void* _p_{p.get('name', 'x')}" for p in eparams]
                            e_hidden = []
                            for _pe in eparams:
                                _pn = _pe.get("name", "").lower()
                                if _pn in _f_parent_types and _f_parent_types[_pn] <= 0:
                                    e_hidden.append(f"f2c_len _f2c_len_{_pn}")
                            e_fwd_params = ", ".join(eparam_strs + e_hidden) if (eparam_strs or e_hidden) else ""
                            self._emit(f"{_e_ret} {self._abi_name(ename)}({e_fwd_params});")

            # Cross-file subroutine calls are handled via #include
            # in the pre-scan before _emit_includes (above).
            # No forward declarations needed here.  

            # Forward declarations for cross-file function names declared EXTERNAL
            # (used as function calls in expressions, e.g. pspa = ORF(...)).
            # Collect from each unit's EXTERNAL declarations.
            _ext_func_names = set()
            for _unit in units:
                for _s in _unit.get("body", []):
                    if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "EXTERNAL":
                        for _vi in _s.get("variables", []):
                            _vn = _vi.get("name", "").lower()
                            if _vn:
                                _ext_func_names.add(_vn)
            for _fn in sorted(_ext_func_names):
                _fn_upper = _fn.upper()
                # Skip if already handled by subroutine call forward declarations
                if _fn in call_arg_counts:
                    continue
                if _fn_upper in self._global_subroutines and _fn_upper not in file_local_subs:
                    # Skip if header for this function is already included via #include
                    _fid = self._func_def_file.get(_fn)
                    if _fid:
                        _hdr = self._file_id_to_header.get(_fid)
                        if _hdr and _hdr in _cf_headers:
                            continue
                    _abi_fn = self._abi_name(_fn)
                    # Look up actual parameter count from parse results
                    _params = []
                    for _fi in parse_result.get("files", []):
                        for _u in _fi.get("units", []):
                            # Check top-level unit
                            if _u.get("name", "").upper() == _fn_upper:
                                _params = _u.get("params", [])
                                break
                            # Check entries
                            for _e in _u.get("entries", []):
                                if _e.get("name", "").upper() == _fn_upper:
                                    _params = _e.get("params", [])
                                    break
                            if _params:
                                break
                        if _params:
                            break
                    # Subroutines return void unless they have alternate returns
                    # (which use f2c_integer return to encode the RAX branch).
                    if _fn.lower() in self._func_ret_types:
                        _ret = self._func_ret_types[_fn.lower()]
                    elif _params:
                        _has_alt = any(p.get("type") == "alt_return" for p in _params)
                        _ret = "f2c_integer" if _has_alt else "void"
                    else:
                        _ret = "void"
                    if _params:
                        _n = len([p for p in _params if p.get("type") != "alt_return"])
                        # Count hidden f2c_len parameters for CHARACTER*(*) args.
                        # Scan the function body for CHARACTER declarations matching param names,
                        # since param entries themselves don't carry type info.
                        _n_char = 0
                        _body_decls = _u.get("body", []) if _u else []
                        _char_param_names: set = set()
                        for _bs in _body_decls:
                            if isinstance(_bs, dict) and _bs.get("__type__") == "Declaration":
                                _vt = _bs.get("var_type", "").upper()
                                if _vt == "CHARACTER":
                                    _cl = _bs.get("length", 0)
                                    if _cl <= 0:  # CHARACTER*(*) or bare CHARACTER
                                        for _bvi in _bs.get("variables", []):
                                            if isinstance(_bvi, dict):
                                                _bv_name = _bvi.get("name", "").lower()
                                                if _bv_name:
                                                    _char_param_names.add(_bv_name)
                        for _p in _params:
                            if _p.get("type") != "alt_return":
                                _pn = _p.get("name", "").lower()
                                if _pn in _char_param_names:
                                    _n_char += 1
                        _void_params = ", ".join(["void*"] * _n) if _n else "void"
                        if _n_char > 0:
                            _void_params += ", " + ", ".join(["f2c_len"] * _n_char)
                    else:
                        _void_params = "void*, void*"
                    self._emit(f"extern {_ret} {_abi_fn}({_void_params});")

            if any(unit.get("__type__") in ("Subroutine", "Function") for unit in units):
                self._emit()
            # Pre-scan for implied_program bodies (trailing labels referenced
            # by goto/alt-return in main).  These must be emitted inside main's
            # function scope, so collect them before _emit_program is called.
            # Only merge into the main program when there IS a main program to
            # absorb them — standalone implied_programs are emitted normally.
            self._pending_implied_bodies = []
            _has_main = any(_u.get("__type__") == "Program" and _u.get("name") != "implied_program"
                           for _u in units)
            if _has_main:
                for _u in units:
                    if _u.get("__type__") == "Program" and _u.get("name") == "implied_program":
                        _ib = _u.get("body", [])
                        if _ib:
                            self._pending_implied_bodies.append(_ib)

            # Process units to emit declarations + body.
            # Save/restore _declared_dims per-unit to prevent dimension leakage
            # across program units (e.g. DIMENSION in a subroutine affecting
            # identically-named variables in the main program).
            saved_dims = dict(self._declared_dims)
            saved_vector_vars = set(self._vector_vars)
            file_has_errors = False
            for unit in units:
                self._static_arr_inits = []
                try:
                    self._emit_unit(unit)
                except Exception as _e:
                    _uname = unit.get("name", "unknown")
                    print(f"[WARN] Generator failed on unit '{_uname}' in {source_path}: {_e}", file=sys.stderr)
                    file_has_errors = True
                    # Restore _declared_dims even on error to prevent state leakage
                    # to subsequent files (e.g. DIMENSION Y(3) from a failed unit
                    # leaking into the next file's scalar variable y).
                    self._declared_dims.clear()
                    self._declared_dims.update(saved_dims)
                    self._vector_vars.clear()
                    self._vector_vars.update(saved_vector_vars)
                    # Skip this unit entirely by jumping past its body emissions.
                    # The file will be treated as fallback (no valid .cpp output).
                    self.output_lines = []
                    break
                self._declared_dims.clear()
                self._declared_dims.update(saved_dims)
                self._vector_vars.clear()
                self._vector_vars.update(saved_vector_vars)

            if file_has_errors:
                # Mark file as error so the pipeline treats it as fallback.
                files_output.append({
                    "file": self._output_filename(source_path, ".cpp"),
                    "header": self._output_filename(source_path, ".h"),
                    "cpp_source": "",
                    "header_source": self._generate_header(file_info, analyze_result),
                    "error": True,
                })
                self._current_file_id = ""
                continue

            # Close extern "C" block
            self._emit("} // extern \"C\"")
            # Emit C++ wrapper forward declarations (outside extern C)
            for decl in getattr(self, '_func_fwd_decls', []):
                self._emit(decl)
            self._emit()

            cpp_source = "\n".join(self.output_lines)
            # Collect cross-file function call targets to determine external includes
            _current_file_id = file_info.get("id", "")
            _external_headers = set()
            for _unit in units:
                for _stmt in _unit.get("body", []):
                    if isinstance(_stmt, dict):
                        _collect_cross_file_refs(_stmt, _current_file_id,
                                                  self._func_def_file, self._file_id_to_header,
                                                  _external_headers)
            header_source = self._generate_header(file_info, analyze_result,
                                                  external_headers=_external_headers)

            cpp_filename = self._output_filename(source_path, ".cpp")
            hdr_filename = self._output_filename(source_path, ".h")
            files_output.append({
                "file": cpp_filename, "header": hdr_filename,
                "cpp_source": cpp_source, "header_source": header_source,
            })

        # Merge COMMON blocks from unconverted (error) files.
        # Error files don't go through _build_common_block_info, so we scan
        # their raw source for COMMON declarations using the fallback regex.
        self._merge_fallback_common_blocks(parse_result)

        # Generate shared files (only when COMMON blocks exist)
        shared = {}
        if getattr(self, '_common_block_info', None):
            shared["common_blocks.h"] = self._generate_common_blocks_h()
            shared["common_blocks.cpp"] = self._generate_common_blocks_cpp()

        return {
            "files": files_output,
            "shared": shared,
        }

        return {
            "files": files_output,
            "shared": shared,
        }

    def _collect_names(self, unit: dict, names: set):
        """Collect all identifier names used in assignments that need declaration."""
        unit_type = unit.get("__type__", "")
        body = unit.get("body", [])
        declared = set()

        # First pass: collect declared names
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        declared.add(vi.get("name", ""))

        # Second pass: collect used-but-undeclared names
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") != "Declaration":
                self._collect_stmt_names(stmt, names, declared)

    def _collect_param_values(self, body: list) -> dict:
        """Collect PARAMETER constant values from the AST body and resolve them.
        Returns {name_lower: resolved_int_value} for integer parameters
        whose values can be determined at transpile time."""
        raw = {}  # name -> initial_value AST node
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                var_type = stmt.get("var_type", "")
                # PARAMETER keyword explicitly, or typed declarations with initial_value
                # (e.g. "Integer, Parameter:: X=10" may be parsed as var_type='INTEGER')
                if var_type == "PARAMETER":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            name = vi.get("name", "").lower()
                            init = vi.get("initial_value")
                            if name and init is not None:
                                raw[name] = init
                elif var_type and var_type not in ("", "COMMON", "SAVE", "IMPLICIT", "EXTERNAL"):
                    # Also collect from typed declarations with initial values
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            name = vi.get("name", "").lower()
                            init = vi.get("initial_value")
                            if name and init is not None:
                                raw[name] = init

        def _resolve(node, resolved):
            """Recursively resolve a PARAMETER constant expression to an integer."""
            if not isinstance(node, dict):
                return None
            t = node.get("__type__")
            if t == "Literal":
                val = node.get("value")
                lit_type = node.get("lit_type", "")
                if isinstance(val, int) and lit_type == "INTEGER":
                    return val
                if isinstance(val, (int, float)):
                    return int(val)
                return None
            elif t == "Identifier":
                n = node.get("name", "").lower()
                if n in resolved:
                    return resolved[n]
                if n in raw:
                    return _resolve(raw[n], resolved)
                return None
            elif t == "BinaryOp":
                op = node.get("op", "")
                left = _resolve(node.get("left"), resolved)
                right = _resolve(node.get("right"), resolved)
                if left is None or right is None:
                    return None
                if op == "+": return left + right
                if op == "-": return left - right
                if op == "*": return left * right
                if op == "/": return left // right
                if op == "**": return left ** right
                return None
            elif t == "FunctionCall":
                fname = node.get("name", "").upper()
                args = node.get("args", [])
                if fname == "KIND" and args:
                    arg0 = args[0]
                    if isinstance(arg0, dict) and arg0.get("__type__") == "Literal":
                        lt = arg0.get("lit_type", "")
                        if lt == "REAL":
                            return self.real_width
                        elif lt == "DOUBLE":
                            return 8
                        elif lt == "INTEGER":
                            return self.int_width
                        elif lt == "CHARACTER":
                            return 1
                        return self.int_width
                    elif isinstance(arg0, dict) and arg0.get("__type__") == "Identifier":
                        # Look up the type from Fortran type info
                        aname = arg0.get("name", "").lower()
                        sym_type = getattr(self, '_fortran_types', {}).get(aname, "").upper()
                        if "REAL" in sym_type:
                            return self.real_width
                        elif "DOUBLE" in sym_type:
                            return 8
                        elif "INTEGER" in sym_type:
                            return self.int_width
                        elif "CHARACTER" in sym_type or "CHAR" in sym_type:
                            return 1
                        return self.int_width
                elif fname == "SELECTED_INT_KIND" and args:
                    arg0 = args[0]
                    if isinstance(arg0, dict) and arg0.get("__type__") == "Literal":
                        lit_type = arg0.get("lit_type", "")
                        try:
                            n = int(arg0.get("value", 0))
                        except (ValueError, TypeError):
                            return None
                        if n <= 2:
                            return 1
                        elif n <= 4:
                            return 2
                        elif n <= 9:
                            return 4
                        else:
                            return 8
                    return self.int_width
                elif fname == "SELECTED_REAL_KIND" and args:
                    arg0 = args[0]
                    if isinstance(arg0, dict) and arg0.get("__type__") == "Literal":
                        try:
                            n = int(arg0.get("value", 0))
                        except (ValueError, TypeError):
                            return None
                        if n <= 6:
                            return 4
                        elif n <= 15:
                            return 8
                        else:
                            return 16
                    return self.real_width
                return None
            return None

        # Iterate until no new resolutions (handles dependency chains like n2→n1)
        resolved = {}
        changed = True
        while changed:
            changed = False
            for name, node in raw.items():
                if name not in resolved:
                    val = _resolve(node, resolved)
                    if val is not None:
                        resolved[name] = val
                        changed = True
        return resolved

    def _has_non_constexpr_dep(self, node) -> bool:
        """Check if an expression AST node references any non-constexpr PARAMETER."""
        if not isinstance(node, dict):
            return False
        t = node.get("__type__")
        if t == "Identifier":
            name = node.get("name", "").lower()
            return name in self._non_constexpr_params
        elif t == "BinaryOp":
            return (self._has_non_constexpr_dep(node.get("left")) or
                    self._has_non_constexpr_dep(node.get("right")))
        elif t == "UnaryOp":
            return self._has_non_constexpr_dep(node.get("operand"))
        elif t == "FunctionCall":
            for a in node.get("args", []):
                if self._has_non_constexpr_dep(a):
                    return True
            return False
        elif t == "ArrayRef":
            for idx in node.get("indices", []):
                if self._has_non_constexpr_dep(idx):
                    return True
            return False
        return False

    def _resolve_dim_bound(self, bound, param_values: dict):
        """Try to resolve a dimension bound to an integer value.
        Returns (is_int, value) where:
          - (True, int) if resolved to a concrete integer
          - (False, str_expr) if not resolvable (pass through as C++ expression)"""
        if isinstance(bound, int):
            return (True, bound)
        # Handle Literal dict nodes from parser: {"__type__": "Literal", "value": 3}
        if isinstance(bound, dict) and bound.get("__type__") == "Literal":
            val = bound.get("value", 0)
            if isinstance(val, int):
                return (True, val)
            if isinstance(val, str):
                try:
                    return (True, int(val))
                except ValueError:
                    pass
            return (False, str(val).lower())
        if isinstance(bound, str):
            s = bound.strip().lower()
            # Try as literal integer string
            try:
                return (True, int(s))
            except ValueError:
                pass
            # Try as parameter name resolved to integer
            if s in param_values:
                return (True, param_values[s])
            # Try to evaluate expression strings like '6*2*n3dmax'
            # by substituting known parameter values
            if param_values:
                import re as _re
                expr = s
                for pname, pval in sorted(param_values.items(), key=lambda x: -len(x[0])):
                    expr = _re.sub(r'\b' + pname + r'\b', str(pval), expr)
                try:
                    # Safe eval: only allow arithmetic operators and numbers
                    if _re.match(r'^[\d\s\+\-\*\/\(\)]+$', expr):
                        return (True, int(eval(expr)))
                except Exception:
                    pass
            # Return as C++ expression string
            return (False, s)
        return (False, str(bound).lower())

    def _collect_stmt_names(self, stmt: dict, names: set, declared: set):
        """Collect undeclared identifier names from a statement."""
        if not isinstance(stmt, dict):
            return
        t = stmt.get("__type__", "")
        if t == "Assignment":
            tgt = stmt.get("target", {})
            if isinstance(tgt, dict):
                n = tgt.get("name", "")
                if n and n.lower() not in declared:
                    names.add(n)
            self._collect_expr_names(tgt, names, declared)
            val = stmt.get("value", {})
            self._collect_expr_names(val, names, declared)
        elif t == "PointerAssignment":
            tgt = stmt.get("target", {})
            if isinstance(tgt, dict):
                n = tgt.get("name", "")
                if n and n.lower() not in declared:
                    names.add(n)
            self._collect_expr_names(tgt, names, declared)
            val = stmt.get("value", {})
            self._collect_expr_names(val, names, declared)
        elif t == "NullifyStmt":
            n = stmt.get("name", "")
            if n and n.lower() not in declared:
                names.add(n.lower())
        elif t == "FunctionCall":
            for a in stmt.get("args", []):
                self._collect_expr_names(a, names, declared)
        elif t == "Call":
            for a in stmt.get("args", []):
                self._collect_expr_names(a, names, declared)
        elif t == "IoStatement" or "io_type" in stmt:
            for item in stmt.get("io_list", []):
                self._collect_expr_names(item, names, declared)
            # IOSTAT variable
            ios = stmt.get("iostat_var", "")
            if ios and ios.lower() not in declared:
                names.add(ios.lower())
            # Unit (may be a bare identifier string like 'PTAPE', '*', or an integer literal)
            unit = stmt.get("unit", "")
            if isinstance(unit, str) and unit and unit != "*" and not unit.isdigit() and unit.lower() not in declared:
                names.add(unit.lower())
            # Internal file (CHARACTER variable for internal READ/WRITE)
            intfile = stmt.get("internal_file", {})
            if isinstance(intfile, dict):
                self._collect_expr_names(intfile, names, declared)
            # Inquire/open/close file name variable (only if it looks like a
            # Fortran identifier — string literals like 'input.txt' are excluded)
            fn = stmt.get("file", "")
            if isinstance(fn, str) and fn and fn[0].isalpha() and fn.replace('_','').isalnum() and fn.lower() not in declared:
                names.add(fn.lower())
            # CHARACTER format expression (fmt_expr)
            fmt_expr = stmt.get("fmt_expr", None)
            if fmt_expr is not None:
                self._collect_expr_names(fmt_expr, names, declared)
        elif t == "DoLoop":
            # The DO loop variable is declared inline in the for-loop init
            var = stmt.get("var_name", "")
            if var:
                self._do_vars.add(var.lower())
            self._collect_expr_names(stmt.get("start"), names, declared)
            self._collect_expr_names(stmt.get("end"), names, declared)
            self._collect_expr_names(stmt.get("step"), names, declared)
            self._collect_expr_names(stmt.get("while_condition"), names, declared)
            for s in stmt.get("body", []):
                self._collect_stmt_names(s, names, declared)
        elif t == "ForallConstruct":
            # FORALL loop variables are declared inline in the for-loop init
            for idx_spec in stmt.get("indices", []):
                if idx_spec:
                    var = idx_spec[0].lower()
                    if var:
                        self._do_vars.add(var)
            self._collect_expr_names(stmt.get("mask"), names, declared)
            for s in stmt.get("body", []):
                self._collect_stmt_names(s, names, declared)
        elif t == "IfBlock":
            self._collect_expr_names(stmt.get("condition"), names, declared)
            for s in stmt.get("then_body", []):
                self._collect_stmt_names(s, names, declared)
            for eb in stmt.get("else_if_blocks", []):
                for s in eb.get("body", []):
                    self._collect_stmt_names(s, names, declared)
            for s in stmt.get("else_body", []):
                self._collect_stmt_names(s, names, declared)
        elif t == "ArithmeticIf":
            self._collect_expr_names(stmt.get("expression"), names, declared)
        elif t == "ComputedGoto":
            self._collect_expr_names(stmt.get("expression"), names, declared)

    def _collect_expr_names(self, node, names: set, declared: set):
        """Collect variable names from an expression subtree."""
        if not isinstance(node, dict):
            return
        t = node.get("__type__", "")
        if t == "Identifier":
            n = node.get("name", "")
            if n and n.lower() not in declared:
                names.add(n)
        elif t == "BinaryOp":
            self._collect_expr_names(node.get("left"), names, declared)
            self._collect_expr_names(node.get("right"), names, declared)
        elif t == "ArrayRef":
            n = node.get("name", "")
            if n and n.lower() not in declared:
                names.add(n)
            for idx in node.get("indices", []):
                self._collect_expr_names(idx, names, declared)
        elif t == "SubstringRef":
            self._collect_expr_names(node.get("target"), names, declared)
        elif t == "FunctionCall":
            for a in node.get("args", []):
                self._collect_expr_names(a, names, declared)
        elif t == "UnaryOp":
            self._collect_expr_names(node.get("operand"), names, declared)
        elif t == "ImpliedDo":
            # Collect the loop variable name
            do_var = node.get("var", "")
            if do_var and do_var.lower() not in declared:
                names.add(do_var)
            # Collect names from the body expression
            body = node.get("body")
            if isinstance(body, dict):
                self._collect_expr_names(body, names, declared)
            elif isinstance(body, list):
                for b in body:
                    self._collect_expr_names(b, names, declared)

    # ── Emit helpers ───────────────────────────────────────────

    def _emit(self, line: str = ""):
        indent = "    " * self.indent_level
        self.output_lines.append(indent + line if line else "")

    def _prescan_char_star_params(self, unit: dict):
        """Pre-scan a unit's params to populate _char_star_params before emission."""
        uname = unit.get("name", "").lower()
        if not uname:
            return
        params = unit.get("params", [])
        param_names = set()
        for p in params:
            pname = p.get("name", "").lower()
            if pname:
                param_names.add(pname)
        # Scan body declarations for param info
        body = unit.get("body", [])
        p_idx = 0
        for p in params:
            if p.get("type") == "alt_return":
                continue
            pname = p.get("name", "").lower()
            # Look up this param's declaration in body
            for stmt in body:
                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                    vt = stmt.get("var_type", "")
                    if vt == "CHARACTER":
                        length = stmt.get("length", 0)
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict) and vi.get("name", "").lower() == pname:
                                cl = vi.get("char_len", 0) or length
                                if cl < 0:
                                    star_set = self._char_star_params.setdefault(uname, set())
                                    star_set.add(p_idx)
            p_idx += 1

    def _addr_of_var(self, aname: str) -> str:
        """Return the address-of expression for a variable, correctly handling
        common_ref<T> types (which need &static_cast<T&>(var) instead of &var)."""
        safe = _safe_ident(aname)
        _atype = self._local_var_types.get(aname.lower(), "")
        if "common_ref<" in _atype:
            import re as _re_ad
            _m = _re_ad.search(r"common_ref<(.+)>$", _atype)
            if _m:
                return f"&static_cast<{_m.group(1)}&>({safe})"
        return f"&{safe}"

    def _emit_header_comment(self, source_path: str):
        src = source_path or "unknown.f"
        self._emit(f"// Generated by deepf2c from: {src}")
        self._emit(f"// Platform: {self.platform}, Compiler: {self.fortran_compiler}")
        self._emit()

    def _emit_includes(self, hdr_name: str = "", cross_file_headers: set = None):
        if self.int_width == 8:
            self._emit('#define F2C_INTEGER_IS_I8')
            # Use %ld on LP64 (Linux/macOS), %lld on LLP64 (Windows)
            # Leading space matches Fortran list-directed spacing conventions.
            if self.platform == 'windows':
                self._emit('#define F2C_FMT_INTEGER " %21lld"  // Fortran -i8: 64-bit integer')
            else:
                self._emit('#define F2C_FMT_INTEGER " %21ld"   // Fortran -i8: 64-bit integer')
        if self.real_width == 8:
            self._emit('#define F2C_REAL_IS_DOUBLE')
            self._emit('#define F2C_FMT_REAL    "% 24.15e"  // Fortran -r8: list-directed double')
        # Compiler-specific defines
        if self.fortran_compiler == 'ifort':
            self._emit('#define F2C_COMPILER_IFORT')
            self._emit('#define F2C_ABI_IFORT')
        else:
            self._emit('#define F2C_FC_GFORTRAN')
        self._emit('#include "runtime/common.h"')
        self._emit('#include "runtime/abi_mangle.h"')
        # Include common_blocks.h if COMMON blocks exist (emitted during generate())
        if getattr(self, '_common_block_info', None):
            self._emit('#include "common_blocks.h"')
        if hdr_name:
            self._emit(f'#include "{hdr_name}"')
        if cross_file_headers:
            for _h in sorted(cross_file_headers):
                self._emit(f'#include "{_h}"')
        self._emit()
        self._emit('extern "C" {')
        self._emit()

    def _scan_impl_identifiers(self, node: dict, names: set):
        """Recursively scan an AST node for Identifier names (implicit variables)."""
        if not isinstance(node, dict):
            return
        t = node.get("__type__", "")
        if t == "Identifier":
            n = node.get("name", "").lower()
            if n:
                names.add(n)
        elif t == "ArrayRef":
            n = node.get("name", "").lower()
            if n:
                names.add(n)
            for idx in node.get("indices", []):
                self._scan_impl_identifiers(idx, names)
        elif t in ("BinaryOp", "UnaryOp"):
            for k in ("left", "right", "operand"):
                self._scan_impl_identifiers(node.get(k), names)
        elif t == "FunctionCall":
            for a in node.get("args", []):
                self._scan_impl_identifiers(a, names)

    def _emit_entry_shared_locals(self, unit: dict, save_names: set = None, param_names: set = None,
                                   promote_scalars: bool = False):
        """Emit file-scope statics for non-COMMON locals shared across ENTRY points.
        Returns (shared_names, shared_decls) where shared_decls is {name: (decl_str, shared_var_name)}.
        promote_scalars: also promote scalar (non-array) locals. Only enabled for --fno-automatic."""
        if save_names is None:
            save_names = set()
        if param_names is None:
            param_names = set()
        shared_names = set()
        shared_decls = {}
        func_name = unit.get("name", "unknown").lower()
        body = unit.get("body", [])
        common_names = set()
        
        # First collect COMMON variable names
        for s in body:
            if isinstance(s, dict) and s.get("var_type") == "COMMON":
                for vi in s.get("variables", []):
                    if isinstance(vi, dict):
                        common_names.add(vi.get("name", "").lower())
        
        # Collect EQUIVALENCE variable names to avoid double-promoting storage
        equiv_names = set()
        for s in body:
            if isinstance(s, dict) and s.get("__type__") == "Declaration" and s.get("var_type") == "EQUIVALENCE":
                for vi in s.get("variables", []):
                    if isinstance(vi, dict):
                        equiv_names.add(vi.get("name", "").lower())
        # Also check for EQUIVALENCE in body statements
        for s in body:
            if isinstance(s, dict) and s.get("__type__") == "Equivalence":
                for grp in s.get("groups", []):
                    if isinstance(grp, list):
                        for vi in grp:
                            if isinstance(vi, dict):
                                equiv_names.add(vi.get("name", "").lower())
        
        # Collect DATA variable names to avoid promoting DATA-initialized vars
        # (DATA initializers are applied in local scope and not portable to file scope)
        data_var_names = set()
        for s in body:
            if isinstance(s, dict) and s.get("__type__") == "DataStmt":
                for tgt in s.get("targets", []):
                    if isinstance(tgt, dict):
                        data_var_names.add(tgt.get("name", "").lower())
                # Also check groups format (alternative AST representation)
                for grp in s.get("groups", []):
                    if isinstance(grp, dict):
                        for v in grp.get("variables", []):
                            if isinstance(v, dict):
                                data_var_names.add(v.get("name", "").lower())
        
        # Collect non-COMMON, non-SAVE, non-PARAMETER, non-EQUIVALENCE, non-DATA local declarations
        emitted_vi = set()
        for s in body:
            if isinstance(s, dict) and s.get("__type__") == "Declaration":
                vt = s.get("var_type", "")
                if vt in ("COMMON", "PARAMETER", "EXTERNAL", "EQUIVALENCE"):
                    continue
                if vt == "SAVE":
                    continue
                char_len = s.get("length", 0)
                for vi in s.get("variables", []):
                    vname_vi = vi.get("name", "").lower()
                    if not vname_vi or vname_vi in common_names or vname_vi in equiv_names or vname_vi in save_names or vname_vi in param_names or vname_vi in data_var_names:
                        continue
                    if vname_vi in emitted_vi:
                        continue
                    emitted_vi.add(vname_vi)
                    # Determine C type
                    vi_type = vi.get("var_type", "") or vt
                    if not vi_type or vi_type in ("", "DIMENSION"):
                        # Use implicit typing
                        first = vname_vi[0] if vname_vi else 'x'
                        vi_type = "INTEGER" if first in 'ijklmn' else "REAL"
                    if vi_type == "CHARACTER":
                        vi_char_len = vi.get("char_len", 0) or char_len
                        if vi_char_len <= 0:
                            vi_char_len = 1
                        c_type = f"f2c::fstring<{vi_char_len}>"
                    else:
                        c_type = self._c_type(vi_type)
                    dims = vi.get("dimension", [])
                    safe_name = _safe_ident(vname_vi)
                    shared_name = f"_f2c_shared_{func_name}_{safe_name}"
                    
                    if dims:
                        dim_strs = []
                        _has_symbolic = False
                        for d in dims:
                            if isinstance(d, list) and len(d) >= 2:
                                try:
                                    dim_strs.append(str(int(d[1])))
                                except (ValueError, TypeError):
                                    dim_strs.append(str(d[1]))
                                    _has_symbolic = True
                            elif isinstance(d, list) and len(d) >= 1:
                                try:
                                    dim_strs.append(str(int(d[0])))
                                except (ValueError, TypeError):
                                    dim_strs.append(str(d[0]))
                                    _has_symbolic = True
                            else:
                                try:
                                    dim_strs.append(str(int(d)))
                                except (ValueError, TypeError):
                                    dim_strs.append(str(d))
                                    _has_symbolic = True
                        if _has_symbolic:
                            # Symbolic dims reference parameter names that don't
                            # exist at file scope — skip file-scope promotion.
                            continue
                        shared_names.add(vname_vi)
                        dim_args = ", ".join(dim_strs)
                        n_dims = len(dim_strs)
                        if n_dims == 1:
                            decl = f"static f2c::arr<{c_type}> {shared_name}({dim_args});"
                        elif n_dims == 2:
                            decl = f"static f2c::arr<{c_type}, 2> {shared_name}({dim_args});"
                        elif n_dims == 3:
                            decl = f"static f2c::arr<{c_type}, 3> {shared_name}({dim_args});"
                        else:
                            total = "*".join(dim_strs)
                            decl = f"static f2c::arr<{c_type}> {shared_name}({total});"
                    else:
                        # f2c::fstring<N> cannot use {0} initialization; use default init
                        if "f2c::fstring" in c_type:
                            decl = f"static {c_type} {shared_name} = {{}};"
                        else:
                            decl = f"static {c_type} {shared_name} = {{0}};"
                        if promote_scalars:
                            shared_names.add(vname_vi)
                    
                    shared_decls[vname_vi] = (decl, shared_name)
        
        # Emit declarations
        if shared_names:
            self._emit(f"// Shared local variables for {func_name} entries")
            for vn in sorted(shared_names):
                decl, _ = shared_decls[vn]
                self._emit(decl)
            self._emit()
        
        return shared_names, shared_decls
    
    def _emit_unit(self, unit: dict):
        """Emit a program unit (PROGRAM, SUBROUTINE, FUNCTION)."""
        unit_type = unit.get("__type__", "")
        name = unit.get("name", "")

        # Skip implied_program units whose bodies were pre-collected and
        # emitted inside the main program function by _emit_program.
        if unit_type == "Program" and name == "implied_program":
            if self._pending_implied_bodies:
                return

        if unit_type == "Program":
            self._emit_program(unit)
        elif unit_type == "Subroutine":
            # Check for body entry Subroutine nodes and emit file-scope statics for shared SAVE'd variables
            _func_body = unit.get("body", [])
            _has_body_entries = any(isinstance(s, dict) and s.get("__type__") == "Subroutine" for s in _func_body)
            _has_entries = _has_body_entries or bool(unit.get("entries", []))
            _fse_save_names = set()
            _fse_save_types = {}
            if _has_entries:
                # Collect explicitly declared names (SAVE, declaration, etc.)
                _explicit_names = set()
                for _s in _func_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                        _vt = _s.get("var_type", "")
                        if _vt not in ("COMMON", "PARAMETER", "EXTERNAL", "EQUIVALENCE"):
                            for _vi in _s.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    if _vn:
                                        _explicit_names.add(_vn)
                        if _vt == "SAVE":
                            for _vi in _s.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    if _vn:
                                        _fse_save_names.add(_vn)
                                        _first = _vn[0] if _vn else 'x'
                                        _fse_save_types[_vn] = self._c_type("INTEGER") if _first in 'ijklmn' else self._c_type("REAL")
                
                # Collect implicit variable names used in body statements
                # (identifiers not in explicit declarations). These must be shared
                # across ENTRY points via file-scope statics when --fno-automatic
                # is enabled, otherwise each ENTRY wrapper gets its own local copy.
                _impl_names = set()
                # Collect COMMON block member names so they are excluded from
                # implicit variable promotion (they are already handled by
                # common_ref emission and must not have _f2c_shared_* aliases).
                _common_member_names = set()
                for _s in _func_body:
                    if isinstance(_s, dict) and _s.get("var_type") == "COMMON":
                        for _vi in _s.get("variables", []):
                            if isinstance(_vi, dict):
                                _common_member_names.add(_vi.get("name", "").lower())
                # Also collect EQUIVALENCE alias names — they are emitted as
                # reinterpret_cast/reference aliases by _emit_equivalence_refs
                # and must not get _f2c_shared_* promotion.
                for _s in _func_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Equivalence":
                        for _grp in _s.get("groups", []):
                            if isinstance(_grp, list):
                                for _vi in _grp:
                                    if isinstance(_vi, dict):
                                        _vn = _vi.get("name", "").lower()
                                        if _vn:
                                            _common_member_names.add(_vn)
                # Also collect EQUIVALENCE alias names — they are emitted as
                # reinterpret_cast/reference aliases by _emit_equivalence_refs
                # and must not get _f2c_shared_* promotion.
                for _s in _func_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Equivalence":
                        for _grp in _s.get("groups", []):
                            if isinstance(_grp, list):
                                for _vi in _grp:
                                    if isinstance(_vi, dict):
                                        _vn = _vi.get("name", "").lower()
                                        if _vn:
                                            _common_member_names.add(_vn)
                for _s in _func_body:
                    if isinstance(_s, dict):
                        _st = _s.get("__type__", "")
                        if _st in ("Assignment", "AssignStmt"):
                            self._scan_impl_identifiers(_s.get("target", {}), _impl_names)
                            self._scan_impl_identifiers(_s.get("value", {}), _impl_names)
                        elif _st in ("WriteStmt", "ReadStmt", "PrintStmt"):
                            for _io in _s.get("io_list", []):
                                self._scan_impl_identifiers(_io, _impl_names)
                            self._scan_impl_identifiers(_s.get("unit", {}), _impl_names)
                            self._scan_impl_identifiers(_s.get("fmt", {}), _impl_names)
                        elif _st in ("IfStmt", "ArithmeticIf"):
                            self._scan_impl_identifiers(_s.get("cond", {}), _impl_names)
                        elif _st == "DoStmt":
                            self._scan_impl_identifiers(_s.get("var", {}), _impl_names)
                            self._scan_impl_identifiers(_s.get("start", {}), _impl_names)
                            self._scan_impl_identifiers(_s.get("end", {}), _impl_names)
                            self._scan_impl_identifiers(_s.get("step", {}), _impl_names)
                        elif _st in ("OpenStmt", "CloseStmt"):
                            self._scan_impl_identifiers(_s.get("unit", {}), _impl_names)
                        elif _st == "EndfileStmt":
                            self._scan_impl_identifiers(_s.get("unit", {}), _impl_names)
                # Remove explicitly declared names; only keep truly implicit ones
                _impl_names -= _explicit_names
                # Also remove COMMON block member names — they are handled by
                # common_ref emission and must not get _f2c_shared_* aliases.
                _impl_names -= _common_member_names
                
                # NOTE: implicit names are NOT added to _fse_save_names here.
                # They are handled via _fse_shared_decls after _emit_entry_shared_locals.
                if _fse_save_names:
                    self._emit(f"// Shared SAVE'd variables for {name} entries")
                    for _vn in sorted(_fse_save_names):
                        self._emit(f"static {_fse_save_types[_vn]} _f2c_save_{name.lower()}_{_vn} = {{0}};")
                    self._emit()
            # Emit file-scope statics for all non-COMMON locals shared across ENTRY points.
            # Arrays (DIMENSION) are always promoted because Fortran ENTRY points always share
            # the parent subroutine's local variable storage. Scalar promotion is only enabled
            # when --fno-automatic is active (gfortran), because ifort does not implicitly SAVE
            # scalars and promoting them would change behavior.
            _fse_shared_names, _fse_shared_decls = set(), {}
            if _has_entries:
                _param_names = {p.get("name", "").lower() for p in unit.get("params", []) if p.get("name")}
                _fse_shared_names, _fse_shared_decls = self._emit_entry_shared_locals(unit, save_names=_fse_save_names,
                                                                                       param_names=_param_names,
                                                                                       promote_scalars=self.config.get("saveall", False))
                # Also promote implicit variable names (used in body but not explicitly declared)
                # to file-scope statics so ENTRY wrappers share them.
                if self.config.get("saveall", False):
                    _fse_implicit_emitted = set()
                    for _vn in _impl_names:
                        if _vn not in _fse_shared_names and _vn not in _fse_save_names and _vn not in _param_names and _vn not in _common_member_names:
                            _first = _vn[0] if _vn else 'x'
                            _c_type = self._c_type("INTEGER") if _first in 'ijklmn' else self._c_type("REAL")
                            _safe_name = _safe_ident(_vn)
                            _shared_name = f"_f2c_shared_{name.lower()}_{_safe_name}"
                            self._emit(f"static {_c_type} {_shared_name} = {{0}};")
                            _fse_shared_names.add(_vn)
                            _fse_shared_decls[_vn] = (_c_type, _shared_name)
                            _fse_implicit_emitted.add(_vn)
                    if _fse_implicit_emitted:
                        self._emit()
            # Pre-scan entries to detect those whose body references labels
            # defined before the entry point (external label references).
            # These entries cannot be split into separate functions and need
            # a flag-based dispatch approach.
            _entry_dispatch_info = []
            _pre_shift = 0
            for _entry in unit.get("entries", []):
                _body_pos = _entry.get("body_pos", -1)
                if _body_pos < 0:
                    continue
                _has_params = bool(_entry.get("params", []) and 
                    any(p.get("type") != "alt_return" for p in _entry.get("params", [])))
                if _has_params:
                    _pre_shift += 1
                    continue
                # Entry body in current parent body starts at body_pos.
                # Use _pre_shift to account for previous entries' body removal,
                # mirroring the same logic in _emit_subroutine_entry.
                _parent_body = unit.get("body", [])
                _e_slice_start = _body_pos - _pre_shift
                if _e_slice_start < 0:
                    _e_slice_start = 0
                _e_body = _parent_body[_e_slice_start:]
                _ref_labels = set()
                for _s in _e_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Goto":
                        _tgt = _s.get("target_label", 0)
                        if _tgt:
                            _ref_labels.add(_tgt)
                        # Assigned GOTO also references labels via allowed_labels
                        if _s.get("is_assigned"):
                            for _albl in _s.get("allowed_labels", []):
                                _ref_labels.add(_albl)
                _entry_labels = set()
                for _s in _e_body:
                    _lbl = _s.get("label", 0) if isinstance(_s, dict) else 0
                    if _lbl:
                        _entry_labels.add(_lbl)
                _external_refs = _ref_labels - _entry_labels
                if _external_refs:
                    _entry_dispatch_info.append((_entry.get("name", "").lower(), _external_refs))
                _pre_shift += 1
            # Emit file-scope static flags for entries needing dispatch
            for _ename, _ in _entry_dispatch_info:
                self._emit(f"static bool _f2c_entry_flag_{name.lower()}_{_ename} = false;")
            if _entry_dispatch_info:
                self._emit()
            self._emit_subroutine(unit, contained_subs=unit.get("contains", []),
                                  _entry_dispatch_info=_entry_dispatch_info,
                                  _body_entry_save_names=_fse_save_names,
                                  _body_entry_save_types=_fse_save_types,
                                  _body_entry_shared_locals=_fse_shared_names,
                                  _body_entry_shared_decls=_fse_shared_decls)
            # Emit entry ABI wrappers after subroutine body
            _entry_shift = 0
            if unit.get("entries"):
                # Pre-compute entry positions in the parent body
                _entry_pos_map = self._compute_entry_positions(unit)
                self._emit()
                for entry in unit.get("entries", []):
                    self._emit_subroutine_entry(entry, unit, _entry_shift, _entry_positions=_entry_pos_map,
                                                _body_entry_shared_locals=_fse_shared_names,
                                                _body_entry_shared_decls=_fse_shared_decls)
                    # Each entry (Subroutine node) was removed from the parent body,
                    # shifting all subsequent entries' body_pos by 1.
                    # Only count entries that actually have a Subroutine-type
                    # node in the parent body (some entries are tracked via the
                    # entries list without a corresponding Subroutine node).
                    if entry.get("body", None) is not None:
                        _entry_shift += 1
                    elif entry.get("body_pos", -1) >= 0:
                        _ep_body = unit.get("body", [])
                        _ep_idx = entry.get("body_pos", -1)
                        if (_ep_idx < len(_ep_body)
                                and isinstance(_ep_body[_ep_idx], dict)
                                and _ep_body[_ep_idx].get("__type__") == "Subroutine"):
                            _entry_shift += 1
        elif unit_type == "Function":
            # Check for body entry Subroutine nodes and emit file-scope statics for shared SAVE'd variables
            _func_body = unit.get("body", [])
            _has_body_entries = any(isinstance(s, dict) and s.get("__type__") == "Subroutine" for s in _func_body)
            _fse_save_names = set()
            _fse_save_types = {}
            if _has_body_entries:
                for _s in _func_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "SAVE":
                        for _vi in _s.get("variables", []):
                            if isinstance(_vi, dict):
                                _vn = _vi.get("name", "").lower()
                                if _vn:
                                    _fse_save_names.add(_vn)
                                    _first = _vn[0] if _vn else 'x'
                                    _fse_save_types[_vn] = self._c_type("INTEGER") if _first in 'ijklmn' else self._c_type("REAL")
                if _fse_save_names:
                    self._emit(f"// Shared SAVE'd variables for {name} entries")
                    for _vn in sorted(_fse_save_names):
                        self._emit(f"static {_fse_save_types[_vn]} _f2c_save_{name.lower()}_{_vn} = {{0}};")
                    self._emit()
            # Emit file-scope statics for all non-COMMON locals shared across ENTRY points.
            # Arrays are always promoted (Fortran ENTRY always shares locals). Scalars only
            # promoted when --fno-automatic is active (gfortran).
            _fse_shared_names, _fse_shared_decls = set(), {}
            if _has_body_entries:
                _param_names = {p.get("name", "").lower() for p in unit.get("params", []) if p.get("name")}
                _fse_shared_names, _fse_shared_decls = self._emit_entry_shared_locals(unit, save_names=_fse_save_names,
                                                                                       param_names=_param_names,
                                                                                       promote_scalars=self.config.get("saveall", False))
            self._emit_function(unit, contained_subs=unit.get("contains", []),
                                _body_entry_save_names=_fse_save_names, _body_entry_save_types=_fse_save_types,
                                _body_entry_shared_locals=_fse_shared_names,
                                _body_entry_shared_decls=_fse_shared_decls)
            # Emit entry ABI wrappers after function body
            _entry_shift = 0
            if unit.get("entries"):
                # Pre-compute entry positions in the parent body
                _entry_pos_map = self._compute_entry_positions(unit)
                self._emit()
                for entry in unit.get("entries", []):
                    self._emit_subroutine_entry(entry, unit, _entry_shift, _entry_positions=_entry_pos_map,
                                                _body_entry_shared_locals=_fse_shared_names,
                                                _body_entry_shared_decls=_fse_shared_decls)
                    # Each entry (Subroutine node) was removed from the parent body,
                    # shifting all subsequent entries' body_pos by 1.
                    if entry.get("body", None) is not None:
                        _entry_shift += 1
                    else:
                        body_pos = entry.get("body_pos", -1)
                        if body_pos >= 0:
                            _entry_shift += 1
        elif unit_type == "Module":
            # Module: emit body declarations (with DATA initializers merged in)
            # and any contained subprograms
            self._char_vars = set()
            body = unit.get("body", [])
            data_map = getattr(self, '_file_data_map', {})
            for stmt in body:
                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                    self._emit_declaration(stmt, data_map=data_map, unit=unit)
                elif isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                    # DATA values already merged into declarations via data_map;
                    # skip standalone assignments at file scope (invalid C++).
                    pass
                else:
                    self._emit_statement(stmt)
            for sub in unit.get("contains", []):
                if sub.get("__type__") == "Subroutine":
                    self._emit_subroutine(sub, contained_subs=sub.get("contains", []))
                elif sub.get("__type__") == "Function":
                    self._emit_function(sub, contained_subs=sub.get("contains", []))
        elif unit_type == "BlockData":
            # BLOCK DATA: emit initialization code that runs at startup
            # to initialize the extern C COMMON buffers.
            body = unit.get("body", [])
            # Scan for COMMON variable names and DATA
            common_names_bd = set()
            data_stmts = []
            for stmt in body:
                if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            common_names_bd.add(vi.get("name", "").lower())
                elif isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                    data_stmts.append(stmt)
            if common_names_bd and data_stmts:
                # Compute offsets for COMMON variables from BlockData's declarations
                bd_type_map = {}
                bd_dim_map = {}
                bd_param_map = {}
                for stmt in body:
                    if not isinstance(stmt, dict): continue
                    vt = stmt.get("var_type", "")
                    has_dim = any(isinstance(vi, dict) and vi.get("dimension", [])
                                 for vi in stmt.get("variables", []))
                    if vt == "PARAMETER":
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict):
                                pn = vi.get("name", "").lower()
                                pv = vi.get("initial_value")
                                result = CppGenerator._eval_param_expr(pv, bd_param_map)
                                if pn not in bd_param_map:
                                    bd_param_map[pn] = str(result)
                    if vt not in ("", "COMMON", "PARAMETER", "SAVE"):
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict):
                                vn = vi.get("name", "").lower()
                                if not vn: continue
                                dd = vi.get("dimension", [])
                                if dd: bd_dim_map[vn] = dd
                                vi_ch = vi.get("char_len", 0) or stmt.get("length", 0)
                                vi_vt = vi.get("var_type", "") or vt
                                bd_type_map[vn] = (vi_vt, vi_ch, stmt.get("kind", 0) or vi.get("kind", 0))
                    # Also collect dimensions from COMMON declarations (dimension stored there)
                    if vt == "COMMON":
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict):
                                vn = vi.get("name", "").lower()
                                dd = vi.get("dimension", [])
                                if dd and vn not in bd_dim_map:
                                    bd_dim_map[vn] = dd
                # Compute per-variable offset from COMMON declarations
                bd_offsets = {}
                for stmt in body:
                    if not isinstance(stmt, dict) or stmt.get("var_type") != "COMMON": continue
                    offset = 0
                    for vi in stmt.get("variables", []):
                        if not isinstance(vi, dict): continue
                        vn = vi.get("name", "").lower()
                        if not vn: continue
                        ti = bd_type_map.get(vn)
                        if ti:
                            vt_name, char_len, kind = ti
                        else:
                            first = vn[0] if vn else 'x'
                            vt_name = "INTEGER" if first in 'ijklmn' else "REAL"
                            char_len = 0; kind = 0
                        if char_len <= 0: char_len = vi.get("char_len", 0)
                        dd = bd_dim_map.get(vn, vi.get("dimension", []))
                        elem_cnt = 1
                        for d in dd:
                            if isinstance(d, list) and len(d) >= 2:
                                lo, hi = d[0], d[1]
                                if isinstance(lo, str) and lo.lower() in bd_param_map:
                                    lo = int(bd_param_map[lo.lower()])
                                if isinstance(hi, str) and hi.lower() in bd_param_map:
                                    hi = int(bd_param_map[hi.lower()])
                                elem_cnt *= (int(hi) - int(lo) + 1)
                            else:
                                try: elem_cnt *= int(d)
                                except (ValueError, TypeError):
                                    self._diagnostics.append(f"BLOCK DATA: cannot statically evaluate dimension '{d}' for '{vn}'")
                        elem_sz = self._fortran_type_size(vt_name, kind, char_len)
                        bd_offsets[vn] = {'offset': offset, 'type': vt_name, 'elem_size': elem_sz}
                        offset += elem_sz * elem_cnt
                # Get the block name and symbol
                bd_sym = ""
                for stmt in body:
                    if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                        bname = stmt.get("common_name", "").lower()
                        binfo = self._common_block_info.get(bname, {})
                        bd_sym = binfo.get('sym', f'{bname}_')
                        break
                self._emit("// BLOCK DATA initialization for COMMON blocks")
                self._emit("__attribute__((constructor)) static void _f2c_blockdata_init() {")
                self.indent_level += 1
                # Emit typed pointers for COMMON variables used in DATA
                bd_ptr_map = {}
                for vn in common_names_bd:
                    info = bd_offsets.get(vn, {})
                    if not info: continue
                    vt = info.get('type', 'INTEGER')
                    c_type = self._c_type(vt)
                    ptr_name = f"_bd_p_{vn}"
                    bd_ptr_map[vn] = ptr_name
                    self._emit(f"{c_type}* {ptr_name} = reinterpret_cast<{c_type}*>({bd_sym} + {info['offset']});")
                for ds in data_stmts:
                    targets = ds.get("targets", [])
                    values = ds.get("values", [])
                    # Check for ImpliedDo targets
                    has_implied = any(
                        isinstance(t, dict) and t.get("__type__") == "ImpliedDo"
                        for t in targets
                    )
                    if has_implied:
                        for tgt in targets:
                            if not isinstance(tgt, dict): continue
                            if tgt.get("__type__") != "ImpliedDo": continue
                            # Get innermost variable name
                            inner_name = self._ido_innermost_name(tgt)
                            if inner_name not in bd_ptr_map: continue
                            ptr_name = bd_ptr_map[inner_name]
                            info = bd_offsets.get(inner_name, {})
                            val_type = self._c_type(info.get('type', 'INTEGER'))
                            val_strs = [self._expr_str(v) for v in values]
                            val_array = f"_bd_v_{inner_name}"
                            self._emit("{")
                            self.indent_level += 1
                            self._emit("f2c_integer _bd_vi = 0;")
                            self._emit(f"const {val_type} {val_array}[] = {{{', '.join(val_strs)}}};")
                            self._emit_blockdata_ido(tgt, val_array, "_bd_vi", bd_ptr_map, bd_dim_map)
                            self.indent_level -= 1
                            self._emit("}")
                    else:
                        # Simple (non-ImpliedDo) targets — existing handling
                        for i, tgt in enumerate(targets):
                            if not isinstance(tgt, dict): continue
                            tgt_name = tgt.get("name", "").lower()
                            if tgt_name not in common_names_bd: continue
                            info = bd_offsets.get(tgt_name, {})
                            offset = info.get('offset', 0)
                            vt = info.get('type', 'INTEGER')
                            elem_size = info.get('elem_size', 8)
                            c_type = self._c_type(vt)
                            tgt_str = self._expr_str(tgt)
                            if len(targets) == 1 and len(values) > 1:
                                for j, val in enumerate(values):
                                    if tgt_str:
                                        if vt == "CHARACTER" and elem_size > 1:
                                            self._emit(f"std::memcpy({bd_sym} + {offset + j * elem_size}, {self._expr_str(val)}, {elem_size});")
                                        else:
                                            self._emit(f"*reinterpret_cast<{c_type}*>({bd_sym} + {offset + j * elem_size}) = {self._expr_str(val)};")
                            elif i < len(values):
                                val_str = self._expr_str(values[i])
                                if vt == "CHARACTER" and elem_size > 1:
                                    self._emit(f"std::memcpy({bd_sym} + {offset}, {val_str}, {elem_size});")
                                else:
                                    self._emit(f"*reinterpret_cast<{c_type}*>({bd_sym} + {offset}) = {val_str};")
                self.indent_level -= 1
                self._emit("}")
                self._emit()
        else:
            self._char_vars = set()
            body = unit.get("body", [])
            for stmt in body:
                self._emit_statement(stmt)

    def _ido_innermost_name(self, ido: dict) -> str:
        """Extract the innermost variable name from a (possibly nested) ImpliedDo."""
        body = ido.get("body")
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            return self._ido_innermost_name(body)
        if isinstance(body, dict):
            return body.get("name", "").lower()
        return ""

    def _emit_blockdata_ido(self, ido: dict, val_array: str, counter: str,
                            bd_ptr_map: dict, dim_map: dict):
        """Emit nested for loops for an ImpliedDo target in BLOCK DATA.

        Always emits a for loop for the current ImpliedDo.  If the body is
        another ImpliedDo (nested), recurses.  Otherwise emits the actual
        array assignment (leaf), reading from val_array[counter].
        """
        body = ido.get("body")
        var = ido.get("var", "i")
        start = self._expr_str(ido.get("start"))
        end = self._expr_str(ido.get("end"))

        # Every ImpliedDo generates a for loop
        self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += 1) {{")
        self.indent_level += 1

        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            # Nested: recurse (inner loops and/or leaf)
            self._emit_blockdata_ido(body, val_array, counter, bd_ptr_map, dim_map)
        else:
            # Leaf: body is FunctionCall (e.g. skip(i,j)) or Identifier
            if isinstance(body, dict):
                name = body.get("name", "").lower()
                ptr = bd_ptr_map.get(name, "")
                if ptr:
                    args = body.get("args", [])
                    dd = dim_map.get(name, [])

                    # Build column-major index expression
                    if args and len(args) > 1 and len(dd) >= 2:
                        # Compute strides for each dimension
                        dim_sizes = []
                        for d in dd:
                            if isinstance(d, list) and len(d) >= 2:
                                dim_sizes.append(int(d[1]) - int(d[0]) + 1)
                            elif isinstance(d, list) and len(d) == 1:
                                try:
                                    dim_sizes.append(int(d[0]))
                                except (ValueError, TypeError):
                                    dim_sizes.append(1)
                            else:
                                try:
                                    dim_sizes.append(int(d))
                                except (ValueError, TypeError):
                                    dim_sizes.append(1)
                        strides = [1]
                        for ds in dim_sizes[:-1]:
                            strides.append(strides[-1] * ds)
                        idx_parts = []
                        for ai, arg in enumerate(args):
                            arg_expr = self._expr_str(arg)
                            term = f"({arg_expr} - 1)"
                            if ai > 0 and strides[ai] != 1:
                                term = f"{term} * {strides[ai]}"
                            idx_parts.append(term)
                        idx_str = " + ".join(idx_parts)
                    elif args:
                        idx_str = f"({self._expr_str(args[0])} - 1)"
                    else:
                        idx_str = "0"

                    self._emit(f"{ptr}[{idx_str}] = {val_array}[{counter}];")
                    self._emit(f"{counter}++;")

        self.indent_level -= 1
        self._emit("}")

    def _get_implicit_type(self, unit: dict, vname: str) -> str:
        """Resolve the C++ type for a variable using IMPLICIT rules from the source.
        Falls back to the Fortran default: I-N → f2c_integer, others → f2c_real.
        Returns 'f2c_real' for empty names (safe default).
        """
        body = unit.get("body", [])
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "IMPLICIT":
                rules = stmt.get("implicit_rules", None)
                if rules is None:
                    continue
                if not rules:
                    # IMPLICIT NONE — should not reach here, but treat as REAL
                    return self._c_type("REAL")
                first = vname[0].lower() if vname else ''
                fort_type = rules.get(first, "")
                return self._c_type(fort_type) if fort_type else self._c_type("REAL")
        # Fortran default
        first = vname[0].lower() if vname and vname[0] else ''
        if first and first in 'ijklmn':
            return self._c_type("INTEGER")
        return self._c_type("REAL")

    def _distribute_data_values(self, targets: list, values: list, stmt: dict) -> dict:
        """Distribute flat DATA values to targets using per-group boundaries.

        The parser stores target_groups/value_groups lists that map /.../ groups
        to their targets and values.  Each group's last target gets all remaining
        values in that group (for array initialization).
        """
        data_map = {}
        val_idx = 0
        tgt_idx = 0
        tgs = stmt.get("target_groups", [])
        vgs = stmt.get("value_groups", [])
        if tgs and vgs and len(tgs) == len(vgs):
            for gi in range(len(tgs)):
                n_tgts = tgs[gi]
                n_vals = vgs[gi]
                for ti in range(n_tgts):
                    if tgt_idx >= len(targets):
                        break
                    tgt = targets[tgt_idx]
                    tgt_idx += 1
                    if not isinstance(tgt, dict):
                        continue
                    tgt_name = tgt.get("name", "")
                    if not tgt_name:
                        continue
                    tgt_low = tgt_name.lower()
                    n_needed = n_vals - (n_tgts - 1) if ti == n_tgts - 1 else 1
                    if n_needed <= 0:
                        n_needed = 1
                    vals = []
                    for _ in range(n_needed):
                        if val_idx < len(values):
                            v = values[val_idx]
                            val_idx += 1
                            if isinstance(v, dict):
                                raw, lit_type = self._resolve_data_node(v)
                                if lit_type == "HOLLERITH":
                                    vals.append(("HOLLERITH", raw))
                                elif isinstance(raw, str) and raw.startswith("'"):
                                    vals.append(self._fort_string_to_cpp(raw))
                                else:
                                    vals.append(raw)
                            else:
                                vals.append(v)
                    if vals:
                        data_map[tgt_low] = vals
        else:
            # Fallback: 1 value per target
            for i, tgt in enumerate(targets):
                if not isinstance(tgt, dict) or val_idx >= len(values):
                    continue
                if not tgt.get("name"):
                    continue
                v = values[val_idx]
                val_idx += 1
                if isinstance(v, dict):
                    raw, lit_type = self._resolve_data_node(v)
                    if lit_type == "HOLLERITH":
                        data_map[tgt["name"].lower()] = [("HOLLERITH", raw)]
                    elif isinstance(raw, str) and raw.startswith("'"):
                        data_map[tgt["name"].lower()] = [self._fort_string_to_cpp(raw)]
                    else:
                        data_map[tgt["name"].lower()] = [raw]
                else:
                    data_map[tgt["name"].lower()] = [v]
        return data_map

    def _build_data_map(self, units: list) -> dict:
        """Scan all units' body for DataStmt and build {varname: [values]} map.
        Only handles simple Identifier targets (no ArrayRef, no ImpliedDo)."""
        data_map = {}
        param_vals = getattr(self, '_param_values', {})
        # Collect DATA from all units, preferring PROGRAM over SUBROUTINE for COMMON vars
        program_data = {}
        sub_data = {}
        for unit in units:
            utype = unit.get("__type__", "")
            target_map = program_data if utype == "Program" else sub_data
            for stmt in unit.get("body", []):
                if not isinstance(stmt, dict):
                    continue
                if stmt.get("__type__") != "DataStmt":
                    continue
                targets = stmt.get("targets", [])
                values = stmt.get("values", [])
                values = self._expand_data_repeat_counts(values, param_vals)
                # Skip if any target is ImpliedDo or ArrayRef (handled by _emit_data)
                has_complex = False
                for t in targets:
                    tt = t.get("__type__", "") if isinstance(t, dict) else type(t).__name__
                    if tt in ("ImpliedDo", "ArrayRef", "SubstringRef"):
                        has_complex = True
                        break
                if has_complex:
                    continue
                if len(targets) == 1 and len(values) > 1:
                    tgt = targets[0]
                    if isinstance(tgt, dict):
                        tgt_name = tgt.get("name", "")
                        if tgt_name:
                            vals = []
                            for v in values:
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                            if vals:
                                target_map[tgt_name.lower()] = vals
                else:
                    # Build dimension map from all units' bodies
                    dim_map = {}
                    for u in units:
                        ubody = u.get("body", []) if isinstance(u, dict) else []
                        dim_map.update(self._get_body_dim_map(ubody))
                    val_idx = 0
                    for i, tgt in enumerate(targets):
                        if not isinstance(tgt, dict):
                            continue
                        tgt_name = tgt.get("name", "")
                        if not tgt_name:
                            continue
                        tgt_low = tgt_name.lower()
                        # Determine how many values this target consumes
                        n_needed = dim_map.get(tgt_low, 1)
                        vals = []
                        for _ in range(n_needed):
                            if val_idx < len(values):
                                v = values[val_idx]
                                val_idx += 1
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                        if vals:
                            target_map[tgt_low] = vals
        # Merge: program DATA takes priority over subroutine DATA for COMMON
        data_map = {}
        data_map.update(sub_data)
        data_map.update(program_data)  # program overrides
        return data_map

    @staticmethod
    def _get_body_dim_map(body: list) -> dict:
        """Scan body for Declaration and build {vname_lower: total_element_count}.
        Scalars return count 1, arrays return product of all dimensions."""
        dim_map = {}
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            stmt_dims = stmt.get("dimension", [])
            for vi in stmt.get("variables", []):
                if not isinstance(vi, dict):
                    continue
                vname = vi.get("name", "").lower()
                if not vname:
                    continue
                dims = vi.get("dimension", [])
                if not dims:
                    dims = stmt_dims
                if vname in dim_map:
                    continue
                if not dims:
                    dim_map[vname] = 1  # scalar
                else:
                    total = 1
                    for d in dims:
                        if isinstance(d, list) and len(d) == 1:
                            val = d[0]
                            if isinstance(val, (int, str)):
                                try:
                                    total *= int(val)
                                except (ValueError, TypeError):
                                    total *= 1
                            else:
                                total *= 1
                        elif isinstance(d, list) and len(d) >= 2:
                            # Range: [lo, hi]
                            try:
                                hi = int(d[1])
                                lo = int(d[0])
                                total *= (hi - lo + 1)
                            except (ValueError, TypeError):
                                total *= 1
                        elif isinstance(d, int):
                            total *= d
                        else:
                            total *= 1
                    dim_map[vname] = total
        return dim_map

    def _fortran_type_size(self, fort_type: str, kind: int = 0, char_len: int = 0) -> int:
        """Return byte size of a Fortran type, respecting kind and -i8/-r8 defaults.
        
        With -i8: INTEGER → 8 bytes, INTEGER*4 → 4 bytes, etc.
        With -r8: REAL → 8 bytes, REAL*4 → 4 bytes, etc.
        
        LOGICAL promotion depends on compiler:
        - gfortran -i8: LOGICAL → 8 bytes (matches -fdefault-integer-8)
        - ifort   -i8: LOGICAL stays at 4 bytes
        """
        t = fort_type.upper()
        if t == "CHARACTER":
            return max(1, char_len) if char_len > 0 else 1
        if t == "DOUBLE PRECISION" or t == "DOUBLE":
            return 8
        if t == "COMPLEX":
            rw = getattr(self, 'real_width', 4)
            return 2 * (rw if rw in (4, 8) else 4)  # 2 * real_width (8 for default REAL*4, 16 for REAL*8)
        if t == "LOGICAL":
            kind_map = {1: 1, 2: 2, 4: 4, 8: 8}
            default_sz = kind_map.get(kind, 0)
            if default_sz:
                return default_sz
            # Bare LOGICAL (no kind): size depends on -i8 flag
            # Verified: both gfortran (-fdefault-integer-8) and ifort (-i8)
            # promote LOGICAL to 8 bytes.
            if getattr(self, 'int_width', 4) == 8:
                return 8
            return 4  # Default: 4-byte LOGICAL
        if t == "INTEGER":
            kind_map = {1: 1, 2: 2, 4: 4, 8: 8}
            if kind in kind_map:
                return kind_map[kind]
            return getattr(self, 'int_width', 4)  # 4 without -i8, 8 with -i8
        if t == "REAL":
            kind_map = {4: 4, 8: 8}
            if kind in kind_map:
                return kind_map[kind]
            return getattr(self, 'real_width', 4)  # 4 without -r8, 8 with -r8
        if t == "INTEGER*1":  return 1
        if t == "INTEGER*2":  return 2
        if t == "INTEGER*4":  return 4
        if t == "INTEGER*8":  return 8
        if t == "BYTE":       return 1
        if t == "REAL*4":     return 4
        if t == "REAL*8":     return 8
        if t == "REAL*16":    return 16
        if t == "LOGICAL*1":  return 1
        if t == "LOGICAL*2":  return 2
        if t == "LOGICAL*4":  return 4
        if t == "COMPLEX*8":  return 8
        if t == "COMPLEX*16": return 16
        if t == "COMPLEX*32": return 32
        if "COMPLEX" in t:
            rw = getattr(self, 'real_width', 4)
            return 2 * (rw if rw in (4, 8) else 4)
        return 8  # default fallback (f2c_real with -r8)

    def _common_block_name(self, raw_name: str) -> str:
        """Return the Fortran ABI symbol name for a COMMON block.
        
        Uses the compiler-specific name_suffix (e.g., '_' for gfortran,
        '' for ifort) to generate ABI-compatible symbols.
        gfortran: 'scr_'   ifort: 'scr'
        Blank: '' → '__BLNK__' (or appropriate)."""
        if raw_name:
            return raw_name.lower() + self.name_suffix
        return "__BLNK__"

    def _collect_equivalence_info(self, body: list, common_names: set) -> dict:
        """Scan body for Equivalence nodes and map alias variables to base variables.

        Returns {alias_var_name: [(base_name, base_indices, alias_indices), ...]}
        where each tuple maps one EQUIVALENCE group.  Multiple entries for the same
        alias occur when separate EQUIVALENCE groups partition an array across
        several base variables (e.g., XBEAMS(1..4) → XBEAMC..XBEAMF).

        Also populates self._equiv_substr_info with substring reference info
        for pairs that have character substring references.
        """
        self._equiv_substr_info = {}
        self._equiv_raw_groups = []  # [[(name, indices), ...], ...]
        equiv_map: dict[str, list] = {}
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Equivalence":
                continue
            for group in stmt.get("groups", []):
                if not group or len(group) < 2:
                    continue
                # Save raw group for later DATA merging
                raw_group = []
                for var in group:
                    vname = var.get("name", "").lower()
                    indices = [int(v) if isinstance(v, (int, float)) else 1 for v in var.get("indices", [1])]
                    raw_group.append((vname, indices))
                self._equiv_raw_groups.append(raw_group)
                # Find which variable in this group is a COMMON array element
                array_var = None
                array_indices = None
                for var in group:
                    vname = var.get("name", "").lower()
                    indices = var.get("indices", [])
                    if vname in common_names:
                        array_var = vname
                        array_indices = indices if indices else [1]
                        break
                # Capture character substring info for offset computation
                for var in group:
                    ssi = var.get("substr_start")
                    sei = var.get("substr_end")
                    if ssi is not None:
                        _ss = ssi.get("value") if isinstance(ssi, dict) else ssi
                        _se = sei.get("value") if isinstance(sei, dict) else sei
                        for other in group:
                            ov = other.get("name", "").lower()
                            oi = other.get("indices", [])
                            if ov != var.get("name", "").lower():
                                key = (var.get("name", "").lower(), ov)
                                if key not in self._equiv_substr_info:
                                    self._equiv_substr_info[key] = {}
                                self._equiv_substr_info[key][var.get("name", "").lower()] = (_ss, _se)

                if array_var is not None:
                    # COMMON-based EQUIVALENCE: all non-common vars alias the common element
                    for var in group:
                        vname = var.get("name", "").lower()
                        indices = var.get("indices", [])
                        if vname != array_var and vname not in common_names:
                            equiv_map.setdefault(vname, []).append(
                                (array_var, array_indices, indices))
                else:
                    # Local-to-local EQUIVALENCE: pick first variable with indices as base
                    base_var = None
                    base_indices = None
                    for var in group:
                        vname = var.get("name", "").lower()
                        indices = var.get("indices", [])
                        if indices:
                            base_var = vname
                            base_indices = indices
                            break
                    if base_var is None:
                        # Scalar-to-scalar: no indices, just use the first variable
                        base_var = group[0].get("name", "").lower()
                        base_indices = [1]
                    # Map all other variables as aliases of the base
                    for var in group:
                        vname = var.get("name", "").lower()
                        indices = var.get("indices", [])
                        if vname != base_var and vname not in common_names:
                            equiv_map.setdefault(vname, []).append(
                                (base_var, base_indices if base_indices else [1],
                                 indices if indices else [1]))
        # Simplify: when an alias maps to multiple COMMON variables, keep only the
        # mapping to the COMMON variable with the smallest byte offset (the array
        # base).  Offsets are available from _common_var_offsets when called from
        # _emit_equivalence_refs (which is the main consumer); fall back to the
        # smallest alias index when offsets are not yet computed.
        merged: dict[str, tuple] = {}
        for aname, eq_list in equiv_map.items():
            if len(eq_list) == 1:
                merged[aname] = eq_list[0]
                continue
            # Multi-mapping: pick the COMMON base with minimum offset.
            common_candidates = []
            non_common = []
            has_offsets = hasattr(self, '_common_var_offsets')
            for (bname, bindices, aindices) in eq_list:
                if bname in common_names and has_offsets:
                    common_candidates.append(
                        (self._common_var_offsets.get(bname, 999999), bname, bindices, aindices))
                elif bname in common_names and not has_offsets:
                    common_candidates.append(
                        (0, bname, bindices, aindices))
                else:
                    non_common.append((bname, bindices, aindices))
            if common_candidates:
                if has_offsets:
                    common_candidates.sort(key=lambda x: x[0])
                _, bname, bindices, aindices = common_candidates[0]
                merged[aname] = (bname, bindices, [aindices[0]])
            elif non_common:
                merged[aname] = non_common[0]
            else:
                merged[aname] = eq_list[0]
        return merged

    def _collect_equiv_alias_names(self, body: list, common_names: set) -> set:
        """Return set of EQUIVALENCE alias variable names (not base names).

        For each EQUIVALENCE group, the first variable with indices (or the
        first variable for scalar-to-scalar) is the base.  All other variables
        in the group are aliases.  Commmon variables are always bases.
        """
        aliases = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                for group in stmt.get("groups", []):
                    if not group or len(group) < 2:
                        continue
                    # Find if any variable in this group is a COMMON variable
                    base_var = None
                    for var in group:
                        vname = var.get("name", "").lower()
                        if vname in common_names:
                            base_var = vname
                            break
                    if base_var is None:
                        # Local-to-local: first variable with indices is base
                        for var in group:
                            indices = var.get("indices", [])
                            if indices:
                                base_var = var.get("name", "").lower()
                                break
                    if base_var is None:
                        # Scalar-to-scalar: first variable is base
                        base_var = group[0].get("name", "").lower()
                    # All other variables are aliases
                    for var in group:
                        vname = var.get("name", "").lower()
                        if vname != base_var:
                            aliases.add(vname)
        return aliases

    def _expand_equiv_storage(self, equiv_map: dict, body: list, common_names: set):
        """Expand EQUIVALENCE storage variables to accommodate aliases.
        
        When an alias extends beyond the base variable's allocation, the base
        (storage) variable's first dimension must be expanded to avoid buffer
        overflow. Also tracks expanded sizes in _equiv_expanded_sizes for use
        during C++ declaration emission.
        
        _equiv_orig_dims must be cleared per-unit at the start to prevent
        cross-file contamination: two files may define the same variable name
        with incompatible dimensions (e.g. TAB1(6) vs TAB1(10,9)).
        """
        # Clear per-unit EQUIVALENCE multi-dim tracking to avoid cross-file
        # contamination when the same variable name appears in multiple files
        # with different dimensions.  Must run BEFORE the early-return check
        # below so that units WITHOUT EQUIVALENCE also clear stale state.
        self._equiv_orig_dims.clear()
        if not equiv_map:
            return
        # Build body_dims: dimension info from body declarations
        body_dims: dict[str, list] = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    vn = vi.get("name", "").lower()
                    dd = vi.get("dimension", [])
                    if vn and dd:
                        body_dims[vn] = dd
        for aname, (bname, bindices, aindices) in list(equiv_map.items()):
            if bname in common_names:
                # COMMON-based: already handled by COMMON block extension
                continue
            alias_dims = body_dims.get(aname)
            if not alias_dims:
                continue
            alias_size = self._compute_total_size(alias_dims)
            if alias_size <= 1:
                continue
            base_dims = body_dims.get(bname)
            if not base_dims:
                # Base is a scalar (no dimensions) — treat as size 1 so that
                # the alias array can trigger storage expansion below.
                base_size = 1
            else:
                base_size = self._compute_total_size(base_dims)
            # Compute 0-based pointer offset with multi-dimensional support.
            # For column-major: flat_idx_0based = (i-1) + (j-1)*dim1
            if bindices and aindices and len(bindices) >= 2 and len(aindices) >= 2 and len(base_dims) >= 1:
                base_dim0 = int(base_dims[0][0]) if isinstance(base_dims[0], list) else int(base_dims[0])
                bi_flat = (int(bindices[0]) - 1) + (int(bindices[1]) - 1) * base_dim0
                ai_flat = (int(aindices[0]) - 1) + (int(aindices[1]) - 1) * base_dim0
                _ptr_off = bi_flat - ai_flat
            else:
                _bi_str = str(bindices[0]) if bindices else ""
                _ai_str = str(aindices[0]) if aindices else ""
                _bi_ok = _bi_str.lstrip('-').isdigit()
                _ai_ok = _ai_str.lstrip('-').isdigit()
                if _bi_ok and _ai_ok:
                    _ptr_off = int(_bi_str) - int(_ai_str)
                else:
                    _ptr_off = 0
            if _ptr_off < 0:
                # Swap: alias becomes base (storage), base becomes alias
                new_base_name = aname
                new_alias_name = bname
                new_bindices = aindices
                new_aindices = bindices
                if new_alias_name.lower() not in equiv_map:
                    equiv_map[new_alias_name.lower()] = (new_base_name, new_bindices, new_aindices)
                if aname.lower() in equiv_map:
                    del equiv_map[aname.lower()]
                # Compute flat offset for swapped case (multi-dim support)
                if len(new_bindices) >= 2 and len(new_aindices) >= 2 and len(base_dims) >= 1:
                    bdim1_sw = int(base_dims[0][0]) if isinstance(base_dims[0], list) else int(base_dims[0])
                    _bi2 = (int(new_bindices[0]) - 1) + (int(new_bindices[1]) - 1) * bdim1_sw
                    _ai2 = (int(new_aindices[0]) - 1) + (int(new_aindices[1]) - 1) * bdim1_sw
                    _ptr_off = _bi2 - _ai2
                else:
                    _bi2 = int(new_bindices[0])
                    _ai2 = int(new_aindices[0])
                    _ptr_off = _bi2 - _ai2
                alias_size, base_size = base_size, alias_size
                alias_dims, base_dims = base_dims, alias_dims
                bname = new_base_name
            # Save original write size and track expanded size
            if bname.lower() not in self._equiv_write_sizes:
                self._equiv_write_sizes[bname.lower()] = base_size if base_size > 0 else 1
            group_span = max(base_size, _ptr_off + alias_size)
            if base_size > 0 and group_span > base_size:
                self._equiv_expanded_sizes[bname.lower()] = group_span
                # Save original multi-dimensional dimensions before overwriting
                # (needed by _emit_declaration to emit a 2D wrapper over flat buffer)
                _orig_base_dims = body_dims.get(bname, [])
                if len(_orig_base_dims) >= 2:
                    self._equiv_orig_dims[bname] = list(_orig_base_dims)
                # Modify body AST declaration directly
                for stmt in body:
                    if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict) and vi.get("name", "").lower() == bname:
                                vi["dimension"] = [[group_span]]
                                break

    def _merge_equiv_data_values(self, data_map: dict, common_names: set):
        """Merge DATA values across EQUIVALENCE groups into expanded base arrays.

        When multiple variables (A, B) are EQUIVALENCE'd through a common bridge
        variable (C), e.g. A(1) ≡ C(1) and B(1) ≡ C(N), the generator expands A
        to accommodate C's full span but only initializes A's DATA values.  The
        DATA for B (which falls within the expanded region) is left uninitialized.

        This method detects such patterns in self._equiv_raw_groups and merges
        DATA values from all overlapping variables into the expanded base.
        """
        expanded = getattr(self, '_equiv_expanded_sizes', {})
        if not expanded:
            return
        raw_groups = getattr(self, '_equiv_raw_groups', [])
        if not raw_groups:
            return

        # Helper: get first dimension size for a variable (stride for column-major)
        def _get_stride(vname: str, default_span: int) -> int:
            dims = self._get_var_dim(vname)
            if dims and isinstance(dims[0], list) and len(dims[0]) > 0:
                try:
                    return int(dims[0][0])
                except (ValueError, TypeError, IndexError):
                    pass
            return default_span

        # Helper: compute flat 1-based index from multi-dimensional indices
        def _flat_index(indices: list, stride: int) -> int:
            if len(indices) >= 2:
                return (int(indices[0]) - 1) + (int(indices[1]) - 1) * stride + 1
            return int(indices[0])

        # Build a map: variable name -> set of EQUIVALENCE group indices it belongs to
        var_to_groups: dict[str, set] = {}
        for gi, group in enumerate(raw_groups):
            for vname, _ in group:
                var_to_groups.setdefault(vname, set()).add(gi)

        # Find bridge variables: variables that appear in 2+ groups
        bridge_vars = {v for v, gs in var_to_groups.items() if len(gs) >= 2}

        # For each expanded base variable, trace through bridges to find
        # other variables whose DATA should be merged into it.
        for base_name, span in expanded.items():
            if base_name in common_names:
                continue
            if base_name not in data_map:
                continue
            base_data = list(data_map[base_name])

            # Find which groups this base belongs to
            base_groups = var_to_groups.get(base_name, set())
            # Find bridge variables that share a group with this base
            for bridge in bridge_vars:
                bridge_groups = var_to_groups.get(bridge, set())
                shared = base_groups & bridge_groups
                if not shared:
                    continue
                # Compute base offset within the bridge
                # For pair (base(index_b), bridge(index_br)): base[i] = bridge[i + br - b]
                # So base's first element is at bridge[(b-1) + br - b] = bridge[br-1]
                # Offsets are: base starts at (bridge_idx - base_idx) in the bridge storage
                # For multi-dimensional indices, compute flat column-major 1-based index.
                base_offset_in_bridge = 0
                for gi in shared:
                    bridge_idx = None
                    base_idx = None
                    for vname, vindices in raw_groups[gi]:
                        if vname == bridge and vindices:
                            b_stride = _get_stride(bridge, span)
                            bridge_idx = _flat_index(vindices, b_stride)
                        elif vname == base_name and vindices:
                            base_idx = int(vindices[0])
                    if bridge_idx is not None and base_idx is not None:
                        base_offset_in_bridge = bridge_idx - base_idx
                        break

                # Find other variables that share a group with the same bridge
                for gi in bridge_groups - shared:
                    for vname, vindices in raw_groups[gi]:
                        if vname == base_name or vname == bridge:
                            continue
                        # Also check common_names — skip COMMON variables as storage
                        if vname in common_names:
                            continue
                        if vname not in data_map:
                            continue
                        # Compute this var's offset within the bridge
                        # For pair (var(index_v), bridge(index_br)): var[i] = bridge[i + br - v]
                        # So var's first element is at bridge[br - v] relative to bridge base
                        var_offset_in_bridge = 0
                        br_idx2 = None
                        v_idx2 = None
                        for vn2, vi2 in raw_groups[gi]:
                            if vn2 == bridge and vi2:
                                b_stride2 = _get_stride(bridge, span)
                                br_idx2 = _flat_index(vi2, b_stride2)
                            elif vn2 == vname and vi2:
                                v_idx2 = int(vi2[0])
                        if br_idx2 is not None and v_idx2 is not None:
                            var_offset_in_bridge = br_idx2 - v_idx2
                        # Offset relative to base
                        rel_offset = var_offset_in_bridge - base_offset_in_bridge
                        if rel_offset < 0:
                            # This var starts before the base — skip (base not the storage)
                            continue
                        # Merge DATA values at the computed offset
                        var_data = data_map.get(vname, [])
                        if not var_data:
                            continue
                        # Extend base_data if needed
                        needed_len = rel_offset + len(var_data)
                        while len(base_data) < needed_len:
                            base_data.append(0)
                        # Place values, but don't overwrite existing (base's own DATA wins)
                        for j, val in enumerate(var_data):
                            idx = rel_offset + j
                            if idx < len(base_data):
                                if base_data[idx] == 0 or idx >= len(data_map.get(base_name, [])):
                                    base_data[idx] = val
                            else:
                                base_data.append(val)
            if base_data != list(data_map[base_name]):
                data_map[base_name] = base_data

    def _emit_equivalence_refs(self, equiv_map: dict, scope_unit: dict, common_names: set):
        """Emit C++ reference declarations for EQUIVALENCE aliases."""
        if not equiv_map:
            return
        # Pre-scan scope body for explicit variable types
        body = scope_unit.get("body", [])
        explicit_types = {}  # varname -> C++ type
        var_dims = {}  # varname -> dimension list
        var_char_len = {}  # varname -> character length (for CHARACTER vars)
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA"):
                    continue
                kind = stmt.get("kind", 0)
                decl_char_len = stmt.get("length", 0)
                if kind:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if vn:
                            # Collect character length info
                            char_len = vi.get("char_len", 0) or decl_char_len
                            if vt == "CHARACTER" and char_len > 0:
                                var_char_len[vn] = char_len
                            if vt:  # Only set type when explicitly declared
                                ctype = self._c_type(vt) if vt else ""
                                if ctype:
                                    explicit_types[vn] = ctype
                            dims = vi.get("dimension", [])
                            if dims:
                                var_dims[vn] = dims
        # Emit shared buffers for CHARACTER EQUIVALENCE groups with different lengths.
        # These groups use a raw char buffer instead of referencing the base variable,
        # to avoid buffer overflow when alias char_len differs from base char_len.
        buf_info = getattr(self, '_equiv_char_buffers', None)
        buf_group_vars = set()
        if buf_info:
            for buf_id, group_vars in buf_info.items():
                # group_vars entries are (name, char_len, offset, array_dims_or_None)
                def _entry_total_size(vn, cl, offset, arr_dims):
                    sz = cl
                    if arr_dims:
                        total_elems = 1
                        for d in arr_dims:
                            if isinstance(d, list) and len(d) >= 2:
                                try:
                                    total_elems *= (int(d[1]) - int(d[0]) + 1)
                                except (ValueError, TypeError):
                                    pass
                            elif isinstance(d, list) and len(d) >= 1:
                                try:
                                    total_elems *= int(d[0])
                                except (ValueError, TypeError):
                                    pass
                            else:
                                try:
                                    total_elems *= int(d)
                                except (ValueError, TypeError):
                                    pass
                        sz *= max(1, total_elems)
                    return offset + sz
                buf_size = max(_entry_total_size(vn, cl, offset, arr_dims) for vn, cl, offset, arr_dims in group_vars)
                self._emit(f"char {buf_id}[{buf_size}] = {{}};")
                for vn, cl, offset, arr_dims in group_vars:
                    safe_vn = _safe_ident(vn)
                    if arr_dims:
                        # Array base: emit as reference to array so that array
                        # element access (e.g., c(1) -> c[0]) works correctly.
                        total_elems = 1
                        for d in arr_dims:
                            if isinstance(d, list) and len(d) >= 2:
                                try:
                                    total_elems *= (int(d[1]) - int(d[0]) + 1)
                                except (ValueError, TypeError):
                                    pass
                            elif isinstance(d, list) and len(d) >= 1:
                                try:
                                    total_elems *= int(d[0])
                                except (ValueError, TypeError):
                                    pass
                            else:
                                try:
                                    total_elems *= int(d)
                                except (ValueError, TypeError):
                                    pass
                        if total_elems < 1:
                            total_elems = 1
                        if offset > 0:
                            self._emit(f"f2c::fstring<{cl}> (&{safe_vn})[{total_elems}] = *reinterpret_cast<f2c::fstring<{cl}>(*)[{total_elems}]>({buf_id} + {offset});")
                        else:
                            self._emit(f"f2c::fstring<{cl}> (&{safe_vn})[{total_elems}] = *reinterpret_cast<f2c::fstring<{cl}>(*)[{total_elems}]>({buf_id});")
                        # Save dimensions so _expr_str treats c(1) as array access, not function call
                        if vn not in self._declared_dims:
                            self._declared_dims[vn] = arr_dims
                    else:
                        if offset > 0:
                            self._emit(f"f2c::fstring<{cl}>& {safe_vn} = *reinterpret_cast<f2c::fstring<{cl}>*>({buf_id} + {offset});")
                        else:
                            self._emit(f"f2c::fstring<{cl}>& {safe_vn} = *reinterpret_cast<f2c::fstring<{cl}>*>({buf_id});")
                    self._local_var_types[vn] = f"f2c::fstring<{cl}>"
                    buf_group_vars.add(vn)
        self._emit("// EQUIVALENCE aliases")
        # Topological sort: if alias A depends on alias B as its base (A.base_name
        # is also an equivalence alias), B must be emitted before A.
        equiv_keys = set(equiv_map.keys())
        def _equiv_sort_key(vn):
            base = equiv_map[vn][0]
            if base in equiv_keys:
                return (1, base)  # depends on another equiv alias → emit later
            return (0, vn)       # no dependency → emit first
        for vname in sorted(equiv_map, key=_equiv_sort_key):
            if vname in buf_group_vars:
                continue
            base_name, indices, alias_indices = equiv_map[vname]
            safe_name = _safe_ident(vname)
            safe_base = _safe_ident(base_name)
            c_type = explicit_types.get(vname, self._get_implicit_type(scope_unit, vname))
            # For Cray pointer variables in EQUIVALENCE, use f2c_i8 (always 8 bytes in ifort)
            # to match the pointer size, not the base variable's type which may differ.
            _pm = getattr(self, '_pointee_map', {})
            if vname in _pm.values() and c_type not in ("f2c_i8", "f2c_ptr_int"):
                c_type = "f2c_i8"
            base_dims = self._get_var_dim(base_name) or var_dims.get(base_name, [])
            alias_dims = self._get_var_dim(vname) or var_dims.get(vname, [])

            # Special handling for character-type EQUIVALENCE with COMMON base.
            # Character types use f2c::fstring<N> which cannot be directly aliased
            # via C++ references when character lengths differ (e.g. fstring<3> vs
            # fstring<6>).  Instead, emit a reinterpret_cast from the COMMON buffer.
            if (c_type == "char" and base_name in common_names
                    and hasattr(self, '_common_var_offsets')):
                char_len = var_char_len.get(vname, 0)
                if char_len > 0 and hasattr(self, '_common_var_to_block'):
                    buf_name = self._common_var_to_block.get(base_name, "")
                    binfo = self._common_block_info.get(buf_name, {})
                    buf_sym = binfo.get('sym', '')
                    if buf_sym:
                        base_offset = self._common_var_offsets.get(base_name, 0)
                        # Get base element size for index-based byte offset
                        base_types = self._common_var_types_info.get(base_name, ('', 1, 0))
                        base_char_len = base_types[1] if len(base_types) > 1 else 1
                        base_elem_size = max(1, base_char_len)
                        idx = int(indices[0]) if indices else 1
                        index_offset = (idx - 1) * base_elem_size
                        total_offset = base_offset + max(0, index_offset)

                        if alias_dims:
                            # Array alias: emit as f2c::fstring<N>(&name)[count]
                            resolved = []
                            for d in alias_dims:
                                if isinstance(d, list) and len(d) >= 2:
                                    try:
                                        rd = int(d[1]) - int(d[0]) + 1
                                    except (ValueError, TypeError):
                                        rd = 1
                                elif isinstance(d, list) and len(d) >= 1:
                                    try:
                                        rd = int(d[0])
                                    except (ValueError, TypeError):
                                        rd = 1
                                else:
                                    try:
                                        rd = int(d)
                                    except (ValueError, TypeError):
                                        rd = 1
                                resolved.append(rd)
                            brackets = ''.join(f'[{d}]' for d in resolved) if resolved else ''
                            self._emit(f"f2c::fstring<{char_len}>(&{safe_name}){brackets}"
                                       f" = *reinterpret_cast<f2c::fstring<{char_len}>(*){brackets}>"
                                       f"({buf_sym} + {total_offset});")
                        else:
                            # Scalar alias
                            self._emit(f"f2c::fstring<{char_len}>& {safe_name}"
                                       f" = *reinterpret_cast<f2c::fstring<{char_len}>*>("
                                       f"{buf_sym} + {total_offset});")

                        if vname not in self._declared_dims:
                            self._declared_dims[vname] = alias_dims
                        self._local_var_types[vname] = f"f2c::fstring<{char_len}>"
                        continue  # Skip the rest of the EQUIVALENCE emit logic

            if base_name in common_names:
                if alias_dims and len(indices) == 1 and str(indices[0]) == "1":
                    # Full-array alias of a COMMON array
                    elem_count = self._compute_total_size(alias_dims)
                    base_elem_count = self._compute_total_size(base_dims) if base_dims else 0
                    # Check type compatibility: if alias type differs from COMMON
                    # base type, use reinterpret_cast even when element counts match.
                    base_fort_type = (self._common_var_types_info.get(base_name, (None, 0, 0))[0]
                                      if hasattr(self, '_common_var_types_info') else None)
                    types_match = True
                    if base_fort_type is not None:
                        base_c_type = self._c_type(base_fort_type)
                        types_match = (base_c_type == c_type)
                    if elem_count == base_elem_count and types_match:
                        # Same size and same type: reference the same variable
                        if len(alias_dims) == 2:
                            alias_type = f"f2c::arr<{c_type}, 2>"
                        elif len(alias_dims) == 3:
                            alias_type = f"f2c::arr<{c_type}, 3>"
                        else:
                            alias_type = f"f2c::arr<{c_type}>"
                        # Check if base is a different arr_view/common_arr variant -> use auto&
                        base_type = self._local_var_types.get(base_name, "")
                        if base_type and base_type != alias_type:
                            # Alias has different dimensionality from base
                            # (e.g. S(12,12) ≡ KE(144)).  auto& would deduce base's
                            # type (1D), not the alias type (2D).  Emit a new arr
                            # wrapping the base's data pointer with alias dims.
                            _ad = alias_dims
                            _resolved = []
                            for _d in _ad:
                                if isinstance(_d, list) and len(_d) >= 2:
                                    try:
                                        _resolved.append(str(int(_d[1]) - int(_d[0]) + 1))
                                    except (ValueError, TypeError):
                                        _resolved.append("0")
                                elif isinstance(_d, list) and len(_d) >= 1:
                                    try:
                                        _resolved.append(str(int(_d[0])))
                                    except (ValueError, TypeError):
                                        _resolved.append("0")
                                else:
                                    try:
                                        _resolved.append(str(int(_d)))
                                    except (ValueError, TypeError):
                                        _resolved.append("0")
                            _n_dim = len(_resolved)
                            _arr_type = alias_type
                            self._emit(f"{_arr_type} {safe_name}({safe_base}.data(), std::array<int, {_n_dim}>{{{', '.join(_resolved)}}});")
                            self._local_var_types[vname] = _arr_type
                        else:
                            self._emit(f"{alias_type}& {safe_name} = {safe_base};")
                        self._local_var_types[vname] = alias_type
                    else:
                        # Different size or different type: use reinterpret_cast from COMMON buffer
                        buf_sym = self._common_block_info.get(
                            self._common_var_to_block.get(base_name, ""), {}
                        ).get('sym', '')
                        buf_offset = self._common_var_offsets.get(base_name, 0) if hasattr(self, '_common_var_offsets') else 0
                        if buf_sym:
                            self._local_var_types[vname] = f"{c_type}*"
                            self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>({buf_sym} + {buf_offset});")
                        else:
                            # Fallback: reference the base variable with its original type
                            self._emit(f"auto& {safe_name} = {safe_base};")
                    if vname not in self._declared_dims:
                        self._declared_dims[vname] = alias_dims
                elif alias_dims:
                    # Array alias into COMMON at an offset: use pointer into the COMMON array.
                    # The COMMON array is stored flat (arr_view<T,1>), so we must compute
                    # a single flat column-major offset rather than multi-dimensional subscripting.
                    base_resolved = (getattr(self, '_common_var_dims_resolved', {})
                                     .get(base_name, []))
                    # Check type compatibility: if alias type differs from COMMON
                    # base type, use reinterpret_cast for the pointer assignment.
                    base_fort_type = (self._common_var_types_info.get(base_name, (None, 0, 0))[0]
                                      if hasattr(self, '_common_var_types_info') else None)
                    types_match = True
                    if base_fort_type is not None:
                        base_c_type = self._c_type(base_fort_type)
                        types_match = (base_c_type == c_type)
                    if len(indices) <= 1 or not base_resolved:
                        # Simple 1-D offset: use pointer arithmetic
                        lb = self._dim_lower_bound(0, base_name) if base_dims else 1
                        alias_ofs = f"({alias_indices[0]} - 1)" if alias_indices else "0"
                        sub = f"({indices[0]} - {lb}) - {alias_ofs}" if indices else "0"
                        self._local_var_types[vname] = f"{c_type}*"
                        sub_op = f"({sub}) + 1"
                        if types_match:
                            self._emit(f"{c_type}* {safe_name} = &{safe_base}({sub_op});")
                        else:
                            self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>(&{safe_base}({sub_op}));")
                    else:
                        # Multi-dimensional Fortran indices → flat column-major offset
                        # flat = sum_{k} (idx[k]-lb[k]) * prod_{j<k} dim[j]
                        offset_parts = []
                        for k, idx in enumerate(indices):
                            lb = self._dim_lower_bound(k, base_name) if k < len(base_dims) else 1
                            term = f"(({idx}) - {lb})"
                            stride = 1
                            for j in range(k):
                                stride *= base_resolved[j]
                            if stride > 1:
                                term = f"{term} * {stride}"
                            offset_parts.append(term)
                        flat_idx = " + ".join(offset_parts)
                        # Subtract alias offset (where the alias variable starts within the flat array)
                        alias_offset_parts = []
                        for k, aidx in enumerate(alias_indices):
                            term = f"(({aidx}) - 1)"
                            stride = 1
                            for j in range(k):
                                stride *= (self._compute_total_size(alias_dims[:j+1]) if j+1 <= len(alias_dims) else 1)
                            if stride > 1:
                                term = f"{term} * {stride}"
                            alias_offset_parts.append(term)
                        if alias_offset_parts:
                            flat_idx = f"({flat_idx}) - ({' + '.join(alias_offset_parts)})"
                        self._local_var_types[vname] = f"{c_type}*"
                        if types_match:
                            self._emit(f"{c_type}* {safe_name} = {safe_base}.data() + ({flat_idx});")
                        else:
                            self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>({safe_base}.data() + ({flat_idx}));")
                    if vname not in self._declared_dims:
                        self._declared_dims[vname] = alias_dims
                else:
                    if not base_dims:
                        # COMMON base is a scalar
                        # Check for type mismatch (e.g., REAL base, INTEGER alias)
                        base_fort_type = (self._common_var_types_info.get(base_name, (None, 0, 0))[0]
                                          if hasattr(self, '_common_var_types_info') else None)
                        types_match = True
                        if base_fort_type is not None:
                            base_c_type = self._c_type(base_fort_type)
                            types_match = (base_c_type == c_type)
                        if types_match:
                            self._emit(f"{c_type}& {safe_name} = {safe_base};")
                        else:
                            self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>(&{safe_base});")
                    else:
                        # COMMON-based: scalar reference to a COMMON array element
                        # Use flat column-major offset computation
                        base_resolved = (getattr(self, '_common_var_dims_resolved', {})
                                         .get(base_name, []))
                        if len(indices) <= 1 or not base_resolved:
                            sub_strs = []
                            for i, idx in enumerate(indices):
                                lb = self._dim_lower_bound(i, base_name) if i < len(base_dims) else 1
                                alias_ofs = f"({alias_indices[i]} - 1)" if i < len(alias_indices) else "0"
                                sub_strs.append(f"({idx} - {lb}) - {alias_ofs}")
                            subscript = "][".join(sub_strs)
                            # Use 1-based operator() with reinterpret_cast for type-mismatched EQUIVALENCE
                            _be_type = self._local_var_types.get(base_name, "")
                            _needs_cast = False
                            if "arr<" in _be_type:
                                _be_elem = _be_type.split('<', 1)[1].split(',')[0].split('>')[0].strip()
                                if _be_elem and _be_elem != c_type:
                                    _needs_cast = True
                            if _needs_cast:
                                _ibe = self._local_var_types.get(base_name, "")
                                if _ibe.endswith('*'):
                                    self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>({safe_base});")
                                else:
                                    self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>(&{safe_base}({indices[0]}));")
                            else:
                                _ibe = self._local_var_types.get(base_name, "")
                                if _ibe.endswith('*'):
                                    self._emit(f"{c_type}& {safe_name} = *{safe_base};")
                                else:
                                    self._emit(f"{c_type}& {safe_name} = {safe_base}({indices[0]});")
                        else:
                            # Multi-dimensional → flat offset for scalar alias
                            offset_parts = []
                            for k, idx in enumerate(indices):
                                lb = self._dim_lower_bound(k, base_name) if k < len(base_dims) else 1
                                term = f"(({idx}) - {lb})"
                                stride = 1
                                for j in range(k):
                                    stride *= base_resolved[j]
                                if stride > 1:
                                    term = f"{term} * {stride}"
                                offset_parts.append(term)
                            flat_idx = " + ".join(offset_parts)
                            alias_offset_parts = []
                            for k, aidx in enumerate(alias_indices):
                                term = f"(({aidx}) - 1)"
                                stride = 1
                                for j in range(k):
                                    stride *= (self._compute_total_size(alias_dims[:j+1]) if j+1 <= len(alias_dims) else 1)
                                if stride > 1:
                                    term = f"{term} * {stride}"
                                alias_offset_parts.append(term)
                            if alias_offset_parts:
                                flat_idx = f"({flat_idx}) - ({' + '.join(alias_offset_parts)})"
                            _be_type = self._local_var_types.get(base_name, "")
                            _needs_cast = False
                            if "arr<" in _be_type:
                                _be_elem = _be_type.split('<', 1)[1].split(',')[0].split('>')[0].strip()
                                if _be_elem and _be_elem != c_type:
                                    _needs_cast = True
                            if _needs_cast:
                                self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>({safe_base}.data() + ({flat_idx}));")
                            else:
                                self._emit(f"{c_type}& {safe_name} = {safe_base}.data()[{flat_idx}];")
            elif alias_dims and base_dims:
                # Local-to-local array alias: emit as pointer to base array
                # Both have same element type; the alias name becomes a pointer
                # For CHARACTER*N equivalence aliases where _c_type("CHARACTER")
                # returns "char", use the proper f2c::fstring<N> type.
                _cl = var_char_len.get(vname, 0)
                if c_type == "char" and _cl > 0:
                    c_type = f"f2c::fstring<{_cl}>"
                self._local_var_types[vname] = f"{c_type}*"
                # Compute pointer offset: base[bindices[0]-1] = alias[aindices[0]-1]
                #   -> alias ptr = base ptr + (bindices[0] - aindices[0])
                # Only apply offset when both indices are simple integers.
                _bi_str = str(indices[0]) if indices else ""
                _ai_str = str(alias_indices[0]) if alias_indices else ""
                _bi_ok = _bi_str.lstrip('-').isdigit()
                _ai_ok = _ai_str.lstrip('-').isdigit()
                if _bi_ok and _ai_ok:
                    _ptr_off = int(_bi_str) - int(_ai_str)
                else:
                    _ptr_off = 0  # Symbolic indices (e.g. PARAMETER refs): skip offset
                _base_type = self._local_var_types.get(base_name, "")
                _base_expr = f"{safe_base}.data()" if ("arr<" in _base_type or "arr_view<" in _base_type) else safe_base
                # Add reinterpret_cast if alias type differs from base element type
                _needs_cast = False
                if "arr<" in _base_type or "arr_view<" in _base_type:
                    _base_elem = _base_type.split('<', 1)[1].split(',')[0].split('>')[0].strip()
                    if _base_elem and _base_elem != c_type:
                        _needs_cast = True
                    # f2c_logical is a struct, always needs reinterpret_cast
                    if c_type == "f2c_logical" or _base_elem == "f2c_logical":
                        _needs_cast = True
                elif _base_type.endswith('*'):
                    # Base is a pointer type (e.g., f2c_real*); compare element types
                    _base_elem = _base_type[:-1].strip()
                    if _base_elem and _base_elem != c_type:
                        _needs_cast = True
                if _needs_cast:
                    if _ptr_off != 0:
                        self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>({_base_expr} + {_ptr_off});")
                    else:
                        self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>({_base_expr});")
                else:
                    if _ptr_off != 0:
                        self._emit(f"{c_type}* {safe_name} = {_base_expr} + {_ptr_off};")
                    else:
                        self._emit(f"{c_type}* {safe_name} = {_base_expr};")
                # Register alias dimensions so write/array handling still works
                if vname not in self._declared_dims:
                    self._declared_dims[vname] = alias_dims
            else:
                # Local scalar alias: scalar reference
                if not base_dims and base_name not in common_names:
                    # Base is a non-COMMON scalar — use reinterpret_cast for type aliasing.
                    # This handles EQUIVALENCE between different types (e.g. BYTE and CHARACTER*1,
                    # or INTEGER*8 and INTEGER, where the base and alias have different sizes).
                    # If the base variable hasn't been declared yet, emit a declaration for it.
                    if safe_base not in self._emitted_vars and base_name not in self._emitted_vars:
                        _btype = self._get_implicit_type(scope_unit, base_name)
                        # Check for DATA initializer
                        _bdata = getattr(self, '_current_data_map', {}).get(base_name, [])
                        if not _bdata:
                            _bdata = getattr(self, '_file_data_map', {}).get(base_name, [])
                        if _bdata:
                            _bdval = self._data_value_to_cpp(_bdata[0], _btype)
                            self._emit(f"static {_btype} {safe_base} = {_bdval};")
                        else:
                            self._emit(f"static {_btype} {safe_base} = {{0}};")
                        self._emitted_vars.add(base_name)
                    char_len = var_char_len.get(vname, 0)
                    if alias_dims:
                        # Alias has array dimensions — emit as pointer so that
                        # array-style subscripting (e.g. lst[i]) works correctly.
                        if c_type == "char" and char_len > 0:
                            alias_type = f"f2c::fstring<{char_len}>"
                            self._local_var_types[vname] = f"{alias_type}*"
                            self._emit(f"{alias_type}* {safe_name} = reinterpret_cast<{alias_type}*>(&{safe_base});")
                        else:
                            self._local_var_types[vname] = f"{c_type}*"
                            self._emit(f"{c_type}* {safe_name} = reinterpret_cast<{c_type}*>(&{safe_base});")
                        if vname not in self._declared_dims:
                            self._declared_dims[vname] = alias_dims
                    else:
                        if c_type == "char" and char_len > 0:
                            alias_type = f"f2c::fstring<{char_len}>"
                            self._local_var_types[vname] = alias_type
                            self._emit(f"{alias_type}& {safe_name} = *reinterpret_cast<{alias_type}*>(&{safe_base});")
                        else:
                            self._emit(f"{c_type}& {safe_name} = *reinterpret_cast<{c_type}*>(&{safe_base});")
                else:
                    sub_strs = []
                    for i, idx in enumerate(indices):
                        lb = self._dim_lower_bound(i, base_name) if i < len(base_dims) else 1
                        sub_strs.append(f"({idx} - {lb})")
                    subscript = "][".join(sub_strs) if sub_strs else ""
                    if subscript:
                        # Check type compatibility: if alias type differs from base
                        # element type, use reinterpret_cast to get the right-sized reference.
                        _base_type = self._local_var_types.get(base_name, "")
                        _needs_cast = False
                        if "arr<" in _base_type or "arr_view<" in _base_type or "common_arr<" in _base_type:
                            _base_elem = _base_type.split('<', 1)[1].split(',')[0].split('>')[0].strip()
                            if _base_elem and _base_elem != c_type:
                                _needs_cast = True
                            # f2c_logical is a struct (not directly assignable from
                            # integer types), so always use reinterpret_cast.
                            if c_type == "f2c_logical" or _base_elem == "f2c_logical":
                                _needs_cast = True
                        elif _base_type.endswith('*'):
                            # Base is a pointer type; check element type compatibility
                            _base_elem = _base_type[:-1].strip()
                            if _base_elem and _base_elem != c_type:
                                _needs_cast = True
                            # f2c_logical is a struct, always needs reinterpret_cast
                            if c_type == "f2c_logical" or _base_elem == "f2c_logical":
                                _needs_cast = True
                        if _needs_cast:
                            # CHARACTER*N alias of a different base type:
                            # use the correct f2c::fstring<N> type so that
                            # f2c::read_str() and other fstring methods work.
                            _cl = var_char_len.get(vname, 0)
                            _actual_type = f"f2c::fstring<{_cl}>" if (c_type == "char" and _cl > 0) else c_type
                            self._local_var_types[vname] = _actual_type
                            sub_op = ", ".join(f"{idx}" for idx in indices)
                            _ibe = self._local_var_types.get(base_name, "")
                            if _ibe.endswith('*'):
                                _ptr_lb = self._dim_lower_bound(0, base_name) if base_dims else 1
                                _ptr_off = f"({indices[0]} - {_ptr_lb})"
                                self._emit(f"{_actual_type}& {safe_name} = *reinterpret_cast<{_actual_type}*>({safe_base} + ({_ptr_off}));")
                            else:
                                self._emit(f"{_actual_type}& {safe_name} = *reinterpret_cast<{_actual_type}*>(&{safe_base}({sub_op}));")
                        else:
                            sub_op = ", ".join(f"{idx}" for idx in indices)
                            _ibe = self._local_var_types.get(base_name, "")
                            if _ibe.endswith('*'):
                                # Compute flat pointer offset from indices
                                _ptr_lb = self._dim_lower_bound(0, base_name) if base_dims else 1
                                _ptr_off = f"({indices[0]} - {_ptr_lb})"
                                self._emit(f"{c_type}& {safe_name} = *({safe_base} + ({_ptr_off}));")
                            else:
                                self._emit(f"{c_type}& {safe_name} = {safe_base}({sub_op});")
                    else:
                        self._emit(f"{c_type}& {safe_name} = {safe_base};")
            # Track in _emitted_vars to prevent duplicate declarations
            # (e.g., Cray pointer vars that appear in EQUIVALENCE)
            if vname not in self._emitted_vars:
                self._emitted_vars.add(vname)
            # Set local_var_types for aliases that don't already have it
            if vname not in self._local_var_types:
                self._local_var_types[vname] = c_type
            # Build reverse mapping: EQUIVALENCE base → Cray pointer aliases
            # Used by _emit_assignment to update pointees when base is assigned
            if vname in self._pointee_map.values():
                if not hasattr(self, '_equiv_cray_ptr_reverse'):
                    self._equiv_cray_ptr_reverse = {}
                self._equiv_cray_ptr_reverse.setdefault(base_name, []).append(vname)
        self._emit()

    @staticmethod
    def _eval_param_expr(expr, pmap) -> int:
        """Evaluate a PARAMETER initial_value expression, looking up identifiers in pmap."""
        if not isinstance(expr, dict):
            try: return int(expr)
            except (ValueError, TypeError): return 0
        if expr.get("__type__") == "Literal":
            lit_type = expr.get("lit_type", "")
            if lit_type in ("COMPLEX", "CHARACTER", "STRING"):
                return 0  # Non-integer values not used for dimension calculations
            val = expr.get("value", 0)
            try:
                return int(val)
            except (ValueError, TypeError):
                try:
                    return int(float(val))
                except (ValueError, TypeError):
                    return 0
        if expr.get("__type__") == "Identifier":
            nm = expr.get("name", "").lower()
            if nm in pmap:
                return int(pmap[nm])
            return 0
        if expr.get("__type__") == "BinaryOp":
            op = expr.get("op", "")
            left = CppGenerator._eval_param_expr(expr.get("left", 0), pmap)
            right = CppGenerator._eval_param_expr(expr.get("right", 0), pmap)
            if op == "+": return left + right
            if op == "-": return left - right
            if op == "*": return left * right
            if op == "/": return left // right
        if expr.get("__type__") == "UnaryOp":
            op = expr.get("op", "")
            operand = CppGenerator._eval_param_expr(expr.get("operand", 0), pmap)
            if op == "-": return -operand
            if op == "+": return operand
        return 0

    def _build_common_block_info(self, units: list) -> dict:
        """Build {block_name: {sym: symbol, total_size: int}} for each COMMON block.
        
        total_size is the MAXIMUM across all layouts (different functions may
        declare the same COMMON block with different variables of different sizes).
        
        Accumulates across multiple calls by merging into self._accumulated_common_sizes
        so COMMON blocks from ALL files (not just the last) are included.
        
        Per-variable offset/layout is computed per-function in _emit_common_refs.
        """
        def _resolve_dim(d, pmap) -> int:
            """Resolve a dimension bound to its integer value, looking up PARAMETERs."""
            if isinstance(d, list) and len(d) > 0:
                if len(d) == 2 and d[1] != ":":
                    lo, hi = d[0], d[1]
                    if isinstance(lo, str) and lo.lower() in pmap:
                        lo = int(pmap[lo.lower()])
                    if isinstance(hi, str) and hi.lower() in pmap:
                        hi = int(pmap[hi.lower()])
                    return int(hi) - int(lo) + 1
                val = d[0]
                if isinstance(val, str) and val.lower() in pmap:
                    return int(pmap[val.lower()])
                if isinstance(val, dict) and val.get("__type__") == "Identifier":
                    nm = val.get("name", "").lower()
                    if nm in pmap: return int(pmap[nm])
                try: return int(val)
                except (ValueError, TypeError): return 1
            return 1

        # Collect COMMON declarations from this file's units
        block_sizes: dict[str, int] = {}   # bname -> max size seen
        param_map: dict[str, str] = {}
        # Collect Cray pointer names (POINTER(p, ...)) — need f2c_ptr_int size in COMMON
        cray_ptr_names: set[str] = set()
        for unit in units:
            for stmt in unit.get("body", []):
                if isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                    for pair in stmt.get("pairs", []):
                        if isinstance(pair, dict) and pair.get("pointer"):
                            cray_ptr_names.add(pair["pointer"].lower())
        self._cray_ptr_names = cray_ptr_names
        
        # Collect IMPLICIT rules from all units (they override default I-N→INTEGER)
        implicit_rules = {}
        for unit in units:
            for stmt in unit.get("body", []):
                if isinstance(stmt, dict) and stmt.get("var_type") == "IMPLICIT":
                    ir = stmt.get("implicit_rules", None)
                    if ir:
                        implicit_rules.update(ir)
        self._implicit_rules = implicit_rules
        
        # Collect PARAMETER values from all units (program-wide constants)
        for unit in units:
            for stmt in unit.get("body", []):
                if not isinstance(stmt, dict): continue
                if stmt.get("var_type") == "PARAMETER":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            pn = vi.get("name", "").lower()
                            pv = vi.get("initial_value")
                            if isinstance(pv, dict) and pv.get("lit_type") in ("CHARACTER", "STRING"):
                                continue
                            result = CppGenerator._eval_param_expr(pv, param_map)
                            if pn not in param_map:
                                param_map[pn] = str(result)
        for unit in units:
            # Build LOCAL dim_map and type_map for this unit only, so that
            # DIMENSION/type declarations from unrelated functions do NOT
            # inflate the COMMON block size (GitHub issue #...).
            unit_dim_map: dict[str, list] = {}
            unit_type_map: dict[str, tuple] = {}
            for stmt in unit.get("body", []):
                if not isinstance(stmt, dict): continue
                vt = stmt.get("var_type", "")
                if vt == "COMMON": continue
                if vt == "PARAMETER":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            pn = vi.get("name", "").lower()
                            pv = vi.get("initial_value")
                            if isinstance(pv, dict) and pv.get("lit_type") in ("CHARACTER", "STRING"):
                                continue
                            result = CppGenerator._eval_param_expr(pv, param_map)
                            if pn not in param_map:
                                param_map[pn] = str(result)
                    continue
                char_len = stmt.get("length", 0)
                kind = stmt.get("kind", 0)
                for v in stmt.get("variables", []):
                    if isinstance(v, dict):
                        vn = v.get("name", "").lower()
                        if not vn: continue
                        dd = v.get("dimension", [])
                        if dd: unit_dim_map[vn] = dd
                        if vt not in ("SAVE", ""):
                            vi_ch = v.get("char_len", 0) or char_len
                            vi_vt = v.get("var_type", "") or vt
                            unit_type_map[vn] = (vi_vt, vi_ch, kind or v.get("kind", 0))
            for stmt in unit.get("body", []):
                if not isinstance(stmt, dict): continue
                vt = stmt.get("var_type", "")
                if vt != "COMMON": continue
                cname = stmt.get("common_name", "").lower()
                offset = 0
                has_placeholder = False
                largest_elem_sz = 0
                for vi in stmt.get("variables", []):
                    if not isinstance(vi, dict): continue
                    vn = vi.get("name", "").lower()
                    if not vn: continue
                    # Look up type and dimension from UNIT-LOCAL maps
                    if vn in unit_type_map:
                        vt_name, char_len, kind = unit_type_map[vn]
                    else:
                        first = vn[0] if vn else 'x'
                        if first in implicit_rules:
                            vt_name = implicit_rules[first]
                        else:
                            vt_name = "INTEGER" if first in 'ijklmn' else "REAL"
                        char_len = 0; kind = 0
                    if char_len <= 0: char_len = vi.get("char_len", 0)
                    # Use dimension from unit-local declaration
                    dd = unit_dim_map.get(vn, vi.get("dimension", []))
                    elem_cnt = 1
                    for d in dd:
                        if isinstance(d, list) and len(d) >= 2:
                            lo, hi = d[0], d[1]
                            if isinstance(lo, str) and lo.lower() in param_map:
                                lo = int(param_map[lo.lower()])
                            if isinstance(hi, str) and hi.lower() in param_map:
                                hi = int(param_map[hi.lower()])
                            try:
                                elem_cnt *= (int(hi) - int(lo) + 1)
                            except (ValueError, TypeError):
                                self._diagnostics.append(f"COMMON '{cname}': cannot statically evaluate dimension range [{lo}:{hi}] for '{vn}'")
                        elif isinstance(d, list) and len(d) == 1:
                            val = d[0]
                            if isinstance(val, str) and val.lower() in param_map:
                                elem_cnt *= int(param_map[val.lower()])
                            else:
                                try:
                                    elem_cnt *= int(val)
                                except (ValueError, TypeError):
                                    self._diagnostics.append(f"COMMON '{cname}': cannot statically evaluate dimension '{val}' for '{vn}'")
                        else:
                            try: elem_cnt *= int(d)
                            except (ValueError, TypeError):
                                self._diagnostics.append(f"COMMON '{cname}': cannot statically evaluate dimension '{d}' for '{vn}'")
                    elem_sz = self._fortran_type_size(vt_name, kind, char_len)
                    # Detect Fortran "placeholder array" idiom: an array with
                    # a very small declared dimension (e.g. COMMON /X/ Z(1))
                    # that is routinely accessed far beyond its declared bounds.
                    # Inflate the COMMON block buffer so these accesses land
                    # within valid memory.
                    if dd and elem_cnt <= 4 and elem_sz > largest_elem_sz:
                        has_placeholder = True
                        largest_elem_sz = elem_sz
                    offset += elem_sz * elem_cnt
                # For blocks with placeholder arrays, ensure the buffer is
                # large enough for typical out-of-bounds accesses.
                # Use a minimum of 1024 elements of the largest placeholder type.
                if has_placeholder and largest_elem_sz > 0:
                    min_bytes = largest_elem_sz * 1024
                    if offset < min_bytes:
                        offset = min_bytes
                # Keep max size
                if cname not in block_sizes or offset > block_sizes[cname]:
                    block_sizes[cname] = offset
        
        # Merge per-file sizes into accumulated dict (keep MAX across ALL files).
        # This implements the Fortran longest-declaration-wins rule.
        accum = getattr(self, '_accumulated_common_sizes', {})
        for bname, size in block_sizes.items():
            if bname not in accum or size > accum[bname]:
                accum[bname] = size
        self._accumulated_common_sizes = accum

        # Rebuild _common_block_info from accumulated sizes every call
        # so it always reflects ALL files seen so far.
        self._common_block_info = {}
        for bname, size in accum.items():
            self._common_block_info[bname] = {
                'sym': self._common_block_name(bname),
                'total_size': size,
            }
        return self._common_block_info

    def _emit_common_scope_vars(self, units: list, data_map: dict = None):
        """Legacy: no longer emits file-scope statics.
        
        COMMON block info is now built in _build_common_block_info() called
        during generate(). Local references are emitted per-function via
        _emit_common_refs()."""
        pass

    def _emit_common_refs(self, common_names: set, body: list):
        """Emit local references for COMMON variables used in this function.
        
        Computes offsets PER FUNCTION from the function's own body declarations,
        because different functions may have DIFFERENT layouts for the same
        COMMON block (Fortran allows this).
        
        Uses _common_block_info (global) only for symbol name and total size.
        """
        if not common_names or not hasattr(self, '_common_block_info'):
            return
        
        # Build type_map, dim_map, param_map from the function's own declarations
        type_map: dict[str, tuple] = {}
        dim_map: dict[str, list] = {}
        param_map: dict[str, str] = {}
        for stmt in body:
            if not isinstance(stmt, dict): continue
            vt = stmt.get("var_type", "")
            has_dim = any(isinstance(vi, dict) and vi.get("dimension", [])
                         for vi in stmt.get("variables", []))
            if vt == "PARAMETER":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        pn = vi.get("name", "").lower()
                        pv = vi.get("initial_value")
                        result = CppGenerator._eval_param_expr(pv, param_map)
                        if pn not in param_map:
                            param_map[pn] = str(result)
            if has_dim or vt not in ("COMMON", "PARAMETER", "SAVE", ""):
                char_len = stmt.get("length", 0)
                kind = stmt.get("kind", 0)
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        if not vn: continue
                        dd = vi.get("dimension", [])
                        if dd: dim_map[vn] = dd
                        if vt not in ("", "COMMON", "PARAMETER", "SAVE"):
                            vi_ch = vi.get("char_len", 0) or char_len
                            vi_vt = vi.get("var_type", "") or vt
                            type_map[vn] = (vi_vt, vi_ch, kind or vi.get("kind", 0))
        
        def _resolve_dim(d) -> int:
            if isinstance(d, list) and len(d) > 0:
                if len(d) == 2 and d[1] != ":":
                    lo, hi = d[0], d[1]
                    if isinstance(lo, str) and lo.lower() in param_map:
                        lo = int(param_map[lo.lower()])
                    if isinstance(hi, str) and hi.lower() in param_map:
                        hi = int(param_map[hi.lower()])
                    return int(hi) - int(lo) + 1
                val = d[0]
                if isinstance(val, str) and val.lower() in param_map:
                    return int(param_map[val.lower()])
                if isinstance(val, dict) and val.get("__type__") == "Identifier":
                    nm = val.get("name", "").lower()
                    if nm in param_map: return int(param_map[nm])
                try: return int(val)
                except (ValueError, TypeError): return 1
            return 1
        
        # Collect IMPLICIT rules from the function body (override default I-N→INTEGER)
        implicit_rules = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "IMPLICIT":
                ir = stmt.get("implicit_rules", None)
                if ir:
                    implicit_rules.update(ir)

        # Compute per-function offset for each COMMON variable
        var_to_block: dict[str, str] = {}
        var_offsets: dict[str, int] = {}
        var_types: dict[str, tuple] = {}
        var_dims_resolved: dict[str, list] = {}
        # Clear _declared_dims for COMMON variables that lose their dims in this function
        for vn in common_names:
            if vn in self._declared_dims:
                del self._declared_dims[vn]
        # Track offsets per block (accumulates across multiple COMMON declarations)
        block_offsets: dict[str, int] = {}
        for stmt in body:
            if not isinstance(stmt, dict): continue
            if stmt.get("var_type") != "COMMON": continue
            bname = stmt.get("common_name", "").lower()
            offset = block_offsets.get(bname, 0)
            for vi in stmt.get("variables", []):
                if not isinstance(vi, dict): continue
                vn = vi.get("name", "").lower()
                if not vn: continue
                ti = type_map.get(vn)
                if ti:
                    vt_name, char_len, kind = ti
                else:
                    # Cray pointer COMMON variables store addresses — always integer
                    ptr_vals = getattr(self, '_pointee_map', {})
                    is_cray_ptr = vn in ptr_vals.values()
                    if is_cray_ptr:
                        vt_name = "INTEGER"
                    else:
                        first = vn[0] if vn else 'x'
                        if first in implicit_rules:
                            vt_name = implicit_rules[first]
                        else:
                            vt_name = "INTEGER" if first in 'ijklmn' else "REAL"
                    char_len = 0; kind = 0
                if char_len <= 0: char_len = vi.get("char_len", 0)
                dd = dim_map.get(vn, vi.get("dimension", []))
                resolved = []
                elem_cnt = 1
                for d in dd:
                    rd = _resolve_dim(d)
                    resolved.append(rd)
                    elem_cnt *= rd
                elem_sz = self._fortran_type_size(vt_name, kind, char_len)
                # Cray pointer vars in COMMON need f2c_ptr_int size (8 bytes on x86_64)
                if vn in getattr(self, '_cray_ptr_names', set()):
                    elem_sz = max(elem_sz, 8)
                    kind = 8  # Signal _emit_common_refs to use f2c_ptr_int
                if vn in common_names:
                    var_to_block[vn] = bname
                    var_offsets[vn] = offset
                    var_types[vn] = (vt_name, char_len, kind)
                    var_dims_resolved[vn] = resolved
                    if resolved:
                        # Store original dims for COMMON variables
                        self._declared_dims[vn] = dd
                offset += elem_sz * elem_cnt
            block_offsets[bname] = offset
        
        # Save for EQUIVALENCE alias reference emission
        self._common_var_offsets = var_offsets
        self._common_var_to_block = var_to_block
        self._common_var_types_info = var_types
        self._common_var_dims_resolved = var_dims_resolved
        
        # Group by block and emit references
        blocks_used: dict[str, list] = {}
        for vn in common_names:
            if vn in var_to_block:
                bname = var_to_block[vn]
                blocks_used.setdefault(bname, []).append(vn)
        for bname, vnames in blocks_used.items():
            binfo = self._common_block_info.get(bname, {})
            sym = binfo.get('sym', f'{bname}_')
            total = binfo.get('total_size', 0)

            # Sort variables by offset within the COMMON block
            vnames_sorted = sorted(vnames, key=lambda vn: var_offsets.get(vn, 0))

            # Emit variable declarations (non-owning views)
            _lb_setters = []
            self._emit(f"// COMMON /{bname}/ ({total} bytes)")
            for vn in vnames_sorted:
                vt_name, char_len, kind = var_types.get(vn, ('INTEGER', 0, 0))
                resolved = var_dims_resolved.get(vn, [])
                elem_count = 1
                for r in resolved: elem_count *= r
                safe_name = _safe_ident(vn)
                if char_len > 0:
                    # Strings stay as reinterpret_cast references
                    offset = var_offsets.get(vn, 0)
                    brackets = ''.join(f'[{d}]' for d in resolved) if resolved else ''
                    if brackets:
                        self._emit(f"f2c::fstring<{char_len}>(&{vn}){brackets} = *reinterpret_cast<f2c::fstring<{char_len}>(*){brackets}>({sym} + {offset});")
                    else:
                        self._emit(f"f2c::fstring<{char_len}>& {vn} = *reinterpret_cast<f2c::fstring<{char_len}>*>({sym} + {offset});")
                elif elem_count > 1 or resolved:
                    c_type = self._c_type(vt_name)
                    # Respect explicit kind specifiers (INTEGER*2 → f2c_i2, etc.)
                    if kind:
                        _kind_type = {
                            ("INTEGER", 1): "f2c_i1", ("INTEGER", 2): "f2c_i2",
                            ("INTEGER", 4): "f2c_i4", ("INTEGER", 8): "f2c_i8",
                            ("REAL", 4): "f2c_r4", ("REAL", 8): "f2c_r8",
                            ("REAL", 16): "f2c_r16",
                            ("LOGICAL", 1): "f2c_l1", ("LOGICAL", 2): "f2c_l2",
                            ("LOGICAL", 4): "f2c_logical", ("LOGICAL", 8): "f2c_l8",
                        }
                        c_type = _kind_type.get((vt_name, kind), c_type)
                    # Collect lower bound setters for emission after binding
                    _orig_dims = self._declared_dims.get(vn, [])
                    if len(resolved) == 2:
                        type_str = f"f2c::arr<{c_type}, 2>"
                        self._emit(f"{type_str} {safe_name};")
                        self._emit(f"{safe_name}._dims = {{{resolved[0]}, {resolved[1]}}};")
                    elif len(resolved) == 3:
                        type_str = f"f2c::arr<{c_type}, 3>"
                        self._emit(f"{type_str} {safe_name};")
                        self._emit(f"{safe_name}._dims = {{{resolved[0]}, {resolved[1]}, {resolved[2]}}};")
                    else:
                        type_str = f"f2c::arr<{c_type}>"
                        self._emit(f"{type_str} {safe_name};")
                        self._emit(f"{safe_name}._dims = {{{elem_count}}};")
                    for _di, _od in enumerate(_orig_dims):
                        if isinstance(_od, list) and len(_od) >= 2:
                            try:
                                _lbv = int(_od[0])
                                if _lbv != 1:
                                    _lb_setters.append(f"{safe_name}.set_lbound({_di}, {_lbv});  // declared {_od[0]}:{_od[1]}")
                                    self._has_explicit_lb.add(safe_name)
                            except (ValueError, TypeError):
                                pass
                    self._local_var_types[safe_name] = type_str
                else:
                    c_type = self._c_type(vt_name)
                    # Respect explicit kind specifiers (INTEGER*2 → f2c_i2, etc.)
                    if kind:
                        _kind_type = {
                            ("INTEGER", 1): "f2c_i1", ("INTEGER", 2): "f2c_i2",
                            ("INTEGER", 4): "f2c_i4", ("INTEGER", 8): "f2c_i8",
                            ("REAL", 4): "f2c_r4", ("REAL", 8): "f2c_r8",
                            ("REAL", 16): "f2c_r16",
                            ("LOGICAL", 1): "f2c_l1", ("LOGICAL", 2): "f2c_l2",
                            ("LOGICAL", 4): "f2c_logical", ("LOGICAL", 8): "f2c_l8",
                        }
                        c_type = _kind_type.get((vt_name, kind), c_type)
                    # Cray pointer vars in COMMON need f2c_ptr_int type
                    # (8 bytes on x86_64, even when f2c_integer is 4 bytes in i4)
                    if c_type == "f2c_integer" and kind >= 8:
                        c_type = "f2c_ptr_int"
                    self._emit(f"f2c::common_ref<{c_type}> {safe_name};")
                    self._local_var_types[safe_name] = f"f2c::common_ref<{c_type}>"

            # Emit binding
            nonstr_vars = [
                vn for vn in vnames_sorted
                if var_types.get(vn, ('', 0, 0))[1] <= 0
            ]
            str_vars = [
                vn for vn in vnames_sorted
                if var_types.get(vn, ('', 0, 0))[1] > 0
            ]
            # Use F2C_COMMON macro only for non-blank blocks where
            # the symbol matches the simple block##_ convention.
            can_use_macro = bool(bname) and sym == f"{bname}_"
            if nonstr_vars and not str_vars and can_use_macro:
                # Pure non-string block: use F2C_COMMON macro (lowercase for ABI)
                var_list = ", ".join(_safe_ident(vn) for vn in nonstr_vars)
                self._emit(f"F2C_COMMON({bname.lower()}), {var_list};");
            elif nonstr_vars:
                # Mixed string/non-string: emit explicit binding block
                self._emit("{")
                self.indent_level += 1
                self._emit("int _f2c_ofs_ = 0;")
                for vn in vnames_sorted:
                    vt_name, char_len, kind = var_types.get(vn, ('INTEGER', 0, 0))
                    if char_len > 0:
                        resolved = var_dims_resolved.get(vn, [])
                        elem_count = 1
                        for r in resolved: elem_count *= r
                        self._emit(f"_f2c_ofs_ += {char_len * elem_count};")
                        continue
                    safe_name = _safe_ident(vn)
                    self._emit(f"{safe_name}._bind({sym}, _f2c_ofs_);")
                self.indent_level -= 1
                self._emit("}")
            # Emit lower bound setter calls after binding (binding resets _lb to 1)
            for _lb_set in _lb_setters:
                self._emit(_lb_set)
            self._emit()

    def _collect_first_uses(self, body: list, declared: set) -> Dict[str, Tuple[bool, int]]:
        """Scan body in order.  Returns {name: (needs_init, first_stmt_index)}.
        needs_init=True means first use is a read (needs = {0} initialiser)."""
        first: Dict[str, Tuple[bool, int]] = {}
        seen: Set[str] = set()
        stmt_idx = [0]  # boxed counter

        def _visit_read(n: str):
            if n and n.lower() not in declared and n not in seen:
                first[n] = (True, stmt_idx[0])
                seen.add(n)

        def _visit_write(n: str):
            if n and n.lower() not in declared and n not in seen:
                first[n] = (False, stmt_idx[0])
                seen.add(n)

        def _scan_expr(node):
            if not isinstance(node, dict):
                return
            t = node.get("__type__", "")
            if t == "Identifier":
                _visit_read(node.get("name", ""))
            elif t == "ArrayRef":
                _visit_read(node.get("name", ""))
                for idx in node.get("indices", []):
                    _scan_expr(idx)
            elif t == "SubstringRef":
                _scan_expr(node.get("target"))
            elif t == "BinaryOp":
                _scan_expr(node.get("left"))
                _scan_expr(node.get("right"))
            elif t == "FunctionCall":
                for a in node.get("args", []):
                    _scan_expr(a)
            elif t == "ImpliedDo":
                # Loop variable is SET by the DO loop, but we need it declared first.
                # Treat as read so it gets an explicit ={0} initializer.
                _visit_read(node.get("var", ""))
                body = node.get("body")
                if isinstance(body, dict):
                    _scan_expr(body)
                elif isinstance(body, list):
                    for b in body:
                        _scan_expr(b)

        def _scan_stmt(stmt):
            if not isinstance(stmt, dict):
                return
            t = stmt.get("__type__", "")
            if t == "Assignment":
                tgt = stmt.get("target", {})
                if isinstance(tgt, dict):
                    _visit_write(tgt.get("name", ""))
                _scan_expr(stmt.get("value"))
            elif t in ("FunctionCall", "Call"):
                for a in stmt.get("args", []):
                    _scan_expr(a)
            elif t == "IoStatement" or "io_type" in stmt:
                for item in stmt.get("io_list", []):
                    _scan_expr(item)
                ios = stmt.get("iostat_var", "")
                if ios:
                    _visit_read(ios.lower())
            elif t == "DoLoop":
                # The DO loop variable is SET by the loop, but it still needs
                # an explicit declaration (= {0}) before the loop — treat as read.
                var = stmt.get("var_name", "")
                if var:
                    _visit_read(var)
                _scan_expr(stmt.get("start"))
                _scan_expr(stmt.get("end"))
                _scan_expr(stmt.get("step"))
                _scan_expr(stmt.get("while_condition"))
                for s in stmt.get("body", []):
                    _scan_stmt(s)
            elif t == "IfBlock":
                _scan_expr(stmt.get("condition"))
                for s in stmt.get("then_body", []):
                    _scan_stmt(s)
                for eb in stmt.get("else_if_blocks", []):
                    for s in eb.get("body", []):
                        _scan_stmt(s)
                for s in stmt.get("else_body", []):
                    _scan_stmt(s)

        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") not in ("Declaration", "DataStmt", "Format"):
                _scan_stmt(stmt)
                stmt_idx[0] += 1

        return first

    def _merge_declarations(self, body: list) -> list:
        """Merge declarations that are split across statements.
        E.g. 'REAL a, b' + 'DIMENSION b(3)' → one merged declaration for b.
        Returns a list of merged declaration dicts.
        """
        merged = {}  # varname.lower() -> dict with type, dims, char_len
        types = {}   # varname.lower() -> var_type (INTEGER, REAL, etc.)
        kinds = {}   # varname.lower() -> kind (2 for INTEGER*2, etc.)
        attrs_map = {}  # varname.lower() -> list of attribute strings
        stmt_order = {}  # varname.lower() -> last statement index in body

        for si, stmt in enumerate(body):
            if not isinstance(stmt, dict):
                continue
            stmt_type = stmt.get("__type__", "")
            if stmt_type == "Declaration":
                var_type = stmt.get("var_type", "")
                char_len = stmt.get("length", 0)
                stmt_attrs = stmt.get("attributes", [])
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if not vname:
                        continue
                    dims = vi.get("dimension", [])
                    if not dims:
                        # Propagate declaration-level dimension to variable
                        stmt_dims = stmt.get("dimension", [])
                        if stmt_dims:
                            dims = stmt_dims
                    if vname not in merged:
                        # For PARAMETER, don't propagate statement-level var_type to variable
                        vi_type = vi.get("var_type") or ""
                        if not vi_type and var_type != "PARAMETER":
                            vi_type = var_type or ""
                        merged[vname] = {"name": vi.get("name", ""), "dimension": dims,
                                         "char_len": 0, "initial_value": vi.get("initial_value"),
                                         "var_type": vi_type}
                        types[vname] = var_type
                        kinds[vname] = stmt.get("kind", 0) or vi.get("kind", 0)
                        attrs_map[vname] = list(stmt_attrs)
                        stmt_order[vname] = si
                    else:
                        # Merge dimensions: if new decl has dims but old didn't, add them
                        if dims and not merged[vname]["dimension"]:
                            merged[vname]["dimension"] = dims
                        # Update char_len if new decl has it
                        if char_len > 0:
                            merged[vname]["char_len"] = char_len
                        # Preserve initial_value if not already set
                        if merged[vname].get("initial_value") is None:
                            merged[vname]["initial_value"] = vi.get("initial_value")
                        # Save explicit type (e.g. INTEGER from "integer array_size")
                        vi_vt = vi.get("var_type") or ""
                        if vi_vt and vi_vt not in ("", "PARAMETER"):
                            merged[vname]["var_type"] = vi_vt
                        # PARAMETER takes priority over other declaration types
                        if var_type == "PARAMETER":
                            types[vname] = "PARAMETER"
                            # PARAMETER entries should maintain their position
                            stmt_order[vname] = si
                        # Propagate statement-level type if more specific than existing
                        # (e.g. DIMENSION-only '' → 'CHARACTER' from CHARACTER decl)
                        if var_type and var_type not in ("", "PARAMETER", "COMMON", "SAVE", "IMPLICIT", "EXTERNAL"):
                            if not types[vname]:
                                types[vname] = var_type
                                merged[vname]["var_type"] = var_type
                        # Merge attributes: POINTER/TARGET from new decls
                        if stmt_attrs:
                            existing = set(attrs_map.get(vname, []))
                            existing.update(a.upper() for a in stmt_attrs if isinstance(a, str))
                            attrs_map[vname] = list(existing)
                    # Track per-variable char_len
                    vi_char_len = vi.get("char_len", 0)
                    if vi_char_len:
                        merged[vname]["char_len"] = vi_char_len
            elif stmt_type == "PointerStmt":
                # Merge pointee dimensions from pointer statements
                for pair in stmt.get("pairs", []):
                    pointee_name = pair.get("pointee", "").lower()
                    dims = pair.get("dims", [])
                    if pointee_name in merged:
                        if dims and not merged[pointee_name]["dimension"]:
                            merged[pointee_name]["dimension"] = dims
                    else:
                        # Pointee not explicitly declared — add implicit declaration
                        # so that its type is registered via implicit rules
                        merged[pointee_name] = {"name": pair.get("pointee", ""),
                                                "dimension": dims,
                                                "char_len": 0,
                                                "initial_value": None,
                                                "var_type": ""}
                        types[pointee_name] = ""
                        kinds[pointee_name] = 0
                        stmt_order[pointee_name] = si

        # Return as declaration statements
        # Group by type to emit compact declarations, sorted by last statement order
        result = []
        seen_types = {}
        sorted_names = sorted(merged.keys(), key=lambda n: stmt_order.get(n, 0))
        for vname in sorted_names:
            info = merged[vname]
            vtype = types.get(vname, "")
            vkind = kinds.get(vname, 0)
            vattrs = frozenset(a.upper() for a in attrs_map.get(vname, []) if isinstance(a, str))
            key = (vtype, vkind, str(info["dimension"]), info["char_len"], vattrs)
            if key not in seen_types:
                seen_types[key] = {
                    "__type__": "Declaration",
                    "var_type": vtype,
                    "kind": vkind,
                    "length": info["char_len"],
                    "attributes": list(vattrs),
                    "variables": []
                }
                result.append(seen_types[key])
            seen_types[key]["variables"].append(info)
        return result

    def _scan_pointer_decls(self, body: list):
        """Scan body for PointerStmt items and build the pointee map."""
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                for pair in stmt.get("pairs", []):
                    ptr_name = pair.get("pointer", "").lower()
                    pointee_name = pair.get("pointee", "").lower()
                    dims = pair.get("dims", [])
                    self._pointee_map[pointee_name] = ptr_name
                    if dims:
                        self._pointee_dims[pointee_name] = dims

    def _flush_pending_extern(self) -> None:
        """Emit pending extern function/sub forward decls and clear."""
        if self._pending_extern_decls:
            for d in sorted(self._pending_extern_decls):
                self._emit(d)
            self._pending_extern_decls.clear()

    def _pre_collect_extern_calls(self, body: list) -> None:
        """Pre-scan body recursively for external function calls and emit forward decls.

        Called at function scope before any nested scopes are entered.

        Also pre-populates _stmt_funcs with statement function definitions found
        in this body, so that forward decls are skipped for names that are
        statement functions (they are emitted as C++ lambdas and colliding
        with a forward declaration causes "redeclared as different kind of
        entity" errors in C++).
        """
        # Pre-scan for CHARACTER variable names so _add_extern_forward_decl
        # can correctly add hidden f2c_len parameters to forward declarations.
        # Only set _prescanned_char_vars when this is NOT a recursive call
        # (i.e., we're processing the top-level function body).  Recursive
        # calls from nested statements should not overwrite the parent's set.
        _local_char_vars: set = set()
        if not getattr(self, '_in_recursive_prescan', False):
            for _s in body:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    _vt = _s.get("var_type", "").upper()
                    if _vt in ("CHARACTER",):
                        for _vi in _s.get("variables", []):
                            if isinstance(_vi, dict):
                                _vn = _vi.get("name", "").lower()
                                if _vn:
                                    _local_char_vars.add(_vn)
            self._prescanned_char_vars = _local_char_vars
        # Pre-scan for statement function definitions before processing
        # FunctionCall nodes — the recursive scan below will encounter
        # FunctionCall nodes inside Assignments (e.g. R = COMPL(5)) and
        # must know whether the callee is a statement function.
        for _s in body:
            if self._is_stmt_func_def(_s):
                _tgt = _s.get("target", {})
                _sn = _tgt.get("name", "").lower()
                if _sn and _sn not in self._stmt_funcs:
                    _params = [i.get("name", "").lower() for i in _tgt.get("indices", [])]
                    self._stmt_funcs[_sn] = (_params, _s.get("value"))
        for stmt in body:
            if isinstance(stmt, dict):
                stype = stmt.get("__type__", "")
                name = stmt.get("name", "")
                if stype in ("Call", "FunctionCall") and name:
                    # Skip Fortran intrinsics — they are handled by the codegen
                    # or runtime and should never get void* forward declarations.
                    _nu = name.upper()
                    _nl = name.lower()
                    if not (_nu in FORTRAN_INTRINSIC_TO_C and _nl not in self._func_def_file) \
                       and not (_nu in ("IDATE", "ITIME") and _nl not in self._func_def_file) \
                       and not (_nu in self._CHAR_INTRINSICS and _nl not in self._func_def_file):
                        self._add_extern_forward_decl(stmt, _local_char_vars)
                # Recurse into child statements
                for key in stmt:
                    if key in ("true_body", "false_body", "then_body", "else_body",
                               "body", "cases", "args", "io_list", "targets",
                               "values", "initial_value", "expr", "items", "value",
                               "var_name", "start", "end", "step", "condition",
                               "left", "right", "operand", "iter_var"):
                        child = stmt.get(key, []) if isinstance(stmt.get(key), (list, dict)) else []
                        if isinstance(child, list):
                            self._pre_collect_extern_calls(child)
                        elif isinstance(child, dict) and child.get("__type__"):
                            self._pre_collect_extern_calls([child])

    def _deep_scan_extern_calls(self, stmts: list) -> None:
        """Deep-scan all Call/FunctionCall nodes and add to pending extern decls.

        This is a belt-and-suspenders safety net to catch any call nodes
        that _pre_collect_extern_calls might have missed due to unusual
        AST nesting patterns.
        """
        for stmt in stmts:
            if isinstance(stmt, dict):
                tt = stmt.get("__type__", "")
                n = stmt.get("name", "").lower()
                if tt in ("Call", "FunctionCall") and n:
                    # Skip Fortran intrinsics — same as _pre_collect_extern_calls.
                    _nu = n.upper()
                    if not (_nu in FORTRAN_INTRINSIC_TO_C and n not in self._func_def_file) \
                       and not (_nu in ("IDATE", "ITIME") and n not in self._func_def_file) \
                       and not (_nu in self._CHAR_INTRINSICS and n not in self._func_def_file):
                        self._add_extern_forward_decl(stmt)
                for key, val in stmt.items():
                    if key in ("__type__", "name", "source_file"):
                        continue
                    if isinstance(val, list):
                        self._deep_scan_extern_calls(val)
                    elif isinstance(val, dict):
                        self._deep_scan_extern_calls([val])

    def _add_extern_forward_decl(self, stmt: dict, local_char_vars: set = None) -> None:
        """Add forward declaration for an external function call."""
        name = stmt.get("name", "")
        if not name:
            return
        name_upper = name.upper()
        name_lower = name.lower()
        # Skip known Fortran intrinsics that are NOT overridden by a user
        # subroutine.  NASTRAN has a user-defined PACK subroutine (in
        # FORTRAN_INTRINSIC_TO_C), so we only skip if not user-defined.
        if name_upper in FORTRAN_INTRINSIC_TO_C and name_lower not in self._func_def_file:
            return
        # Skip runtime-handled intrinsic subroutines — they are handled by
        # _emit_call before the generic extern mechanism fires.
        if name_upper in ("IDATE", "ITIME") and name_lower not in self._func_def_file:
            return
        # Skip if this subroutine/function is defined in the same unit file
        # (_known_subroutines tracks ALL known subroutines across all files).
        # The file-scope forward decl already has the correct signature
        # (including hidden CHARACTER length parameters like f2c_len).
        # The generic void* forward decl here would be wrong for CHARACTER*(*)
        # params (ABI mismatch).  This check was originally present but was
        # briefly removed because pack (cross-file subroutine in the NASTRAN
        # project) is also in _known_subroutines.  The cross-file header
        # emission (#include) handles pack correctly for project mode; for
        # single-file mode pack gets the intrinsic skip check below.
        if name_upper in self._known_subroutines or name_lower in self._known_subroutines:
            return
        # Skip if this name has declared dimensions in the current function
        # scope (it's an array variable, not a function call).  Exception:
        # names that are ALSO known subroutines (e.g., NWDS is both a COMMON
        # array and a function) still need forward decls.
        if self._get_var_dim(name_lower) and name_lower not in self._func_def_file:
            return
        # Skip if this name is already a declared variable (COMMON, local, etc.)
        # EXTERNAL names are exempt — they need forward declarations even if a
        # Fortran type declaration (e.g. INTEGER CFRUNC) adds them to var_types.
        # Also: bare-type names in _current_func_call_names (e.g. INTEGER CORWDS
        # used as CORWDS(I,J)) were skipped by _emit_variable_declarations, but
        # they are recorded in _local_var_types.  They still need forward decls.
        _call_names = getattr(self, '_current_func_call_names', set())
        if name_lower not in self._external_names:
            if name_lower in self._local_var_types or name_lower in self._unit_var_types:
                if name_lower not in _call_names:
                    return
        # NOTE: we deliberately do NOT skip names in _known_subroutines here.
        # Even if a name is a registered subroutine, it still needs a forward
        # declaration at function scope when called as a FunctionCall/Call.
        # Removing this check ensures forward decls are always emitted.
        if self.current_function and name_lower in self._external_func_params.get(self.current_function, {}):
            return
        # Skip forward declarations for statement functions — they are
        # emitted as C++ lambdas, and generating a conflicting forward
        # declaration (e.g. "f2c_integer compl_(void*)" vs "auto compl_ = ...")
        # causes a "redeclared as different kind of entity" error.
        if name_lower in self._stmt_funcs:
            return
        c_func = self._abi_name(name)
        args = stmt.get("args", [])
        n_void = len(args)
        # Count CHARACTER*(*) arguments that need hidden f2c_len parameters.
        # A CHARACTER argument is detected when the arg is an Identifier
        # whose name is in _char_vars (populated from CHARACTER declarations).
        n_char = 0
        _char_check = local_char_vars if local_char_vars else (getattr(self, "_prescanned_char_vars", None) or self._char_vars)
        for a in args:
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                aname = a.get("name", "").lower()
                if aname in _char_check:
                    n_char += 1
        void_params = ", ".join(["void*"] * n_void) if n_void else "void"
        if n_char > 0:
            char_params = ", ".join(["f2c_len"] * n_char)
            void_params = f"{void_params}, {char_params}"
        alt_labels = stmt.get("alternate_return_labels", [])
        has_alt = bool(alt_labels)
        if stmt.get("__type__") == "FunctionCall":
            ret_type = self._func_ret_types.get(name_lower, "f2c_integer")
        else:
            ret_type = "f2c_integer" if has_alt else "void"
        self._pending_extern_decls.add(f"{ret_type} {c_func}({void_params});")

    def _emit_program(self, prog: dict):
        """Emit main() function with PROGRAM body."""
        name = prog.get("name", "main")
        self.current_function = "main"
        self._used_labels = set()
        self._emitted_cont_labels = set()
        self._goto_target_labels = set()
        self._char_vars = set()  # Track character variables for IO spacing
        self._ptr_vars = set()   # Track void* pointer variables (array params, optional params, etc.)
        self._tmp_counter = 0
        self._emitted_vars = set()
        self._param_dims = {}
        self._param_dims = {}
        self._local_var_types = {}
        if hasattr(self, '_external_var_types'):
            self._local_var_types.update(self._external_var_types)
        # Build _unit_var_types from the body's Fortran type declarations
        # (captures types for EXTERNAL functions like INTEGER ORF/COMPLF)
        self._unit_var_types = {}
        _prog_body = prog.get("body", [])
        for _s in _prog_body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "").upper()
                if _vt in ("INTEGER", "REAL", "DOUBLE", "LOGICAL", "CHARACTER"):
                    _ct = self._c_type(_s.get("var_type", ""))
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn and _vn not in self._unit_var_types:
                                self._unit_var_types[_vn] = _ct
        self._vector_vars = set()
        self._declared_dims = {}
        self._pointee_map = {}
        self._pointee_dims = {}
        self._pointer_vars = set()
        self._target_vars = set()
        self._char_star_array_params = set()
        self._current_func_call_names = self._collect_func_call_names(prog.get("body", []))

        body = prog.get("body", [])
        self._scan_pointer_decls(body)

        body = prog.get("body", [])
        self._format_labels = self._collect_format_labels(body)
        # Collect PARAMETER constant values for dimension bound resolution
        self._param_values = self._collect_param_values(body)

        # Collect NAMELIST group definitions
        self._namelist_groups = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "NAMELIST":
                gn = stmt.get("common_name", "").lower()
                vars_list = [v.get("name", "").lower() for v in stmt.get("variables", []) if isinstance(v, dict)]
                if gn:
                    self._namelist_groups[gn] = vars_list

        # Collect all labels for assigned GOTO handling (exclude endif_labels)
        self._all_func_labels = self._collect_assign_target_labels(body)
        self._do_body_labels = self._collect_do_body_labels(body)
        self._all_do_loop_labels = self._collect_do_terminal_labels(body)
        self._goto_target_labels = self._collect_goto_targets(body)
        if self._has_assigned_goto(body):
            self._goto_target_labels.update(self._all_func_labels)
        # Track ASSIGN-set label values for assigned GOTO
        self._assign_labels: dict[str, int] = {}

        # Emit main() function with PROGRAM body
        self._emit(f"// PROGRAM {name}")
        self._emit("int main(int argc, char** argv) {")
        self.indent_level += 1
        self._emit("f2c::init_command_args(argc, argv);")

        # Pre-scan for EXTERNAL declarations BEFORE variable emission
        # so names declared INTEGER ANDF + EXTERNAL ANDF don't emit local vars
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                if _s.get("var_type") == "EXTERNAL":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            self._external_names.add(_vi.get("name", "").lower())

        # Scan for implicit variables and emit inside main()
        declared = set()
        # Module-level variables are already declared at file scope — don't redeclare locally
        module_vars = getattr(self, '_module_var_names', set())
        declared.update(v.lower() for v in module_vars)
        data_map = {}  # varname -> [values from DATA statements]
        param_vals = getattr(self, '_param_values', {})
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        declared.add(vi.get("name", "").lower())
            elif isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                for pair in stmt.get("pairs", []):
                    declared.add(pair.get("pointer", "").lower())
                    declared.add(pair.get("pointee", "").lower())
            elif isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                values = stmt.get("values", [])
                values = self._expand_data_repeat_counts(values, param_vals)
                # Skip complex targets (ImpliedDo, ArrayRef) — handled by _emit_data
                has_complex = False
                for t in targets:
                    tt = t.get("__type__", "") if isinstance(t, dict) else type(t).__name__
                    if tt in ("ImpliedDo", "ArrayRef", "SubstringRef"):
                        has_complex = True
                        break
                if has_complex:
                    continue
                if len(targets) == 1 and len(values) > 1:
                    # Single target with multiple values: array fill
                    tgt = targets[0]
                    if isinstance(tgt, dict):
                        tgt_name = tgt.get("name", "")
                        if tgt_name:
                            vals = []
                            for v in values:
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                            if vals:
                                data_map[tgt_name.lower()] = vals
                else:
                    # Multi-target DATA: use per-group boundaries from
                    # target_groups/value_groups to correctly assign values.
                    # Each group corresponds to one /.../ pair.
                    # Use dim_map to determine how many values each target consumes
                    # (scalar=1, array=total elements).
                    dim_map = {}
                    for _s in body:
                        if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                            _s_dims = _s.get("dimension", [])
                            for _vi in _s.get("variables", []):
                                if not isinstance(_vi, dict):
                                    continue
                                _vn = _vi.get("name", "").lower()
                                if not _vn or _vn in dim_map:
                                    continue
                                _vd = _vi.get("dimension", [])
                                if not _vd:
                                    _vd = _s_dims
                                if not _vd:
                                    dim_map[_vn] = 1
                                else:
                                    _total = 1
                                    for _d in _vd:
                                        if isinstance(_d, list) and len(_d) == 1:
                                            try:
                                                _total *= int(_d[0])
                                            except (ValueError, TypeError):
                                                _total *= 1
                                        elif isinstance(_d, list) and len(_d) >= 2:
                                            try:
                                                _total *= max(0, int(_d[1]) - int(_d[0]) + 1)
                                            except (ValueError, TypeError):
                                                _total *= 1
                                        elif isinstance(_d, int):
                                            _total *= _d
                                    dim_map[_vn] = _total
                    val_idx = 0
                    tgt_idx = 0
                    tgs = stmt.get("target_groups", [])
                    vgs = stmt.get("value_groups", [])
                    if tgs and vgs and len(tgs) == len(vgs):
                        # Use explicit group boundaries
                        for gi in range(len(tgs)):
                            n_tgts = tgs[gi]
                            # Non-last targets in this group: consume dim_map values
                            group_consumed = 0
                            for ti in range(n_tgts - 1):
                                if tgt_idx >= len(targets):
                                    break
                                tgt = targets[tgt_idx]
                                tgt_idx += 1
                                if not isinstance(tgt, dict):
                                    continue
                                tgt_name = tgt.get("name", "")
                                if not tgt_name:
                                    continue
                                tgt_low = tgt_name.lower()
                                n_needed = dim_map.get(tgt_low, 1)
                                group_consumed += n_needed
                                vals = []
                                for _ in range(n_needed):
                                    if val_idx < len(values):
                                        v = values[val_idx]
                                        val_idx += 1
                                        if isinstance(v, dict):
                                            raw, lit_type = self._resolve_data_node(v)
                                            if lit_type == "HOLLERITH":
                                                vals.append(("HOLLERITH", raw))
                                            elif isinstance(raw, str) and raw.startswith("'"):
                                                vals.append(self._fort_string_to_cpp(raw))
                                            else:
                                                vals.append(raw)
                                        else:
                                            vals.append(v)
                                if vals:
                                    data_map[tgt_low] = vals
                            # Last target in this group: consume all remaining values
                            if tgt_idx < len(targets):
                                tgt = targets[tgt_idx]
                                tgt_idx += 1
                                if isinstance(tgt, dict):
                                    tgt_name = tgt.get("name", "")
                                    if tgt_name:
                                        tgt_low = tgt_name.lower()
                                        n_vals = vgs[gi]
                                        n_needed = n_vals - group_consumed
                                        if n_needed <= 0:
                                            n_needed = 1
                                        vals = []
                                        for _ in range(n_needed):
                                            if val_idx < len(values):
                                                v = values[val_idx]
                                                val_idx += 1
                                                if isinstance(v, dict):
                                                    raw, lit_type = self._resolve_data_node(v)
                                                    if lit_type == "HOLLERITH":
                                                        vals.append(("HOLLERITH", raw))
                                                    elif isinstance(raw, str) and raw.startswith("'"):
                                                        vals.append(self._fort_string_to_cpp(raw))
                                                    else:
                                                        vals.append(raw)
                                                else:
                                                    vals.append(v)
                                        if vals:
                                            data_map[tgt_low] = vals
                    else:
                        # Fallback: 1 value per target (no group info)
                        for i, tgt in enumerate(targets):
                            if not isinstance(tgt, dict):
                                continue
                            tgt_name = tgt.get("name", "")
                            if not tgt_name:
                                continue
                            tgt_low = tgt_name.lower()
                            if val_idx < len(values):
                                v = values[val_idx]
                                val_idx += 1
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        data_map[tgt_low] = [("HOLLERITH", raw)]
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        data_map[tgt_low] = [self._fort_string_to_cpp(raw)]
                                    else:
                                        data_map[tgt_low] = [raw]
                                else:
                                    data_map[tgt_low] = [v]
        # Collect COMMON variable names to skip local declarations
        common_names = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        common_names.add(vi.get("name", "").lower())
        self._common_var_names = common_names

        # Collect EQUIVALENCE info: variables aliased to COMMON array elements
        equiv_map = self._collect_equivalence_info(body, common_names)
        equiv_names = set(equiv_map.keys())

        # Detect CHARACTER EQUIVALENCE groups with different character lengths.
        # These need a shared raw buffer (not a reference to the base variable)
        # to avoid buffer overflow when the alias is larger than the base.
        self._equiv_char_buffers = {}
        equiv_skip_base = set()
        # Build char_len map from declarations
        char_lens = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA"):
                    continue
                decl_char_len = stmt.get("length", 0)
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        v_char_len = vi.get("char_len", 0) or decl_char_len
                        if vt == "CHARACTER" and v_char_len > 0:
                            char_lens[vn] = v_char_len
        # Build dimension info for EQUIVALENCE base variables
        body_dims: dict[str, list] = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") not in ("COMMON", "PARAMETER"):
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        dd = vi.get("dimension", [])
                        if vn and dd:
                            body_dims[vn] = dd

        # Group character EQUIVALENCE pairs by base variable name.
        # When multiple aliases share the same base array (e.g., C(1) and C(2)),
        # they must share a single merged buffer to correctly model memory overlap.
        char_equiv_groups = {}
        for aname, (bname, _bindices, _aindices) in list(equiv_map.items()):
            # Note: equiv_map stores (base_var, base_indices, alias_indices)
            if bname in common_names:
                continue
            a_cl = char_lens.get(aname, 0)
            b_cl = char_lens.get(bname, 0)
            if a_cl > 0 and b_cl > 0 and a_cl != b_cl:
                if bname not in char_equiv_groups:
                    char_equiv_groups[bname] = []
                char_equiv_groups[bname].append({
                    'aname': aname, 'a_cl': a_cl,
                    'base_indices': _bindices,  # base's indices
                    'alias_indices': _aindices,  # alias's indices
                    'bname': bname
                })

        # Also scan EQUIVALENCE statements directly to find variables
        # that were dropped from equiv_map (e.g., when a variable appears
        # in multiple groups but only one mapping survives merging).
        raw_equiv_vars: dict[str, set] = {}  # var → set of equivalents
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Equivalence":
                for group in stmt.get("groups", []):
                    for var in group:
                        vn = var.get("name", "").lower()
                        if vn not in raw_equiv_vars:
                            raw_equiv_vars[vn] = set()
                        for other in group:
                            ov = other.get("name", "").lower()
                            if ov != vn:
                                raw_equiv_vars[vn].add(ov)

        if char_equiv_groups:
            # Merge char_equiv_groups that share variables transitively.
            # When a variable appears as both an alias in one group and a base
            # in another (e.g., s1→s3 and s2→s1), all groups merge into one.
            # Build name→group mapping to detect shared variables
            name_to_group = {}
            for bname in list(char_equiv_groups.keys()):
                for m in char_equiv_groups[bname]:
                    name_to_group[m['aname']] = bname
                name_to_group[bname] = bname
            # Merge groups that share names
            merged_groups = {}
            assigned = set()
            for bname in list(char_equiv_groups.keys()):
                if bname in assigned:
                    continue
                # Find all groups transitively connected to bname
                connected = set([bname])
                changed = True
                while changed:
                    changed = False
                    for obname in list(char_equiv_groups.keys()):
                        if obname in connected:
                            continue
                        # Check if any member of obname connects to connected set
                        ob_members = set([obname])
                        for m in char_equiv_groups[obname]:
                            ob_members.add(m['aname'])
                        if connected & ob_members:
                            connected.add(obname)
                            changed = True
                # Merge all connected groups into one
                merged_key = tuple(sorted(connected))
                merged_members = []
                for cbname in connected:
                    merged_members.extend(char_equiv_groups[cbname])
                    assigned.add(cbname)
                merged_groups[merged_key] = merged_members
            char_equiv_groups = merged_groups

        # Add any character variables that are equivalent (via EQUIVALENCE statements)
        # to variables already in buffer groups, but were dropped during equiv_map merging.
        # This ensures transitive variables like s4(≡s1≡s3) are included.
        # We add them only as members (aliases into the buffer), NOT as new base keys.
        added_any = True
        _safety_limit = 20
        while added_any and _safety_limit > 0:
            _safety_limit -= 1
            added_any = False
            for group_key, members in list(char_equiv_groups.items()):
                # Collect all variable names in this group (bases + aliases)
                group_var_set = set()
                if isinstance(group_key, tuple):
                    for bn in group_key:
                        group_var_set.add(bn)
                else:
                    group_var_set.add(group_key)
                for m in members:
                    group_var_set.add(m['aname'])
                # Check if any variable from raw_equiv_vars is missing
                for gv in list(group_var_set):
                    for eq_v in raw_equiv_vars.get(gv, set()):
                        if eq_v not in group_var_set and char_lens.get(eq_v, 0) > 0:
                            # Add this variable as a member entry (NOT as a base key)
                            eq_cl = char_lens.get(eq_v, 0)
                            eq_dims = body_dims.get(eq_v, [])
                            new_members = list(members)
                            new_members.append({
                                'aname': eq_v, 'a_cl': eq_cl,
                                'base_indices': [1],
                                'alias_indices': [1],
                                'bname': eq_v  # treat as its own base for offset calc
                            })
                            # Keep the same group_key (don't add eq_v to it)
                            del char_equiv_groups[group_key]
                            char_equiv_groups[group_key] = new_members
                            added_any = True
                            break
                    if added_any:
                        break
                if added_any:
                    break

        buf_counter = 0
        for group_key, members in char_equiv_groups.items():
            # group_key is a tuple of base variable names (merged groups)
            base_names = list(group_key) if isinstance(group_key, tuple) else [group_key]
            buf_entries = []
            max_end = 0
            seen_aliases = set()

            # Collect all base names and their info
            base_info = {}
            for bn in base_names:
                b_cl = char_lens.get(bn, 0)
                b_dims = body_dims.get(bn, [])
                base_info[bn] = (b_cl, b_dims)
                # Include each base variable in the buffer at offset 0
                if b_cl > 0:
                    buf_entries.append((bn, b_cl, 0, b_dims))
                    seen_aliases.add(bn)
                    if b_dims:
                        total_elems = 1
                        for d in b_dims:
                            if isinstance(d, list) and len(d) >= 2:
                                try:
                                    total_elems *= (int(d[1]) - int(d[0]) + 1)
                                except (ValueError, TypeError):
                                    pass
                            elif isinstance(d, list) and len(d) >= 1:
                                try:
                                    total_elems *= int(d[0])
                                except (ValueError, TypeError):
                                    pass
                            else:
                                try:
                                    total_elems *= int(d)
                                except (ValueError, TypeError):
                                    pass
                        total_base_size = total_elems * b_cl
                        max_end = max(max_end, total_base_size)

            # Helper to look up substring start for a var in equivalence with another
            def _get_substr_start(var, other, default=1):
                key1 = (var, other)
                key2 = (other, var)
                info = self._equiv_substr_info.get(key1) or self._equiv_substr_info.get(key2, {})
                ss = info.get(var) or info.get(other)
                if ss is not None:
                    return int(ss[0]) if not isinstance(ss[0], dict) else int(ss[0].get("value", 1))
                return default

            for m in members:
                aname = m['aname']
                a_cl = m['a_cl']
                if aname in seen_aliases:
                    continue
                seen_aliases.add(aname)
                base_indices = m.get('base_indices', [1])
                alias_indices = m.get('alias_indices', [1])
                bname_for_offset = m.get('bname', base_names[0])
                # If bname not in base_info (e.g. transitive member added later),
                # use char_lens directly
                if bname_for_offset in base_info:
                    b_cl_for_offset = base_info[bname_for_offset][0]
                else:
                    b_cl_for_offset = char_lens.get(bname_for_offset, 0)

                # Compute byte offset considering array index AND substring start
                b_substr_start = _get_substr_start(bname_for_offset, aname, 1)
                a_substr_start = _get_substr_start(aname, bname_for_offset, 1)
                b_idx = int(base_indices[0]) if base_indices else 1
                a_idx = int(alias_indices[0]) if alias_indices else 1
                base_byte_pos = (b_idx - 1) * b_cl_for_offset + (b_substr_start - 1)
                alias_byte_pos = (a_idx - 1) * a_cl + (a_substr_start - 1)
                # equivalence: base_addr + base_byte_pos = alias_addr + alias_byte_pos
                alias_offset = base_byte_pos - alias_byte_pos  # alias starts relative to base

                alias_dims = body_dims.get(aname)
                buf_entries.append((aname, a_cl, alias_offset, alias_dims))
                # Compute alias total size from dimensions or char_len
                if alias_dims:
                    a_total = 1
                    for d in alias_dims:
                        if isinstance(d, list) and len(d) >= 2:
                            try:
                                a_total *= (int(d[1]) - int(d[0]) + 1)
                            except (ValueError, TypeError):
                                pass
                        else:
                            try:
                                a_total *= int(d)
                            except (ValueError, TypeError):
                                pass
                    a_sz = a_total * a_cl
                else:
                    a_sz = a_cl
                max_end = max(max_end, alias_offset + a_sz)

            # Also include any base variables not yet added (e.g. s4 in transitive groups)
            for bn in base_names:
                if bn not in seen_aliases:
                    b_cl = char_lens.get(bn, 0)
                    b_dims = body_dims.get(bn, [])
                    if b_cl > 0:
                        buf_entries.append((bn, b_cl, 0, b_dims))
                        seen_aliases.add(bn)
                        if b_dims:
                            total_elems = 1
                            for d in b_dims:
                                if isinstance(d, list) and len(d) >= 2:
                                    try:
                                        total_elems *= (int(d[1]) - int(d[0]) + 1)
                                    except (ValueError, TypeError):
                                        pass
                                elif isinstance(d, list) and len(d) >= 1:
                                    try:
                                        total_elems *= int(d[0])
                                    except (ValueError, TypeError):
                                        pass
                                else:
                                    try:
                                        total_elems *= int(d)
                                    except (ValueError, TypeError):
                                        pass
                            total_base_size = total_elems * b_cl
                            max_end = max(max_end, total_base_size)

            # Normalize offsets: shift so the minimum is 0
            if buf_entries:
                min_offset = min(e[2] for e in buf_entries)
                if min_offset < 0:
                    buf_entries = [(vn, cl, off - min_offset, dims) for vn, cl, off, dims in buf_entries]

            if not buf_entries:
                continue

            buf_id = f"f2c_equiv_buf_{buf_counter}"
            buf_counter += 1
            buf_entry_names = {e[0] for e in buf_entries}
            self._equiv_char_buffers[buf_id] = buf_entries
            for bn in base_names:
                equiv_skip_base.add(bn)
            # Also skip declarations for all variables in this buffer
            for en in buf_entry_names:
                equiv_skip_base.add(en)
        for aname, (bname, bindices, aindices) in list(equiv_map.items()):
            if bname in common_names:
                # COMMON-based: extend the COMMON block if alias extends storage
                alias_dims = body_dims.get(aname)
                if not alias_dims:
                    continue
                alias_size = self._compute_total_size(alias_dims)
                if alias_size <= 1:
                    continue
                # Find which COMMON block bname belongs to
                cname = None
                for stmt in body:
                    if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "COMMON":
                        for vi in stmt.get("variables", []):
                            if isinstance(vi, dict) and vi.get("name", "").lower() == bname:
                                cname = stmt.get("common_name", "").lower()
                                break
                        if cname:
                            break
                if cname and cname in self._common_block_info:
                    # Compute footprint: alias starts at bindices[0] (1-based Fortran index)
                    first_idx = int(bindices[0]) if bindices else 1
                    elem_end = (first_idx - 1) + alias_size  # 0-based end in elements
                    ctype = self._get_implicit_type({"body": []}, bname)
                    elem_sz = self._fortran_type_size(
                        "INTEGER" if ctype in ("f2c_integer", "int") or (bname and bname[0] in "ijklmn") else "REAL",
                        0, 0)
                    needed_bytes = elem_end * elem_sz
                    curr_size = self._common_block_info[cname]['total_size']
                    if needed_bytes > curr_size:
                        self._common_block_info[cname]['total_size'] = needed_bytes
                continue
        # Expand local (non-COMMON) EQUIVALENCE storage dimensions
        self._expand_equiv_storage(equiv_map, body, common_names)
        # Rebuild equiv_names set after potential swaps
        equiv_names = set(equiv_map.keys())
        # Merge DATA values across EQUIVALENCE groups into expanded base arrays
        self._merge_equiv_data_values(data_map, common_names)

        # Pre-scan for statement function definitions to exclude their names
        # from implicit variable declaration.
        # Pass declared set to avoid misidentifying explicit ArrayRef (e.g. buf(i,j))
        # as a statement function when _declared_dims is not yet populated.
        _sf_names, _sf_params = self._collect_stmt_func_info(body, declared)
        _sf_all_names = _sf_names | _sf_params

        implicit = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") not in ("Declaration", "DataStmt"):
                self._collect_stmt_names(stmt, implicit, declared | _sf_names)
        # Also collect DATA-only variable names for implicit decl emission.
        # Skip if already explicitly declared.
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                for t in stmt.get("targets", []):
                    if isinstance(t, dict) and t.get("__type__") == "Identifier":
                        vn = t.get("name", "").lower()
                        if vn not in declared and vn not in self._do_vars:
                            implicit.add(vn)
        # Explicitly-declared variables used as DO loop indices must retain their
        # value after the loop ends (Fortran semantics). Remove from _do_vars so
        # the variable declaration is emitted outside the for-loop, making it
        # accessible after the loop body.
        self._do_vars -= declared
        # Remove DO vars that also appear as plain assignment targets (not just
        # as for-loop control variables). These need explicit declarations since
        # the C++ for-loop scope would otherwise hide them.
        _plain_assign_targets = set()
        def _collect_assign_targets(stmts):
            for _s in stmts:
                if isinstance(_s, dict) and _s.get("__type__") == "Assignment":
                    _tgt = _s.get("target", {})
                    if isinstance(_tgt, dict) and _tgt.get("__type__") == "Identifier":
                        _plain_assign_targets.add(_tgt.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "Call":
                    for _a in _s.get("args", []):
                        if isinstance(_a, dict) and _a.get("__type__") == "Identifier":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                        elif isinstance(_a, dict) and _a.get("__type__") == "ArrayRef":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "DoLoop":
                    _collect_assign_targets(_s.get("body", []))
                elif isinstance(_s, dict) and _s.get("__type__") == "IfBlock":
                    _collect_assign_targets(_s.get("then_body", []))
                    for _eb in _s.get("else_if_blocks", []):
                        _collect_assign_targets(_eb.get("body", []))
                    _collect_assign_targets(_s.get("else_body", []))
        _collect_assign_targets(body)
        # If the program has ASSIGN statements, hoist all remaining DO loop
        # variables to function scope — the assigned-goto emulation can jump
        # to any label and may use loop variables as plain assignments.
        assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(body, assign_vars)
        if assign_vars:
            self._do_vars.clear()
            self._hoisted_do_vars.clear()
        else:
            self._do_vars -= _plain_assign_targets
        # First-use locations: {name: (needs_init, stmt_index)}
        first_use_locs = self._collect_first_uses(body, declared | _sf_names)
        # Vars whose first use is an assignment → merge declaration with value
        self._pending_merge_decls: dict[str, str] = {}
        for vname, (needs_init, _idx) in first_use_locs.items():
            if not needs_init and vname.lower() not in self._do_vars and vname.lower() not in equiv_names:
                self._pending_merge_decls[vname.lower()] = self._get_implicit_type(prog, vname)

        # Emit explicit declarations (with DATA initializers merged in)
        # First, merge dimension info across declarations (e.g. REAL a,b + DIMENSION b(3))
        merged_decls = self._merge_declarations(body)
        for stmt in merged_decls:
            self._emit_declaration(stmt, skip_names=common_names | equiv_names | equiv_skip_base | self._do_vars | _sf_names, data_map=data_map, unit=prog)

        # Emit COMMON variable local references into the extern C buffer
        self._emit_common_refs(common_names, body)
        # Emit DATA assignments for COMMON variables (from file-level data_map,
        # which correctly prioritizes PROGRAM DATA over SUBROUTINE DATA).
        # Per-subroutine/function COMMON DATA initialization is removed because
        # COMMON block values are initialized once at program startup, not per-call.
        _common_char_vars = set()
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _common_char_vars.add(_vi.get("name", "").lower())
        _file_data_map = getattr(self, '_file_data_map', {})
        if common_names and _file_data_map:
            _common_data_emitted = False
            for _varname, _vals in _file_data_map.items():
                if _varname in common_names and _vals:
                    if not _common_data_emitted:
                        self._emit(f"if (!_f2c_comdata_init) {{")
                        self.indent_level += 1
                        self._emit("// DATA initialization for COMMON variables")
                        _common_data_emitted = True
                    _is_char = _varname in _common_char_vars
                    if not _is_char and hasattr(self, '_common_var_types_info'):
                        _info = self._common_var_types_info.get(_varname, (None, 0, 0))
                        if _info[1] > 0:
                            _is_char = True
                    _is_ptr = self._local_var_types.get(_varname, "").endswith("*")
                    _safe_name = _safe_ident(_varname)
                    if len(_vals) == 1:
                        self._emit(f"{_safe_name} = {self._hollerith_or_char_str(_vals[0], _is_char)};")
                    elif not _is_char and not _is_ptr:
                        items = ", ".join(str(v) for v in _vals)
                        self._emit(f"{_safe_name} = {{{items}}};")
                    else:
                        for _j, _val in enumerate(_vals):
                            self._emit(f"{_safe_name}[{_j}] = {self._hollerith_or_char_str(_val, _is_char)};")
            if _common_data_emitted:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        # Collect ASSIGN statement variables (for ASSIGN label tracking)
        assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(body, assign_vars)

        if implicit or assign_vars:
            self._emit("// Local variables")
            # Pre-declare DO loop variables with labels at function scope
            # (needed when they're referenced after the loop body, e.g. via
            # goto targets like label_9010 referencing iloop).
            _labeled_do_vars = set()
            for _s in body:
                if isinstance(_s, dict):
                    self._collect_labeled_do_vars(_s, _labeled_do_vars)
            for _v in sorted(_labeled_do_vars):
                if _v not in self._emitted_vars and _v not in declared and _v not in common_names and _v not in equiv_names:
                    self._emit(f"f2c_integer {_v} = {{0}};")
                    self._emitted_vars.add(_v)
                    self._do_vars.discard(_v)
                    # Also pop from pending_merge_decls to prevent merge-decl
                    self._pending_merge_decls.pop(_v, None)
            # Emit all implicit declarations upfront to avoid C++ "crosses initialization"
            # errors when gotos jump past inline declarations
            for vname in sorted(implicit):
                vlow = vname.lower()
                if vlow in self._do_vars or vlow in equiv_names or vlow in common_names:
                    continue
                # Skip vars already declared by labeled-do-vars pre-declaration
                if vlow in self._emitted_vars:
                    continue
                if vlow in self._emitted_vars or vlow in declared:
                    continue
                # Skip names that are known subroutines/functions in the file
                # (they are function references, not local variables)
                # BUT if the variable appears in the implicit set (used as
                # assignment target or in expressions), declare it anyway,
                # unless it's a known function call target in this scope.
                if vlow.upper() in self._known_subroutines or vlow in self._external_names:
                    _call_names = getattr(self, '_current_func_call_names', set())
                    if vlow in _call_names:
                        continue  # used as a function call — not a local variable
                    ctype = self._get_implicit_type(prog, vname)
                    safe_vlow = _safe_ident(vlow)
                    # Check DATA initializer — the name may be both a variable with
                    # DATA values (common in NASTRAN) AND a subroutine in another file.
                    data_vals = data_map.get(vlow, [])
                    if data_vals:
                        if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                            ctype = self._c_type("INTEGER")
                        self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                    else:
                        _skw = "static " if self.config.get("saveall", False) else ""
                    self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
                    self._emitted_vars.add(vlow)
                    declared.add(vlow)
                    self._pending_merge_decls.pop(vlow, None)
                    first_use_locs.pop(vname, None)
                    continue
                ctype = self._get_implicit_type(prog, vname)
                # Check for DATA initializer
                data_vals = data_map.get(vlow, [])
                safe_vlow = _safe_ident(vlow)
                if data_vals:
                    if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                        ctype = self._c_type("INTEGER")
                    self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                else:
                    self._emit(f"{ctype} {safe_vlow} = {{0}};")
                self._emitted_vars.add(vlow)
                declared.add(vlow)
                # Clear from pending_merge_decls so first assignment doesn't re-declare
                self._pending_merge_decls.pop(vlow, None)
                # Clear from first_use_locs so inline emission is skipped
                first_use_locs.pop(vname, None)
            # Declare ASSIGN label tracking variables
            for av in sorted(assign_vars):
                if f"_f2c_assign_{av}" not in self._emitted_vars:
                    self._emit(f"f2c_integer _f2c_assign_{av} = {{0}};")
                    self._emitted_vars.add(f"_f2c_assign_{av}")
            self._emit()  # blank line after declarations

        # Emit declarations for EQUIVALENCE base variables with DATA
        # that are not otherwise declared (e.g., DATA on the base of a
        # local-to-local EQUIVALENCE where the base is never directly used).
        _equiv_bases_with_data = set()
        for _aname, (_bname, _, _) in list(equiv_map.items()):
            if _bname not in common_names and _bname not in self._emitted_vars:
                _bdata = data_map.get(_bname, [])
                if not _bdata:
                    # Also check file-level data_map
                    _fdata = getattr(self, '_file_data_map', {})
                    _bdata = _fdata.get(_bname, [])
                if _bdata:
                    _ctype = self._get_implicit_type(prog, _bname)
                    _safe_bname = _safe_ident(_bname)
                    self._emit(f"static {_ctype} {_safe_bname} = {self._data_value_to_cpp(_bdata[0], _ctype)};")
                    self._emitted_vars.add(_bname)
                    declared.add(_bname)
                    _equiv_bases_with_data.add(_bname)
        if _equiv_bases_with_data:
            self._emit()

        # Emit EQUIVALENCE alias references (after all variables are declared)
        self._emit_equivalence_refs(equiv_map, prog, common_names)

        # Emit DATA initialization for EQUIVALENCE aliases of COMMON variables
        # (after equiv refs so alias names are declared)
        _file_data_map_equiv = getattr(self, '_file_data_map', {})
        if equiv_map and _file_data_map_equiv and common_names:
            _equiv_comdata_emitted = False
            for _aname, (_bname, _bindices, _aindices) in equiv_map.items():
                if _bname in common_names and _aname in _file_data_map_equiv:
                    _vals = _file_data_map_equiv[_aname]
                    if _vals:
                        if not _equiv_comdata_emitted:
                            self._emit("// DATA initialization for COMMON variables via EQUIVALENCE")
                            _equiv_comdata_emitted = True
                        _safe_aname = _safe_ident(_aname)
                        _is_ptr = self._local_var_types.get(_aname, "").endswith("*")
                        if len(_vals) == 1:
                            self._emit(f"{_safe_aname}[0] = {self._hollerith_or_char_str(_vals[0], False)};")
                        elif not _is_ptr:
                            items = ", ".join(self._hollerith_or_char_str(v, False) for v in _vals)
                            self._emit(f"{_safe_aname} = {{{items}}};")
                        else:
                            for _j, _val in enumerate(_vals):
                                self._emit(f"{_safe_aname}[{_j}] = {self._hollerith_or_char_str(_val, False)};")
            if _equiv_comdata_emitted:
                self._emit()

        # Emit complex DATA statements (ImpliedDo, ArrayRef) after all declarations.
        # Also emit simple (Identifier) DATA for equivalence-group variables whose
        # declarations were skipped (their DATA was not merged via data_map).
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                has_complex = any(
                    t.get("__type__", "") in ("ImpliedDo", "ArrayRef", "SubstringRef") if isinstance(t, dict) else False
                    for t in targets
                )
                if has_complex:
                    self._emit_data(stmt)
                elif equiv_map and targets:
                    t0 = targets[0]
                    if isinstance(t0, dict) and t0.get("__type__") == "Identifier":
                        tname = t0.get("name", "").lower()
                        if tname in equiv_names or tname in equiv_skip_base:
                            self._emit_data(stmt)

        # One-time init for SAVE arrays
        if self._static_arr_inits:
            self._emit("// One-time init for SAVE arrays")
            self._emit("{ static bool _f2c_init = false; if (!_f2c_init) {")
            self.indent_level += 1
            for _s in self._static_arr_inits:
                # For one-element init on arr types, zero the full buffer
                # (handles EQUIVALENCE-expanded storage beyond declared size)
                if _s.endswith(" = {0};"):
                    _vname = _s.split(" = ")[0]
                    self._emit(f"{_vname}._data.setZero();")
                else:
                    self._emit(_s)
            self._emit("_f2c_init = true;")
            self.indent_level -= 1
            self._emit("} }")
            self._emit()

        # Pre-process EXTERNAL declarations to populate _external_names
        # BEFORE variable emission below, so names declared INTEGER ANDF
        # that are ALSO EXTERNAL don't emit a local variable.
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                if _s.get("var_type") == "EXTERNAL":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn:
                                self._external_names.add(_vn)

        self._pre_collect_extern_calls(body)
        self._flush_pending_extern()
        # Emit body statements (declarations already emitted upfront)
        # (Declaration statements are skipped in the main loop below)
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                var_type = stmt.get("var_type", "")
                if var_type == "EXTERNAL":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                self._external_names.add(vname)
                                if vname in self._known_func_declared_types:
                                    self._local_var_types[vname] = self._known_func_declared_types[vname]
                elif var_type and var_type not in ("COMMON", "PARAMETER", "SAVE", "IMPLICIT"):
                    # Type declaration for a known function name (e.g., "integer real_func")
                    # Save the declared type for potential EXTERNAL use
                    c_type = self._c_type(var_type)
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            vname = vi.get("name", "").lower()
                            if vname:
                                if vname.upper() in self._known_subroutines:
                                    self._known_func_declared_types[vname] = c_type
                                if vname in self._external_names:
                                    self._local_var_types[vname] = c_type
        stmt_index = 0
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") in ("Declaration", "Format"):
                continue
            # DATA: skip simple ones (handled via data_map), complex already emitted
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                if stmt.get("values"):
                    continue
            self._emit_statement(stmt)
            stmt_index += 1
        # Emit trailing implied_program bodies (labels referenced by alt-return/goto).
        # These must be inside the same function scope for C++ goto to work.
        if self._pending_implied_bodies:
            for _ibody in self._pending_implied_bodies:
                for _istmt in _ibody:
                    self._emit_statement(_istmt)
            self._pending_implied_bodies.clear()
        # Emit missing alt-return label targets as no-ops (CONTINUE behavior).
        # The parser may not produce label statements for implied_program labels.
        for _lbl in sorted(getattr(self, '_goto_target_labels', set())):
            if _lbl not in getattr(self, '_used_labels', set()):
                self._emit(f"label_{_lbl}: ;")
                self._used_labels.add(_lbl)
        self._emit("return 0;")
        self.indent_level -= 1
        self._emit("}")
        self._emit()
        self.current_function = ""

    def _emit_contained_subprogram_as_lambda(self, sub: dict, parent_vars: set = None):
        """Emit a CONTAINS subprogram as a C++ lambda with [&] capture.

        Host variables are automatically accessible via capture, so no
        explicit void* host-var parameters are needed.
        Works for both Subroutine and Function contained types.

        parent_vars: set of parent function variable names to skip re-declaration.
        """
        if parent_vars is None:
            parent_vars = set()
        # Save parent state before modifying for lambda body
        saved_char_vars = self._char_vars
        saved_current_char_params = self._current_char_params
        saved_tmp_counter = self._tmp_counter
        saved_emitted_vars = self._emitted_vars.copy()
        saved_local_var_types = self._local_var_types.copy()
        saved_do_vars = self._do_vars.copy()
        saved_pointee_map = self._pointee_map.copy()
        saved_pointee_dims = self._pointee_dims.copy()
        saved_optional_params = self._optional_params.copy()
        saved_optional_param_ptrs = self._optional_param_ptrs.copy()
        saved_ptr_vars = self._ptr_vars.copy()
        saved_format_labels = getattr(self, '_format_labels', {})
        saved_is_function = getattr(self, '_is_function', False)
        saved_current_function = getattr(self, 'current_function', '')
        saved_used_labels = self._used_labels.copy()
        saved_emitted_cont_labels = self._emitted_cont_labels.copy()
        saved_do_loop_labels = self._do_loop_labels.copy()
        saved_do_non_continue = self._do_non_continue_labels.copy()
        saved_current_do_label = self._current_do_label
        saved_goto_target_labels = self._goto_target_labels.copy()

        name = sub.get("name", "unknown")
        sym_name = self._mangle_name(name)
        stype = sub.get("__type__", "")

        # Reset state for lambda body (like _emit_subroutine/_emit_function)
        self._char_vars = set()
        self._ptr_vars = set()   # Track void* pointer variables
        self._current_char_params = set()
        self._tmp_counter = 0
        self._emitted_vars = set()
        self._local_var_types = {}
        if hasattr(self, '_external_var_types'):
            self._local_var_types.update(self._external_var_types)
        self._do_vars = set()
        self._hoisted_do_vars = set()
        self._pointee_map = {}
        self._pointee_dims = {}
        self._char_star_array_params = set()
        self._format_labels = {}
        self._format_lits = {}
        self._optional_params = set()
        self._optional_param_ptrs = {}
        self._used_labels = set()
        self._emitted_cont_labels = set()
        self._do_loop_labels = set()
        self._do_non_continue_labels = set()
        self._current_do_label = 0
        self._goto_target_labels = set()
        self._scan_pointer_decls(sub.get("body", []))
        # Collect GOTO targets for lambda body
        _lambda_body = sub.get("body", [])
        self._goto_target_labels = self._collect_goto_targets(_lambda_body)

        params = sub.get("params", [])
        param_names: set = set()
        param_dims: dict[str, list] = {}
        param_types: dict[str, str] = {}
        param_char_lens: dict[str, int] = {}
        param_array_usage: set = set()
        param_char_usage: set = set()

        # Extract parameter info from body declarations
        for stmt in sub.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                kind = stmt.get("kind", 0)
                _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                             "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                             "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                             "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                if kind:
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        dd = vi.get("dimension", [])
                        if vn and dd:
                            param_dims[vn] = dd
                            self._declared_dims[vn] = dd
                        self._param_dims = param_dims
                        if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                            param_types[vn] = vt
                        cl = vi.get("char_len", 0) or stmt.get("length", 0)
                        if cl:
                            param_char_lens[vn] = cl
                        elif vt == "CHARACTER":
                            # Bare CHARACTER => CHARACTER*1 (not CHARACTER*(*))
                            param_char_lens[vn] = 1
            self._scan_array_refs(stmt, param_array_usage, param_char_usage)

        for cn in param_char_usage:
            self._char_vars.add(cn)
        # Also mark CHARACTER*(*) params as character vars for len() → capacity()
        for vn, cl in param_char_lens.items():
            if cl <= 0:
                self._char_vars.add(vn)

        # Build void* param list (OWN params only — no host vars)
        param_strs = []
        cast_lines = []

        alt_count = 0
        p_idx = 0
        sub_name_lower = name.lower()
        actual_param_count = len(params)
        for p in params:
            if p.get("type") == "alt_return":
                actual_param_count -= 1
        if sub_name_lower in getattr(self, '_call_arg_counts', {}):
            actual_param_count = max(actual_param_count, self._call_arg_counts[sub_name_lower])

        extra_idx = 0
        hidden_len_params = []
        deferred_arr_decls = []
        # Pre-populate param_names with ALL param names before the loop.
        for p in params:
            if p.get("type") != "alt_return":
                param_names.add(p.get("name", "x").lower())
        for p in params:
            if p.get("type") == "alt_return":
                alt_count += 1
                # Alt-return uses RAX return value, not hidden int* params
            else:
                pname = p.get("name", "x")
                pname_low = pname.lower()
                p_idx += 1
                is_char = (param_types.get(pname_low) == "CHARACTER" or
                          pname_low in param_char_usage)
                if pname_low in param_types or is_char:
                    if is_char:
                        cl = param_char_lens.get(pname_low, 1)
                        if cl <= 0:
                            ptype = "f2c::fstring_view"
                            star_set = self._char_star_params.setdefault(name.lower(), set())
                            star_set.add(p_idx - 1)
                        else:
                            ptype = f"f2c::fstring<{cl}>"
                    else:
                        vt = param_types.get(pname_low, "")
                        ptype = self._c_type(vt) if vt else self._get_implicit_type(sub, pname)
                else:
                    ptype = self._get_implicit_type(sub, pname)
                self._local_var_types[pname_low] = ptype
                param_strs.append(f"void* _p_{pname}")
                self._param_void_ptrs[pname_low] = f"_p_{pname}"
                safe_vlow = _safe_ident(pname_low)
                is_optional = p.get("is_optional", False)
                is_array_param = (pname_low in param_dims or
                    (pname_low in param_array_usage and not is_char)) and not is_char
                # Character arrays with explicit dimensions are still arrays
                if not is_array_param and is_char and pname_low in param_dims:
                    is_array_param = True
                if is_char and cl <= 0:
                    _len_param = f"_f2c_len_{pname}"
                    hidden_len_params.append(f"f2c_len {_len_param}")
                    # Check if this is a character*(*) array (has dimensions)
                    is_char_star_array = pname_low in param_dims
                    if is_char_star_array:
                        # CHARACTER*(*) array: store base pointer, element length separately
                        cast_lines.append(f"const char* _f2c_base_{pname_low} = static_cast<const char*>(_p_{pname});")
                        self._char_star_array_params.add(pname_low)
                    else:
                        # CHARACTER*(*) scalar: wrap char* + hidden length as fstring_view
                        cast_lines.append(f"f2c::fstring_view {safe_vlow}(static_cast<char*>(_p_{pname}), {_len_param});")
                elif is_optional:
                    cast_lines.append(f"{ptype}* {safe_vlow} = static_cast<{ptype}*>(_p_{pname});")
                    self._ptr_vars.add(pname_low)
                    self._optional_params.add(pname_low)
                    self._optional_param_ptrs[pname_low] = safe_vlow
                elif is_array_param:
                    # Array parameter: use arr_view instead of raw pointer
                    av_result = self._arr_view_param_decl(pname, ptype, param_dims, param_names) if param_dims else None
                    if av_result:
                        deferred_arr_decls.append((av_result, pname_low))
                    else:
                        cast_lines.append(f"{ptype}* {safe_vlow} = static_cast<{ptype}*>(_p_{pname});")
                        self._ptr_vars.add(pname_low)
                else:
                    cast_lines.append(f"{ptype}& {safe_vlow} = *static_cast<{ptype}*>(_p_{pname});")

        # Emit deferred array views now that all scalar refs are declared.
        for (decl_info, av_pname) in deferred_arr_decls:
            decl_line, av_type = decl_info
            cast_lines.append(f"{decl_line};")
            self._local_var_types[av_pname] = av_type
            if not hasattr(self, '_arr_view_param_names'):
                self._arr_view_param_names = set()
            self._arr_view_param_names.add(av_pname)

        while p_idx + alt_count + extra_idx < actual_param_count:
            extra_idx += 1
            param_strs.append(f"void* _p_extra_{extra_idx}")

        param_str = ", ".join(param_strs + hidden_len_params) if (param_strs or hidden_len_params) else ""

        # Determine return type and emit lambda signature
        # Use sym_name (mangled name) as lambda name so call sites match
        if stype == "Function":
            ret_type = sub.get("return_type", "REAL")
            c_ret = self._c_type(ret_type)
            if ret_type.upper().startswith("CHARACTER"):
                import re as _re
                m = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                if m:
                    c_ret = f"f2c::fstring<{m.group(1)}>"
                else:
                    c_ret = "char"
            lambda_sig = f"auto {sym_name} = [&]({param_str}) -> {c_ret} {{"
        else:
            lambda_sig = f"auto {sym_name} = [&]({param_str}) -> void {{"

        self._emit(lambda_sig)
        self.indent_level += 1
        self.current_function = name.lower()
        self._is_function = (stype == "Function")

        # Emit void* -> typed reference casts
        if cast_lines:
            self._emit("// Restore typed references from void*")
            for line in cast_lines:
                self._emit(line)
            self._emit("")

        # For functions, declare _result_val
        if stype == "Function":
            ret_type = sub.get("return_type", "REAL")
            c_ret = self._c_type(ret_type)
            if ret_type.upper().startswith("CHARACTER"):
                import re as _re
                m = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                if m:
                    c_ret = f"f2c::fstring<{m.group(1)}>"
                else:
                    c_ret = "char"
            self._emit(f"{c_ret} _result_val = {{}};")

        # Local variable declarations
        self._emit("// Local variables")
        body = sub.get("body", [])
        self._format_labels = self._collect_format_labels(body)
        self._param_values = self._collect_param_values(body)
        save_names = set()
        declared = set()
        data_map = {}
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        declared.add(vi.get("name", "").lower())
                if stmt.get("var_type") == "SAVE":
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            vn = vi.get("name", "").lower()
                            if vn:
                                save_names.add(vn)
            elif isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                for pair in stmt.get("pairs", []):
                    declared.add(pair.get("pointer", "").lower())
                    declared.add(pair.get("pointee", "").lower())
            elif isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                values = stmt.get("values", [])
                values = self._expand_data_repeat_counts(values, self._param_values)
                # Skip complex targets (ImpliedDo, ArrayRef) — handled by _emit_data
                has_complex = False
                for t in targets:
                    tt = t.get("__type__", "") if isinstance(t, dict) else type(t).__name__
                    if tt in ("ImpliedDo", "ArrayRef", "SubstringRef"):
                        has_complex = True
                        break
                if has_complex:
                    continue
                if len(targets) == 1 and len(values) > 1:
                    # Single target with multiple values: array fill
                    tgt = targets[0]
                    if isinstance(tgt, dict):
                        tgt_name = tgt.get("name", "")
                        if tgt_name:
                            vals = []
                            for v in values:
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                            if vals:
                                data_map[tgt_name.lower()] = vals
                else:
                    sub_data = self._distribute_data_values(targets, values, stmt)
                    for k, v in sub_data.items():
                        data_map[k] = v

        # Save for ENTRY functions to use when emitting parent declarations
        self._current_data_map = data_map

        # Include parent_vars so host-associated variables are not re-declared
        # Include the function name so it redirects to _result_val, not merged as local
        implicit_skip = declared | param_names | parent_vars
        if stype == "Function":
            implicit_skip.add(name.lower())
        result_name = sub.get("result_name", "").lower()
        if result_name:
            implicit_skip.add(result_name)
        # Pre-scan for statement function definitions to exclude their names
        _sf_names, _sf_params = self._collect_stmt_func_info(body)
        implicit_skip |= _sf_names
        implicit = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") not in ("Declaration", "DataStmt"):
                self._collect_stmt_names(stmt, implicit, implicit_skip)
        # Also collect DATA-only variable names for implicit decl emission.
        # Skip if already explicitly declared (in implicit_skip).
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                for t in stmt.get("targets", []):
                    if isinstance(t, dict) and t.get("__type__") == "Identifier":
                        vn = t.get("name", "").lower()
                        if vn not in implicit_skip and vn not in self._do_vars:
                            implicit.add(vn)
        # Explicitly-declared DO loop variables need declarations outside the
        # for-loop (Fortran semantics: loop variable accessible after loop ends).
        self._do_vars -= declared | param_names | parent_vars
        common_names = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        common_names.add(vi.get("name", "").lower())
        self._common_var_names = common_names

        # Collect EQUIVALENCE info (needed before _pending_merge_decls)
        equiv_map = self._collect_equivalence_info(body, common_names)
        equiv_names = set(equiv_map.keys())

        # Expand EQUIVALENCE storage dimensions before merge_declarations
        self._expand_equiv_storage(equiv_map, body, common_names)
        equiv_names = set(equiv_map.keys())
        # Merge DATA values across EQUIVALENCE groups into expanded base arrays
        self._merge_equiv_data_values(data_map, common_names)

        first_use_locs = self._collect_first_uses(body, implicit_skip)
        self._pending_merge_decls = {}
        for vname, (needs_init, _idx) in first_use_locs.items():
            if not needs_init and vname.lower() not in param_names and vname.lower() not in self._do_vars and vname.lower() not in equiv_names:
                self._pending_merge_decls[vname.lower()] = self._get_implicit_type(sub, vname)

        merged_decls = self._merge_declarations(body)
        sub_skip = param_names | common_names | equiv_names | self._do_vars | parent_vars | _sf_names
        for stmt in merged_decls:
            self._emit_declaration(stmt, skip_names=sub_skip, data_map=data_map,
                                   save_names=save_names, unit=sub)
        self._emit_common_refs(common_names, body)
        # Emit DATA assignments for COMMON variables (from file-level data_map)
        _common_char_vars = set()
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _common_char_vars.add(_vi.get("name", "").lower())
        _file_data_map = getattr(self, '_file_data_map', {})
        if common_names and _file_data_map:
            _common_data_emitted = False
            for _varname, _vals in _file_data_map.items():
                if _varname in common_names and _vals:
                    if not _common_data_emitted:
                        self._emit(f"if (!_f2c_comdata_init) {{")
                        self.indent_level += 1
                        self._emit("// DATA initialization for COMMON variables")
                        _common_data_emitted = True
                    _is_char = _varname in _common_char_vars
                    if not _is_char and hasattr(self, '_common_var_types_info'):
                        _info = self._common_var_types_info.get(_varname, (None, 0, 0))
                        if _info[1] > 0:
                            _is_char = True
                    _is_ptr = self._local_var_types.get(_varname, "").endswith("*")
                    _safe_name = _safe_ident(_varname)
                    if len(_vals) == 1:
                        self._emit(f"{_safe_name} = {self._hollerith_or_char_str(_vals[0], _is_char)};")
                    elif not _is_char and not _is_ptr:
                        items = ", ".join(str(v) for v in _vals)
                        self._emit(f"{_safe_name} = {{{items}}};")
                    else:
                        for _j, _val in enumerate(_vals):
                            self._emit(f"{_safe_name}[{_j}] = {self._hollerith_or_char_str(_val, _is_char)};")
            if _common_data_emitted:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()
        # Pre-declare equivalence base variables that are implicitly typed
        # so equivalence alias references can use them
        if equiv_map and implicit:
            for aname, (bname, _, _) in list(equiv_map.items()):
                bl = bname.lower()
                if bl in implicit and bl not in declared and bl not in param_names and bl not in common_names:
                    if bl not in self._emitted_vars:
                        ctype = self._get_implicit_type(sub, bname)
                        _skw = "static " if self.config.get("saveall", False) else ""
                        self._emit(f"{_skw}{ctype} {_safe_ident(bl)} = {{0}};")
                        self._emitted_vars.add(bl)
                        # Remove from implicit to prevent inline re-declaration
                        implicit.discard(bl)
                        # Remove from first_use_locs to prevent inline processing
                        for vn in list(first_use_locs):
                            if vn.lower() == bl:
                                del first_use_locs[vn]
                        # Remove from pending_merge_decls so assignment doesn't re-declare
                        self._pending_merge_decls.pop(bl, None)
        self._emit_equivalence_refs(equiv_map, sub, common_names)

        # Emit DATA initialization for EQUIVALENCE aliases of COMMON variables
        _file_data_map_e1 = getattr(self, '_file_data_map', {})
        if equiv_map and _file_data_map_e1 and common_names:
            _equiv_comdata_e1 = False
            for _aname1, (_bname1, _, _) in equiv_map.items():
                if _bname1 in common_names and _aname1 in _file_data_map_e1:
                    _vals1 = _file_data_map_e1[_aname1]
                    if _vals1:
                        if not _equiv_comdata_e1:
                            self._emit(f"if (!_f2c_comdata_init) {{")
                            self.indent_level += 1
                            self._emit("// DATA initialization for COMMON variables via EQUIVALENCE")
                            _equiv_comdata_e1 = True
                        _safe_aname1 = _safe_ident(_aname1)
                        for _j1, _val1 in enumerate(_vals1):
                            self._emit(f"{_safe_aname1}[{_j1}] = {self._hollerith_or_char_str(_val1, False)};")
            if _equiv_comdata_e1:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        self._emit("")
        self._current_param_names = param_names

        # Pre-declare labeled DO variables at function scope
        # (they may be referenced after the loop body via goto targets
        # or regular statements, and need to be accessible there).
        _labeled_do_vars = set()
        for _s in body:
            if isinstance(_s, dict):
                self._collect_labeled_do_vars(_s, _labeled_do_vars)
        for _v in sorted(_labeled_do_vars):
            if _v not in self._emitted_vars and _v not in declared and _v not in param_names and _v not in parent_vars:
                self._emit(f"f2c_integer {_v} = {{0}};")
                self._emitted_vars.add(_v)
                if _v in self._do_vars:
                    self._do_vars.discard(_v)
                declared.add(_v)
                self._pending_merge_decls.pop(_v, None)
                first_use_locs.pop(_v, None)
        # Body with inline implicit declarations
        stmt_index = 0
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") in ("Declaration", "Format"):
                _dlbl = stmt.get("label", 0)
                if _dlbl and _dlbl in self._goto_target_labels and _dlbl not in self._used_labels:
                    self._used_labels.add(_dlbl)
                    self._emit(f"label_{_dlbl}: ;")
                continue
            # DATA: skip simple ones (handled via data_map), emit complex ones
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                has_complex = any(
                    t.get("__type__", "") in ("ImpliedDo", "ArrayRef", "SubstringRef") if isinstance(t, dict) else False
                    for t in targets
                )
                if not has_complex and stmt.get("values"):
                    continue
            for vname in sorted(implicit):
                if vname.lower() in param_names or vname.lower() in self._do_vars or vname.lower() in equiv_names:
                    continue
                if vname in first_use_locs:
                    needs_init, idx = first_use_locs[vname]
                    if idx == stmt_index and not needs_init:
                        del first_use_locs[vname]
                    elif idx == stmt_index:
                        ctype = self._get_implicit_type(sub, vname)
                        vlow = vname.lower()
                        data_vals = data_map.get(vlow, [])
                        safe_vlow = _safe_ident(vlow)
                        if data_vals:
                            if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                                ctype = self._c_type("INTEGER")
                            self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                        else:
                            _skw = "static " if self.config.get("saveall", False) else ""
                            self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
                        del first_use_locs[vname]
            self._emit_statement(stmt)
            stmt_index += 1

        for vname in sorted(implicit):
            if vname.lower() in param_names or vname.lower() in self._do_vars or vname.lower() in equiv_names:
                continue
            vlow = vname.lower()
            if vlow in self._emitted_vars:
                continue
            if vname in first_use_locs:
                ctype = self._get_implicit_type(sub, vname)
                data_vals = data_map.get(vlow, [])
                safe_vlow = _safe_ident(vlow)
                if data_vals:
                    if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                        ctype = self._c_type("INTEGER")
                    self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                else:
                    _skw = "static " if self.config.get("saveall", False) else ""
                    self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
        if stype == "Function":
            ret_type = sub.get("return_type", "REAL")
            is_char_return = ret_type.upper().startswith("CHARACTER")
            if is_char_return:
                self._emit(f"    _ret = _result_val;  // copy result back through void*")
            self._emit(f"return _result_val;")

        self.indent_level -= 1
        self._emit("};")
        self._emit()

        # Restore parent state
        self._char_vars = saved_char_vars
        self._current_char_params = saved_current_char_params
        self._tmp_counter = saved_tmp_counter
        self._emitted_vars = saved_emitted_vars
        self._local_var_types = saved_local_var_types
        self._do_vars = saved_do_vars
        self._pointee_map = saved_pointee_map
        self._pointee_dims = saved_pointee_dims
        self._optional_params = saved_optional_params
        self._optional_param_ptrs = saved_optional_param_ptrs
        self._ptr_vars = saved_ptr_vars
        self._format_labels = saved_format_labels
        self._is_function = saved_is_function
        self.current_function = saved_current_function
        self._used_labels = saved_used_labels
        self._emitted_cont_labels = saved_emitted_cont_labels
        self._do_loop_labels = saved_do_loop_labels
        self._do_non_continue_labels = saved_do_non_continue
        self._current_do_label = saved_current_do_label
        self._goto_target_labels = saved_goto_target_labels

    def _emit_subroutine(self, sub: dict, parent_host_vars: list = None, contained_subs: list = None,
                         _entry_dispatch_info: list = None,
                         _body_entry_save_names: set = None, _body_entry_save_types: dict = None,
                         _body_entry_shared_locals: set = None, _body_entry_shared_decls: dict = None):
        """Emit a C++ void function for a SUBROUTINE — void* interface."""
        if parent_host_vars is None:
            parent_host_vars = []
        if contained_subs is None:
            contained_subs = []
        name = sub.get("name", "unknown")
        sym_name = self._abi_name(name)  # gfortran-compatible ABI name
        self._contained_lambda_names = set()  # Reset for each scope
        self._char_vars = set()  # Track character variables for IO spacing
        self._ptr_vars = set()   # Track void* pointer variables
        self._current_char_params = set()
        self._tmp_counter = 0
        self._emitted_vars = set()
        self._local_var_types = {}
        # Restore EXTERNAL variable types (persist across scope resets)
        if hasattr(self, '_external_var_types'):
            self._local_var_types.update(self._external_var_types)
        # Build _unit_var_types from the body's Fortran type declarations
        # (captures types for EXTERNAL functions like INTEGER ORF)
        self._unit_var_types = {}
        _body = sub.get("body", [])
        for _s in _body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "").upper()
                if _vt in ("INTEGER", "REAL", "DOUBLE", "LOGICAL", "CHARACTER"):
                    _ct = self._c_type(_s.get("var_type", ""))
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn and _vn not in self._unit_var_types:
                                self._unit_var_types[_vn] = _ct
        # Track pre-existing (module-level) state keys so we can remove
        # per-subroutine state added during this call, preventing cross-
        # subroutine leakage (e.g. CONTAM's 'a' leaking into MYSUB).
        _pre_vector_vars = set(self._vector_vars)
        _pre_declared_dims = set(self._declared_dims.keys())
        _pre_param_dims = set(getattr(self, '_param_dims', {}).keys())
        self._do_vars = set()
        self._hoisted_do_vars = set()
        self._pointee_map = {}
        self._pointee_dims = {}
        self._used_labels = set()
        self._emitted_cont_labels = set()
        self._goto_target_labels = set()
        self._optional_params = set()
        self._optional_param_ptrs = {}
        self._pointer_vars = set()
        self._target_vars = set()
        self._scan_pointer_decls(sub.get("body", []))
        self._all_func_labels = self._collect_assign_target_labels(sub.get("body", []))
        self._do_body_labels = self._collect_do_body_labels(sub.get("body", []))
        self._all_do_loop_labels = self._collect_do_terminal_labels(sub.get("body", []))
        self._goto_target_labels = self._collect_goto_targets(sub.get("body", []))
        if self._has_assigned_goto(sub.get("body", [])):
            self._goto_target_labels.update(self._all_func_labels)
        params = sub.get("params", [])
        alt_returns = sub.get("alternate_returns", 0)

        # ── Track parameter names to avoid re-declaration ──
        param_names = set()

        # Add parent host variable names to param set to prevent re-declaration
        for hv_name, hv_ctype, hv_is_array in parent_host_vars:
            param_names.add(hv_name)

        # ── Build void* parameter list ──
        param_strs = []
        hidden_len_params = []
        cast_lines = []

        # First pass: collect dimension/type info for parameters from body declarations
        # Also detect array parameters by scanning body for ArrayRef usage
        param_dims: dict[str, list] = {}
        # Mark known CHARACTER names in _char_vars for ArrayRef codegen
        self._char_vars = set()
        param_types: dict[str, str] = {}  # explicit type overrides
        param_char_lens: dict[str, int] = {}
        param_array_usage: set = set()
        param_char_usage: set = set()  # substring access → CHARACTER type
        param_pointer_vars: set = set()  # params with POINTER attribute
        for stmt in sub.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                kind = stmt.get("kind", 0)
                if kind:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                attrs = stmt.get("attributes", [])
                is_pointer_stmt = "POINTER" in [a.upper() if isinstance(a, str) else "" for a in attrs]
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        dd = vi.get("dimension", [])
                        if vn and dd:
                            param_dims[vn] = dd
                            self._declared_dims[vn] = dd
                        self._param_dims = param_dims
                        if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                            param_types[vn] = vt
                        cl = vi.get("char_len", 0) or stmt.get("length", 0)
                        if cl:
                            param_char_lens[vn] = cl
                        elif vt == "CHARACTER":
                            # Bare CHARACTER => CHARACTER*1 (Fortran default)
                            # (CHARACTER*(*) assumed-length is a different syntax)
                            param_char_lens[vn] = 1
                        if is_pointer_stmt and vn:
                            param_pointer_vars.add(vn)
            # Scan for ArrayRef usage to detect array parameters and CHARACTER substrings
            self._scan_array_refs(stmt, param_array_usage, param_char_usage)

        # Add CHARACTER-detected names to _char_vars for ArrayRef codegen
        for cn in param_char_usage:
            self._char_vars.add(cn)
        # Also mark CHARACTER*(*) params as character vars for len() → capacity()
        for vn, cl in param_char_lens.items():
            if cl <= 0:
                self._char_vars.add(vn)

        # ── Detect external function parameters ──
        # Scan body for FunctionCall/Call nodes whose name matches a parameter.
        # In Fortran, if a parameter is called as `func(args)` in the body,
        # it's an external function (callback) parameter.
        func_call_names_in_body = self._collect_func_call_names(sub.get("body", []))
        external_param_names: set = set()
        # Also scan body for EXTERNAL declarations — a parameter may be declared
        # EXTERNAL even if not directly called (e.g., forwarded to another call).
        for stmt in (sub.get("body", []) if isinstance(sub.get("body", []), list) else []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "EXTERNAL":
                for v in (stmt.get("variables", []) if isinstance(stmt.get("variables", []), list) else []):
                    vname = v.get("name", "").lower() if isinstance(v, dict) else ""
                    if vname:
                        external_param_names.add(vname)
        for p in params:
            pname_low = p.get("name", "").lower()
            if pname_low in func_call_names_in_body and pname_low not in param_dims:
                # Only treat as external function if it has no dimension declaration
                # (Fortran array access has same syntax as function call, so we must
                # exclude parameters that are declared as arrays)
                external_param_names.add(pname_low)
        self._current_func_call_names = func_call_names_in_body

        # Determine actual parameter count from call sites
        sub_name = name.lower()
        actual_param_count = len(params)
        for p in params:
            if p.get("type") == "alt_return":
                actual_param_count -= 1
        if sub_name in getattr(self, '_call_arg_counts', {}):
            actual_param_count = max(actual_param_count, self._call_arg_counts[sub_name])

        alt_count = 0
        p_idx = 0
        extra_idx = 0
        deferred_arr_decls = []  # (decl_info, pname_low) for array views with symbolic dims
        # Pre-populate param_names with ALL parameter names before the loop,
        # so that _arr_view_param_decl can resolve symbolic dimensions even
        # when the dimension variable (e.g. m) appears after the array param (e.g. a).
        for p in params:
            if p.get("type") != "alt_return":
                pname = p.get("name", "x")
                param_names.add(pname.lower())
        for p in params:
            if p.get("type") == "alt_return":
                alt_count += 1
                # Alt-return uses RAX return value, not hidden int* params
            else:
                pname = p.get("name", "x")
                pname_low = pname.lower()
                p_idx += 1
                # Use explicit type from declaration if available
                # Detect CHARACTER type: explicit decl, substring usage, or by body decl
                is_char = (param_types.get(pname_low) == "CHARACTER" or 
                          pname_low in param_char_usage)
                if pname_low in param_types or is_char:
                    if is_char:
                        cl = param_char_lens.get(pname_low, 1)
                        if cl <= 0:
                            # CHARACTER*(*) assumed-length
                            ptype = "f2c::fstring_view"
                            # Record parameter index for caller-side handling
                            star_set = self._char_star_params.setdefault(name.lower(), set())
                            star_set.add(p_idx - 1)  # 0-based index
                        else:
                            ptype = f"f2c::fstring<{cl}>"
                    else:
                        vt = param_types.get(pname_low, "")
                        ptype = self._c_type(vt) if vt else self._get_implicit_type(sub, pname)
                else:
                    ptype = self._get_implicit_type(sub, pname)
                # Cray pointer variable parameters are always pointer-sized integer
                ptr_vals = set(self._pointee_map.values())
                if pname_low in ptr_vals:
                    ptype = "f2c_ptr_int"
                self._local_var_types[pname_low] = ptype
                param_strs.append(f"void* _p_{pname}")
                self._param_void_ptrs[pname_low] = f"_p_{pname}"
                safe_vlow = _safe_ident(pname_low)
                # Check if this parameter is an external function (callback)
                if pname_low in external_param_names:
                    # External function parameter: store info for callee-side call generation.
                    # Don't emit typed reference cast — _p_<name> is a function pointer, not data.
                    n_args = 0
                    is_subroutine_only = True  # all call sites use 'Call' (subroutine) type
                    def _scan_func_args(stmts):
                        nonlocal n_args, is_subroutine_only
                        for s in stmts if isinstance(stmts, list) else []:
                            if isinstance(s, dict):
                                if s.get("__type__") in ("FunctionCall", "Call") and s.get("name", "").lower() == pname_low:
                                    n_args = max(n_args, len(s.get("args", [])))
                                    if s.get("__type__") == "FunctionCall":
                                        is_subroutine_only = False
                                for _k in ("value", "body", "args", "io_list", "condition", "left", "right", "target"):
                                    _v = s.get(_k)
                                    if isinstance(_v, list):
                                        _scan_func_args(_v)
                                    elif isinstance(_v, dict):
                                        _scan_func_args([_v])
                    _scan_func_args(sub.get("body", []))
                    scope_key = name.lower()
                    # Determine return type from the parameter's type declaration.
                    # If all call sites use 'Call' (subroutine call), return type is void.
                    if is_subroutine_only:
                        ef_ret_type = "void"
                    elif pname_low in param_types:
                        ef_ret_type = self._c_type(param_types[pname_low])
                    elif pname_low in self._local_var_types:
                        ef_ret_type = self._local_var_types[pname_low]
                    else:
                        # Default: void (subroutine parameter, no explicit type → treat as subroutine)
                        ef_ret_type = "void"
                    self._external_func_params.setdefault(scope_key, {})[pname_low] = {
                        "void_ptr": f"_p_{pname}",
                        "ret_type": ef_ret_type,
                        "n_args": n_args,
                    }
                else:
                    # Check if this parameter is optional
                    is_optional = p.get("is_optional", False)
                    # Check if this parameter is a non-CHARACTER array
                    is_array_param = (pname_low in param_dims or 
                        (pname_low in param_array_usage and not is_char)) and not is_char
                    # Character arrays with explicit dimensions are still arrays
                    if not is_array_param and is_char and pname_low in param_dims:
                        is_array_param = True
                    if is_char and cl <= 0:
                        _len_param = f"_f2c_len_{pname}"
                        hidden_len_params.append(f"f2c_len {_len_param}")
                        # Check if this is a character*(*) array (has dimensions)
                        is_char_star_array = pname_low in param_dims
                        if is_char_star_array:
                            # CHARACTER*(*) array: store base pointer, element length separately
                            cast_lines.append(f"const char* _f2c_base_{pname_low} = static_cast<const char*>(_p_{pname});")
                            self._char_star_array_params.add(pname_low)
                        else:
                            # CHARACTER*(*) scalar: wrap char* + hidden length as fstring_view
                            cast_lines.append(f"f2c::fstring_view {safe_vlow}(static_cast<char*>(_p_{pname}), {_len_param});")
                    elif pname_low in param_pointer_vars:
                        # POINTER parameter: void* points to the pointer variable itself,
                        # so cast as pointer-to-pointer to allow reassignment
                        cast_lines.append(f"{ptype}*& {safe_vlow} = *static_cast<{ptype}**>(_p_{pname});")
                        self._ptr_vars.add(pname_low)
                        if pname_low not in self._pointer_vars:
                            self._pointer_vars.add(pname_low)
                    elif is_optional:
                        # Optional parameter: cast to pointer, not reference.
                        # Dereference via *name only after present() is confirmed.
                        cast_lines.append(f"{ptype}* {safe_vlow} = static_cast<{ptype}*>(_p_{pname});")
                        self._ptr_vars.add(pname_low)
                        self._optional_params.add(pname_low)
                        self._optional_param_ptrs[pname_low] = safe_vlow
                    elif is_array_param:
                        # Array parameter: defer to after scalar refs so that
                        # symbolic dimensions (parameter names like m, n) are
                        # in scope as reference variables.
                        av_result = self._arr_view_param_decl(pname, ptype, param_dims, param_names) if param_dims else None
                        if av_result:
                            deferred_arr_decls.append((av_result, pname_low))
                        else:
                            cast_lines.append(f"{ptype}* {safe_vlow} = static_cast<{ptype}*>(_p_{pname});")
                            self._ptr_vars.add(pname_low)
                    else:
                        cast_lines.append(f"{ptype}& {safe_vlow} = *static_cast<{ptype}*>(_p_{pname});")
        # Emit deferred array views now that all scalar refs are declared.
        for (decl_info, av_pname) in deferred_arr_decls:
            decl_line, av_type = decl_info
            cast_lines.append(f"{decl_line};")
            self._local_var_types[av_pname] = av_type
            if not hasattr(self, '_arr_view_param_names'):
                self._arr_view_param_names = set()
            self._arr_view_param_names.add(av_pname)
        # Add extra params if calls pass more args than declared
        while p_idx + alt_count + extra_idx < actual_param_count:
            extra_idx += 1
            param_strs.append(f"void* _p_extra_{extra_idx}")

        # Add parent host variable parameters for contained subprograms
        host_cast_lines = []
        for hv_name, hv_ctype, hv_is_array in parent_host_vars:
            param_strs.append(f"void* _p_host_{hv_name}")
            if hv_is_array:
                # Host array var: create arr_view from void*
                _hv_low = hv_name.lower()
                _hv_dims = self._get_var_dim(_hv_low)
                if _hv_dims:
                    _hv_dim_strs = []
                    for d in _hv_dims:
                        if isinstance(d, list) and len(d) > 0:
                            _sz = self._array_dim_size(d, hv_name)
                            _hv_dim_strs.append(_sz)
                        elif isinstance(d, int):
                            _hv_dim_strs.append(str(d))
                    if _hv_dim_strs:
                        _hv_n = len(_hv_dim_strs)
                        _hv_da = "{" + ", ".join(_hv_dim_strs) + "}"
                        _hv_av = f"f2c::arr<{hv_ctype}, {_hv_n}>" if _hv_n > 1 else f"f2c::arr<{hv_ctype}>"
                        host_cast_lines.append(f"{_hv_av} {hv_name}(static_cast<{hv_ctype}*>(_p_host_{hv_name}), std::array<int, {_hv_n}>{_hv_da});")
                        self._local_var_types[_hv_low] = _hv_av
                    else:
                        host_cast_lines.append(f"{hv_ctype}* {hv_name} = static_cast<{hv_ctype}*>(_p_host_{hv_name});")
                        self._ptr_vars.add(hv_name)
                else:
                    host_cast_lines.append(f"{hv_ctype}* {hv_name} = static_cast<{hv_ctype}*>(_p_host_{hv_name});")
                    self._ptr_vars.add(hv_name)
            else:
                host_cast_lines.append(f"{hv_ctype}& {hv_name} = *static_cast<{hv_ctype}*>(_p_host_{hv_name});")
        cast_lines.extend(host_cast_lines)

        # Add hidden shape parameters for assumed-shape dummy arguments
        self._assumed_shape_params = {}
        for p in params:
            pname = p.get("name", "x")
            pname_low = pname.lower()
            shape_params = self._get_assumed_shape_param_names(pname)
            if shape_params:
                self._assumed_shape_params[pname_low] = shape_params
                for sp in shape_params:
                    param_strs.append(f"f2c_integer {sp}")

        param_str = ", ".join(param_strs + hidden_len_params) if (param_strs or hidden_len_params) else ""

        ret_type = "f2c_integer" if alt_returns > 0 else "void"
        self._emit(f"{ret_type} {sym_name}({param_str}) {{")
        self.indent_level += 1
        self.current_function = name.lower()
        self._is_function = False

        # Alternate return: init local alt-ret variable to 0 (normal return)
        if alt_returns > 0:
            self._emit("f2c_integer _f2c_alt_ret = 0;")

        # ── Emit void* → typed reference casts ──
        if cast_lines:
            self._emit("// Restore typed references from void*")
            for line in cast_lines:
                self._emit(line)
            self._emit("")

        # Local variable declarations (skip those already handled as params)
        self._emit("// Local variables")
        body = sub.get("body", [])
        self._format_labels = self._collect_format_labels(body)

        # Pre-process EXTERNAL declarations BEFORE variable emission
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                if _s.get("var_type") == "EXTERNAL":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            self._external_names.add(_vi.get("name", "").lower())

        # Collect SAVE'd variable names, declared names, and build DATA map
        save_names = set()
        # Module-level variables are already declared at file scope — don't redeclare locally
        _sub_module_vars = getattr(self, '_module_var_names', set())
        declared = set(v.lower() for v in _sub_module_vars)
        data_map = {}  # varname -> [values from DATA statements]
        # Detect bare SAVE (SAVE without variable list): all local vars are saved.
        # The parser emits SAVE as ASTNode (same as EXTERNAL), so we detect it
        # by finding an ASTNode appearing after the last Declaration but before
        # the first executable statement.
        has_bare_save = False
        last_decl_idx = -1
        for idx, stmt in enumerate(body):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and \
               stmt.get("var_type", "") not in ("", "IMPLICIT", "EXTERNAL"):
                last_decl_idx = idx
        if last_decl_idx >= 0 and last_decl_idx + 1 < len(body):
            for idx in range(last_decl_idx + 1, len(body)):
                stmt = body[idx]
                tt = stmt.get("__type__", "") if isinstance(stmt, dict) else ""
                if tt == "ASTNode":
                    has_bare_save = True
                    break
                elif tt not in ("", "Declaration"):
                    break
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        declared.add(vi.get("name", "").lower())
                # Collect SAVE variable names (from standalone SAVE stmt or SAVE attribute)
                if stmt.get("var_type") == "SAVE" or "SAVE" in [a.upper() for a in stmt.get("attributes", [])]:
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            vn = vi.get("name", "").lower()
                            if vn:
                                save_names.add(vn)
            elif isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                for pair in stmt.get("pairs", []):
                    declared.add(pair.get("pointer", "").lower())
                    declared.add(pair.get("pointee", "").lower())
            elif isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                values = stmt.get("values", [])
                values = self._expand_data_repeat_counts(values, getattr(self, '_param_values', {}))
                # Skip complex targets (ImpliedDo, ArrayRef) — handled by _emit_data
                has_complex = False
                for t in targets:
                    tt = t.get("__type__", "") if isinstance(t, dict) else type(t).__name__
                    if tt in ("ImpliedDo", "ArrayRef", "SubstringRef"):
                        has_complex = True
                        break
                if has_complex:
                    continue
                if len(targets) == 1 and len(values) > 1:
                    # Single target with multiple values: array fill
                    tgt = targets[0]
                    if isinstance(tgt, dict):
                        tgt_name = tgt.get("name", "")
                        if tgt_name:
                            vals = []
                            for v in values:
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                            if vals:
                                data_map[tgt_name.lower()] = vals
                else:
                    # Use dimension-aware distribution: a target with DIMENSION(2)
                    # gets 2 values, not 1.  Same logic as _build_data_map.
                    dim_map = self._get_body_dim_map(body)
                    val_idx = 0
                    for tgt in targets:
                        if not isinstance(tgt, dict):
                            continue
                        tgt_name = tgt.get("name", "")
                        if not tgt_name:
                            continue
                        tgt_low = tgt_name.lower()
                        n_needed = dim_map.get(tgt_low, 1)
                        vals = []
                        for _ in range(n_needed):
                            if val_idx < len(values):
                                v = values[val_idx]
                                val_idx += 1
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                        if vals:
                            data_map[tgt_low] = vals
        self._current_data_map = data_map
        # Collect COMMON and EQUIVALENCE info (needed before _pending_merge_decls)
        common_names = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        common_names.add(vi.get("name", "").lower())
        self._common_var_names = common_names
        equiv_map = self._collect_equivalence_info(body, common_names)
        equiv_names = set(equiv_map.keys())

        # Expand EQUIVALENCE storage dimensions before merge_declarations
        self._expand_equiv_storage(equiv_map, body, common_names)
        equiv_names = set(equiv_map.keys())
        # Merge DATA values across EQUIVALENCE groups into expanded base arrays
        self._merge_equiv_data_values(data_map, common_names)

        # Collect implicit (undeclared) names
        _sf_names, _sf_params = self._collect_stmt_func_info(body)
        _sf_all_names = _sf_names | _sf_params

        # Pre-scan declarations to build type map for statement functions
        # (declarations are skipped for names in _sf_names, so their types
        # are not in _local_var_types when _emit_assignment processes them)
        self._sf_type_map = {}
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "")
                _k = _s.get("kind", 0)
                if _k:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    _mapped = _kind_map.get(_vt, {}).get(_k)
                    if _mapped:
                        _vt = _mapped
                _ct = self._c_type(_vt) if _vt else ""
                if _ct:
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            self._sf_type_map[_vn] = _ct
        implicit = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") not in ("Declaration", "DataStmt"):
                self._collect_stmt_names(stmt, implicit, declared | param_names | _sf_names)
        # Also collect DATA-only variable names for implicit decl emission.
        # Skip if already explicitly declared or is a parameter.
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                for t in stmt.get("targets", []):
                    if isinstance(t, dict) and t.get("__type__") == "Identifier":
                        vn = t.get("name", "").lower()
                        if vn not in declared and vn not in param_names and vn not in self._do_vars:
                            implicit.add(vn)
        # Explicitly-declared DO loop variables need declarations outside the
        # for-loop (Fortran semantics: loop variable accessible after loop ends).
        self._do_vars -= declared | param_names
        # Remove DO vars that also appear as plain assignment targets
        _plain_assign_targets = set()
        def _collect_assign_targets(stmts):
            for _s in stmts:
                if isinstance(_s, dict) and _s.get("__type__") == "Assignment":
                    _tgt = _s.get("target", {})
                    if isinstance(_tgt, dict) and _tgt.get("__type__") == "Identifier":
                        _plain_assign_targets.add(_tgt.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "Call":
                    for _a in _s.get("args", []):
                        if isinstance(_a, dict) and _a.get("__type__") == "Identifier":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                        elif isinstance(_a, dict) and _a.get("__type__") == "ArrayRef":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "DoLoop":
                    _collect_assign_targets(_s.get("body", []))
                elif isinstance(_s, dict) and _s.get("__type__") == "IfBlock":
                    _collect_assign_targets(_s.get("then_body", []))
                    for _eb in _s.get("else_if_blocks", []):
                        _collect_assign_targets(_eb.get("body", []))
                    _collect_assign_targets(_s.get("else_body", []))
        _collect_assign_targets(body)
        # If the subroutine has ASSIGN statements, hoist all remaining DO loop
        # variables to function scope — the assigned-goto emulation can jump
        # to any label and may use loop variables as plain assignments.
        _sub_assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(body, _sub_assign_vars)
        if _sub_assign_vars:
            self._do_vars.clear()
            self._hoisted_do_vars.clear()
        else:
            self._do_vars -= _plain_assign_targets
        # First-use locations
        first_use_locs = self._collect_first_uses(body, declared | param_names | _sf_names)
        # Vars whose first use is an assignment → merge declaration with value
        self._pending_merge_decls: dict[str, str] = {}
        for vname, (needs_init, _idx) in first_use_locs.items():
            if not needs_init and vname.lower() not in param_names and vname.lower() not in self._do_vars and vname.lower() not in equiv_names:
                self._pending_merge_decls[vname.lower()] = self._get_implicit_type(sub, vname)

        # If bare SAVE (no variable list), mark all local variables as SAVE'd
        if has_bare_save:
            for vn in declared:
                if vn not in param_names and vn not in common_names and vn not in equiv_names:
                    save_names.add(vn)
            # Also add implicit variables
            for vn in implicit:
                if vn not in param_names and vn not in common_names and vn not in equiv_names:
                    save_names.add(vn)

        # Use passed file-scope save vars (emitted by _emit_program before this function)
        _entry_save_names = _body_entry_save_names if _body_entry_save_names is not None else set()
        _entry_save_types = _body_entry_save_types if _body_entry_save_types is not None else {}
        # Remove hoisted SAVE names from local save_names so they use auto& refs instead of static locals
        if _entry_save_names:
            save_names = save_names - _entry_save_names

        # Use passed file-scope shared locals (emitted by _emit_unit before this function)
        _entry_shared_locals = _body_entry_shared_locals if _body_entry_shared_locals is not None else set()
        _entry_shared_decls = _body_entry_shared_decls if _body_entry_shared_decls is not None else {}

        merged_decls = self._merge_declarations(body)
        sub_skip = param_names | common_names | equiv_names | self._do_vars | _sf_names | _entry_save_names | _entry_shared_locals
        for stmt in merged_decls:
            self._emit_declaration(stmt, skip_names=sub_skip, data_map=data_map,
                                   save_names=save_names, unit=sub)
 
        # Emit reference aliases for file-scope shared SAVE'd variables (used by entries)
        if _entry_save_names:
            for vn in sorted(_entry_save_names):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_save_{name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
        # Emit reference aliases for file-scope shared local variables (used by entries)
        if _entry_shared_locals:
            for vn in sorted(_entry_shared_locals):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_shared_{name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
                self._pending_merge_decls.pop(vn, None)

        # Emit COMMON variable local references into the extern C buffer
        self._emit_common_refs(common_names, body)
        # Emit DATA assignments for COMMON variables (from file-level data_map)
        _common_char_vars = set()
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _common_char_vars.add(_vi.get("name", "").lower())
        _file_data_map = getattr(self, '_file_data_map', {})
        if common_names and _file_data_map:
            _common_data_emitted = False
            for _varname, _vals in _file_data_map.items():
                if _varname in common_names and _vals:
                    if not _common_data_emitted:
                        self._emit(f"if (!_f2c_comdata_init) {{")
                        self.indent_level += 1
                        self._emit("// DATA initialization for COMMON variables")
                        _common_data_emitted = True
                    _is_char = _varname in _common_char_vars
                    if not _is_char and hasattr(self, '_common_var_types_info'):
                        _info = self._common_var_types_info.get(_varname, (None, 0, 0))
                        if _info[1] > 0:
                            _is_char = True
                    _is_ptr = self._local_var_types.get(_varname, "").endswith("*")
                    _safe_name = _safe_ident(_varname)
                    if len(_vals) == 1:
                        self._emit(f"{_safe_name} = {self._hollerith_or_char_str(_vals[0], _is_char)};")
                    elif not _is_char and not _is_ptr:
                        items = ", ".join(str(v) for v in _vals)
                        self._emit(f"{_safe_name} = {{{items}}};")
                    else:
                        for _j, _val in enumerate(_vals):
                            self._emit(f"{_safe_name}[{_j}] = {self._hollerith_or_char_str(_val, _is_char)};")
            if _common_data_emitted:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        self._emit("")
        self._current_param_names = param_names

        # Emit contained subprograms as lambdas with [&] capture
        if contained_subs:
            # Collect parent's local variable names to prevent re-declaration in lambdas
            parent_local_vars = declared | param_names | common_names
            # Register contained lambda names so call sites use correct mangled name
            for cs in contained_subs:
                cs_name = cs.get("name", "").lower()
                if cs_name:
                    self._contained_lambda_names.add(cs_name)
            _saved_cur_func = self.current_function
            for cs in contained_subs:
                self._emit_contained_subprogram_as_lambda(cs, parent_vars=parent_local_vars)
            self.current_function = _saved_cur_func
            self._emit("")

        # Collect ASSIGN statement variables
        assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(body, assign_vars)

        # Pre-declare labeled DO variables at function scope
        # (they may be referenced after the loop body via goto targets
        # or regular statements, and need to be accessible there).
        _labeled_do_vars = set()
        for _s in body:
            if isinstance(_s, dict):
                self._collect_labeled_do_vars(_s, _labeled_do_vars)
        for _v in sorted(_labeled_do_vars):
            if _v not in self._emitted_vars and _v not in declared and _v not in param_names and _v not in set(h[0].lower() for h in parent_host_vars):
                self._emit(f"f2c_integer {_v} = {{0}};")
                self._emitted_vars.add(_v)
                if _v in self._do_vars:
                    self._do_vars.discard(_v)
                declared.add(_v)
                self._pending_merge_decls.pop(_v, None)
                first_use_locs.pop(_v, None)

        # Emit implicit variable declarations upfront to avoid C++ "crosses initialization"
        # errors when gotos jump past inline declarations
        self._emit("// Local variables")
        for vname in sorted(implicit):
            vlow = vname.lower()
            if vlow in param_names or vlow in self._do_vars or vlow in equiv_names or vlow in _sub_module_vars:
                continue
            if vlow in self._emitted_vars:
                continue
            # Skip names that are known subroutines/functions in the file
            # (they are function references, not local variables)
            # BUT if the variable appears in the implicit set (used as
            # assignment target or in expressions), declare it anyway,
            # unless it's a known function call target in this scope.
            if vlow.upper() in self._known_subroutines:
                _call_names = getattr(self, '_current_func_call_names', set())
                if vlow in _call_names:
                    continue  # used as a function call — not a local variable
                ctype = self._get_implicit_type(sub, vname)
                safe_vlow = _safe_ident(vlow)
                # Check DATA initializer — the name may be both a variable with
                # DATA values (common in NASTRAN) AND a subroutine in another file.
                data_vals = data_map.get(vlow, [])
                if data_vals:
                    if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                        ctype = self._c_type("INTEGER")
                    self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                else:
                    _skw = "static " if self.config.get("saveall", False) else ""
                    self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
                self._emitted_vars.add(vlow)
                declared.add(vlow)
                self._pending_merge_decls.pop(vlow, None)
                first_use_locs.pop(vname, None)
                continue
            ctype = self._get_implicit_type(sub, vname)
            safe_vlow = _safe_ident(vlow)
            data_vals = data_map.get(vlow, [])
            if data_vals:
                if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                    ctype = self._c_type("INTEGER")
                self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
            else:
                _skw = "static " if self.config.get("saveall", False) else ""
                self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
            self._emitted_vars.add(vlow)
            declared.add(vlow)
            # Clear from pending_merge_decls so first assignment doesn't re-declare
            self._pending_merge_decls.pop(vlow, None)
            # Clear from first_use_locs so inline emission is skipped
            first_use_locs.pop(vname, None)
        # Declare ASSIGN label tracking variables
        for av in sorted(assign_vars):
            if f"_f2c_assign_{av}" not in self._emitted_vars:
                self._emit(f"f2c_integer _f2c_assign_{av} = {{0}};")
                self._emitted_vars.add(f"_f2c_assign_{av}")
        self._emit()  # blank line after declarations

        # Emit declarations for EQUIVALENCE base variables with DATA
        # that are not otherwise declared (e.g., DATA on the base of a
        # local-to-local EQUIVALENCE where the base is never directly used).
        _equiv_bases_with_data = set()
        for _aname, (_bname, _, _) in list(equiv_map.items()):
            if _bname not in common_names and _bname not in self._emitted_vars:
                _bdata = data_map.get(_bname, [])
                if not _bdata:
                    # Also check file-level data_map for EQUIVALENCE base DATA
                    _fdata = getattr(self, '_file_data_map', {})
                    _bdata = _fdata.get(_bname, [])
                if _bdata:
                    _ctype = self._get_implicit_type(sub, _bname)
                    _safe_bname = _safe_ident(_bname)
                    self._emit(f"static {_ctype} {_safe_bname} = {self._data_value_to_cpp(_bdata[0], _ctype)};")
                    self._emitted_vars.add(_bname)
                    declared.add(_bname)
                    _equiv_bases_with_data.add(_bname)
        if _equiv_bases_with_data:
            self._emit()

        # Emit EQUIVALENCE alias references (after all variables are declared)
        self._emit_equivalence_refs(equiv_map, sub, common_names)

        # Emit DATA initialization for EQUIVALENCE aliases of COMMON variables
        _file_data_map_e2 = getattr(self, '_file_data_map', {})
        if equiv_map and _file_data_map_e2 and common_names:
            _equiv_comdata_e2 = False
            for _aname2, (_bname2, _, _) in equiv_map.items():
                if _bname2 in common_names and _aname2 in _file_data_map_e2:
                    _vals2 = _file_data_map_e2[_aname2]
                    if _vals2:
                        if not _equiv_comdata_e2:
                            self._emit(f"if (!_f2c_comdata_init) {{")
                            self.indent_level += 1
                            self._emit("// DATA initialization for COMMON variables via EQUIVALENCE")
                            _equiv_comdata_e2 = True
                        _safe_aname2 = _safe_ident(_aname2)
                        for _j2, _val2 in enumerate(_vals2):
                            self._emit(f"{_safe_aname2}[{_j2}] = {self._hollerith_or_char_str(_val2, False)};")
            if _equiv_comdata_e2:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        # Pre-process EXTERNAL declarations to populate _external_names
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                if _s.get("var_type") == "EXTERNAL":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            self._external_names.add(_vi.get("name", "").lower())

        self._pre_collect_extern_calls(body)
        self._deep_scan_extern_calls(body)
        # Save for ENTRY functions (separate C++ functions that need the
        # same forward decls but can't see the parent function's scope).
        if self._pending_extern_decls:
            if not hasattr(self, '_file_extern_decls') or not self._file_extern_decls:
                self._file_extern_decls = set()
            self._file_extern_decls.update(self._pending_extern_decls)
        self._flush_pending_extern()
        # Emit body statements (declarations already emitted upfront)
        # Entry dispatch: if any entry needs to jump past parent body statements
        if _entry_dispatch_info:
            for _ename_e, _ in _entry_dispatch_info:
                _flag_name = f"_f2c_entry_flag_{name.lower()}_{_ename_e}"
                _label_name = f"_f2c_entry_{name.lower()}_{_ename_e}"
                self._emit(f"if ({_flag_name}) {{")
                self.indent_level += 1
                self._emit(f"{_flag_name} = false;")
                self._emit(f"goto {_label_name};")
                self.indent_level -= 1
                self._emit("}")
            self._emit()
        if self._static_arr_inits:
            self._emit("// One-time init for SAVE arrays")
            self._emit("{ static bool _f2c_init = false; if (!_f2c_init) {")
            self.indent_level += 1
            for _s in self._static_arr_inits:
                # For one-element init on arr types, zero the full buffer
                if _s.endswith(" = {0};"):
                    _vname = _s.split(" = ")[0]
                    self._emit(f"{_vname}._data.setZero();")
                else:
                    self._emit(_s)
            self._emit("_f2c_init = true;")
            self.indent_level -= 1
            self._emit("} }")
            self._emit()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") in ("Declaration", "Format"):
                # Emit labels on Declaration statements that are GOTO targets,
                # since _emit_statement skips Declarations and the label would
                # otherwise be lost (e.g. label_2260 on TYPE = ...).
                _dlbl = stmt.get("label", 0)
                if _dlbl and _dlbl in self._goto_target_labels and _dlbl not in self._used_labels:
                    self._used_labels.add(_dlbl)
                    self._emit(f"label_{_dlbl}: ;")
                continue
            # DATA: skip simple ones (handled via data_map), emit complex ones
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                has_complex = any(
                    t.get("__type__", "") in ("ImpliedDo", "ArrayRef", "SubstringRef") if isinstance(t, dict) else False
                    for t in targets
                )
                if not has_complex and stmt.get("values"):
                    continue
            self._emit_statement(stmt)

        # Emit implicit return if last statement is not Return
        if body and body[-1].get("__type__") != "Return":
            if alt_returns > 0:
                self._emit("return _f2c_alt_ret;")
            else:
                self._emit("return;")

        # Emit entry labels and their bodies after the main body
        if _entry_dispatch_info:
            for _ename_e, _ in _entry_dispatch_info:
                _label_name = f"_f2c_entry_{name.lower()}_{_ename_e}"
                self._emit(f"{_label_name}:")
                # Find the entry body in the parent - it's body starting at body_pos
                _entry_obj = None
                for _e in sub.get("entries", []):
                    if _e.get("name", "").lower() == _ename_e:
                        _entry_obj = _e
                        break
                if _entry_obj:
                    _body_pos = _entry_obj.get("body_pos", -1)
                    if _body_pos >= 0:
                        _e_body = body[_body_pos:]
                        for _es in _e_body:
                            self._emit_statement(_es)
                        # Emit return if last statement is not a Return
                        if _e_body and _e_body[-1].get("__type__") != "Return":
                            alt_ret_count = sub.get("alternate_returns", 0)
                            if alt_ret_count > 0:
                                self._emit("return _f2c_alt_ret;")
                            else:
                                self._emit("return;")
                    else:
                        # Pure alias fallback
                        _pname = sub.get("name", "unknown")
                        _psym = self._abi_name(_pname)
                        self._emit(f"{_psym}();")

        self.indent_level -= 1
        self._emit("}")
        self._emit()
        self.current_function = ""
        self._current_param_names = set()
        # Remove per-subroutine state added during this call to prevent
        # cross-subroutine leakage (e.g. CONTAM's 'a' leaking into MYSUB).
        for _k in list(self._vector_vars):
            if _k not in _pre_vector_vars:
                self._vector_vars.discard(_k)
        for _k in list(self._declared_dims.keys()):
            if _k not in _pre_declared_dims:
                del self._declared_dims[_k]
        for _k in list(getattr(self, '_param_dims', {}).keys()):
            if _k not in _pre_param_dims:
                del self._param_dims[_k]

    def _compute_entry_positions(self, unit: dict) -> dict:
        """Compute position of each entry's body in the parent body.

        Returns {entry_name_lower: start_index}. Uses body_pos stored by the
        parser, adjusted for the removal of Subroutine nodes (one per earlier
        entry).
        """
        entries = unit.get("entries", [])
        positions: dict = {}
        _num_earlier = 0
        for _e in entries:
            _bp = _e.get("body_pos", -1)
            if _bp >= 0:
                # Each earlier entry removed its Subroutine node, shifting items
                # by -1.  The entry body in new_body starts at body_pos minus
                # the number of Subroutine nodes removed before it.
                positions[_e.get("name", "").lower()] = _bp - _num_earlier
            _num_earlier += 1
        return positions

    def _emit_subroutine_entry(self, entry: dict, parent: dict, entry_shift: int = 0,
                                _entry_positions: dict = None,
                                _body_entry_shared_locals: set = None,
                                _body_entry_shared_decls: dict = None):
        """Emit an ABI wrapper for an ENTRY point into a subroutine/function.

        The entry uses the entry's own params (with alt return support)
        and its own body. Variables declared in the parent body are shared.
        If the entry has no params and no body (body_pos < 0), it is an
        alias that calls the parent. If it has body_pos, extract the
        trailing body from the parent and emit a proper function.

        entry_shift accounts for previous entry Subroutine nodes that were
        removed from the parent body, affecting the body_pos offset.
        """
        ename = entry.get("name", "unknown")
        sym_name = self._abi_name(ename)
        eparams = entry.get("params", [])
        has_params = bool(eparams and any(p.get("type") != "alt_return" for p in eparams))
        # Collect entry param names for scope-checking symbolic dims
        entry_param_names: set = set()
        for _p in eparams:
            if _p.get("type") != "alt_return":
                _pn = _p.get("name", "").lower()
                if _pn:
                    entry_param_names.add(_pn)
        # Prefer the adjusted position from _entry_positions, then raw body_pos
        adjusted_body_pos = (_entry_positions.get(ename.lower(), -1) if _entry_positions 
                    else entry.get("body_pos", -1))

        if not has_params:
            # Check if this entry has body statements in the parent body
            if adjusted_body_pos < 0:
                # Pure alias: no body, no position info
                parent_name = parent.get("name", "unknown")
                parent_sym = self._abi_name(parent_name)
                self._emit(f"// Entry alias: {ename}")
                self._emit(f"f2c_integer {sym_name}() {{")
                self.indent_level += 1
                self._emit(f"{parent_sym}();")
                self._emit("return 0;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()
                return

            # No-param entry with trailing body: extract from parent and emit proper function
            parent_body = parent.get("body", [])
            # body_pos is the index of the entry in the original body.
            # Use the raw body_pos from entry, not the _entry_positions
            # adjustment (which pre-counts entry_shift and would double-count).
            raw_entry_pos = entry.get("body_pos", adjusted_body_pos)
            entry_start = raw_entry_pos - entry_shift
            entry_body = []
            for stmt in parent_body[entry_start:]:
                if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                    break
                entry_body.append(stmt)

            # If the entry body references labels (via GOTO or alternate return)
            # that are not defined in the entry body itself, we cannot split
            # the function — fall back to the alias approach.
            if entry_body:
                referenced_labels = set()
                for stmt in entry_body:
                    if isinstance(stmt, dict) and stmt.get("__type__") == "Goto":
                        tgt = stmt.get("target_label", 0)
                        if tgt:
                            referenced_labels.add(tgt)
                    # Arithmetic IF also generates goto
                    if isinstance(stmt, dict) and stmt.get("__type__") == "ArithmeticIf":
                        for _lbl_key in ("neg_label", "zero_label", "pos_label"):
                            _lbl = stmt.get(_lbl_key, 0)
                            if _lbl:
                                referenced_labels.add(_lbl)
                    # Alternate return labels also generate goto
                    if isinstance(stmt, dict) and stmt.get("__type__") == "Call":
                        alt_lbls = stmt.get("alternate_return_labels", [])
                        for lbl in alt_lbls:
                            if lbl:
                                referenced_labels.add(lbl)
                entry_body_labels = set()
                for stmt in entry_body:
                    lbl = stmt.get("label", 0) if isinstance(stmt, dict) else 0
                    if lbl:
                        entry_body_labels.add(lbl)
                if referenced_labels - entry_body_labels:
                    # Entry body references external labels — cannot split function.
                    # Use flag-based dispatch: entry wrapper sets a static flag,
                    # then calls the parent. The parent function checks the flag
                    # at its start and jumps to the entry label.
                    parent_name = parent.get("name", "unknown")
                    parent_sym = self._abi_name(parent_name)
                    flag_name = f"_f2c_entry_flag_{parent_name.lower()}_{ename.lower()}"
                    self._emit(f"// Entry dispatch: {ename}")
                    self._emit(f"f2c_integer {sym_name}() {{")
                    self.indent_level += 1
                    self._emit(f"{flag_name} = true;")
                    self._emit(f"{parent_sym}();")
                    self._emit("return 0;")
                    self.indent_level -= 1
                    self._emit("}")
                    self._emit()
                    return

            self._char_vars = set()
            self._current_char_params = set()
            self._tmp_counter = 0
            self._emitted_vars = set()
            self._used_labels = set()
            self._emitted_cont_labels = set()
            self._goto_target_labels = self._collect_goto_targets(entry_body)
            self._all_func_labels = self._collect_assign_target_labels(entry_body)
            if self._has_assigned_goto(entry_body):
                self._goto_target_labels.update(self._all_func_labels)

            # Populate _char_vars from parent CHARACTER declarations (shared locals)
            for _s in parent_body:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn:
                                self._char_vars.add(_vn)

            self._current_subr_entry_int_ret = (parent.get("__type__") != "Function")
            self._emit(f"// Entry: {ename}")
            self._emit(f"f2c_integer {sym_name}() {{")
            self.indent_level += 1
            self.current_function = ename.lower()
            self._is_function = False
            # Declare _f2c_alt_ret for entries with alternate returns;
            # it is referenced by the return statement at line 7736.
            if entry.get("alternate_returns", 0) > 0:
                self._emit("f2c_integer _f2c_alt_ret = 0;")

            # Use file-scope shared locals (emitted by _emit_unit before this function)
            _entry_shared_locals = _body_entry_shared_locals if _body_entry_shared_locals is not None else set()
            _entry_shared_decls = _body_entry_shared_decls if _body_entry_shared_decls is not None else {}

            # Collect COMMON variable names from parent body (needed before emission)
            parent_common_names: set = set()
            for _s in parent_body:
                if isinstance(_s, dict) and _s.get("var_type") == "COMMON":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            parent_common_names.add(_vi.get("name", "").lower())
            
            # Collect EQUIVALENCE info from parent (needed to exclude equiv vars from decls)
            _entry_equiv_map = self._collect_equivalence_info(parent_body, parent_common_names)
            _entry_equiv_names = set(_entry_equiv_map.keys()) if _entry_equiv_map else set()
            
            # Local variable declarations from parent (skip COMMON, EQUIVALENCE — emitted as refs below)
            parent_decls = []
            for stmt in parent_body:
                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                    vt = stmt.get("var_type", "")
                    if vt in ("COMMON", "PARAMETER"):
                        continue
                    _skip_decl = False
                    for vi in stmt.get("variables", []):
                        _dd = vi.get("dimension", [])
                        for _d in _dd:
                            if isinstance(_d, list) and len(_d) >= 1:
                                _ds = str(_d[0]) if len(_d) == 1 else str(_d[1])
                                if not _ds.lstrip('-').isdigit() and '.' not in _ds:
                                    _ds_low = _ds.lower()
                                    # Check if this symbolic dim name is known in this entry's scope.
                                    # NOTE: we do NOT check _local_var_types because it inherits types
                                    # from the parent's void* casts (e.g. n as f2c_integer& from parent
                                    # param cast).  Only check entry_param_names (the entry's own params)
                                    # and parent_common_names.
                                    if (_ds_low not in entry_param_names
                                        and _ds_low not in parent_common_names):
                                        _skip_decl = True
                                        break
                        if _skip_decl:
                            break
                    if _skip_decl:
                        # Emit minimal stub (size 1) for declarations whose symbolic
                        # dims reference names not available in this entry function.
                        for vi in stmt.get("variables", []):
                            vn = vi.get("name", "").lower()
                            if vn and vn not in parent_common_names and vn not in _entry_shared_locals and vn not in _entry_equiv_names:
                                if vn in self._emitted_vars:
                                    continue
                                _vt = vi.get("var_type", "") or stmt.get("var_type", "")
                                if not _vt:
                                    first = vn[0] if vn else 'x'
                                    _vt = "INTEGER" if first in 'ijklmn' else "REAL"
                                _ct = self._c_type(_vt)
                                _nd = len(vi.get("dimension", []))
                                if _nd == 2:
                                    self._emit(f"static f2c::arr<{_ct}, 2> {_safe_ident(vn)}(1, 1);")
                                elif _nd == 3:
                                    self._emit(f"static f2c::arr<{_ct}, 3> {_safe_ident(vn)}(1, 1, 1);")
                                else:
                                    self._emit(f"static f2c::arr<{_ct}> {_safe_ident(vn)}(1);")
                                self._emitted_vars.add(vn)
                                self._local_var_types[vn] = f"f2c::arr<{_ct}, {_nd}>" if _nd > 1 else f"f2c::arr<{_ct}>"
                                self._declared_dims[vn] = vi.get("dimension", [])
                        continue
                    for vi in stmt.get("variables", []):
                        vn = vi.get("name", "").lower()
                        if vn and vn not in parent_common_names and vn not in _entry_shared_locals and vn not in _entry_equiv_names:
                            parent_decls.append(stmt)
            if parent_decls:
                self._emit("// Local variables (shared from parent)")
                _entry_data_map = getattr(self, '_current_data_map', {})
                for decl in parent_decls:
                    self._emit_declaration(decl, data_map=_entry_data_map, unit=parent,
                                           skip_names=parent_common_names | _entry_shared_locals | _entry_equiv_names)
            
            # COMMON variable references (shared from parent)
            if parent_common_names:
                self._emit_common_refs(parent_common_names, parent_body)
            
            # EQUIVALENCE alias references (shared from parent)
            if _entry_equiv_map:
                self._emit_equivalence_refs(_entry_equiv_map, parent, parent_common_names)
                for _ev in _entry_equiv_names:
                    self._emitted_vars.add(_ev)
            
            # Emit reference aliases for file-scope shared local variables (used by entries)
            if _entry_shared_locals:
                parent_name = parent.get("name", "unknown")
                # Populate _declared_dims for shared arrays so _expr_str produces
                # proper array access (not function call) for ArrayRef nodes.
                for _s in parent_body:
                    if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                        for _vi in _s.get("variables", []):
                            if isinstance(_vi, dict):
                                _vn = _vi.get("name", "").lower()
                                _dd = _vi.get("dimension", [])
                                if _vn in _entry_shared_locals and _dd:
                                    self._declared_dims[_vn] = _dd
                for vn in sorted(_entry_shared_locals):
                    self._emit(f"auto& {_safe_ident(vn)} = _f2c_shared_{parent_name.lower()}_{_safe_ident(vn)};")
                    self._emitted_vars.add(vn)
            
            # Implicit variable declarations from entry body
            if entry_body:
                entry_implicit = set()
                for stmt in entry_body:
                    self._collect_stmt_names(stmt, entry_implicit, set())
                _sub_module_vars = getattr(self, '_module_var_names', set())
                data_map = getattr(self, '_file_data_map', {})
                for vname in sorted(entry_implicit):
                    vlow = vname.lower()
                    if vlow in self._emitted_vars or vlow in _sub_module_vars or vlow in parent_common_names or vlow in _entry_shared_locals:
                        continue
                    ctype = self._get_implicit_type(parent, vname)
                    data_vals = data_map.get(vlow, [])
                    safe_vlow = _safe_ident(vlow)
                    if data_vals:
                        if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                            ctype = self._c_type("INTEGER")
                        self._emit(f"static {ctype} {safe_vlow} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                    else:
                        _skw = "static " if self.config.get("saveall", False) else ""
                        self._emit(f"{_skw}{ctype} {safe_vlow} = {{0}};")
                    self._emitted_vars.add(vlow)

            # Declare ASSIGN label tracking variables from parent body + entry body.
            # ASSIGN statements may be in the parent body before the entry point.
            _entry_assign_vars: set = set()
            self._collect_assign_stmt_vars(list(parent_body) + list(entry_body), _entry_assign_vars)
            for av in sorted(_entry_assign_vars):
                if f"_f2c_assign_{av}" not in self._emitted_vars:
                    self._emit(f"f2c_integer _f2c_assign_{av} = {{0}};")
                    self._emitted_vars.add(f"_f2c_assign_{av}")

            # Emit forward decls for functions actually called in the entry body.
            # Do NOT replay the global _file_extern_decls.
            self._pre_collect_extern_calls(entry_body)
            self._deep_scan_extern_calls(entry_body)
            self._flush_pending_extern()

            # Emit entry body
            for stmt in entry_body:
                self._emit_statement(stmt)

            # Emit any labels referenced via alt-return but not defined
            _entry_ref_labels = set()
            for _s in entry_body:
                if isinstance(_s, dict) and _s.get("__type__") == "Call":
                    for _lbl in _s.get("alternate_return_labels", []):
                        if _lbl: _entry_ref_labels.add(_lbl)
                if isinstance(_s, dict) and _s.get("__type__") == "Goto":
                    _tgt = _s.get("target_label", 0)
                    if _tgt: _entry_ref_labels.add(_tgt)
            _entry_def_labels = set(self._used_labels)
            for _s in entry_body:
                if isinstance(_s, dict) and _s.get("label", 0):
                    _entry_def_labels.add(_s.get("label"))
            for _lbl in sorted(_entry_ref_labels):
                if _lbl not in _entry_def_labels:
                    self._emit(f"label_{_lbl}: ;")
                    # Use a generic null pointer instead of name.data() which
                    # may not be declared in all subroutines.
                    self._emit(f"F2C_ABI_PROC(mesage)(f2c_arg(f2c_integer((-1))), f2c_arg(f2c_integer(0)), nullptr);")
                    self._used_labels.add(_lbl)

            # Emit return if last statement is not a Return
            if entry_body and entry_body[-1].get("__type__") != "Return":
                if entry.get("alternate_returns", 0) > 0:
                    self._emit("return _f2c_alt_ret;")
                else:
                    self._emit("return 0;")

            if hasattr(self, '_current_subr_entry_int_ret'):
                del self._current_subr_entry_int_ret
            self.indent_level -= 1
            self._emit("}")
            self._emit()
            self.current_function = ""
            return

        self._char_vars = set()
        self._current_char_params = set()
        self._tmp_counter = 0
        self._emitted_vars = set()
        self._used_labels = set()
        self._emitted_cont_labels = set()
        self._goto_target_labels = set()
        # Reset DO loop tracking so that for loops in the shared body
        # don't inherit parent function's _do_vars.  Otherwise _emit_do
        # emits inline 'for (f2c_integer var = ...)' declarations that
        # get crossed by backward goto targets before the for loop.
        self._do_vars = set()
        self._hoisted_do_vars = set()

        # Populate _char_vars from parent CHARACTER declarations (shared locals)
        for _s in parent.get("body", []):
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _vn = _vi.get("name", "").lower()
                        if _vn:
                            self._char_vars.add(_vn)

        ealt_returns = entry.get("alternate_returns", 0)

        # ── Track parameter names ──
        param_names: set = set()

        # ── Build void* parameter list ──
        param_strs = []
        cast_lines = []

        alt_count = 0
        p_idx = 0
        # Build parent declaration type map for type lookup
        parent_decl_types = {}
        parent_decl_lengths: dict[str, int] = {}  # char_len for CHARACTER vars
        parent_decl_dims: dict[str, list] = {}  # dimensions for array vars
        for stmt in parent.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                char_len = stmt.get("length", 0)  # Declaration-level CHARACTER length
                kind = stmt.get("kind", 0)
                if kind:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                if vt not in ("COMMON", "PARAMETER"):
                    for vi in stmt.get("variables", []):
                        if isinstance(vi, dict):
                            vn = vi.get("name", "").lower()
                            if vn:
                                vi_dims = vi.get("dimension", [])
                                is_dims_only = not vt and vi_dims
                                if vt or is_dims_only:
                                    parent_decl_types[vn] = vt if vt else "REAL"
                                vi_ch = vi.get("char_len", 0) or char_len
                                if vi_ch:
                                    parent_decl_lengths[vn] = vi_ch
                                if vi_dims:
                                    parent_decl_dims[vn] = vi_dims
        for p in eparams:
            if p.get("type") == "alt_return":
                alt_count += 1
                # Alt-return uses RAX return value
            else:
                pname = p.get("name", "x")
                pname_low = pname.lower()
                param_names.add(pname_low)
                p_idx += 1
                # Check parent declarations first, then fall back to implicit type
                parent_type = parent_decl_types.get(pname_low, "")
                if parent_type:
                    # For CHARACTER*(*) params, use parent's declared length for fstring<N>&
                    pch = parent_decl_lengths.get(pname_low, 0)
                    pdims = parent_decl_dims.get(pname_low, [])
                    if pch and parent_type.upper().startswith("CHARACTER"):
                        ptype = f"f2c::fstring<{pch}>"
                        self._char_vars.add(pname_low)
                        if pdims:
                            # Character array param: emit as pointer, not scalar ref
                            safe_vlow = _safe_ident(pname_low)
                            param_strs.append(f"void* _p_{pname}")
                            self._param_void_ptrs[pname_low] = f"_p_{pname}"
                            self._local_var_types[pname_low] = ptype
                            self._declared_dims[pname_low] = pdims  # needed to suppress statement-function detection
                            cast_lines.append(f"{ptype}* {safe_vlow} = static_cast<{ptype}*>(_p_{pname});")
                            self._ptr_vars.add(pname_low)
                            continue  # Skip generic cast line
                    elif parent_type.upper().startswith("CHARACTER"):
                        # CHARACTER*(*) or bare CHARACTER (no explicit length)
                        self._char_vars.add(pname_low)
                    elif pdims:
                        # Array parameter: emit as f2c::arr<T> view from void*
                        # Also populate _declared_dims so _emit_assignment can
                        # distinguish array element assignment from statement
                        # function definition (e.g. DX(J)=DX(L) in an ENTRY with
                        # shared trailing body).
                        self._declared_dims[pname_low] = pdims
                        base_type = self._c_type(parent_type)
                        if len(pdims) == 2:
                            ptype = f"f2c::arr<{base_type}, 2>"
                        elif len(pdims) == 3:
                            ptype = f"f2c::arr<{base_type}, 3>"
                        else:
                            ptype = f"f2c::arr<{base_type}>"
                        safe_vlow = _safe_ident(pname_low)
                        param_strs.append(f"void* _p_{pname}")
                        self._param_void_ptrs[pname_low] = f"_p_{pname}"
                        self._local_var_types[pname_low] = ptype
                        _n_dim = len(pdims) if len(pdims) >= 1 else 1
                        _decl_line = f"{ptype} {safe_vlow}(static_cast<{base_type}*>(_p_{pname}), std::array<int, {_n_dim}>{{"
                        # Resolve dimension values
                        _dims_resolved = []
                        _has_symbolic = False
                        for _d in pdims:
                            if isinstance(_d, (int, float)):
                                _dims_resolved.append(str(int(_d)))
                            elif isinstance(_d, list) and len(_d) >= 2:
                                try:
                                    _lo = int(_d[0])
                                    _hi = int(_d[1])
                                    _dims_resolved.append(str(_hi - _lo + 1))
                                except (ValueError, TypeError):
                                    _dims_resolved.append(f"({_d[1]} - {_d[0]} + 1)")
                                    _has_symbolic = True
                            elif isinstance(_d, list) and len(_d) == 1:
                                try:
                                    _dims_resolved.append(str(int(_d[0])))
                                except (ValueError, TypeError):
                                    # Use lowercase to match parameter cast names
                                    # (NCOLA → ncola, NROWA → nrowa)
                                    _dims_resolved.append(str(_d[0]).lower())
                                    _has_symbolic = True
                            else:
                                _dims_resolved.append(str(_d))
                        _decl_line += ", ".join(_dims_resolved) + "});"
                        _lb_setters = []
                        for _di, _d in enumerate(pdims):
                            if isinstance(_d, list) and len(_d) >= 2:
                                _dlo = _d[0]
                                if isinstance(_dlo, int) and _dlo != 1:
                                    _lb_setters.append(f"{safe_vlow}.set_lbound({_di}, {_dlo});")
                        if _has_symbolic:
                            # Symbolic dims reference other params (e.g. NROWA, NCOLA).
                            # Defer to after scalar param casts so the referenced
                            # params are declared first.
                            if not hasattr(self, '_deferred_arr_decls'):
                                self._deferred_arr_decls = []
                            self._deferred_arr_decls.append((_decl_line, _lb_setters))
                        else:
                            cast_lines.append(_decl_line)
                            cast_lines.extend(_lb_setters)
                        continue  # Skip the generic cast line below
                    else:
                        ptype = self._c_type(parent_type)
                else:
                    ptype = self._get_implicit_type(entry, pname)
                safe_vlow = _safe_ident(pname_low)
                param_strs.append(f"void* _p_{pname}")
                self._param_void_ptrs[pname_low] = f"_p_{pname}"
                cast_lines.append(f"{ptype}& {safe_vlow} = *static_cast<{ptype}*>(_p_{pname});")

        param_str = ", ".join(param_strs) if param_strs else ""

        # Determine entry return type based on parent unit type
        parent_type = parent.get("__type__", "")
        if parent_type == "Function":
            # For function entries, determine the return type from parent function
            # or from explicit type declarations in the parent body.
            _parent_ret_type = parent.get("return_type", "")
            if not _parent_ret_type:
                _parent_name = parent.get("name", "")
                first = _parent_name[0].lower() if _parent_name else ''
                _parent_ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
            # Check for per-entry explicit type declaration in parent body
            _entry_explicit = ""
            for _s in parent.get("body", []):
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    _vt = _s.get("var_type", "")
                    if _vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA"):
                        continue
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict) and _vi.get("name", "").lower() == ename.lower():
                            _entry_explicit = _vt
                            break
            _final_ret = _entry_explicit if _entry_explicit else _parent_ret_type
            entry_ret_type = self._c_type(_final_ret)
        else:
            # Subroutine ENTRY points use f2c_integer return to support
            # both subroutine calls (discard return) and function calls
            # (assign return, e.g. I = FACSF(UNIVC) in ffread.f).
            entry_ret_type = "f2c_integer"
        self._current_subr_entry_int_ret = (parent_type != "Function")
        self._emit(f"// Entry: {ename}")
        self._emit(f"{entry_ret_type} {sym_name}({param_str}) {{")
        self.indent_level += 1
        self.current_function = ename.lower()
        self._is_function = (parent_type == "Function")
        
        # For function entries, declare _result_val
        if self._is_function:
            self._emit(f"{entry_ret_type} _result_val = {{}};")
            self._emitted_vars.add("_result_val")

        if ealt_returns > 0:
            self._emit("f2c_integer _f2c_alt_ret = 0;")

        # ── Emit void* → typed reference casts ──

        # ── Emit void* → typed reference casts ──
        if cast_lines:
            self._emit("// Restore typed references from void*")
            for line in cast_lines:
                self._emit(line)
            # Emit deferred array param casts (with symbolic dims that reference
            # other params) after scalar param casts so referenced vars are declared.
            _dad = getattr(self, '_deferred_arr_decls', [])
            if _dad:
                for _decl_line, _lb_setters in _dad:
                    self._emit(_decl_line)
                    for _lb in _lb_setters:
                        self._emit(_lb)
                self._deferred_arr_decls = []
            self._emit("")

        # ── Local variable declarations from parent ──
        parent_body = parent.get("body", [])
        parent_decls = []
        parent_common_names: set = set()
        parent_save_names = set()  # SAVE'd variable names shared with parent
        # Use file-scope shared locals (emitted by _emit_unit before this function)
        _entry_shared_locals = _body_entry_shared_locals if _body_entry_shared_locals is not None else set()
        _entry_shared_decls = _body_entry_shared_decls if _body_entry_shared_decls is not None else {}
        # Detect SAVE variables in parent body (these are hoisted to file-scope statics)
        for _s in parent_body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and \
               (_s.get("var_type") == "SAVE" or "SAVE" in [a.upper() for a in _s.get("attributes", [])]):
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _vn = _vi.get("name", "").lower()
                        if _vn:
                            parent_save_names.add(_vn)
            if isinstance(_s, dict) and _s.get("var_type") == "COMMON":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        parent_common_names.add(_vi.get("name", "").lower())
        # Collect EQUIVALENCE info from parent (needed to exclude equiv vars from decls)
        _entry_equiv_map = self._collect_equivalence_info(parent_body, parent_common_names)
        _entry_equiv_names = set(_entry_equiv_map.keys()) if _entry_equiv_map else set()
        for stmt in parent_body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                if vt in ("COMMON", "PARAMETER"):
                    continue
                # scope (e.g. DIMENSION A(NCOLA) where NCOLA is a parent param
                # but not an entry param).  These need stub declarations.
                # NOTE: _local_var_types is NOT reset between parent function and
                # entry wrapper, so dim names like ncola may be inherited from the
                # parent's void* casts even though the entry doesn't have them.
                _has_unknown_symbolic = False
                for vi in stmt.get("variables", []):
                    _dd = vi.get("dimension", [])
                    for _d in _dd:
                        if isinstance(_d, list) and len(_d) >= 1:
                            _ds = str(_d[0])
                            if not _ds.lstrip('-').isdigit() and '.' not in _ds:
                                _ds_low = _ds.lower()
                                if _ds_low in ('true', 'false'):
                                    continue
                                if _ds_low not in entry_param_names:
                                    _has_unknown_symbolic = True
                    if _has_unknown_symbolic:
                        break
                if _has_unknown_symbolic:
                    for vi in stmt.get("variables", []):
                        vn = vi.get("name", "").lower()
                        if vn and vn not in parent_common_names and vn not in _entry_shared_locals and vn not in _entry_equiv_names:
                            if vn in param_names or vn in self._emitted_vars:
                                continue
                            _vt = vi.get("var_type", "") or stmt.get("var_type", "")
                            if not _vt:
                                first = vn[0] if vn else 'x'
                                _vt = "INTEGER" if first in 'ijklmn' else "REAL"
                            _ct = self._c_type(_vt)
                            _nd = len(vi.get("dimension", []))
                            if _nd == 2:
                                self._emit(f"static f2c::arr<{_ct}, 2> {_safe_ident(vn)}(1, 1);")
                            elif _nd == 3:
                                self._emit(f"static f2c::arr<{_ct}, 3> {_safe_ident(vn)}(1, 1, 1);")
                            else:
                                self._emit(f"static f2c::arr<{_ct}> {_safe_ident(vn)}(1);")
                            self._emitted_vars.add(vn)
                            self._local_var_types[vn] = f"f2c::arr<{_ct}, {_nd}>" if _nd > 1 else f"f2c::arr<{_ct}>"
                            self._declared_dims[vn] = vi.get("dimension", [])
                    continue
                for vi in stmt.get("variables", []):
                    vn = vi.get("name", "").lower()
                    if vn and vn not in parent_save_names and vn not in parent_common_names and vn not in _entry_shared_locals and vn not in _entry_equiv_names:
                        parent_decls.append(stmt)
        _pre_declared_implicits: set = set()
        if parent_decls:
            # Pre-declare any symbolic dim names referenced by parent declarations
            # that are not in the entry's param scope (e.g. ncola, nrowa, ncolb).
            self._emit("// Local variables (shared from parent)")
            for decl in parent_decls:
                self._emit_declaration(decl, skip_names=param_names | parent_common_names | _entry_shared_locals | _entry_equiv_names, unit=parent)
        # Look up this entry's position from the pre-computed map
        _entry_start = _entry_positions.get(entry.get("name", "").lower(), -1) if _entry_positions else -1
        # Scan entry body + shared body for implicit variables (not in explicit decls or params)
        _entry_body = entry.get("body", [])
        _implicit_vars: set = set()
        _excluded = set(param_names)
        _excluded.update(parent_save_names)
        _excluded.update(parent_common_names)
        _excluded.update(_entry_shared_locals)
        # Exclude pre-declared symbolic dims from implicit vars (they're already emitted)
        _excluded.update(_pre_declared_implicits)
        for _d in parent_decls:
            for _vi in _d.get("variables", []):
                if isinstance(_vi, dict):
                    _excluded.add(_vi.get("name", "").lower())
        _scan_start = _entry_start if _entry_start >= 0 else len(parent_body)
        _scan_shared = parent_body[_scan_start + len(_entry_body):]
        for _s in list(_entry_body) + list(_scan_shared):
            self._collect_stmt_names(_s, _implicit_vars, _excluded)
        # Collect_stmt_names preserves original-case names; normalize to lowercase
        # for compatibility with statement emission (which uses lowered identifiers).
        _implicit_vars = {_vn.lower() for _vn in _implicit_vars}
        # (Implicit variables are emitted after backward-GOTO adjustment below)
        # Declare ASSIGN label tracking variables from parent body + entry body
        # + shared body.  ASSIGN statements may be in the parent body before the
        # entry point (e.g. ASSIGN 750 TO BPICK), but the assigned-GOTO switch
        # using _f2c_assign_bpick is in the shared body.
        _entry_assign_vars: set = set()
        _all_entry_body_assign = list(parent_body) + list(_entry_body) + list(_scan_shared)
        self._collect_assign_stmt_vars(_all_entry_body_assign, _entry_assign_vars)
        if _entry_assign_vars:
            for av in sorted(_entry_assign_vars):
                if f"_f2c_assign_{av}" not in self._emitted_vars:
                    self._emit(f"f2c_integer _f2c_assign_{av} = {{0}};")
                    self._emitted_vars.add(f"_f2c_assign_{av}")
        # Emit reference aliases for shared SAVE'd variables
        if parent_save_names:
            parent_name = parent.get("name", "unknown")
            for vn in sorted(parent_save_names):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_save_{parent_name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
        # Emit reference aliases for file-scope shared local variables (used by entries)
        if _entry_shared_locals:
            parent_name = parent.get("name", "unknown")
            # Populate _declared_dims for shared arrays so _expr_str produces
            # proper array access (not function call) for ArrayRef nodes.
            for _s in parent_body:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            _dd = _vi.get("dimension", [])
                            if _vn in _entry_shared_locals and _dd:
                                self._declared_dims[_vn] = _dd
            for vn in sorted(_entry_shared_locals):
                if vn in param_names:
                    continue
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_shared_{parent_name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)

        # ── COMMON variable references (shared from parent) ──
        if parent_common_names:
            self._emit_common_refs(parent_common_names, parent_body)

        # EQUIVALENCE alias references (shared from parent)
        if _entry_equiv_map:
            self._emit_equivalence_refs(_entry_equiv_map, parent, parent_common_names)
            for _ev in _entry_equiv_names:
                self._emitted_vars.add(_ev)
            # Emit DATA initialization for EQUIVALENCE aliases so that
            # ENTRY functions inheriting parent declarations see initialized
            # storage (e.g. DATA TEMP / 'HELLO   ' /).
            _edm = getattr(self, '_file_data_map', {})
            if _edm:
                for _aname in _entry_equiv_names:
                    if _aname in _edm:
                        _vals = _edm[_aname]
                        if _vals:
                            self._emit(f"// DATA initialization for {_aname}")
                            _a_safe = _safe_ident(_aname)
                            _a_type = self._local_var_types.get(_aname, "")
                            if _a_type.endswith("*"):
                                # Pointer-type EQUIVALENCE alias (e.g. f2c_integer*):
                                # emit element-by-element assignment.  Determine the
                                # element type from the pointer type (strip trailing *).
                                _elem_type = _a_type[:-1].strip()
                                for _j, _val in enumerate(_vals):
                                    self._emit(f"{_a_safe}[{_j}] = {self._data_value_to_cpp(_val, _elem_type)};")
                            else:
                                self._emit(f"{_a_safe} = {self._data_value_to_cpp(_vals[0], _a_type if _a_type else 'char')};")

        # Collect GOTO targets from entry body + shared trailing body
        _all_entry_body = list(_entry_body) + list(_scan_shared)
        self._goto_target_labels = self._collect_goto_targets(_all_entry_body)
        _all_func_labels = self._collect_assign_target_labels(_all_entry_body)
        if self._has_assigned_goto(_all_entry_body):
            self._goto_target_labels.update(_all_func_labels)
        # Compute shared body start with backward-GOTO handling:
        # if code after the entry jumps back to a label before the entry
        # position, extend the shared body to include that label.
        # Also handle goto targets from the entry body itself.
        if _entry_start >= 0:
            _shared_start = _entry_start + len(_entry_body)
            # Include entry body's goto/alt-return targets in the backward scan
            _entry_goto_labels = set()
            for _s in _entry_body:
                if isinstance(_s, dict):
                    if _s.get("__type__") == "Goto":
                        _tgt = _s.get("target_label", 0)
                        if _tgt: _entry_goto_labels.add(_tgt)
                    elif _s.get("__type__") == "Call":
                        for _lbl in _s.get("alternate_return_labels", []):
                            if _lbl: _entry_goto_labels.add(_lbl)
            for _tgt in _entry_goto_labels:
                for _li in range(_shared_start):
                    _ls = parent_body[_li]
                    if _ls.get("label", 0) == _tgt:
                        _shared_start = min(_shared_start, _li)
            def _collect_goto_targets_deep(node):
                """Recursively collect all GOTO/alt-return target labels from a
                statement, including those nested inside IfBlock, DoLoop, etc."""
                targets = set()
                if isinstance(node, dict):
                    nt = node.get("__type__", "")
                    if nt == "Goto":
                        tgt = node.get("target_label", 0)
                        if tgt: targets.add(tgt)
                    elif nt == "ArithmeticIf":
                        for _lbl_key in ("neg_label", "zero_label", "pos_label"):
                            _lbl = node.get(_lbl_key, 0)
                            if _lbl: targets.add(_lbl)
                    elif nt == "Call":
                        for _lbl in node.get("alternate_return_labels", []):
                            if _lbl: targets.add(_lbl)
                    # Recurse into child statements
                    for key in ("then_body", "else_body", "body", "cases", "else_if_blocks"):
                        if key in node:
                            val = node[key]
                            if isinstance(val, list):
                                for child in val:
                                    targets.update(_collect_goto_targets_deep(child))
                            elif isinstance(val, dict):
                                targets.update(_collect_goto_targets_deep(val))
                return targets

            _changed = True
            while _changed:
                _changed = False
                for _si in range(_shared_start, len(parent_body)):
                    _tgt_labels = _collect_goto_targets_deep(parent_body[_si])
                    for _tgt in _tgt_labels:
                        for _li in range(_shared_start):
                            _ls = parent_body[_li]
                            if _ls.get("label", 0) == _tgt:
                                _shared_start = _li
                                _changed = True
                                break
                        if _changed:
                            break
        else:
            _shared_start = len(parent_body)
        # Recompute _scan_shared and label targets after backward-GOTO adjustment
        _new_scan_shared = parent_body[_shared_start:] if _shared_start < len(parent_body) else []
        _scan_shared = _new_scan_shared
        # Recompute implicit variables from the adjusted shared body
        _new_implicit_vars: set = set()
        _new_excluded = set(param_names)
        _new_excluded.update(parent_save_names)
        _new_excluded.update(parent_common_names)
        _new_excluded.update(_entry_shared_locals)
        for _d in parent_decls:
            for _vi in _d.get("variables", []):
                if isinstance(_vi, dict):
                    _new_excluded.add(_vi.get("name", "").lower())
        # Also exclude already-emitted variables
        _new_excluded.update(self._emitted_vars)
        for _s in list(_entry_body) + list(_scan_shared):
            self._collect_stmt_names(_s, _new_implicit_vars, _new_excluded)
        _new_implicit_vars = {_vn.lower() for _vn in _new_implicit_vars}
        if _new_implicit_vars:
            self._emit("// Implicit variables from parent")
            for _vn in sorted(_new_implicit_vars):
                _vt = self._get_implicit_type(parent, _vn)
                self._emit(f"{_vt} {_safe_ident(_vn)} = {{0}};")
                self._emitted_vars.add(_vn.lower())
        _all_entry_body = list(_entry_body) + list(_scan_shared)
        self._goto_target_labels = self._collect_goto_targets(_all_entry_body)
        _all_func_labels = self._collect_assign_target_labels(_all_entry_body)
        self._all_func_labels = _all_func_labels
        if self._has_assigned_goto(_all_entry_body):
            self._goto_target_labels.update(_all_func_labels)
        # Also ensure assigned-GOTO labels are always targets
        for _s in _all_entry_body:
            if isinstance(_s, dict) and _s.get("__type__") == "Goto" and _s.get("is_assigned"):
                for _albl in _s.get("allowed_labels", []):
                    self._goto_target_labels.add(_albl)
        # Ensure external subroutines get forward declarations
        # NOTE: we do NOT discard from _known_subroutines here because the
        # cross-file #include mechanism already provides declarations for
        # functions defined in other files (via _collect_cross_file_refs).
        # Discarding here causes _emit_call to emit inline forward decls
        # with "void" return that conflict with the header's declaration
        # (e.g., f2c_integer return for ENTRY A42K8 from a42a8.f).
        # The #include path ensures forward declarations are available
        # without the inline decl conflict.
        if hasattr(self, '_extern_sub_decls'):
            for _s in _all_entry_body:
                if isinstance(_s, dict) and _s.get("__type__") == "Call":
                    _cname = _s.get("name", "")
                    if _cname:
                        _sym_name = self._abi_name(_cname)
                        if _sym_name in self._extern_sub_decls:
                            self._extern_sub_decls.discard(_sym_name)

        # Emit forward decls for functions actually called in the entry
        # body + shared trailing body.  Do NOT replay the global
        # _file_extern_decls (which accumulates externs from ALL functions
        # in the file) — that would inject spurious declarations like
        # intrinsic TRIM from other files into this entry function.
        self._pre_collect_extern_calls(_all_entry_body)
        self._deep_scan_extern_calls(_all_entry_body)
        self._flush_pending_extern()

        # Pre-scan shared body for DO loop variables and declare them at
        # function scope BEFORE the entry body.  Without this, a goto in
        # the entry body that jumps to a label in the shared body crosses
        # the DO loop variable's initialization (declared at start of the
        # shared body), producing a C++ error.
        _shared_do_vars: set = set()
        def _collect_shared_do_vars(ss):
            for _s in ss:
                if isinstance(_s, dict) and _s.get("__type__") == "DoLoop":
                    _v = _s.get("var_name", "").lower()
                    if _v and _v not in self._emitted_vars and _v not in self._local_var_types and _v not in self._common_var_names:
                        _shared_do_vars.add(_v)
                    _collect_shared_do_vars(_s.get("body", []))
                elif isinstance(_s, dict) and _s.get("__type__") not in ("Declaration", "Subroutine"):
                    for _k in ("then_body", "else_body", "body"):
                        _val = _s.get(_k, [])
                        if isinstance(_val, list):
                            _collect_shared_do_vars(_val)
        _collect_shared_do_vars(_scan_shared)
        if _shared_do_vars:
            self._emit("// DO loop variables from shared body")
            for _v in sorted(_shared_do_vars):
                self._emit(f"f2c_integer {_v} = {{0}};")
                self._emitted_vars.add(_v)
                self._do_vars.discard(_v)

        # ── Emit entry body ──
        for stmt in _entry_body:
            self._emit_statement(stmt)

        # Emit the "tail" zone: code between _entry_start+len(entry_body)
        # and _shared_start when the backward-GOTO logic retroceded
        # _shared_start.  Prevents label_235 etc. from being omitted.
        _initial_shared_start = _entry_start + len(_entry_body)
        if _entry_start >= 0 and _shared_start < _initial_shared_start:
            # Reset _do_vars before the tail zone so that DoLoops in this
            # first copy use 'for (var = ...)' instead of inline decls.
            # The _shared_start retrocession causes the shared body to be
            # emitted twice (tail zone + shared body loop).  Gotos from the
            # second copy target labels inside the first copy's DoLoops,
            # crossing inline 'for (f2c_integer var = ...)' declarations.
            self._do_vars = set()
            self._hoisted_do_vars = set()
            for _s in parent_body[_initial_shared_start:]:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    continue
                if isinstance(_s, dict) and _s.get("__type__") == "Subroutine":
                    continue
                self._emit_statement(_s)

        # Emit the shared trailing body (from entry position onward).
        # If the entry body has a Return and does NOT reference any
        # labels in the shared body, the shared body is dead code
        # (e.g. NORM/CROSS entries in mpyl.f).  But when the entry
        # has GOTO referencing a shared label, the body must be
        # emitted (e.g. krshft's KLSHFT → goto label_20).
        def _collect_entry_goto_targets(stmts):
            """Recursively collect GOTO/alt-return target labels."""
            _labels = set()
            for _s in stmts:
                if isinstance(_s, dict):
                    tt = _s.get("__type__", "")
                    if tt == "Goto":
                        _tgt = _s.get("target_label", 0)
                        if _tgt: _labels.add(_tgt)
                    elif tt == "ArithmeticIf":
                        for _lk in ("neg_label", "zero_label", "pos_label"):
                            _lbl = _s.get(_lk, 0)
                            if _lbl: _labels.add(_lbl)
                    elif tt == "Call":
                        for _lbl in _s.get("alternate_return_labels", []):
                            if _lbl: _labels.add(_lbl)
                    for _sk in ("then_body", "else_body", "body"):
                        if _sk in _s:
                            _v = _s[_sk]
                            if isinstance(_v, list):
                                _labels.update(_collect_entry_goto_targets(_v))
                            elif isinstance(_v, dict):
                                _labels.update(_collect_entry_goto_targets([_v]))
            return _labels
        _entry_goto_labels = _collect_entry_goto_targets(_entry_body)
        _entry_refs_shared = any(
            any(parent_body[_si].get("label", 0) == _lbl for _si in range(_shared_start, len(parent_body)))
            for _lbl in _entry_goto_labels
        )
        if _shared_start < len(parent_body):
            self._emit("// Shared body from parent")
            # Reset _do_vars so _emit_do uses the else branch
            # (for (var = ...)) instead of inline decls.  The implicit
            # variable scan above (line ~8119) calls _collect_stmt_names
            # which adds DoLoop var_names to self._do_vars, but those
            # inline f2c_integer declarations get crossed by any backward
            # goto that targets a label before the for loop.
            self._do_vars = set()
            self._hoisted_do_vars = set()
            # Pre-scan shared body for DO loop variables and declare them at
            # function scope to avoid goto-crosses-init errors.
            _shared_do_vars: set = set()
            def _collect_do_vars_recursive(ss):
                for _s in ss:
                    if isinstance(_s, dict) and _s.get("__type__") == "DoLoop":
                        _v = _s.get("var_name", "").lower()
                        if _v and _v not in self._emitted_vars and _v not in self._local_var_types and _v not in self._common_var_names:
                            _shared_do_vars.add(_v)
                        _collect_do_vars_recursive(_s.get("body", []))
                    elif isinstance(_s, dict) and _s.get("__type__") not in ("Declaration", "Subroutine"):
                        for _k in ("then_body", "else_body", "body"):
                            _val = _s.get(_k, [])
                            if isinstance(_val, list):
                                _collect_do_vars_recursive(_val)
            _collect_do_vars_recursive(parent_body[_shared_start:])
            if _shared_do_vars:
                for _v in sorted(_shared_do_vars):
                    self._emit(f"f2c_integer {_v} = {{0}};")
                    self._emitted_vars.add(_v)
                    self._do_vars.discard(_v)
            for _s in parent_body[_shared_start:]:
                # Skip Declaration statements already emitted, but still emit
                # any label on them so that goto targets from the shared body
                # (which are emitted after the skip) resolve correctly.
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    _decl_label = _s.get("label", 0)
                    if _decl_label:
                        self._emit(f"label_{_decl_label}: ;")
                    continue
                # Skip Subroutine nodes (other ENTRY definitions)
                if isinstance(_s, dict) and _s.get("__type__") == "Subroutine":
                    continue
                self._emit_statement(_s)

        # ── Emit any labels referenced in the entry body but not emitted
        # by the shared body.  Without this, goto/alt-return statements from
        # entry handlers jump to undefined labels.
        _emitted_labels = set(self._used_labels)
        _all_emitted_stmts = list(_entry_body)
        if _entry_start >= 0:
            _all_emitted_stmts += parent_body[_shared_start:]
        for _s in _all_emitted_stmts:
            if isinstance(_s, dict) and _s.get("label", 0):
                _emitted_labels.add(_s.get("label"))
        # Collect all referenced labels from the entry body
        _referenced_labels = set()
        for _s in _entry_body:
            if isinstance(_s, dict):
                if _s.get("__type__") == "Goto":
                    _tgt = _s.get("target_label", 0)
                    if _tgt: _referenced_labels.add(_tgt)
                if _s.get("__type__") == "Call":
                    for _lbl in _s.get("alternate_return_labels", []):
                        if _lbl: _referenced_labels.add(_lbl)
        for _lbl in sorted(_referenced_labels):
            if _lbl not in _emitted_labels:
                self._emit(f"label_{_lbl}: ;")
                # Use generic null pointer instead of name.data() which may
                # not be declared in all subroutines.
                self._emit(f"F2C_ABI_PROC(mesage)(f2c_arg(f2c_integer((-1))), f2c_arg(f2c_integer(0)), nullptr);")
                _emitted_labels.add(_lbl)
                self._used_labels.add(_lbl)

        # ── Emit return if last statement is not a Return ──
        _last_body = _entry_body if _entry_body else _scan_shared
        if (not _last_body) or _last_body[-1].get("__type__") != "Return":
            if ealt_returns > 0:
                self._emit("return _f2c_alt_ret;")
            else:
                self._emit("return 0;")

        if hasattr(self, '_current_subr_entry_int_ret'):
            del self._current_subr_entry_int_ret
        self.indent_level -= 1
        self._emit("}")
        self._emit()
        self.current_function = ""

    def _emit_function(self, func: dict, parent_host_vars: list = None, contained_subs: list = None,
                       _body_entry_save_names: set = None, _body_entry_save_types: dict = None,
                       _body_entry_shared_locals: set = None, _body_entry_shared_decls: dict = None):
        """Emit ABI-compatible C++ for a Fortran FUNCTION.
        
        Two conventions:
        1. CHARACTER return → hidden result buffer: void abi_(void* _result, size_t _len, void*...)
        2. Scalar return (INTEGER, REAL, etc.) → return by value: c_ret abi_(void*...)
        Plus a C++ inline wrapper with proper return type for convenience.
        """
        if parent_host_vars is None:
            parent_host_vars = []
        if contained_subs is None:
            contained_subs = []
        name = func.get("name", "unknown")
        sym_name = self._mangle_name(name)       # e.g., DYNFMT (C++ wrapper)
        abi_name = self._abi_name(name)           # e.g., F2C_ABI_PROC(dynfmt) or __mymod_MOD_mysub
        self._contained_lambda_names = set()  # Reset for each scope
        self._char_vars = set()
        self._ptr_vars = set()   # Track void* pointer variables
        self._tmp_counter = 0
        self._emitted_vars = set()
        self._local_var_types = {}
        if hasattr(self, '_external_var_types'):
            self._local_var_types.update(self._external_var_types)
        # Build _unit_var_types from the body's Fortran type declarations
        # (captures types for EXTERNAL functions like INTEGER ORF/COMPLF)
        self._unit_var_types = {}
        _func_body = func.get("body", [])
        for _s in _func_body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "").upper()
                if _vt in ("INTEGER", "REAL", "DOUBLE", "LOGICAL", "CHARACTER"):
                    _ct = self._c_type(_s.get("var_type", ""))
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn and _vn not in self._unit_var_types:
                                self._unit_var_types[_vn] = _ct
        # Track pre-existing (module-level) state keys so we can remove
        # per-function state added during this call, preventing cross-
        # function leakage.
        _pre_vector_vars = set(self._vector_vars)
        _pre_declared_dims = set(self._declared_dims.keys())
        _pre_param_dims = set(getattr(self, '_param_dims', {}).keys())
        self._pointee_map = {}
        self._pointee_dims = {}
        self._used_labels = set()
        self._emitted_cont_labels = set()
        self._goto_target_labels = set()
        self._current_func_call_names = self._collect_func_call_names(func.get("body", []))
        self._scan_pointer_decls(func.get("body", []))
        self._all_func_labels = self._collect_assign_target_labels(func.get("body", []))
        self._do_body_labels = self._collect_do_body_labels(func.get("body", []))
        self._all_do_loop_labels = self._collect_do_terminal_labels(func.get("body", []))
        self._goto_target_labels = self._collect_goto_targets(func.get("body", []))
        if self._has_assigned_goto(func.get("body", [])):
            self._goto_target_labels.update(self._all_func_labels)
        ret_type = func.get("return_type", "")
        if not ret_type:
            ret_type = _scan_function_body_return_type(func, name)
        if not ret_type:
            # Apply Fortran implicit typing to function result variable
            first = name[0].lower() if name else ''
            ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
        c_ret = self._c_type(ret_type)

        # Handle CHARACTER*N return type
        char_ret_len = 0
        is_char_return = ret_type.upper().startswith("CHARACTER")
        is_char_star_return = False  # CHARACTER*(*) assumed-length
        if is_char_return:
            import re as _re
            m = _re.match(r'CHARACTER\*\(?\*\)?', ret_type.upper())
            if m:
                # CHARACTER*(*) assumed-length → hidden result buffer
                is_char_star_return = True
                c_ret = "void"
            else:
                m2 = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                if m2:
                    char_ret_len = int(m2.group(1))
                    c_ret = f"f2c::fstring<{char_ret_len}>"
                else:
                    c_ret = "char"

        params = func.get("params", [])
        param_names = set()

        for p in params:
            pname = p.get("name", "x")
            param_names.add(pname.lower())

        # Add parent host variable names to param set to prevent re-declaration
        for hv_name, hv_ctype, hv_is_array in parent_host_vars:
            param_names.add(hv_name)

        # Collect CHARACTER parameters for len() → capacity() mapping
        _func_char_params: set = set()
        for _s in func.get("body", []):
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "")
                if _vt == "CHARACTER":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn in param_names:
                                _func_char_params.add(_vn)
        self._current_char_params = _func_char_params

        # Check if result variable is an array (needs hidden result param)
        _result_name = func.get("result_name", "").lower()
        _is_array_result = False
        if _result_name:
            for _s in func.get("body", []):
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict) and _vi.get("name", "").lower() == _result_name:
                            _dim = _vi.get("dimension", [])
                            if _dim:
                                _is_array_result = True
                            break

        # Store flag for _emit_assignment
        self._is_char_star_return = is_char_star_return

        # First pass: collect dimension/type info for parameters from body declarations
        # (needed before abi_param_strs to detect CHARACTER*(*) param hidden lengths)
        _pre_param_f_char_lens: dict[str, int] = {}
        for _s in func.get("body", []):
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "")
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict) and _vi.get("name", "").lower() in param_names:
                        _vn = _vi.get("name", "").lower()
                        _cl = _vi.get("char_len", 0) or _s.get("length", 0)
                        if _cl:
                            _pre_param_f_char_lens[_vn] = _cl

        # ═══ Pre-scan param dimensions for assumed-shape detection ═══
        _prescan_param_dims: dict[str, list] = {}
        for stmt in func.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        dd = vi.get("dimension", [])
                        if vn and dd:
                            _prescan_param_dims[vn] = dd
                            self._declared_dims[vn] = dd

        # ═══ ABI-compatible entry point ═══
        if _is_array_result:
            # Array-valued function: hidden result pointer (like gfortran ABI)
            abi_param_strs = ["void* _result"]
            abi_param_strs.extend(f"void* _p_{p.get('name', 'x')}" for p in params)
            abi_return = "void"
        elif is_char_return:
            # Hidden result buffer convention (gfortran: result, len, params...)
            abi_param_strs = ["void* _result", f"size_t _result_len"]
            abi_param_strs.extend(f"void* _p_{p.get('name', 'x')}" for p in params)
            abi_return = "void"
        else:
            # Direct return by value
            abi_param_strs = [f"void* _p_{p.get('name', 'x')}" for p in params]
            if _pre_param_f_char_lens:
                for _p in params:
                    _pn = _p.get('name', 'x').lower()
                    _pcl = _pre_param_f_char_lens.get(_pn, 1)
                    if _pcl <= 0:
                        abi_param_strs.append(f"f2c_len _f2c_len_{_pn}")
            abi_return = c_ret

        # Add parent host variable parameters for contained subprograms
        host_cast_lines = []
        for hv_name, hv_ctype, hv_is_array in parent_host_vars:
            abi_param_strs.append(f"void* _p_host_{hv_name}")
            if hv_is_array:
                # Host array var: create arr_view from void*
                _hv_low = hv_name.lower()
                _hv_dims = self._get_var_dim(_hv_low)
                if _hv_dims:
                    _hv_dim_strs = []
                    for d in _hv_dims:
                        if isinstance(d, list) and len(d) > 0:
                            _sz = self._array_dim_size(d, hv_name)
                            _hv_dim_strs.append(_sz)
                        elif isinstance(d, int):
                            _hv_dim_strs.append(str(d))
                    if _hv_dim_strs:
                        _hv_n = len(_hv_dim_strs)
                        _hv_da = "{" + ", ".join(_hv_dim_strs) + "}"
                        _hv_av = f"f2c::arr<{hv_ctype}, {_hv_n}>" if _hv_n > 1 else f"f2c::arr<{hv_ctype}>"
                        host_cast_lines.append(f"    {_hv_av} {hv_name}(static_cast<{hv_ctype}*>(_p_host_{hv_name}), std::array<int, {_hv_n}>{_hv_da});")
                        self._local_var_types[_hv_low] = _hv_av
                    else:
                        host_cast_lines.append(f"    {hv_ctype}* {hv_name} = static_cast<{hv_ctype}*>(_p_host_{hv_name});")
                        self._ptr_vars.add(hv_name)
                else:
                    host_cast_lines.append(f"    {hv_ctype}* {hv_name} = static_cast<{hv_ctype}*>(_p_host_{hv_name});")
                    self._ptr_vars.add(hv_name)
            else:
                host_cast_lines.append(f"    {hv_ctype}& {hv_name} = *static_cast<{hv_ctype}*>(_p_host_{hv_name});")

        # Add hidden shape parameters for assumed-shape dummy arguments
        self._assumed_shape_params = {}
        for p in params:
            pname = p.get("name", "x")
            pname_low = pname.lower()
            shape_params = self._get_assumed_shape_param_names(pname)
            if shape_params:
                self._assumed_shape_params[pname_low] = shape_params
                for sp in shape_params:
                    abi_param_strs.append(f"f2c_integer {sp}")

        abi_param_str = ", ".join(abi_param_strs)

        # First pass: collect dimension/type info for parameters from body declarations
        param_dims: dict[str, list] = {}
        param_f_types: dict[str, str] = {}
        param_f_char_lens: dict[str, int] = {}
        for stmt in func.get("body", []):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                vt = stmt.get("var_type", "")
                kind = stmt.get("kind", 0)
                if kind:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    mapped = _kind_map.get(vt, {}).get(kind)
                    if mapped:
                        vt = mapped
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        vn = vi.get("name", "").lower()
                        dd = vi.get("dimension", [])
                        if vn and dd:
                            param_dims[vn] = dd
                            self._declared_dims[vn] = dd
                        self._param_dims = param_dims
                        if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                            param_f_types[vn] = vt
                        cl = vi.get("char_len", 0) or stmt.get("length", 0)
                        if cl:
                            param_f_char_lens[vn] = cl

        # Cast lines for ABI entry
        cast_lines = []
        deferred_arr_decls = []
        if is_char_star_return:
            cast_lines.append(f"    char* _ret = static_cast<char*>(_result);")
        elif is_char_return:
            cast_lines.append(f"    {c_ret}& _ret = *static_cast<{c_ret}*>(_result);")
        for p in params:
            pname = p.get("name", "x")
            pname_low = pname.lower()
            # Use explicit type from declaration if available
            if pname_low in param_f_types:
                vt = param_f_types[pname_low]
                if vt == "CHARACTER":
                    cl = param_f_char_lens.get(pname_low, 1)
                    if cl <= 0:
                        # CHARACTER*(*) assumed-length: use fstring_view with hidden len param
                        cast_lines.append(f"    f2c::fstring_view {pname_low}(static_cast<char*>(_p_{pname}), _f2c_len_{pname_low});")
                        self._char_vars.add(pname_low)
                        continue
                    ptype = f"f2c::fstring<{cl}>"
                else:
                    ptype = self._c_type(vt)
            else:
                ptype = self._get_implicit_type(func, pname)
            # Check if this parameter is an array
            if pname_low in param_dims:
                # Array parameter: use arr_view instead of raw pointer
                av_result = self._arr_view_param_decl(pname, ptype, param_dims, param_names)
                if av_result:
                    deferred_arr_decls.append((av_result, pname_low))
                else:
                    cast_lines.append(f"    {ptype}* {pname_low} = static_cast<{ptype}*>(_p_{pname});")
                    self._ptr_vars.add(pname_low)
            else:
                cast_lines.append(f"    {ptype}& {pname_low} = *static_cast<{ptype}*>(_p_{pname});")

        # Emit deferred array views now that all scalar refs are declared.
        for (decl_info, av_pname) in deferred_arr_decls:
            decl_line, av_type = decl_info
            cast_lines.append(f"    {decl_line};")
            self._local_var_types[av_pname] = av_type
            if not hasattr(self, '_arr_view_param_names'):
                self._arr_view_param_names = set()
            self._arr_view_param_names.add(av_pname)

        # Add parent host variable cast lines
        cast_lines.extend(host_cast_lines)

        self._emit(f"// ABI-compatible entry: {abi_name}")
        self._emit(f"{abi_return} {abi_name}({abi_param_str}) {{")
        self.indent_level += 1
        self.current_function = name.lower()
        self.current_result_name = func.get("result_name", "").lower()
        self._is_function = True

        if _is_array_result:
            self._array_return_funcs.add(name.lower())

        if cast_lines:
            self._emit("// Restore typed references from void*")
            for line in cast_lines:
                self._emit(line)
            self._emit("")

        if _is_array_result:
            # For array result, add a hidden result pointer and cast it
            self._emit(f"{c_ret}* {self.current_result_name} = static_cast<{c_ret}*>(_result);")
        elif is_char_star_return:
            # CHARACTER*(*) result: use _ret (char* buffer) directly, no _result_val
            pass
        else:
            result_decl = f"{c_ret} _result_val = {{}};"
            self._emit(result_decl)

        body = func.get("body", [])
        self._param_values = self._collect_param_values(body)

        # Detect entry Subroutine nodes in body (Fortran ENTRY)
        body_entries = []
        for i, stmt in enumerate(body):
            if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                body_entries.append((i, stmt))

        # Use passed file-scope save vars (emitted by _emit_unit before this function)
        _entry_save_names = _body_entry_save_names if _body_entry_save_names is not None else set()
        _entry_save_types = _body_entry_save_types if _body_entry_save_types is not None else {}
        # Use passed file-scope shared locals (emitted by _emit_unit before this function)
        _entry_shared_locals = _body_entry_shared_locals if _body_entry_shared_locals is not None else set()
        _entry_shared_decls = _body_entry_shared_decls if _body_entry_shared_decls is not None else {}

        # Collect COMMON variable names to skip local declarations
        common_names = set()
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        common_names.add(vi.get("name", "").lower())
        self._common_var_names = common_names

        # Collect EQUIVALENCE info
        equiv_map = self._collect_equivalence_info(body, common_names)
        equiv_names = set(equiv_map.keys())

        # Expand EQUIVALENCE storage dimensions before merge_declarations
        self._expand_equiv_storage(equiv_map, body, common_names)
        equiv_names = set(equiv_map.keys())

        # Build data_map from DataStmt for local variable DATA initialization
        data_map = {}  # varname -> [values from DATA statements]
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                values = stmt.get("values", [])
                values = self._expand_data_repeat_counts(values, getattr(self, '_param_values', {}))
                # Skip complex targets (ImpliedDo, ArrayRef) — handled by _emit_data
                has_complex = False
                for t in targets:
                    tt = t.get("__type__", "") if isinstance(t, dict) else type(t).__name__
                    if tt in ("ImpliedDo", "ArrayRef", "SubstringRef"):
                        has_complex = True
                        break
                if has_complex:
                    continue
                if len(targets) == 1 and len(values) > 1:
                    tgt = targets[0]
                    if isinstance(tgt, dict):
                        tgt_name = tgt.get("name", "")
                        if tgt_name:
                            vals = []
                            for v in values:
                                if isinstance(v, dict):
                                    raw, lit_type = self._resolve_data_node(v)
                                    if lit_type == "HOLLERITH":
                                        vals.append(("HOLLERITH", raw))
                                    elif isinstance(raw, str) and raw.startswith("'"):
                                        vals.append(self._fort_string_to_cpp(raw))
                                    else:
                                        vals.append(raw)
                                else:
                                    vals.append(v)
                            if vals:
                                data_map[tgt_name.lower()] = vals
                else:
                    func_data = self._distribute_data_values(targets, values, stmt)
                    for k, v in func_data.items():
                        data_map[k] = v
        self._current_data_map = data_map
        self._merge_equiv_data_values(data_map, common_names)

        # Collect all explicitly declared variable names
        declared_func = set()
        # Reset EXTERNAL names for this function scope and re-scan from body
        # (prevents EXTERNAL declarations from sibling units, e.g. Program, from
        # leaking into this function's declaration processing).
        self._external_names = set()
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "EXTERNAL":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _vn = _vi.get("name", "").lower()
                        if _vn:
                            self._external_names.add(_vn)
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                for vi in stmt.get("variables", []):
                    if isinstance(vi, dict):
                        declared_func.add(vi.get("name", "").lower())

        # Collect statement function names to skip their variable declarations
        _sf_names, _sf_params = self._collect_stmt_func_info(body)

        # Pre-scan declarations to build type map for statement functions
        # (declarations are skipped for names collected above, so their types
        # are not in _local_var_types when _emit_assignment processes them)
        self._sf_type_map = {}
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                _vt = _s.get("var_type", "")
                _k = _s.get("kind", 0)
                if _k:
                    _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                 "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                 "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                    _mapped = _kind_map.get(_vt, {}).get(_k)
                    if _mapped:
                        _vt = _mapped
                _ct = self._c_type(_vt) if _vt else ""
                if _ct:
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            self._sf_type_map[_vn] = _ct

        # Explicit declarations
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                skip_decl = param_names | common_names | equiv_names | _sf_names
                if self.current_result_name:
                    skip_decl = skip_decl | {self.current_result_name}
                if is_char_star_return:
                    skip_decl = skip_decl | {name.lower()}
                if body_entries:
                    skip_decl = skip_decl | _entry_save_names | _entry_shared_locals
                self._emit_declaration(stmt, skip_names=skip_decl, data_map=data_map, unit=func)

        # Emit one-time initialization for SAVE'd arrays with DATA values
        if self._static_arr_inits:
            self._emit("// One-time init for SAVE arrays")
            self._emit("{ static bool _f2c_init = false; if (!_f2c_init) {")
            self.indent_level += 1
            for _s in self._static_arr_inits:
                # For one-element init on arr types, zero the full buffer
                if _s.endswith(" = {0};"):
                    _vname = _s.split(" = ")[0]
                    self._emit(f"{_vname}._data.setZero();")
                else:
                    self._emit(_s)
            self._emit("_f2c_init = true;")
            self.indent_level -= 1
            self._emit("} }")
            self._emit()

        # Emit reference aliases for file-scope shared SAVE'd variables (used by entries)
        if _entry_save_names:
            for vn in sorted(_entry_save_names):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_save_{name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
        # Emit reference aliases for file-scope shared local variables (used by entries)
        if _entry_shared_locals:
            for vn in sorted(_entry_shared_locals):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_shared_{name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
                self._pending_merge_decls.pop(vn, None)

        # Emit COMMON variable local references into the extern C buffer
        self._emit_common_refs(common_names, body)
        # Emit DATA assignments for COMMON variables (from file-level data_map)
        _common_char_vars = set()
        for _s in body:
            if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                for _vi in _s.get("variables", []):
                    if isinstance(_vi, dict):
                        _common_char_vars.add(_vi.get("name", "").lower())
        _file_data_map = getattr(self, '_file_data_map', {})
        if common_names and _file_data_map:
            _common_data_emitted = False
            for _varname, _vals in _file_data_map.items():
                if _varname in common_names and _vals:
                    if not _common_data_emitted:
                        self._emit(f"if (!_f2c_comdata_init) {{")
                        self.indent_level += 1
                        self._emit("// DATA initialization for COMMON variables")
                        _common_data_emitted = True
                    _is_char = _varname in _common_char_vars
                    if not _is_char and hasattr(self, '_common_var_types_info'):
                        _info = self._common_var_types_info.get(_varname, (None, 0, 0))
                        if _info[1] > 0:
                            _is_char = True
                    _is_ptr = self._local_var_types.get(_varname, "").endswith("*")
                    _safe_name = _safe_ident(_varname)
                    if len(_vals) == 1:
                        self._emit(f"{_safe_name} = {self._hollerith_or_char_str(_vals[0], _is_char)};")
                    elif not _is_char and not _is_ptr:
                        items = ", ".join(str(v) for v in _vals)
                        self._emit(f"{_safe_name} = {{{items}}};")
                    else:
                        for _j, _val in enumerate(_vals):
                            self._emit(f"{_safe_name}[{_j}] = {self._hollerith_or_char_str(_val, _is_char)};")
            if _common_data_emitted:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        # Emit contained subprograms as lambdas with [&] capture
        if contained_subs:
            # Collect parent's declared variable names to prevent re-declaration in lambdas
            parent_local_vars = set(param_names) | common_names
            # Also collect explicitly declared names from parent body
            for _s in body:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            parent_local_vars.add(_vi.get("name", "").lower())
            # Register contained lambda names so call sites use correct mangled name
            for cs in contained_subs:
                cs_name = cs.get("name", "").lower()
                if cs_name:
                    self._contained_lambda_names.add(cs_name)
            _saved_cur_func = self.current_function
            for cs in contained_subs:
                self._emit_contained_subprogram_as_lambda(cs, parent_vars=parent_local_vars)
            self.current_function = _saved_cur_func
            self._emit("")

        # Determine the body segment for the main function (before first entry, if any)
        if body_entries:
            main_body = body[:body_entries[0][0]]
        else:
            main_body = body

        # Collect implicit (undeclared) variable names from main body
        _sf_names, _sf_params = self._collect_stmt_func_info(main_body)
        _func_module_vars = getattr(self, '_module_var_names', set())
        # Skip: already declared, COMMON block references, function name → maps to _result_val
        _func_skip_set = (declared_func | common_names | param_names
                          | set(v.lower() for v in _func_module_vars) | _sf_names)
        if self.current_result_name:
            _func_skip_set = _func_skip_set | {self.current_result_name}
        # Always skip the function name itself (it maps to _result_val)
        _func_skip_set = _func_skip_set | {name.lower()}
        implicit = set()
        for stmt in main_body:
            if isinstance(stmt, dict) and stmt.get("__type__") not in ("Declaration", "DataStmt"):
                self._collect_stmt_names(stmt, implicit, _func_skip_set)
        # Also collect DATA-only variable names for implicit decl emission.
        # Skip if already explicitly declared (in _func_skip_set).
        for stmt in main_body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                for t in stmt.get("targets", []):
                    if isinstance(t, dict) and t.get("__type__") == "Identifier":
                        vn = t.get("name", "").lower()
                        if vn not in _func_skip_set:
                            implicit.add(vn)
        # Explicitly-declared DO loop variables need declarations outside the
        # for-loop (Fortran semantics: loop variable accessible after loop ends).
        self._do_vars -= _func_skip_set
        # Remove DO vars that also appear as plain assignment targets (not just
        # as for-loop control variables). These need explicit declarations since
        # the C++ for-loop scope would otherwise hide them.
        _plain_assign_targets = set()
        def _collect_assign_targets(stmts):
            for _s in stmts:
                if isinstance(_s, dict) and _s.get("__type__") == "Assignment":
                    _tgt = _s.get("target", {})
                    if isinstance(_tgt, dict) and _tgt.get("__type__") == "Identifier":
                        _plain_assign_targets.add(_tgt.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "Call":
                    for _a in _s.get("args", []):
                        if isinstance(_a, dict) and _a.get("__type__") == "Identifier":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                        elif isinstance(_a, dict) and _a.get("__type__") == "ArrayRef":
                            _plain_assign_targets.add(_a.get("name", "").lower())
                elif isinstance(_s, dict) and _s.get("__type__") == "DoLoop":
                    _collect_assign_targets(_s.get("body", []))
                elif isinstance(_s, dict) and _s.get("__type__") == "IfBlock":
                    _collect_assign_targets(_s.get("then_body", []))
                    for _eb in _s.get("else_if_blocks", []):
                        _collect_assign_targets(_eb.get("body", []))
                    _collect_assign_targets(_s.get("else_body", []))
        _collect_assign_targets(main_body)
        # Collect ASSIGN statement variables (for ASSIGN label tracking)
        _func_assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(main_body, _func_assign_vars)
        # If the function has ASSIGN statements, hoist all remaining DO loop
        # variables to function scope — the assigned-goto emulation can jump
        # to any label in the function, and the code there may use loop
        # variables as plain assignment targets (which the AST-level scan
        # above may miss when entries/fallback labels are involved).
        if _func_assign_vars:
            self._do_vars.clear()
            self._hoisted_do_vars.clear()
        else:
            self._do_vars -= _plain_assign_targets
        first_use_locs = self._collect_first_uses(main_body, _func_skip_set)

        # Collect ASSIGN statement variables
        assign_vars: set[str] = set()
        self._collect_assign_stmt_vars(main_body, assign_vars)

        # Collect entry names from this function's entries to prevent them
        # from being filtered by the _known_subroutines check below (entry
        # names like LSHIFT are both subroutine entry points AND local
        # integer variables used as assignment targets).
        _func_entry_names = set()
        if func.get("entries"):
            for _e in func.get("entries", []):
                _en = _e.get("name", "").lower()
                if _en:
                    _func_entry_names.add(_en)

        # Pre-declare labeled DO variables at function scope
        # (they may be referenced after the loop body via goto targets
        # or regular statements, and need to be accessible there).
        _func_labeled_do_vars = set()
        for _s in main_body:
            if isinstance(_s, dict):
                self._collect_labeled_do_vars(_s, _func_labeled_do_vars)
        for _v in sorted(_func_labeled_do_vars):
            if _v not in self._emitted_vars and _v not in declared_func and _v not in param_names:
                self._emit(f"f2c_integer {_v} = {{0}};")
                self._emitted_vars.add(_v)
                if _v in self._do_vars:
                    self._do_vars.discard(_v)
                first_use_locs.pop(_v, None)
                self._pending_merge_decls.pop(_v, None)

        # Emit implicit variable declarations upfront to avoid C++ "crosses initialization"
        # errors when gotos jump past inline declarations
        self._emit("// Local variables")
        for vname in sorted(implicit):
            vlow = vname.lower()
            if vlow in param_names or vlow in self._do_vars or vlow in equiv_names or vlow in _func_module_vars or vlow in common_names:
                continue
            if vlow in self._emitted_vars:
                continue
            # Skip names that are known subroutines/functions in the file
            # (they are function references, not local variables)
            # But DO declare function entry names that are used as local
            # variables (assignment targets) in the main function body.
            # Also declare any known-subroutine name used as a variable,
            # unless it's a known function call target in this scope.
            if vlow.upper() in self._known_subroutines and vlow not in _func_entry_names:
                _call_names = getattr(self, '_current_func_call_names', set())
                if vlow in _call_names:
                    continue  # used as a function call — not a local variable
                ctype = self._get_implicit_type(func, vname)
                # Check DATA initializer — the name may be both a variable with
                # DATA values (common in NASTRAN) AND a subroutine in another file.
                data_vals = data_map.get(vlow, [])
                if data_vals:
                    if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                        ctype = self._c_type("INTEGER")
                    self._emit(f"static {ctype} {_safe_ident(vlow)} = {self._data_value_to_cpp(data_vals[0], ctype)};")
                else:
                    _skw = "static " if self.config.get("saveall", False) else ""
                    self._emit(f"{_skw}{ctype} {_safe_ident(vlow)} = {{0}};")
                self._emitted_vars.add(vlow)
                first_use_locs.pop(vname, None)
                continue
            ctype = self._get_implicit_type(func, vname)
            data_vals = data_map.get(vlow, [])
            if data_vals:
                if isinstance(data_vals[0], int) and ctype == self._c_type("REAL"):
                    ctype = self._c_type("INTEGER")
                self._emit(f"static {ctype} {_safe_ident(vlow)} = {self._data_value_to_cpp(data_vals[0], ctype)};")
            else:
                _skw = "static " if self.config.get("saveall", False) else ""
                self._emit(f"{_skw}{ctype} {_safe_ident(vlow)} = {{0}};")
            self._emitted_vars.add(vlow)
            first_use_locs.pop(vname, None)
        # Declare ASSIGN label tracking variables
        for av in sorted(assign_vars):
            if f"_f2c_assign_{av}" not in self._emitted_vars:
                self._emit(f"f2c_integer _f2c_assign_{av} = {{0}};")
                self._emitted_vars.add(f"_f2c_assign_{av}")
        self._emit()  # blank line after declarations

        # Emit EQUIVALENCE alias references (after all variables are declared)
        self._emit_equivalence_refs(equiv_map, func, common_names)

        # Emit DATA initialization for EQUIVALENCE aliases of COMMON variables
        _file_data_map_f = getattr(self, '_file_data_map', {})
        if equiv_map and _file_data_map_f and common_names:
            _equiv_comdata_f = False
            for _aname_f, (_bname_f, _, _) in equiv_map.items():
                if _bname_f in common_names and _aname_f in _file_data_map_f:
                    _vals_f = _file_data_map_f[_aname_f]
                    if _vals_f:
                        if not _equiv_comdata_f:
                            self._emit(f"if (!_f2c_comdata_init) {{")
                            self.indent_level += 1
                            self._emit("// DATA initialization for COMMON variables via EQUIVALENCE")
                            _equiv_comdata_f = True
                        _safe_aname_f = _safe_ident(_aname_f)
                        for _j_f, _val_f in enumerate(_vals_f):
                            self._emit(f"{_safe_aname_f}[{_j_f}] = {self._hollerith_or_char_str(_val_f, False)};")
            if _equiv_comdata_f:
                self._emit(f"_f2c_comdata_init = true;")
                self.indent_level -= 1
                self._emit("}")
                self._emit()

        self._pre_collect_extern_calls(main_body)
        # Save for ENTRY functions (separate C++ functions that need the
        # same forward decls but can't see the parent function's scope).
        if self._pending_extern_decls:
            if not hasattr(self, '_file_extern_decls') or not self._file_extern_decls:
                self._file_extern_decls = set()
            self._file_extern_decls.update(self._pending_extern_decls)
        self._flush_pending_extern()
        # Emit body statements (declarations already emitted upfront)
        for stmt in main_body:
            if isinstance(stmt, dict) and stmt.get("__type__") in ("Declaration", "Format", "Subroutine"):
                continue
            # DATA: skip simple ones, emit complex ones (ImpliedDo, ArrayRef)
            if isinstance(stmt, dict) and stmt.get("__type__") == "DataStmt":
                targets = stmt.get("targets", [])
                has_complex = any(
                    t.get("__type__", "") in ("ImpliedDo", "ArrayRef", "SubstringRef") if isinstance(t, dict) else False
                    for t in targets
                )
                if not has_complex and stmt.get("values"):
                    continue
            self._emit_statement(stmt)

        if _is_array_result:
            # Array-valued function: result written through hidden pointer, no return needed
            pass
        elif is_char_star_return:
            # CHARACTER*(*) result written through _ret buffer, no copy-back needed
            pass
        elif is_char_return:
            self._emit(f"_ret = _result_val;  // copy result back through void*")
        else:
            self._emit(f"return _result_val;")
        self.indent_level -= 1
        self._emit("}")
        self._emit()

        # Emit entry wrapper functions for body-contained ENTRY points
        if body_entries:
            self._emit_function_body_entries(func, body_entries, body, _entry_save_names, _entry_save_types,
                                              _entry_shared_locals, _entry_shared_decls)

        self.current_function = ""
        self.current_result_name = ""
        # Remove per-function state added during this call to prevent
        # cross-function leakage.
        for _k in list(self._vector_vars):
            if _k not in _pre_vector_vars:
                self._vector_vars.discard(_k)
        for _k in list(self._declared_dims.keys()):
            if _k not in _pre_declared_dims:
                del self._declared_dims[_k]
        for _k in list(getattr(self, '_param_dims', {}).keys()):
            if _k not in _pre_param_dims:
                del self._param_dims[_k]

    def _emit_function_body_entries(self, func, body_entries, full_body, entry_save_names, entry_save_types,
                                     entry_shared_locals=None, entry_shared_decls=None):
        """Emit wrapper functions for ENTRY Subroutine nodes inside a Function body.

        Each entry shares SAVE'd variables with the parent function via file-scope statics.
        """
        name = func.get("name", "unknown")
        ret_type = func.get("return_type", "")
        if not ret_type:
            ret_type = _scan_function_body_return_type(func, name)
        if not ret_type:
            # Apply Fortran implicit typing to function result variable
            first = name[0].lower() if name else ''
            ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
        c_ret = self._c_type(ret_type)
        is_char_return = ret_type.upper().startswith("CHARACTER")
        if is_char_return:
            import re as _re
            m = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
            if m:
                c_ret = f"f2c::fstring<{m.group(1)}>"
            else:
                c_ret = "char"

        for idx, (pos, entry_stmt) in enumerate(body_entries):
            ename = entry_stmt.get("name", "")
            if not ename:
                continue
            eparams = entry_stmt.get("params", [])
            # Determine body segment: from after this entry to next entry (or end)
            next_pos = body_entries[idx + 1][0] if idx + 1 < len(body_entries) else len(full_body)
            entry_body = full_body[pos + 1:next_pos]

            sym_name = self._abi_name(ename) if ename.lower() in self._module_proc_map else (ename.lower() + "_")

            # Pre-scan parent declarations for explicit entry param types
            # Build {pname_lower → (fort_type, char_len)} map
            _parent_explicit_types = {}
            for _s in func.get("body", []):
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    vt = _s.get("var_type", "")
                    if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA", ""):
                        continue
                    decl_char_len = _s.get("length", 0)
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            if _vn:
                                _cl = _vi.get("char_len", decl_char_len)
                                _parent_explicit_types[_vn] = (vt, _cl)

            # Detect CHARACTER*(*) entry params and build signature
            _entry_char_star = set()  # indices of CHAR*(*) params
            hidden_len_params = []  # hidden length parameter names
            param_strs = []
            for p_idx, p in enumerate(eparams):
                pname = p.get("name", "x").lower()
                param_strs.append(f"void* _p_{pname}")
                # Check if parent declares this param as CHARACTER*(*)
                if pname in _parent_explicit_types:
                    _ft, _cl = _parent_explicit_types[pname]
                    if _ft == "CHARACTER" and _cl <= 0:
                        _entry_char_star.add(p_idx)
                        _len_name = f"_f2c_len_{pname}"
                        hidden_len_params.append(f"f2c_len {_len_name}")
            # Register in _char_star_params so call sites pass hidden length
            if _entry_char_star:
                _star_set = self._char_star_params.setdefault(ename.lower(), set())
                _star_set.update(_entry_char_star)
            # Add hidden length params to function signature
            all_params = param_strs + hidden_len_params
            param_str = ", ".join(all_params) if all_params else ""

            # Resolve entry-specific return type from parent declarations
            _entry_ret_type = ret_type  # default: parent function's return type
            if ename.lower() in _parent_explicit_types:
                _ft, _cl = _parent_explicit_types[ename.lower()]
                if _ft not in ("", "IMPLICIT", "SAVE"):
                    _entry_ret_type = _ft
            _entry_c_ret = self._c_type(_entry_ret_type)
            if _entry_ret_type.upper().startswith("CHARACTER"):
                import re as _re
                _m = _re.match(r'CHARACTER\*(\d+)', _entry_ret_type.upper())
                if _m:
                    _entry_c_ret = f"f2c::fstring<{_m.group(1)}>"
                else:
                    _entry_c_ret = "char"

            # Emit entry function
            self._char_vars = set()
            self._current_char_params = set()
            self._tmp_counter = 0
            self._emitted_vars = set()
            self._used_labels = set()
            self._emitted_cont_labels = set()
            self._goto_target_labels = self._collect_goto_targets(entry_body)
            self._emit(f"// ENTRY: {ename}")
            self._emit(f"extern \"C\" {_entry_c_ret} {sym_name}({param_str}) {{")
            self.indent_level += 1
            self.current_function = ename.lower()
            self._is_function = True

            # Cast entry params from void* (with parent declaration type lookup)
            for p_idx, p in enumerate(eparams):
                pname = p.get("name", "x").lower()
                ptype = self._get_implicit_type(func, pname)
                # Check parent declarations for explicit type
                if pname in _parent_explicit_types:
                    _ft, _cl = _parent_explicit_types[pname]
                    if _ft == "CHARACTER":
                        if _cl > 0:
                            ptype = f"f2c::fstring<{_cl}>"
                        else:
                            # CHARACTER*(*) — use fstring_view + hidden length
                            _len_param = f"_f2c_len_{pname}"
                            self._emit(f"f2c::fstring_view {pname}(static_cast<char*>(_p_{pname}), {_len_param});")
                            self._local_var_types[pname] = "f2c::fstring_view"
                            continue  # skip generic reference cast
                    else:
                        ptype = self._c_type(_ft)
                self._emit(f"{ptype}& {pname} = *static_cast<{ptype}*>(_p_{pname});")
                self._local_var_types[pname] = ptype

            # Declare _result_val
            self._emit(f"{_entry_c_ret} _result_val = {{}};")

            # Ensure shared locals is a set
            if entry_shared_locals is None:
                entry_shared_locals = set()

            # Add reference aliases for shared SAVE'd variables
            for vn in sorted(entry_save_names):
                self._emit(f"auto& {_safe_ident(vn)} = _f2c_save_{name.lower()}_{_safe_ident(vn)};")
                self._emitted_vars.add(vn)
            # Add reference aliases for file-scope shared local variables
            # (exclude names that are this entry's own parameters — they are cast from void*)
            _param_names_entry = {p.get("name", "").lower() for p in eparams}
            for vn in sorted(entry_shared_locals):
                if vn not in _param_names_entry:
                    self._emit(f"auto& {_safe_ident(vn)} = _f2c_shared_{name.lower()}_{_safe_ident(vn)};")
                    self._emitted_vars.add(vn)
                    # Register the type in _local_var_types so temp variable generation works
                    if vn in self._local_var_types:
                        pass  # Already known
                    elif entry_shared_decls and vn in entry_shared_decls:
                        _decl_str, _shared_name = entry_shared_decls[vn]
                        # Parse type from "static {type} {name} = ..." or "static {type} {name}(...);"
                        import re as _re_ty
                        _m_ty = _re_ty.search(r'static\s+(.+?)\s+' + _re_ty.escape(_shared_name), _decl_str)
                        if _m_ty:
                            self._local_var_types[vn] = _m_ty.group(1)

            # Collect implicit variables from entry body
            _implicit = set()
            _param_names_entry = {p.get("name", "").lower() for p in eparams}
            _sf_entry_names, _sf_entry_params = self._collect_stmt_func_info(entry_body)
            # Skip the entry name itself (it maps to _result_val, not a local variable)
            # as well as save names, shared locals, params, and statement function names
            _skip = _param_names_entry | entry_save_names | entry_shared_locals | _sf_entry_names | _sf_entry_params | {ename.lower()}
            for _s in entry_body:
                if isinstance(_s, dict) and _s.get("__type__") not in ("Declaration", "DataStmt", "Subroutine"):
                    self._collect_stmt_names(_s, _implicit, _skip)
            _first_use = self._collect_first_uses(entry_body, _skip)
            _idx = 0
            for _s in entry_body:
                if isinstance(_s, dict) and _s.get("__type__") in ("Declaration", "Format", "Subroutine"):
                    continue
                # Emit implicit declarations before first use
                for _vn in sorted(_implicit):
                    if _vn in _first_use:
                        _ni, _fidx = _first_use[_vn]
                        if _fidx == _idx:
                            if _vn.lower() not in self._emitted_vars:
                                # Check parent explicit type first, then fall back to implicit
                                if _vn in _parent_explicit_types:
                                    _ft, _cl = _parent_explicit_types[_vn]
                                    if _ft == "CHARACTER":
                                        _ct = f"f2c::fstring<{max(_cl, 1)}>" if _cl > 0 else "f2c::fstring<1>"
                                    else:
                                        _ct = self._c_type(_ft)
                                else:
                                    _ct = self._get_implicit_type(func, _vn)
                                # Always declare the variable; initialize to zero
                                # even if first use is a write (Fortran expects variables
                                # to have a defined value before use)
                                self._emit(f"{_ct} {_vn.lower()} = {{0}};")
                                self._emitted_vars.add(_vn.lower())
                            del _first_use[_vn]
                self._emit_statement(_s)
                _idx += 1

            if _entry_ret_type.upper().startswith("CHARACTER"):
                self._emit(f"_ret = _result_val;")
            else:
                self._emit(f"return _result_val;")
            self.indent_level -= 1
            self._emit("}")
            self._emit("")
        self.current_function = ""

    # ── Statement emitters ────────────────────────────────────

    def _emit_statement(self, stmt: dict):
        """Emit a single statement."""
        if not isinstance(stmt, dict):
            return

        # Emit label if present (skip duplicates — valid in Fortran for nested
        # DO loops sharing the same label, e.g. "do 20 … do 20 … 20 continue")
        # DoLoop labels are DO terminal labels — emit them after the loop body,
        # not before, so 'goto label' jumps to the loop terminal (after body,
        # before increment/check) rather than re-initializing the loop.
        stmt_type = stmt.get("__type__", "")
        label = stmt.get("label", 0)
        if label and stmt_type != "DoLoop" and label in self._goto_target_labels:
            if label not in self._used_labels:
                self._used_labels.add(label)
                self._emit(f"label_{label}: ;")

        if stmt_type == "Assignment":
            self._emit_assignment(stmt)
        elif stmt_type == "PointerAssignment":
            self._emit_pointer_assignment(stmt)
        elif stmt_type == "Call":
            self._emit_call(stmt)
        elif stmt_type == "IfBlock":
            self._emit_if(stmt)
        elif stmt_type == "DoLoop":
            self._emit_do(stmt)
        elif stmt_type == "ComputedGoto":
            self._emit_computed_goto(stmt)
        elif stmt_type == "Goto":
            self._emit_goto(stmt)
        elif stmt_type == "Return":
            self._emit_return(stmt)
        elif stmt_type == "Stop":
            self._emit_stop(stmt)
        elif stmt.get("node_type") == 20:  # NodeType.CYCLE
            loop_name = stmt.get("loop_name", "")
            if loop_name:
                self._emit(f"goto f2c_continue_{loop_name};")
            else:
                self._emit("continue;")
        elif stmt.get("node_type") == 21:  # NodeType.EXIT
            loop_name = stmt.get("loop_name", "")
            if loop_name:
                self._emit(f"goto f2c_exit_{loop_name};")
            else:
                self._emit("break;")
        elif stmt_type == "PAUSE" or stmt.get("node_type") == 18:  # NodeType.PAUSE
            self._emit(f'f2c::fortran_pause();')
        elif stmt_type == "IoStatement" or "io_type" in stmt:
            self._emit_io(stmt)
        elif stmt_type == "Declaration":
            self._emit_declaration(stmt)
        elif stmt_type == "TypeDeclaration":
            self._emit_type_declaration(stmt)
        elif stmt_type == "StructureDeclaration":
            pass  # struct definition is emitted in the header
        elif stmt_type == "PointerStmt":
            self._emit_pointer_stmt(stmt)
        elif stmt_type == "FunctionCall":
            self._emit_function_call(stmt)
        elif stmt_type == "DataStmt":
            self._emit_data(stmt)
        elif stmt_type == "Allocate":
            self._emit_allocate(stmt)
        elif stmt_type == "Deallocate":
            self._emit_deallocate(stmt)
        elif stmt_type == "NullifyStmt":
            self._emit_nullify(stmt)
        elif stmt_type == "SelectCase":
            self._emit_select_case(stmt)
        elif stmt_type == "WhereConstruct":
            self._emit_where(stmt)
        elif stmt_type == "ForallConstruct":
            self._emit_forall(stmt)
        elif stmt_type == "ArithmeticIf":
            self._emit_arithmetic_if(stmt)

    def _is_real_expr(self, node) -> bool:
        """Check if an expression AST node evaluates to a real/float type."""
        if node is None:
            return False
        if isinstance(node, (int, float)):
            return isinstance(node, float)
        if isinstance(node, str):
            return False
        if not isinstance(node, dict):
            return False

        ntype = node.get("__type__", "")

        if ntype == "Literal":
            lit_type = node.get("lit_type", "INTEGER")
            return lit_type in ("REAL", "DOUBLE")

        elif ntype == "BinaryOp":
            op = node.get("op", "")
            # Arithmetic ops: if either operand is real, result is real
            if op in ("+", "-", "*", "/", "**"):
                return self._is_real_expr(node.get("left")) or self._is_real_expr(node.get("right"))
            # Relational/logical ops: result is integer/logical, not real
            return False

        elif ntype == "UnaryOp":
            op = node.get("op", "")
            if op in ("+", "-"):
                return self._is_real_expr(node.get("operand"))
            return False

        elif ntype in ("Identifier", "ArrayRef"):
            name = node.get("name", "").lower()
            return self._is_real_var_name(name)

        elif ntype == "FunctionCall":
            name = node.get("name", "").lower()
            # Check if this is actually an array reference disguised as FunctionCall
            # (e.g. DIMENSION XDATA(2) → XDATA(1) parsed as FunctionCall, not ArrayRef)
            arr_dims = self._get_var_dim(name)
            if arr_dims:
                return self._is_real_var_name(name)
            # Conservative: assume math intrinsics may return real
            args = node.get("args", [])
            if args and self._is_real_expr(args[0]):
                return True
            return False

        return False

    def _is_real_var_name(self, name: str) -> bool:
        """Check if a variable name maps to a real type via declarations or IMPLICIT rules."""
        if not name:
            return False
        name_low = name.lower()
        # Check explicit type declarations
        if name_low in self._local_var_types:
            ctype = self._local_var_types[name_low].lower()
            if "real" in ctype or "float" in ctype or "double" in ctype:
                return True
            if "integer" in ctype or "int" in ctype:
                return False
            # Unrecognized type — fall through to IMPLICIT
        # Fortran default IMPLICIT: I-N → integer, others → real
        first = name_low[0] if name_low else ''
        return not (first and first in 'ijklmn')

    def _emit_arithmetic_if(self, stmt: dict):
        """Emit arithmetic IF: IF (expr) label1, label2, label3

        The expression is evaluated once, then branches:
          expr < 0  → goto label1
          expr == 0 → goto label2
          expr > 0  → goto label3
        """
        expr_node = stmt.get("expression", {})
        neg_lbl = stmt.get("neg_label", 0)
        zero_lbl = stmt.get("zero_label", 0)
        pos_lbl = stmt.get("pos_label", 0)

        if not (neg_lbl or zero_lbl or pos_lbl):
            return

        expr_str = self._expr_str(expr_node) if isinstance(expr_node, dict) else str(expr_node)
        is_real = self._is_real_expr(expr_node)
        tmp_var = "_f2c_artmp"
        tmp_type = "f2c_real" if is_real else "f2c_integer"
        zero_val = "0.0f" if is_real else "0"

        self._emit("{")
        self.indent_level += 1
        self._emit(f"{tmp_type} {tmp_var} = {expr_str};")
        if neg_lbl:
            if neg_lbl in self._do_loop_labels and neg_lbl == self._current_do_label:
                if neg_lbl in self._do_non_continue_labels:
                    self._emit(f"if ({tmp_var} < {zero_val}) goto label_{neg_lbl};")
                else:
                    self._emit(f"if ({tmp_var} < {zero_val}) continue;")
            elif neg_lbl in self._do_loop_labels:
                if neg_lbl in self._do_non_continue_labels:
                    self._emit(f"if ({tmp_var} < {zero_val}) goto label_{neg_lbl};")
                else:
                    self._emit(f"if ({tmp_var} < {zero_val}) goto label_{neg_lbl}_cont;")
            else:
                self._emit(f"if ({tmp_var} < {zero_val}) goto label_{neg_lbl};")
        if zero_lbl:
            if zero_lbl in self._do_loop_labels and zero_lbl == self._current_do_label:
                if zero_lbl in self._do_non_continue_labels:
                    self._emit(f"if ({tmp_var} == {zero_val}) goto label_{zero_lbl};")
                else:
                    self._emit(f"if ({tmp_var} == {zero_val}) continue;")
            elif zero_lbl in self._do_loop_labels:
                if zero_lbl in self._do_non_continue_labels:
                    self._emit(f"if ({tmp_var} == {zero_val}) goto label_{zero_lbl};")
                else:
                    self._emit(f"if ({tmp_var} == {zero_val}) goto label_{zero_lbl}_cont;")
            else:
                self._emit(f"if ({tmp_var} == {zero_val}) goto label_{zero_lbl};")
        if pos_lbl:
            if pos_lbl in self._do_loop_labels and pos_lbl == self._current_do_label:
                if pos_lbl in self._do_non_continue_labels:
                    self._emit(f"goto label_{pos_lbl};")
                else:
                    self._emit("continue;")
            elif pos_lbl in self._do_loop_labels:
                if pos_lbl in self._do_non_continue_labels:
                    self._emit(f"goto label_{pos_lbl};")
                else:
                    self._emit(f"goto label_{pos_lbl}_cont;")
            else:
                self._emit(f"goto label_{pos_lbl};")
        self.indent_level -= 1
        self._emit("}")

    def _emit_forall(self, stmt: dict):
        """Emit FORALL statement/construct as nested for loops.

        FORALL (i=1:n, j=1:m, mask) assignment
        → for (i=1; i<=n; i++) for (j=1; j<=m; j++) if (mask) { assignment }
        """
        indices = stmt.get("indices", [])
        mask = stmt.get("mask", None)
        body = stmt.get("body", [])

        if not indices:
            self._emit("// FORALL construct skipped — no indices")
            return

        # Scan body for array assignment targets that use FORALL index
        # variables as subscripts. When the declared array dimension is
        # smaller than the FORALL loop's end bound, clamp the loop to
        # prevent out-of-bounds writes that corrupt heap memory.
        _idx_vars = {idx_spec[0].lower() for idx_spec in indices}
        _clamped_ends: dict[str, str] = {}
        for _var in _idx_vars:
            _ce = self._forall_find_clamped_end(_var, body)
            if _ce is not None:
                _clamped_ends[_var] = str(_ce)

        # Open a new scope block
        self._emit("{")
        self.indent_level += 1

        # Emit nested for-loops
        for idx_spec in indices:
            var = idx_spec[0].lower()
            start = self._expr_str(idx_spec[1])
            end = self._expr_str(idx_spec[2])
            step = self._expr_str(idx_spec[3]) if len(idx_spec) > 3 and idx_spec[3] is not None else "1"

            # Clamp end to declared array dimension when applicable
            if var in _clamped_ends:
                end = f"std::min(static_cast<f2c_integer>({end}), static_cast<f2c_integer>({_clamped_ends[var]}))"

            self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += {step}) {{")
            self.indent_level += 1

        # If mask exists, wrap body in if statement
        if mask is not None:
            mask_str = self._expr_str(mask)
            if mask_str.startswith("f2c_logical(") and mask_str.endswith(")"):
                mask_str = mask_str[12:-1]
            self._emit(f"if ({mask_str}) {{")
            self.indent_level += 1

        # Emit body statements
        for s in body:
            self._emit_statement(s)

        # Close mask if
        if mask is not None:
            self.indent_level -= 1
            self._emit("}")

        # Close nested for-loops (in reverse order)
        for _ in indices:
            self.indent_level -= 1
            self._emit("}")

        # Close outer scope block
        self.indent_level -= 1
        self._emit("}")

    def _forall_find_clamped_end(self, var: str, body: list) -> Optional[int]:
        """Scan FORALL body for array assignment targets that use `var` as
        a subscript, and return the minimum upper bound from the array's
        declared dimensions. Returns None if no clamping is needed."""
        _result = None
        for _s in body:
            if isinstance(_s, dict):
                _t = _s.get("__type__", "")
                if _t == "Assignment":
                    _tgt = _s.get("target", {})
                    if _tgt.get("__type__") == "ArrayRef":
                        _arr_name = _tgt.get("name", "").lower()
                        _arr_dims = self._declared_dims.get(_arr_name, [])
                        if _arr_dims:
                            _idxs = _tgt.get("indices", [])
                            for _di, _idx in enumerate(_idxs):
                                if isinstance(_idx, dict) and _idx.get("__type__") == "Identifier" and _idx.get("name", "").lower() == var:
                                    if _di < len(_arr_dims):
                                        _dim = _arr_dims[_di]
                                        if isinstance(_dim, list) and len(_dim) == 1:
                                            try:
                                                _ub = int(_dim[0])
                                            except (ValueError, TypeError):
                                                continue
                                            if _result is None or _ub < _result:
                                                _result = _ub
                elif _t == "ForallConstruct":
                    # Nested FORALL: recurse
                    _nested = self._forall_find_clamped_end(var, _s.get("body", []))
                    if _nested is not None and (_result is None or _nested < _result):
                        _result = _nested
        return _result

    def _emit_where(self, stmt: dict):
        """Emit WHERE statement/construct as a for loop with element-wise operations.
        Handles nesting: nested WHERE constructs reuse the outer loop's index."""
        mask_expr = stmt.get("mask_expr", {})
        body = stmt.get("body", [])
        elsewhere_body = stmt.get("elsewhere_body", [])  # list of [cond_or_None, [stmts]]

        is_nested = self._where_depth > 0

        if not is_nested:
            # Top-level WHERE: emit a for loop
            size_str = self._where_find_size(mask_expr)
            if not size_str:
                self._emit(f"// WHERE construct skipped — unable to determine array size")
                return
            self._emit(f"{{")
            self._emit(f"f2c_integer const _f2c_where_n = {size_str};")
            self._emit(f"for (f2c_integer {self._where_idx_var} = 1; {self._where_idx_var} <= _f2c_where_n; {self._where_idx_var}++) {{")

        self._where_depth += 1

        # Emit mask condition (element-wise)
        mask_ew = self._where_make_elementwise(mask_expr, self._where_idx_var)
        mask_str = self._expr_str(mask_ew)
        if mask_str.startswith("f2c_logical(") and mask_str.endswith(")"):
            mask_str = mask_str[12:-1]
        self._emit(f"if ({mask_str}) {{")

        for s in body:
            s_ew = self._where_make_elementwise(s, self._where_idx_var)
            self._emit_statement(s_ew)

        # Emit ELSEWHERE branches as else-if / else chains
        for i, (cond, eb) in enumerate(elsewhere_body):
            if cond is not None:
                cond_ew = self._where_make_elementwise(cond, self._where_idx_var)
                cond_str = self._expr_str(cond_ew)
                if cond_str.startswith("f2c_logical(") and cond_str.endswith(")"):
                    cond_str = cond_str[12:-1]
                self._emit(f"}} else if ({cond_str}) {{")
            else:
                self._emit(f"}} else {{")
            for s in eb:
                s_ew = self._where_make_elementwise(s, self._where_idx_var)
                self._emit_statement(s_ew)

        self._emit(f"}}")  # close if-else chain

        self._where_depth -= 1

        if not is_nested:
            self._emit(f"}}")  # close for loop
            self._emit(f"}}")  # close block

    def _where_find_size(self, expr) -> str:
        """Extract the array size from an expression by finding the first array reference.
        Returns a string representing the size (e.g., "6") or empty string if unknown."""
        if not isinstance(expr, dict):
            return ""
        ntype = expr.get("__type__", "")
        if ntype == "Identifier":
            name = expr.get("name", "").lower()
            dims = self._get_var_dim(name)
            if dims and len(dims) >= 1:
                d = dims[0]
                if isinstance(d, list):
                    if len(d) >= 2:
                        # Range [lo, hi]
                        lo = d[0]
                        hi = d[1]
                        if isinstance(lo, (int, str)) and lo != ":" and lo != "*":
                            lo_val = int(lo) if isinstance(lo, str) and lo.lstrip('-').isdigit() else (lo if isinstance(lo, int) else 1)
                        else:
                            lo_val = 1
                        if isinstance(hi, (int, str)):
                            if isinstance(hi, int) or (isinstance(hi, str) and hi.lstrip('-').isdigit()):
                                return str(int(hi) - lo_val + 1)
                    elif len(d) >= 1:
                        val = d[0]
                        if isinstance(val, (int, str)):
                            if isinstance(val, int) or (isinstance(val, str) and val.lstrip('-').isdigit()):
                                return str(val)
        if ntype == "ArrayRef":
            name = expr.get("name", "").lower()
            dims = self._get_var_dim(name)
            if dims and len(dims) >= 1:
                d = dims[0]
                if isinstance(d, list):
                    if len(d) >= 2:
                        lo = d[0]
                        hi_val = d[1]
                        if isinstance(lo, (int, str)) and (isinstance(lo, int) or (isinstance(lo, str) and lo.lstrip('-').isdigit())):
                            lo_val = int(lo)
                        else:
                            lo_val = 1
                        if isinstance(hi_val, int) or (isinstance(hi_val, str) and hi_val.lstrip('-').isdigit()):
                            return str(int(hi_val) - lo_val + 1)
                    elif len(d) >= 1:
                        val = d[0]
                        if isinstance(val, int) or (isinstance(val, str) and val.lstrip('-').isdigit()):
                            return str(val)
                elif isinstance(d, int):
                    return str(d)
        # Recursively search operands
        for key in ("operand", "lhs", "rhs", "left", "right", "target"):
            val = expr.get(key, None)
            if isinstance(val, dict):
                result = self._where_find_size(val)
                if result:
                    return result
        for key in ("args", "values"):
            lst = expr.get(key, [])
            if isinstance(lst, list):
                for item in lst:
                    if isinstance(item, dict):
                        result = self._where_find_size(item)
                        if result:
                            return result
        return ""

    def _where_make_elementwise(self, node, idx_var: str):
        """Recursively replace array identifiers with subscripted references
        for element-wise operations inside a WHERE loop."""
        if isinstance(node, dict):
            node = dict(node)  # shallow copy
            ntype = node.get("__type__", "")
            if ntype == "Identifier":
                name = node.get("name", "").lower()
                dim = self._get_var_dim(name)
                if dim:
                    return {
                        "__type__": "ArrayRef",
                        "name": name,
                        "indices": [{"__type__": "Identifier", "name": idx_var}]
                    }
            for key, val in list(node.items()):
                if isinstance(val, dict):
                    node[key] = self._where_make_elementwise(val, idx_var)
                elif isinstance(val, list):
                    node[key] = [self._where_make_elementwise(v, idx_var)
                                 if isinstance(v, (dict, list)) else v for v in val]
            return node
        elif isinstance(node, list):
            return [self._where_make_elementwise(v, idx_var)
                    if isinstance(v, (dict, list)) else v for v in node]
        return node

    def _emit_select_case(self, stmt: dict):
        """Emit SELECT CASE as if-else chain."""
        expr_str = self._expr_str(stmt.get("expression", {}))
        cases = stmt.get("cases", [])  # list of [selectors_list, body_list]
        default_body = stmt.get("default_body", [])

        first = True
        for selectors, body in cases:
            if not isinstance(selectors, list):
                selectors = [selectors]
            or_conditions = []
            is_default = False
            for sel in selectors:
                if not isinstance(sel, dict):
                    continue
                if sel.get("is_default", False):
                    is_default = True
                    continue
                lo = sel.get("low")
                hi = sel.get("high")
                if lo is not None and hi is not None:
                    lo_str = self._expr_str(lo)
                    hi_str = self._expr_str(hi)
                    if lo_str == hi_str:
                        or_conditions.append(f"{expr_str} == {lo_str}")
                    else:
                        or_conditions.append(f"{expr_str} >= {lo_str} && {expr_str} <= {hi_str}")
                elif lo is not None:
                    lo_str = self._expr_str(lo)
                    or_conditions.append(f"{expr_str} >= {lo_str}")
                elif hi is not None:
                    hi_str = self._expr_str(hi)
                    or_conditions.append(f"{expr_str} <= {hi_str}")
            if is_default:
                if first:
                    self._emit("{")
                else:
                    self._emit("} else {")
            elif or_conditions:
                cond = " || ".join(or_conditions)
                if first:
                    self._emit(f"if ({cond}) {{")
                else:
                    self._emit(f"}} else if ({cond}) {{")
            else:
                continue
            first = False
            self.indent_level += 1
            for s in body:
                self._emit_statement(s)
            self.indent_level -= 1

        # Default case from default_body field
        if default_body:
            if first:
                self._emit("{")
            else:
                self._emit("} else {")
            first = False
            self.indent_level += 1
            for s in default_body:
                self._emit_statement(s)
            self.indent_level -= 1

        if not first:
            self._emit("}")

    def _emit_data(self, stmt: dict):
        """Emit DATA statement initialization.
        Handles Identifier, ArrayRef, and ImpliedDo targets."""
        targets = stmt.get("targets", [])
        values = stmt.get("values", [])
        if not targets or not values:
            return
        tgt_name = self._expr_str(targets[0]) if targets else ""
        # Check for ImpliedDo targets: expand to loop or inline assignments
        has_implied = False
        for t in targets:
            tt = t.get("__type__", "") if isinstance(t, dict) else ""
            if tt == "ImpliedDo":
                has_implied = True
                break
        if has_implied:
            if len(targets) == 1 and targets[0].get("__type__", "") == "ImpliedDo":
                # Single ImpliedDo target
                self._emit_data_single_implied_do(targets[0], values)
            else:
                # Mixed targets: ImpliedDo + explicit (ArrayRef, Identifier)
                self._emit("// DATA multiple implied-DO groups")
                self._emit("{")
                self.indent_level += 1
                val_offset = 0
                for tgt in targets:
                    tt = tgt.get("__type__", "") if isinstance(tgt, dict) else ""
                    if tt == "ImpliedDo":
                        n_vals = self._implied_do_value_count(tgt)
                        chunk = values[val_offset:val_offset + n_vals]
                        self._emit_data_single_implied_do(tgt, chunk)
                        val_offset += n_vals
                    else:
                        # Explicit target (ArrayRef, Identifier) consumes exactly 1 value
                        if val_offset < len(values):
                            self._emit(f"{self._expr_str(tgt)} = {self._expr_str(values[val_offset])};")
                            val_offset += 1
                self.indent_level -= 1
                self._emit("}")
            return
        # Check for SubstringRef targets: character substring assignments (e.g., s2s(1)(1:1) = 'A')
        has_substring = False
        for t in targets:
            tt = t.get("__type__", "") if isinstance(t, dict) else ""
            if tt == "SubstringRef":
                has_substring = True
                break
        if has_substring:
            for i, tgt in enumerate(targets):
                if i < len(values):
                    tt = tgt.get("__type__", "") if isinstance(tgt, dict) else ""
                    if tt == "SubstringRef":
                        inner = tgt.get("target", {})
                        inner_name = inner.get("name", "").lower() if isinstance(inner, dict) else ""
                        lo = self._expr_str(tgt.get("start"))
                        hi = self._expr_str(tgt.get("end"))
                        val = self._expr_str(values[i])
                        inner_type = inner.get("__type__", "") if isinstance(inner, dict) else ""
                        if inner_type == "ArrayRef":
                            # Character array element with substring: s2s(1)(1:1) → s2s[0].write_substr(1,1,val)
                            inner_indices = inner.get("indices", [])
                            safe_name = _safe_ident(inner_name)
                            dims = self._get_var_dim(inner_name)
                            if dims and len(inner_indices) >= 1:
                                idx = self._expr_str(inner_indices[0])
                                lb = self._dim_lower_bound(0, inner_name)
                                self._emit(f"{safe_name}[({idx} - {lb})].write_substr({lo}, {hi}, {val});")
                            else:
                                self._emit(f"{safe_name}.write_substr({lo}, {hi}, {val});")
                        else:
                            self._emit(f"{_safe_ident(inner_name)}.write_substr({lo}, {hi}, {val});")
            return
        # Check for ArrayRef targets: individual element assignments
        has_arrayref = False
        for t in targets:
            tt = t.get("__type__", "") if isinstance(t, dict) else ""
            if tt == "ArrayRef":
                has_arrayref = True
                break
        if has_arrayref:
            for i, tgt in enumerate(targets):
                if i < len(values):
                    # Check for character substring range: use write_substr instead of =
                    tgt_name = tgt.get("name", "").lower() if isinstance(tgt, dict) else ""
                    tgt_indices = tgt.get("indices", []) if isinstance(tgt, dict) else []
                    if (tgt_name
                            and tgt_indices
                            and isinstance(tgt_indices[0], list)
                            and len(tgt_indices[0]) >= 2
                            and tgt_name in getattr(self, "_char_vars", set())):
                        lo = self._expr_str(tgt_indices[0][0])
                        hi = self._expr_str(tgt_indices[0][1])
                        self._emit(f"{_safe_ident(tgt_name)}.write_substr({lo}, {hi}, {self._expr_str(values[i])});")
                    else:
                        self._emit(f"{self._expr_str(tgt)} = {self._expr_str(values[i])};")
            return
        # Simple Identifier targets
        if len(targets) == 1 and len(values) > 1:
            for i, val in enumerate(values):
                if tgt_name:
                    self._emit(f"{tgt_name}[{i}] = {self._expr_str(val)};")
        else:
            # Multi-target DATA: distribute values according to array sizes.
            # Build a dim_map from the current context's declarations.
            dim_map = {}
            for name, dims in self._declared_dims.items():
                total = 1
                for d in dims:
                    if isinstance(d, list) and len(d) >= 2:
                        try:
                            total *= max(0, int(d[1]) - int(d[0]) + 1)
                        except (ValueError, TypeError):
                            total *= 1
                    elif isinstance(d, list) and len(d) == 1:
                        try:
                            total *= int(d[0])
                        except (ValueError, TypeError):
                            total *= 1
                    elif isinstance(d, (int, str)):
                        try:
                            total *= int(d)
                        except (ValueError, TypeError):
                            total *= 1
                dim_map[name] = total
            val_idx = 0
            for tgt in targets:
                if val_idx >= len(values):
                    break
                tgt_expr = self._expr_str(tgt)
                if not isinstance(tgt, dict):
                    continue
                tgt_name = tgt.get("name", "")
                if not tgt_name:
                    continue
                tgt_low = tgt_name.lower()
                n_needed = dim_map.get(tgt_low, 1)
                if n_needed <= 1:
                    self._emit(f"{tgt_expr} = {self._expr_str(values[val_idx])};")
                    val_idx += 1
                else:
                    for ei in range(n_needed):
                        if val_idx < len(values):
                            self._emit(f"{tgt_expr}[{ei}] = {self._expr_str(values[val_idx])};")
                            val_idx += 1

    def _emit_array_constructor_implied_do(self, vals: list, tgt_str: str, tgt_key: str):
        """Emit for-loop expansion for ArrayConstructor with ImpliedDo values."""
        # Determine element type from target variable
        pt = self._local_var_types.get(tgt_key, "")
        elem_type = pt if pt else "f2c_integer"
        # Strip pointer/array type decorators to get base type
        base_type = elem_type.replace("*", "").strip()
        if not base_type or base_type == "f2c::fstring<1>":
            base_type = "f2c_integer"
        # Compute total number of values from all ImpliedDos
        total = 0
        for v in vals:
            if isinstance(v, dict) and v.get("__type__") == "ImpliedDo":
                total += self._implied_do_value_count(v)
            else:
                total += 1
        self._tmp_counter += 1
        ai = self._tmp_counter
        self._emit(f"{{")
        self._emit(f"    f2c_integer _f2c_ai_{ai} = 0;")
        for v in vals:
            if isinstance(v, dict) and v.get("__type__") == "ImpliedDo":
                self._emit_array_constructor_ido_loop(v, tgt_str, f"_f2c_ai_{ai}")
            else:
                val_str = self._expr_str(v)
                self._emit(f"    {tgt_str}[_f2c_ai_{ai}++] = {val_str};")
        self._emit(f"}}")

    def _emit_array_constructor_ido_loop(self, ido: dict, tgt_str: str, counter: str):
        """Recursively emit for loops for an ImpliedDo in an array constructor."""
        body = ido.get("body")
        var = ido.get("var", "i")
        start = self._expr_str(ido.get("start"))
        end = self._expr_str(ido.get("end"))
        step = ido.get("step")
        step_str = f" += {self._expr_str(step)}" if step is not None else "++"
        self._emit(f"    for (f2c_integer {var} = {start}; {var} <= {end}; {var}{step_str}) {{")
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            self._emit_array_constructor_ido_loop(body, tgt_str, counter)
        elif isinstance(body, list):
            for item in body:
                item_str = self._expr_str(item)
                self._emit(f"        {tgt_str}[{counter}++] = {item_str};")
        else:
            body_str = self._expr_str(body)
            self._emit(f"        {tgt_str}[{counter}++] = {body_str};")
        self._emit(f"    }}")

    def _emit_data_single_implied_do(self, ido: dict, values: list):
        """Emit a single ImpliedDo DATA target with its values."""
        body = ido.get("body")
        # Check for nested ImpliedDo: e.g. ((nums(i,j),j=1,3),i=1,2)
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            self._emit_data_nested_implied_do(ido, values)
            return
        var = ido.get("var", "i")
        start = self._expr_str(ido.get("start"))
        end = self._expr_str(ido.get("end"))
        step = ido.get("step")
        step_inc = self._expr_str(step) if step is not None else "1"
        # Normalize body to a list (single expression → one-element list)
        body_items = body if isinstance(body, list) else [body]
        num_body = len(body_items)
        self._emit(f"// DATA implied-DO ({var}={start},{end})")
        if len(values) == 1:
            # Single value repeats for all iterations and all body items
            val_str = self._expr_str(values[0])
            self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += {step_inc}) {{")
            for item in body_items:
                self._emit(f"    {self._expr_str(item)} = {val_str};")
            self._emit(f"}}")
        else:
            # Map each value to a specific (iteration, body_item) pair
            vals_per_iter = num_body
            self._emit(f"{{")
            self._emit(f"    f2c_integer _di_{var} = {start};")
            for iter_idx in range(0, len(values), vals_per_iter):
                chunk = values[iter_idx:iter_idx + vals_per_iter]
                assignments = "; ".join(
                    f"{self._expr_str(body_items[j])} = {self._expr_str(chunk[j])}"
                    for j in range(min(len(chunk), num_body))
                )
                self._emit(f"    {{ f2c_integer {var} = _di_{var}; {assignments}; }}")
                if iter_idx + vals_per_iter < len(values):
                    self._emit(f"    _di_{var} += {step_inc};")
            self._emit(f"}}")

    def _implied_do_value_count(self, ido: dict) -> int:
        """Compute total number of values consumed by an (optionally nested) ImpliedDo."""
        start_val = ido.get("start", {})
        end_val = ido.get("end", {})

        def _int_val(v):
            if isinstance(v, dict):
                vv = v.get("value", 1)
                return int(vv) if not isinstance(vv, str) else int(vv)
            return int(v)

        start = _int_val(start_val)
        end = _int_val(end_val)
        step_v = ido.get("step", None)
        if step_v is not None:
            step = _int_val(step_v)
        else:
            step = 1
        iters = max(0, (end - start) // step + 1)

        body = ido.get("body")
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            inner_total = self._implied_do_value_count(body)
            return iters * inner_total
        elif isinstance(body, list):
            return iters * len(body)
        else:
            return iters

    def _data_value_c_type(self, values: list) -> str:
        """Determine C++ array element type for a list of DATA values."""
        for val in values:
            if isinstance(val, dict):
                lt = val.get("lit_type", "")
                if lt == "INTEGER":
                    return "f2c_integer"
                elif lt in ("REAL", "DOUBLE"):
                    return self._c_type("REAL")
                elif lt == "COMPLEX":
                    return "f2c_dcomplex"
                elif lt == "CHARACTER":
                    # For multi-character strings, use const char* (array elements
                    # become const char* via static const). Single char → char.
                    raw_val = str(val.get("value", ""))
                    if raw_val.startswith("'") and raw_val.endswith("'"):
                        inner = raw_val[1:-1]
                        inner_len = len(inner)
                    else:
                        inner_len = len(raw_val)
                    if inner_len == 1:
                        return "char"
                    return "char*"
                elif lt == "LOGICAL":
                    return "f2c_logical"
        return "f2c_integer"

    def _get_data_implied_do_leaf_items(self, ido: dict) -> list:
        """Extract the leaf body items from a (possibly nested) ImpliedDo.

        Walks down nested ImpliedDo nodes until finding the innermost body,
        which may be a single node or a list of nodes.
        Returns a list of leaf items (single items wrapped in a list).
        """
        body = ido.get("body")
        if isinstance(body, list):
            return body
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            return self._get_data_implied_do_leaf_items(body)
        return [body]

    def _emit_data_nested_implied_do(self, ido: dict, values: list):
        """Emit nested for loops for a nested ImpliedDo DATA target.

        Handles cases like:  data ((nums(i,j),j=1,3),i=1,2) /1,2,3,4,5,6/
        Also handles multi-item leaf body: ((nums(i,j), s2s(i,j), i=1,2), j=1,2)
        Generates nested for-loops with a counter indexing into the values array.
        """
        # Check if leaf body has multiple items (mixed types possible)
        leaf_items = self._get_data_implied_do_leaf_items(ido)
        is_multi = len(leaf_items) > 1

        if is_multi:
            # Multiple leaf items per iteration — values may be mixed types,
            # so build separate typed arrays per body-item position.
            num_items = len(leaf_items)
            item_values = [[] for _ in range(num_items)]
            for i, val in enumerate(values):
                item_values[i % num_items].append(val)

            self._emit("// DATA nested implied-DO")
            self._emit("{")
            self.indent_level += 1
            for idx, iv in enumerate(item_values):
                if not iv:
                    continue
                c_type = self._data_value_c_type(iv)
                val_strs = [self._expr_str(v) for v in iv]
                n = len(iv)
                self._emit(f"static const {c_type} _di_vals_{idx}[{n}] = {{{', '.join(val_strs)}}};")
            self._emit(f"f2c_integer _di_idx = 0;")
            self._emit_data_nested_implied_do_loop_multi(ido, "_di_idx")
            self.indent_level -= 1
            self._emit("}")
            return

        # Single body item — all values share one type
        c_type = self._data_value_c_type(values)
        val_strs = [self._expr_str(v) for v in values]
        val_list = ", ".join(val_strs)
        n = len(values)

        self._emit("// DATA nested implied-DO")
        self._emit("{")
        self.indent_level += 1
        self._emit(f"static const {c_type} _di_vals[{n}] = {{{val_list}}};")
        self._emit(f"f2c_integer _di_idx = 0;")
        self._emit_data_nested_implied_do_loop(ido, "_di_vals", "_di_idx")
        self.indent_level -= 1
        self._emit("}")

    def _emit_data_nested_implied_do_loop(self, ido: dict, val_arr: str,
                                           counter: str):
        """Recursively emit for loops for a (possibly nested) ImpliedDo.

        When the body is itself an ImpliedDo, recurses to emit an inner loop.
        Otherwise emits the leaf assignment, reading from val_arr[counter].
        """
        body = ido.get("body")
        var = ido.get("var", "i")
        start = self._expr_str(ido.get("start"))
        end = self._expr_str(ido.get("end"))
        step = ido.get("step")
        step_str = self._expr_str(step) if step is not None else "1"

        self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += {step_str}) {{")
        self.indent_level += 1

        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            self._emit_data_nested_implied_do_loop(body, val_arr, counter)
        else:
            body_str = self._expr_str(body)
            self._emit(f"{body_str} = {val_arr}[{counter}];")
            self._emit(f"{counter}++;")

        self.indent_level -= 1
        self._emit("}")

    def _emit_data_nested_implied_do_loop_multi(self, ido: dict, counter: str):
        """Recursively emit for loops for nested ImpliedDo with multi-item leaf.

        At the leaf level, the body is a list of items; each item gets a
        value from its corresponding typed array (_di_vals_0, _di_vals_1, ...),
        all sharing the same counter. The counter is advanced once per iteration.
        """
        body = ido.get("body")
        var = ido.get("var", "i")
        start = self._expr_str(ido.get("start"))
        end = self._expr_str(ido.get("end"))
        step = ido.get("step")
        step_str = self._expr_str(step) if step is not None else "1"

        self._emit(f"for (f2c_integer {var} = {start}; {var} <= {end}; {var} += {step_str}) {{")
        self.indent_level += 1

        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            self._emit_data_nested_implied_do_loop_multi(body, counter)
        else:
            # Leaf: body may be a list of items, or a single item
            leaf_items = body if isinstance(body, list) else [body]
            for idx, item in enumerate(leaf_items):
                item_str = self._expr_str(item)
                self._emit(f"{item_str} = _di_vals_{idx}[{counter}];")
            self._emit(f"{counter}++;")

        self.indent_level -= 1
        self._emit("}")

    def _emit_allocate(self, stmt: dict):
        """Emit ALLOCATE statement."""
        stat_var = stmt.get("stat_var", "")
        for alloc in stmt.get("allocations", []):
            var_name = alloc.get("name", "").lower().replace("%", ".")
            shape = alloc.get("shape", [])
            if shape:
                size_exprs = [self._expr_str(s) for s in shape]
                # Pass individual dimensions for multi-D arrays
                if len(size_exprs) == 1:
                    dim_args = size_exprs[0]
                else:
                    dim_args = ", ".join(size_exprs)
                if stat_var:
                    self._emit(f"{_safe_ident(stat_var)} = {var_name}.resize({dim_args});")
                else:
                    self._emit(f"{var_name}.resize({dim_args});")
            else:
                if stat_var:
                    self._emit(f"{_safe_ident(stat_var)} = {var_name}.resize(1);")
                else:
                    self._emit(f"{var_name}.resize(1);")

    def _emit_deallocate(self, stmt: dict):
        """Emit DEALLOCATE statement."""
        for alloc_name_raw in stmt.get("allocations", []):
            aname = alloc_name_raw.lower() if isinstance(alloc_name_raw, str) else ""
            if aname:
                cpp_name = aname.replace("%", ".")
                # Use deallocate() for struct member accesses (ptr_array), clear() for others
                if "%" in alloc_name_raw:
                    self._emit(f"{cpp_name}.deallocate();")
                else:
                    self._emit(f"{cpp_name}.clear();")
                    self._emit(f"{cpp_name}.shrink_to_fit();")

    def _emit_assignment(self, stmt: dict):
        target = stmt.get("target", {})
        value = stmt.get("value", {})
        tgt_str = self._expr_str(target)

        # Character substring assignment: str(lo:hi) = expr
        if (isinstance(target, dict) and target.get("__type__") == "ArrayRef"
                and target.get("name", "").lower() in getattr(self, "_char_vars", set())):
            indices = target.get("indices", [])
            if indices and isinstance(indices[0], list) and len(indices[0]) >= 2:
                raw_name = target.get("name", "").lower()
                name = _safe_ident(raw_name)
                lo = self._expr_str(indices[0][0])
                hi = self._expr_str(indices[0][1])
                # Check if the target is the current function's result variable
                _cur_func = self.current_function.lower() if self.current_function else ""
                _is_func_result = (raw_name == _cur_func
                                   or (getattr(self, 'current_result_name', '')
                                       and raw_name == self.current_result_name.lower()))
                if _is_func_result:
                    _ret_c_type = self._func_ret_types.get(raw_name, "")
                    if _ret_c_type == "char":
                        # CHARACTER*1: result is char, substring(1:1) = whole result
                        if isinstance(value, dict) and value.get("lit_type") == "CHARACTER":
                            raw = str(value.get("value", ""))
                            if raw.startswith("'") and raw.endswith("'"):
                                inner = raw[1:-1]
                                inner = inner.replace("''", "'")
                                inner = inner.replace("\\", "\\\\")
                                inner = inner.replace('"', '\\"')
                                self._emit(f'_result_val = \'{inner}\';')
                                return
                        val_str = self._expr_str(value)
                        self._emit(f'_result_val = {val_str};')
                        return
                    else:
                        # f2c_string<N>: use write_substr on _result_val
                        if isinstance(value, dict) and value.get("lit_type") == "CHARACTER":
                            raw = str(value.get("value", ""))
                            if raw.startswith("'") and raw.endswith("'"):
                                inner = raw[1:-1]
                                inner = inner.replace("''", "'")
                                inner = inner.replace("\\", "\\\\")
                                inner = inner.replace('"', '\\"')
                                self._emit(f'_result_val.write_substr({lo}, {hi}, "{inner}", {len(inner)});')
                                return
                        val_str = self._expr_str(value)
                        self._emit(f'_result_val.write_substr({lo}, {hi}, {val_str});')
                        return
                # Pointer vars (void* array params) need -> instead of .
                accessor = "->" if name in getattr(self, "_ptr_vars", set()) else "."
                if isinstance(value, dict) and value.get("lit_type") == "CHARACTER":
                    raw = str(value.get("value", ""))
                    if raw.startswith("'") and raw.endswith("'"):
                        inner = raw[1:-1]
                        inner = inner.replace("''", "'")
                        inner = inner.replace("\\", "\\\\")
                        inner = inner.replace('"', '\\"')
                        self._emit(f'{name}{accessor}write_substr({lo}, {hi}, "{inner}", {len(inner)});')
                        return
                # RHS is an expression (variable, function call, etc.)
                val_str = self._expr_str(value)
                self._emit(f'{name}{accessor}write_substr({lo}, {hi}, {val_str});')
                return

        # Array slice assignment: target has range indices like a(1:3) = expr
        # Generate a loop nest to expand the slice
        if (isinstance(target, dict) and target.get("__type__") == "ArrayRef"
                and not target.get("name", "").lower() in getattr(self, "_char_vars", set())):
            tgt_indices = target.get("indices", [])
            # A range entry is a list [lo, hi] where hi != null (explicit range like 1:3)
            # OR both lo==null and hi==null (bare colon ':' meaning all elements).
            tgt_ranges = [(i, idx) for i, idx in enumerate(tgt_indices)
                          if isinstance(idx, list) and len(idx) == 2 and (idx[1] is not None or idx[0] is None)]
            # Also handle implicit trailing dimensions:
            # For m1(1,:) the AST has indices=[[Literal(1), null]] (1 entry for 2D array).
            # The [1, null] means "dim 0 = 1 (scalar)" with dim 1 implied as all.
            # Compute how many trailing dims are implied.
            tgt_name = target.get("name", "").lower()
            dims = self._get_var_dim(tgt_name)
            implied_dims = len(dims) - len(tgt_indices) if dims else 0
            has_implied_all = implied_dims > 0
            if tgt_ranges or has_implied_all:
                tgt_name = target.get("name", "").lower()
                # ArrayConstructor value with range target: emit bulk copy directly
                if isinstance(value, dict) and value.get("__type__") == "ArrayConstructor":
                    vals = value.get("values", [])
                    items = ", ".join(self._expr_str(v) for v in vals)
                    total = len(vals)
                    safe_name = _safe_ident(tgt_name)
                    dims = self._get_var_dim(tgt_name)
                    # Compute starting offset and stride for column-major array slice.
                    # For a target like m1(1,:) with 2x3 array:
                    #   dim 0 fixed at 1 → offset contribution: (1-1) = 0
                    #   dim 1 is range   → offset: (1-1)*num_rows = 0, stride = num_rows = 2
                    #   Result: write 3 elements at offsets 0, 2, 4 = m1(1,1), m1(1,2), m1(1,3)
                    offset_parts = []
                    dim_stride = 1
                    range_stride = 1
                    num_explicit = len(tgt_indices)
                    for dim_idx, idx in enumerate(tgt_indices):
                        lb = self._dim_lower_bound(dim_idx, tgt_name)
                        is_range = isinstance(idx, list) and len(idx) == 2 and (idx[1] is not None or idx[0] is None)
                        if is_range:
                            lo_val = idx[0]
                            lo = self._expr_str(lo_val) if lo_val is not None else str(lb)
                            if dim_stride != 1:
                                offset_parts.append(f"({lo} - {lb}) * {dim_stride}")
                            else:
                                offset_parts.append(f"({lo} - {lb})")
                            if range_stride == 1:
                                range_stride = dim_stride
                        else:
                            idx_str = self._expr_str(idx[0]) if (isinstance(idx, list) and len(idx) == 2) else self._expr_str(idx)
                            if dim_stride != 1:
                                offset_parts.append(f"({idx_str} - {lb}) * {dim_stride}")
                            else:
                                offset_parts.append(f"({idx_str} - {lb})")
                        # Advance dim_stride for the next dimension
                        if dims and dim_idx < len(dims):
                            dim_sz_str = self._array_dim_size(dims[dim_idx], safe_name)
                            try:
                                dim_stride *= int(dim_sz_str)
                            except (ValueError, TypeError):
                                dim_stride *= total
                    # Handle implied trailing dimensions (all ':')
                    if has_implied_all:
                        for ei in range(num_explicit, len(dims)):
                            lb = self._dim_lower_bound(ei, tgt_name)
                            offset_parts.append(f"({lb} - {lb}) * {dim_stride}" if dim_stride != 1 else f"({lb} - {lb})")
                            if range_stride == 1:
                                range_stride = dim_stride
                            if dims and ei < len(dims):
                                dim_sz_str = self._array_dim_size(dims[ei], safe_name)
                                try:
                                    dim_stride *= int(dim_sz_str)
                                except (ValueError, TypeError):
                                    dim_stride *= total
                    start_idx = " + ".join(offset_parts) if offset_parts else "0"
                    elem_type = self._local_var_types.get(tgt_name, self._get_implicit_type({"body": []}, tgt_name))
                    # Extract scalar type for arr/arr_view targets
                    _et_str = str(elem_type)
                    if _et_str.startswith("f2c::arr<") or _et_str.startswith("f2c::arr<"):
                        _scalar_type = self._arr_element_type(_et_str)
                    else:
                        _scalar_type = _et_str
                    if total > 1 and range_stride > 1:
                        # Strided write: detect row access on 2D f2c::arr
                        # Row case: dim 0 is fixed (scalar), dim 1+ is range (explicit or implied).
                        _needs_row_col = False
                        _row_idx = None
                        _is_row = False
                        if "arr<" in self._local_var_types.get(tgt_name, "") and dims and len(dims) == 2:
                            # Check if dim 0 is scalar and dim 1 is range (explicit or implied)
                            if len(tgt_ranges) == 1 and tgt_ranges[0][0] == 1:
                                # Explicit second-dim range, first dim is scalar
                                for _di, _ix in enumerate(tgt_indices):
                                    if _di == 0:
                                        if not isinstance(_ix, list):
                                            _row_idx = self._expr_str(_ix)
                                        elif isinstance(_ix, list) and len(_ix) == 2 and _ix[1] is None:
                                            _row_idx = self._expr_str(_ix[0])
                                        break
                                if _row_idx:
                                    _lb0 = self._dim_lower_bound(0, tgt_name)
                                    _row_idx = _row_idx if _lb0 == 1 else f"({_row_idx} + 1 - {_lb0})"
                                    _needs_row_col = True
                                    _is_row = True
                            elif has_implied_all and len(tgt_indices) == 1:
                                # Implicit second-dim range (m1(1,:) style)
                                _ix0 = tgt_indices[0]
                                if not isinstance(_ix0, list):
                                    _row_idx = self._expr_str(_ix0)
                                elif isinstance(_ix0, list) and len(_ix0) == 2 and _ix0[1] is None:
                                    _row_idx = self._expr_str(_ix0[0])
                                if _row_idx:
                                    _lb0 = self._dim_lower_bound(0, tgt_name)
                                    _row_idx = _row_idx if _lb0 == 1 else f"({_row_idx} + 1 - {_lb0})"
                                    _needs_row_col = True
                                    _is_row = True
                        if _needs_row_col and _is_row:
                            self._emit(f"{safe_name}.row({_row_idx}) = {{{items}}};")
                        else:
                            self._emit(f"{{ {_scalar_type} const _f2c_tmp[] = {{{items}}}; for (int _si = 0; _si < {total}; ++_si) {{ {safe_name}[{start_idx} + _si * {range_stride}] = _f2c_tmp[_si]; }} }}")
                    else:
                        # Contiguous write.
                        # Check if target is f2c::arr and range covers the whole array,
                        # in which case direct arr = {...} is cleaner than arr_view proxy.
                        # Also detect column access on 2D: m2(:,1) where range is first dim.
                        _needs_col = False
                        _col_idx = None
                        if "arr<" in self._local_var_types.get(tgt_name, "") and len(tgt_ranges) == 1:
                            _range_dim = tgt_ranges[0][0]
                            for _di, _ix in enumerate(tgt_indices):
                                if _di != _range_dim:
                                    if not isinstance(_ix, list):
                                        _col_idx = self._expr_str(_ix)
                                    elif isinstance(_ix, list) and len(_ix) == 2 and _ix[1] is None and _ix[0] is not None:
                                        _col_idx = self._expr_str(_ix[0])
                                    if _col_idx:
                                        _lb = self._dim_lower_bound(_di, tgt_name)
                                        _col_idx = _col_idx if _lb == 1 else f"({_col_idx} + 1 - {_lb})"
                                        _needs_col = (_range_dim == 0)  # range on first dim = column access
                                        break
                        if _needs_col and _col_idx is not None:
                            self._emit(f"{safe_name}.col({_col_idx}) = {{{items}}};")
                            return
                        _is_full_arr = False
                        if _et_str.startswith("f2c::arr<"):
                            try:
                                _tdims = self._get_var_dim(tgt_name)
                                _arr_tot = self._compute_total_size(_tdims)
                                # Check if start offset is zero: first range starts at lower bound
                                # Check if start offset is zero: first range starts at lower bound
                                _starts_at_lb = True
                                for dim_idx, idx in enumerate(tgt_indices):
                                    lb = self._dim_lower_bound(dim_idx, tgt_name)
                                    is_range = isinstance(idx, list) and len(idx) == 2 and (idx[1] is not None or idx[0] is None)
                                    if is_range:
                                        lo_val = idx[0]
                                        if lo_val is not None:
                                            # Extract literal integer value from dict
                                            _lo_int = None
                                            if isinstance(lo_val, dict) and lo_val.get("__type__") == "Literal":
                                                try: _lo_int = int(str(lo_val.get("value", 0)))
                                                except (ValueError, TypeError):
                                                    self._diagnostics.append(f"array subscript: cannot convert literal '{lo_val}' to int")
                                            elif isinstance(lo_val, (int, str)):
                                                try: _lo_int = int(str(lo_val))
                                                except (ValueError, TypeError):
                                                    self._diagnostics.append(f"array subscript: cannot convert '{lo_val}' to int")
                                            if _lo_int is not None and _lo_int != lb:
                                                _starts_at_lb = False
                                        break
                                    else:
                                        # Scalar index at this dim means partial coverage
                                        _starts_at_lb = False
                                        break
                                if _starts_at_lb and _arr_tot == total:
                                    _is_full_arr = True
                            except (ValueError, TypeError, SyntaxError):
                                self._diagnostics.append(f"array assignment: cannot compute total size for '{tgt_name}'")
                        if _is_full_arr:
                            self._emit(f"{safe_name} = {{{items}}};")
                        else:
                            self._emit(f"{{ f2c::arr<{_scalar_type}>(&{safe_name}[{start_idx}], {{{total}}}) = {{{items}}}; }}")
                    return

                # Build loop variables: one per range dimension
                loop_vars = []  # list of (var_name, lo_str, hi_str)
                for dim_idx, (lo, hi) in tgt_ranges:
                    var = f"_s{len(loop_vars)}"
                    lo_str = self._expr_str(lo)
                    hi_str = self._expr_str(hi)
                    loop_vars.append((var, lo_str, hi_str))

                # Recursively replace range indices with loop variable identifiers
                def _replace_ranges(node, lvars):
                    if not isinstance(node, dict):
                        return node
                    node = dict(node)
                    ntype = node.get("__type__", "")
                    if ntype == "ArrayRef":
                        indices = list(node.get("indices", []))
                        vi = 0
                        new_indices = []
                        for idx in indices:
                            if isinstance(idx, list) and len(idx) >= 2:
                                if vi < len(lvars):
                                    new_indices.append({"__type__": "Identifier", "name": lvars[vi][0]})
                                else:
                                    new_indices.append(idx[0])  # fallback to lower bound
                                vi += 1
                            else:
                                new_indices.append(idx)
                        node["indices"] = new_indices
                    for key, val in list(node.items()):
                        if isinstance(val, dict):
                            node[key] = _replace_ranges(val, lvars)
                        elif isinstance(val, list):
                            node[key] = [_replace_ranges(v, lvars) if isinstance(v, (dict, list)) else v for v in val]
                    return node

                # Emit loop nest
                for var, lo, hi in loop_vars:
                    self._emit(f"for (f2c_integer {var} = {lo}; {var} <= {hi}; ++{var}) {{")
                    self.indent_level += 1

                # Emit assignment body with ranges replaced by loop variables
                new_target = _replace_ranges(target, loop_vars)
                new_value = _replace_ranges(value, loop_vars)
                tgt_str = self._expr_str(new_target)
                val_str = self._expr_str(new_value)
                self._emit(f"{tgt_str} = {val_str};")

                # Close loops
                for _ in loop_vars:
                    self.indent_level -= 1
                    self._emit("}")
                return

        # Fortran ASSIGN statement: generate runtime label assignment.
        # ASSIGN sets a separate label value for assigned GOTO. Under ifort -i8
        # it also modifies the integer variable — ifort -i8 stores label // 5
        # (e.g., assign 10 → integer 2).  Under ifort -i4, the integer variable
        # retains its prior value from regular assignments.
        # gfortran stores the label address (unmatchable), so we leave the
        # integer variable untouched for both generators and only match ifort's
        # encoding when using -i8.
        if stmt.get("is_assign_stmt"):
            tgt_name = target.get("name", "") if isinstance(target, dict) else ""
            lbl_val = value.get("value", 0) if isinstance(value, dict) else 0
            if tgt_name:
                self._emit(f"_f2c_assign_{tgt_name.lower()} = {lbl_val};")
                # ifort -i8: also set the integer variable to match its encoding
                if self.int_width == 8 and "gfortran" not in self.fortran_compiler:
                    self._emit(f"{tgt_name.lower()} = {lbl_val // 5};")
            return

        # Detect statement function definition: target is ArrayRef with all-Identifier indices
        # and no declared dimension for the name
        if (isinstance(target, dict) and target.get("__type__") == "ArrayRef"
                and not self._get_var_dim(target.get("name", "").lower())):
            indices = target.get("indices", [])
            if indices and all(isinstance(i, dict) and i.get("__type__") == "Identifier" for i in indices):
                sf_name = target.get("name", "").lower()
                sf_params = [i.get("name", "").lower() for i in indices]
                self._stmt_funcs[sf_name] = (sf_params, value)
                # Emit a C++ lambda for the statement function
                val_str = self._expr_str(value)
                # Determine types via standard Fortran implicit typing (first letter),
                # but check if parameter names match declared variables in scope.
                def _sf_type(n: str) -> str:
                    first = n[0].lower() if n else ''
                    # Check declared local variables for explicit type
                    declared_type = self._local_var_types.get(n.lower(), "")
                    if declared_type:
                        return declared_type
                    # Also check _sf_type_map (pre-computed from body declarations)
                    sf_type = getattr(self, '_sf_type_map', {}).get(n.lower(), "")
                    if sf_type:
                        return sf_type
                    return self._c_type("INTEGER") if first in 'ijklmn' else self._c_type("REAL")
                ret_type = _sf_type(sf_name)
                param_list = ", ".join(f"{_sf_type(p)} {p}" for p in sf_params)
                self._emit(f"auto {_safe_ident(sf_name)} = [&]({param_list}) -> {ret_type} {{")
                self.indent_level += 1
                self._emit(f"return {val_str};")
                self.indent_level -= 1
                self._emit("};")
                return  # Skip code generation, statement function emitted as lambda

        # Check for assignment overloading: ASSIGNMENT(=) in interface_map
        # Apply when the target is a derived-type variable and the RHS is a
        # scalar (Literal or Identifier of a non-struct type).  Struct
        # constructors (v1 = vec2d(...)) and struct-typed RHS handle via
        # default C++ copy assignment.
        interface_map = getattr(self, '_interface_map', {})
        iface_assign_key = "ASSIGNMENT(=)"
        if iface_assign_key in interface_map:
            tgt_ntype = target.get("__type__") if isinstance(target, dict) else ""
            if tgt_ntype == "Identifier":
                tgt_name = target.get("name", "").lower()
                tgt_type = getattr(self, '_local_var_types', {}).get(tgt_name, "")
                derived_names = getattr(self, '_derived_type_names', set())
                if tgt_type in derived_names:
                    # Only apply when RHS is a Literal or scalar Identifier
                    val_ntype = value.get("__type__") if isinstance(value, dict) else ""
                    _should_overload = False
                    if val_ntype == "Literal":
                        _should_overload = True
                    elif val_ntype == "Identifier":
                        val_name = value.get("name", "").lower()
                        val_type = getattr(self, '_local_var_types', {}).get(val_name, "")
                        if val_type not in derived_names:
                            _should_overload = True
                    if _should_overload:
                        procs = interface_map[iface_assign_key]
                        if procs:
                            proc = procs[0].lower()
                            abi_name = self._abi_name(proc)
                            # LHS: pass address of original variable directly (no temp copy)
                            tgt_name_lower = target.get("name", "").lower()
                            tgt_safe = _safe_ident(tgt_name_lower) if tgt_name_lower else ""
                            # RHS: use temp for ABI-compatible void* argument
                            val_decl, val_addr = self._get_arg_temp_decl(value)
                            if val_decl:
                                self._emit(val_decl)
                            self._emit(f"{abi_name}(&{tgt_safe}, {val_addr});")
                            return

        # If assigning to the current function name or result variable, use _result_val
        # (unless the result is an array — then use the pointer variable directly)
        _func_lower = self.current_function.lower() if self.current_function else ""
        _skip_result = not (self._func_ret_types.get(_func_lower, "") and
                           _func_lower in self._array_return_funcs)
        _is_func_result: bool = False
        if (isinstance(target, dict) and target.get("__type__") == "Identifier"
                and (target.get("name", "").lower() == self.current_function
                     or (self.current_result_name
                         and target.get("name", "").lower() == self.current_result_name))):
            _is_func_result = True
            if _func_lower in self._array_return_funcs:
                # Array result: use the result pointer variable directly
                pass  # tgt_str remains as the result variable name (the pointer)
            elif self._is_char_star_return:
                # CHARACTER*(*) result: write directly to _ret buffer
                tgt_str = "_ret"
            else:
                tgt_str = "_result_val"
        val_str = self._expr_str(value)
        tgt_name = target.get("name", "") if isinstance(target, dict) else ""
        tgt_key = tgt_name.lower()

        # COMPLEX literal type must match the target variable type.
        # A plain (re, im) literal defaults to f2c_complex (float components),
        # but when assigned to an f2c_dcomplex target it should be f2c_dcomplex.
        if (isinstance(value, dict) and value.get("lit_type") == "COMPLEX"
                and tgt_key and "f2c_dcomplex" in self._local_var_types.get(tgt_key, "")):
            val_str = val_str.replace("f2c_complex{", "f2c_dcomplex{", 1)

        # HOLLERITH to integer target: emit integer literal directly (bit-preserving)
        if (isinstance(value, dict) and value.get("lit_type") == "HOLLERITH"
                and tgt_key):
            tgt_ctype = self._local_var_types.get(tgt_key, "")
            if tgt_ctype and "integer" in tgt_ctype.lower():
                h_str = str(value.get("value", "0"))
                int_size = self._hollerith_int_size(tgt_ctype)
                val_str = CppGenerator._hollerith_to_f2c_call(h_str, int_size, tgt_ctype)

        # CHARACTER literal to integer target: pack chars into little-endian integer
        if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
                and tgt_key):
            tgt_ctype = self._local_var_types.get(tgt_key, "")
            if tgt_ctype and "integer" in tgt_ctype.lower():
                raw = str(value.get("value", ""))
                if raw.startswith("'") and raw.endswith("'"):
                    inner = raw[1:-1]
                    inner = inner.replace("''", "'")
                    int_size = self.int_width
                    chars = inner[:int_size].ljust(int_size, ' ')
                    val = 0
                    for i in range(int_size):
                        val |= ord(chars[i]) << (i * 8)
                    val_str = str(val)

        # CHARACTER literal to real target: use hollerith_to_real
        if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
                and tgt_key):
            tgt_ctype = self._local_var_types.get(tgt_key, "")
            if tgt_ctype and ("real" in tgt_ctype.lower() or "double" in tgt_ctype.lower()):
                raw = str(value.get("value", ""))
                inner = ""
                if raw.startswith("'") and raw.endswith("'"):
                    inner = raw[1:-1]
                    inner = inner.replace("''", "'")
                elif raw.startswith('"') and raw.endswith('"'):
                    inner = raw[1:-1]
                    inner = inner.replace('""', '"')
                if inner:
                    escaped = inner.replace('\\', '\\\\').replace('"', '\\"')
                    val_str = f'f2c::hollerith<f2c_real>("{escaped}")'

        # Handle ArrayConstructor: name = {val1, val2, ...}
        if isinstance(value, dict) and value.get("__type__") == "ArrayConstructor":
            vals = value.get("values", [])
            # Check if any value contains ImpliedDo — need runtime loop expansion
            has_implied_do = any(
                isinstance(v, dict) and v.get("__type__") == "ImpliedDo" for v in vals
            )
            if has_implied_do:
                self._emit_array_constructor_implied_do(vals, tgt_str, tgt_key)
                return
            items = ", ".join(self._expr_str(v) for v in vals)
            # If target is still pending merge-decl (not yet emitted), merge with declaration
            if tgt_key in self._pending_merge_decls:
                ctype = self._pending_merge_decls.pop(tgt_key)
                self._emit(f"{ctype} {tgt_str} = {{{items}}};")
                self._emitted_vars.add(tgt_key)
            else:
                # Already declared C array / vector — use temp array + copy
                dims = self._get_var_dim(tgt_key)
                # Check if target has deferred-shape dims on a non-pointer std::vector
                # (allocatable or deferred-shape, but NOT a POINTER array)
                # → use initializer_list assignment; f2c::arr::operator=
                # handles resize for owning (allocatable) arrays
                if (tgt_key and tgt_key not in self._pointer_vars
                    and any(
                        isinstance(d, list) and len(d) == 1 and d[0] == ":"
                        for d in dims
                    )):
                    self._emit(f"{tgt_str} = {{{items}}};")
                    return
                total = 1
                param_vals = getattr(self, '_param_values', {})
                for d in dims:
                    if isinstance(d, list) and len(d) > 0:
                        if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                            lo = self._resolve_dim_bound(d[0], param_vals)
                            hi = self._resolve_dim_bound(d[1], param_vals)
                            if lo[0] and hi[0]:
                                sz = hi[1] - lo[1] + 1
                            else:
                                sz = 1
                        elif d[0] == ":":
                            sz = 1  # deferred shape; will use actual value count
                        else:
                            resolved = self._resolve_dim_bound(d[0], param_vals)
                            sz = resolved[1] if resolved[0] else 1
                        total *= sz
                # For deferred-shape (vector) targets, use the actual value count
                if total <= 1 and len(vals) > 1:
                    total = len(vals)
                if total > 0:
                    flats = "[0]"
                    # Determine element type from target or value literals
                    if tgt_key:
                        elem_type = self._local_var_types.get(tgt_key, self._get_implicit_type({"body": []}, tgt_key))
                    else:
                        # For MemberAccess or other complex targets, infer from value lit_type
                        val_lit_type = None
                        for v in vals:
                            if isinstance(v, dict):
                                vt = v.get("lit_type", "")
                                if vt:
                                    val_lit_type = vt
                                    break
                        if val_lit_type and val_lit_type in ("INTEGER", "REAL", "LOGICAL", "COMPLEX"):
                            elem_type = self._c_type(val_lit_type)
                        else:
                            elem_type = self._c_type("REAL")  # safe default
                    # For arr_view targets, use direct initializer_list assignment
                    if tgt_key and tgt_key in self._common_var_names:
                        self._emit(f"{tgt_str} = {{{items}}};")
                    elif tgt_key and ("arr<" in str(self._local_var_types.get(tgt_key, "")) or "arr_view" in str(self._local_var_types.get(tgt_key, ""))):
                        self._emit(f"{tgt_str} = {{{items}}};")
                    else:
                        _et = str(elem_type)
                        _sc = self._arr_element_type(_et)
                        self._emit(f"{{ f2c::arr<{_sc}>(&{tgt_str}{flats}, {{{total}}}) = {{{items}}}; }}")
                else:
                    self._emit(f"{tgt_str} = {{{items}}};")
            return

        # Merge first-use implicit declaration with assignment value
        if tgt_key in self._pending_merge_decls:
            ctype = self._pending_merge_decls.pop(tgt_key)
            if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
                and isinstance(target, dict) and target.get("__type__") == "Identifier"
                and not target.get("indices")):
                raw = str(value.get("value", ""))
                if raw.startswith("'") and raw.endswith("'") and len(raw) == 3:
                    self._emit(f"{ctype} {_safe_ident(tgt_key)} = '{raw[1]}';")
                    self._emitted_vars.add(tgt_key)
                    return
            self._emit(f"{ctype} {_safe_ident(tgt_key)} = {val_str};")
            self._emitted_vars.add(tgt_key)
            return

        # Handle scalar-to-array assignment: arr = scalar (Fortran: set all elements)
        # Skip for std::vector variables (allocatable arrays)
        if (isinstance(target, dict) and target.get("__type__") == "Identifier"
                and not target.get("indices")):
            # Special case: RESHAPE intrinsic with ArrayConstructor first arg
            if (isinstance(value, dict) and value.get("__type__") == "FunctionCall"
                    and value.get("name", "").lower() == "reshape"):
                args = value.get("args", [])
                if args and isinstance(args[0], dict) and args[0].get("__type__") == "ArrayConstructor":
                    vals = args[0].get("values", [])
                    items = ", ".join(self._expr_str(v) for v in vals)
                    dims = self._get_var_dim(tgt_key)
                    total = 0
                    for d in dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                                sz = int(d[1]) - int(d[0]) + 1
                                total = total * sz if total else sz
                            elif isinstance(d[0], (str, int)) and str(d[0]) != "*":
                                try:
                                    sz = int(str(d[0]))
                                    total = total * sz if total else sz
                                except ValueError:
                                    total = 0
                    if total == 0:
                        total = len(vals)
                    elem_type = self._local_var_types.get(tgt_key, "f2c_integer")
                    _et2 = str(elem_type)
                    _sc2 = self._arr_element_type(_et2)
                    self._emit(f"{{ f2c::arr<{_sc2}>(&{tgt_str}[0], {{{total}}}) = {{{items}}}; }}")
                    return
            dims = self._get_var_dim(tgt_key)
            # Check if allocatable (deferred-shape dim with ":")
            is_allocatable_var = False
            if dims:
                for d in dims:
                    if isinstance(d, list) and len(d) == 1 and d[0] == ":":
                        is_allocatable_var = True
                        break
            if dims and not is_allocatable_var:
                # Compute total element count as string expression (handles symbolic dims)
                flats = "[0]"
                total_parts = []
                for d in dims:
                    if isinstance(d, list) and len(d) > 0:
                        if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                            sz = int(d[1]) - int(d[0]) + 1
                            total_parts.append(str(sz))
                        elif d[0] == ":":
                            total_parts.append("1")  # placeholder for deferred-shape
                        else:
                            val = d[0]
                            if isinstance(val, int):
                                total_parts.append(str(val))
                            elif isinstance(val, str) and str(val).lstrip('-').isdigit():
                                total_parts.append(str(int(val)))
                            else:
                                total_parts.append(str(val).lower())
                total_expr = " * ".join(total_parts) if total_parts else "1"
                total = total_expr
                _tgt_type = self._local_var_types.get(tgt_key, "")
                _is_arr_target = "arr<" in _tgt_type and "arr_view" not in _tgt_type
                _is_arr_view_target = tgt_key in getattr(self, '_arr_view_param_names', set())
                # Check if value is also an array variable → array copy
                val_name = value.get("name", "") if isinstance(value, dict) else ""
                val_dims = self._get_var_dim(val_name.lower()) if val_name else []
                _val_type = self._local_var_types.get(val_name.lower(), "") if val_name else ""
                _is_arr_val = "arr<" in _val_type and "arr_view" not in _val_type
                if val_dims:
                    if _is_arr_target and _is_arr_val and not _is_arr_view_target:
                        # arr-to-arr copy (owning → owning): use operator=
                        self._emit(f"{tgt_str} = {val_str};")
                        return
                    # Non-arr array copy: use std::copy
                    val_flats = "[0]"
                    self._emit(f"std::copy(&{val_str}{val_flats}, &{val_str}{val_flats} + {total_expr}, &{tgt_str}{flats});")
                    return
                elif _is_arr_target and isinstance(value, dict) and value.get("__type__") == "Literal":
                    # Scalar literal to arr: use operator=
                    self._emit(f"{tgt_str} = {val_str};")
                    return
                elif _is_arr_target and isinstance(value, dict) and value.get("__type__") == "Identifier" and not val_dims and not _val_type.startswith("f2c::arr"):
                    # Scalar identifier (non-arr) to arr: use operator=
                    self._emit(f"{tgt_str} = {val_str};")
                    return
                elif val_str:
                    # Check if the value expression involves array identifiers
                    # Only trigger arr_view wrapper for BinaryOp (array arithmetic),
                    # not for FunctionCall (intrinsics handle arr1d natively).
                    if isinstance(value, dict) and value.get("__type__") == "BinaryOp":
                        # Collect unique array variable names referenced in the value tree
                        arr_vars = set()
                        def _collect_arr_ids(n):
                            if isinstance(n, dict):
                                if n.get("__type__") == "Identifier":
                                    nm = n.get("name", "").lower()
                                    if self._get_var_dim(nm):
                                        arr_vars.add(nm)
                                for v in n.values():
                                    if isinstance(v, (dict, list)):
                                        _collect_arr_ids(v)
                            elif isinstance(n, list):
                                for v in n:
                                    _collect_arr_ids(v)
                        _collect_arr_ids(value)
                        if arr_vars:
                            # Check if ALL array variables in the expression are
                            # f2c::arr types (not raw C arrays or pointers).
                            # With unified arr, we can pass them directly — wrapper
                            # variables are only needed for non-arr array types.
                            _all_are_arr = True
                            for vn in arr_vars:
                                _vt = self._local_var_types.get(vn, "")
                                if "arr<" not in _vt and "arr_view" not in _vt and "col_arr" not in _vt:
                                    _all_are_arr = False
                                    break
                            if _all_are_arr:
                                # Direct assignment — operators use Eigen::Map internally
                                self._emit(f"{tgt_str} = ({val_str});")
                                return
                            else:
                                # Generate arr wrapper variables for non-arr types
                                self._tmp_counter += 1
                                _aw_batch = self._tmp_counter
                                for vn in sorted(arr_vars):
                                    fnm = _safe_ident(vn)
                                    raw_type = self._local_var_types.get(vn, "f2c_real")
                                    if "arr<" in raw_type or "col_arr2d" in raw_type or "col_arr3d" in raw_type:
                                        _start = raw_type.find('<')
                                        _end = raw_type.find(',')
                                        if _end < 0:
                                            _end = raw_type.find('>')
                                        vtype = raw_type[_start+1:_end].strip() if _start >= 0 and _end > _start else "f2c_real"
                                        vtype = vtype.replace('static ', '')
                                        arr_ptr = f"{fnm}.data()"
                                else:
                                    vtype = raw_type
                                    arr_ptr = fnm
                                dims = self._get_var_dim(vn)
                                sz = 1
                                for d in dims:
                                    if isinstance(d, list) and len(d) > 0:
                                        if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                                            sz *= int(d[1]) - int(d[0]) + 1
                                        elif isinstance(d[0], (str, int)) and str(d[0]) != "*":
                                            try:
                                                sz *= int(str(d[0]))
                                            except ValueError:
                                                pass
                                self._emit(f"f2c::arr<{vtype}> _aw_{vn}_{_aw_batch}({arr_ptr}, {{{sz}}});")
                            # Replace array identifiers in the expression with arr_view wrappers
                            wrap_val_str = val_str
                            for vn in sorted(arr_vars, key=len, reverse=True):
                                safe = _safe_ident(vn)
                                # Use word-boundary replacement to avoid partial matches
                                import re as _re2
                                wrap_val_str = _re2.sub(r'\b' + _re2.escape(safe) + r'\b', f"_aw_{vn}_{_aw_batch}", wrap_val_str)
                            # Generate the wrapper result and copy back
                            self._tmp_counter += 1
                            self._emit(f"auto _f2c_arr_res_{self._tmp_counter} = ({wrap_val_str});")
                            self._emit(f"std::copy(_f2c_arr_res_{self._tmp_counter}.data(), _f2c_arr_res_{self._tmp_counter}.data() + {total}, &{tgt_str}{flats});")
                        else:
                            self._emit(f"std::fill(&{tgt_str}{flats}, &{tgt_str}{flats} + {total}, {val_str});")
                    elif isinstance(value, dict) and value.get("__type__") == "FunctionCall":
                        fn_name = value.get("name", "").lower()
                        # If this is an array-returning function, handle with hidden result param
                        if fn_name in self._array_return_funcs:
                            func_args = value.get("args", [])
                            # Create temp array for the function result
                            self._tmp_counter += 1
                            tmp_res = f"_f2c_arr_res_{self._tmp_counter}"
                            elem_type = self._local_var_types.get(tgt_key, "f2c_real")
                            if not elem_type or elem_type == "f2c_real" and tgt_key:
                                # Get element type from assignment target
                                pass
                            # Extract scalar type from arr<T,N> for the temp array
                            _et_str = str(elem_type)
                            if "arr<" in _et_str or "arr_view<" in _et_str:
                                _scalar_et = self._arr_element_type(_et_str)
                            else:
                                _scalar_et = _et_str
                            self._emit(f"{_scalar_et} {tmp_res}[{total}] = {{0}};")
                            # Build call with hidden result param + ABI args
                            abi = self._abi_name(fn_name)
                            pre_lines = []
                            call_addr_strs = [f"&{tmp_res}[0]"]
                            for a in func_args:
                                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                                    aname = a.get("name", "").lower()
                                    dims = self._get_var_dim(aname)
                                    if dims:
                                        call_addr_strs.append(f"&{_safe_ident(aname)}[0]")
                                    else:
                                        decl, addr = self._get_arg_temp_decl(a)
                                        if decl:
                                            self._emit(decl)
                                        call_addr_strs.append(addr)
                                else:
                                    decl, addr = self._get_arg_temp_decl(a)
                                    if decl:
                                        self._emit(decl)
                                    call_addr_strs.append(addr)
                            self._emit(f"{abi}({', '.join(call_addr_strs)});")
                            self._emit(f"std::copy(&{tmp_res}[0], &{tmp_res}[0] + {total}, &{tgt_str}{flats});")
                            return
                        # If this is an ELEMENTAL function call already handled via loop,
                        # the result is a temp array — direct std::copy without arr1d wrappers
                        if fn_name in self._elemental_funcs and val_str.startswith("_f2c_el_"):
                            self._emit(f"std::copy(&{val_str}[0], &{val_str}[0] + {total}, &{tgt_str}{flats});")
                            return
                        # Function call RHS involving arrays — wrap arrays in arr_view/arr2d views
                        # Check if this is a scalar-returning Fortran intrinsic (no arr wrapping needed)
                        is_array_intrinsic = fn_name.upper() in (
                            "MATMUL", "TRANSPOSE", "CSHIFT", "EOSHIFT",
                            "PACK", "UNPACK", "RESHAPE",
                        )
                        is_scalar_intrinsic = fn_name.upper() in FORTRAN_INTRINSIC_TO_C and not is_array_intrinsic
                        if is_scalar_intrinsic:
                            # Scalar-returning intrinsic: emit direct assignment
                            self._emit(f"{tgt_str}{flats} = {val_str};")
                            return
                        arr_vars = set()
                        def _collect_arr_ids2(n):
                            if isinstance(n, dict):
                                if n.get("__type__") == "Identifier":
                                    nm = n.get("name", "").lower()
                                    if self._get_var_dim(nm):
                                        arr_vars.add(nm)
                                for v in n.values():
                                    if isinstance(v, (dict, list)):
                                        _collect_arr_ids2(v)
                            elif isinstance(n, list):
                                for v in n:
                                    _collect_arr_ids2(v)
                        _collect_arr_ids2(value)
                        if arr_vars:
                            # Check if ALL array variables are f2c::arr — no wrapping needed
                            _all_are_arr = True
                            for vn in arr_vars:
                                _vt = self._local_var_types.get(vn, "")
                                if "arr<" not in _vt and "col_arr" not in _vt:
                                    _all_are_arr = False
                                    break
                            if _all_are_arr:
                                # Direct intrinsic call — operators use Eigen::Map internally
                                self._emit(f"{tgt_str} = {val_str};")
                                return
                            else:
                                self._tmp_counter += 1
                                _aw_batch = self._tmp_counter
                                for vn in sorted(arr_vars):
                                    fnm = _safe_ident(vn)
                                    raw_type = self._local_var_types.get(vn, "f2c_real")
                                    if "arr<" in raw_type or "col_arr2d" in raw_type or "col_arr3d" in raw_type:
                                        _start = raw_type.find('<')
                                        _end = raw_type.find(',')
                                        if _end < 0:
                                            _end = raw_type.find('>')
                                        vtype = raw_type[_start+1:_end].strip() if _start >= 0 and _end > _start else "f2c_real"
                                        vtype = vtype.replace('static ', '')
                                    sz = self._compute_total_size(dims)
                                    self._emit(f"f2c::arr<{vtype}> _aw_{vn}_{_aw_batch}({arr_ptr}, {{{sz}}});")
                            wrap_val_str = val_str
                            for vn in sorted(arr_vars, key=len, reverse=True):
                                safe = _safe_ident(vn)
                                import re as _re3
                                wrap_val_str = _re3.sub(r'\b' + _re3.escape(safe) + r'\b', f"_aw_{vn}_{_aw_batch}", wrap_val_str)
                            self._tmp_counter += 1
                            self._emit(f"auto _f2c_arr_res_{self._tmp_counter} = ({wrap_val_str});")
                            self._emit(f"std::copy(_f2c_arr_res_{self._tmp_counter}.data(), _f2c_arr_res_{self._tmp_counter}.data() + {total}, &{tgt_str}{flats});")
                        else:
                            self._emit(f"std::fill(&{tgt_str}{flats}, &{tgt_str}{flats} + {total}, {val_str});")
                    else:
                        # Scalar value (literal/identifier) assigned to array: fill all elements
                        self._emit(f"std::fill(&{tgt_str}{flats}, &{tgt_str}{flats} + {total}, {val_str});")
                else:
                    self._emit(f"std::fill(&{tgt_str}{flats}, &{tgt_str}{flats} + {total}, 0);")
                return

        # Handle CHARACTER*(*) function result assignment: write to _ret buffer
        # using f2c::strcpy helper (Fortran space-padding semantics)
        if self._is_char_star_return and _is_func_result:
            if isinstance(value, dict) and value.get("lit_type") == "CHARACTER":
                raw = str(value.get("value", ""))
                if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
                    s = raw[1:-1]
                    self._emit(f"f2c_strcpy(_ret, _result_len, \"{s}\", {len(s)});")
                    return
            self._emit(f"f2c_strcpy(_ret, _result_len, reinterpret_cast<const char*>(&{val_str}), sizeof({val_str}));")
            return

        # Fix: if assigning a single-char string literal to a scalar, use 'X'
        if (isinstance(value, dict) and value.get("lit_type") == "CHARACTER"
            and isinstance(target, dict) and target.get("__type__") == "Identifier"
            and not target.get("indices")):
            raw = str(value.get("value", ""))
            if raw.startswith("'") and raw.endswith("'") and len(raw) == 3:
                self._emit(f"{tgt_str} = '{raw[1]}';")
                return
        # Fix: str(i) = cstr.substr(j, k) → str(i) = cstr(j) (single char assignment)
        if '.substr(' in val_str and '(' in tgt_str and not '.substr' in tgt_str:
            # Target is a single char (operator()), value is a substring
            # Extract first char from the substring source
            import re as _re
            m = _re.search(r'(\w+)\.substr\(([^,]+)', val_str)
            if m:
                src_name = m.group(1)
                src_start = m.group(2)
                self._emit(f"{tgt_str} = {src_name}({src_start});")
                return
        # Fix: complex-valued expression assigned to a real variable → extract real part
        if isinstance(value, dict):
            vt = self._local_var_types.get(tgt_key, "")
            _complex_types = ("f2c_complex", "f2c_dcomplex", "f2c_c32",
                              "f2c::f2c_complex", "f2c::f2c_dcomplex", "f2c::f2c_c32")
            # Check if the target is a complex type, including array wrappers
            # like f2c::arr<f2c_complex>, f2c::col_arr2d<f2c_dcomplex>, etc.
            def _is_complex_type(t: str) -> bool:
                if not t:
                    return False
                if t in _complex_types:
                    return True
                # Check if it's an array wrapper of a complex type
                # e.g. "f2c::arr<f2c_complex>" → element is complex
                for ct in _complex_types:
                    if f"<{ct}>" in t or f"<{ct}," in t:
                        return True
                return False
            is_real_target = vt and not _is_complex_type(vt)
            if is_real_target:
                # Check if value involves complex references NOT wrapped in scalar-returning intrinsics
                _safe_intrinsics = ('real', 'dble', 'dreal', 'aimag', 'imag', 'dimag', 'abs', 'cabs', 'cdabs')
                def _has_exposed_complex_ref(n):
                    if isinstance(n, dict):
                        if n.get("__type__") == "FunctionCall" and n.get("name", "").lower() in _safe_intrinsics:
                            return False  # This intrinsic returns scalar; nested complex refs are safe
                        if n.get("__type__") in ("Identifier", "FunctionCall"):
                            nm = n.get("name", "").lower()
                            vt2 = self._local_var_types.get(nm)
                            if vt2 in _complex_types:
                                return True
                        for v in n.values():
                            if isinstance(v, (dict, list)) and _has_exposed_complex_ref(v):
                                return True
                    elif isinstance(n, list):
                        for v in n:
                            if _has_exposed_complex_ref(v):
                                return True
                    return False
                if (_has_exposed_complex_ref(value) or RTS.CMPLX_PREFIX in val_str or RTS.dconjg in val_str or RTS.conjg in val_str):
                    val_str = f"({val_str}).r"
        # Handle assignment from a CHARACTER*(*) function call:
        # caller must pass hidden result buffer + length
        if (isinstance(value, dict) and value.get("__type__") == "FunctionCall"
                and not value.get("is_intrinsic", False)
                and value.get("name", "").lower() in self._char_star_returns
                and isinstance(target, dict) and target.get("__type__") == "Identifier"
                and not target.get("indices")):
            _fn = value.get("name", "").lower()
            _abi_name = self._abi_name(_fn) if _fn in self._module_proc_map else (self._mangle_name(_fn).lower() + "_")
            _tgt_name = target.get("name", "").lower()
            # Determine the character length of the target variable
            _tgt_len = 0
            for _s in self._current_func_body if hasattr(self, '_current_func_body') else []:
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict) and _vi.get("name", "").lower() == _tgt_name:
                            _tgt_len = _vi.get("char_len", 0) or _s.get("length", 0)
                            break
            if _tgt_len > 0:
                self._emit(f"{_abi_name}({_safe_ident(_tgt_name)}.data(), {_tgt_len});")
            else:
                # Fallback: pass pointer and a reasonable default
                self._emit(f"{_abi_name}({_safe_ident(_tgt_name)}.data(), {_safe_ident(_tgt_name)}.capacity());")
            return
        self._emit(f"{tgt_str} = {val_str};")

        # If the target is a Cray pointer variable, update associated pointees
        if tgt_key and tgt_key in self._pointee_map.values():
            for pointee_name, ptr_name in self._pointee_map.items():
                if ptr_name == tgt_key:
                    ptype = self._local_var_types.get(pointee_name, "f2c_integer")
                    pointee_type = self._arr_element_type(ptype) if "arr<" in ptype else ptype
                    if tgt_key in self._common_var_names:
                        # COMMON variables are references (e.g., f2c_real&),
                        # extract pointer bits via reinterpret_cast
                        rhs = f"reinterpret_cast<{pointee_type}*>(*reinterpret_cast<f2c_ptr_int*>(&{_safe_ident(tgt_key)}))"
                    else:
                        rhs = f"({pointee_type}*){_safe_ident(tgt_key)}"
                    if "arr<" in ptype:
                        # Use _bind (dims not known at assignment time, set from declaration)
                        self._emit(f"{_safe_ident(pointee_name)}._bind({rhs});")
                    else:
                        self._emit(f"{_safe_ident(pointee_name)} = {rhs};")
        # Also check: if target is an EQUIVALENCE base whose alias is a Cray ptr
        if (tgt_key and hasattr(self, '_equiv_cray_ptr_reverse')
                and tgt_key in self._equiv_cray_ptr_reverse):
            for alias_name in self._equiv_cray_ptr_reverse[tgt_key]:
                for pointee_name, ptr_name in self._pointee_map.items():
                    if ptr_name == alias_name:
                        ptype = self._local_var_types.get(pointee_name, "f2c_integer")
                        pointee_type = self._arr_element_type(ptype) if "arr<" in ptype else ptype
                        rhs = f"reinterpret_cast<{pointee_type}*>({_safe_ident(alias_name)})"
                        if "arr<" in ptype:
                            self._emit(f"{_safe_ident(pointee_name)}._bind({rhs});")
                        else:
                            self._emit(f"{_safe_ident(pointee_name)} = {rhs};")

    def _emit_pointer_assignment(self, stmt: dict):
        """Emit => pointer assignment. Handle both scalar and array POINTERs."""
        target = stmt.get("target", {})
        value = stmt.get("value", {})
        tgt_name = target.get("name", "").lower() if isinstance(target, dict) else ""
        if not tgt_name:
            return
        
        if tgt_name in self._pointer_vars:
            # This is a Fortran 90 POINTER variable
            dims = self._get_var_dim(tgt_name)
            if not dims:
                # Scalar pointer: p => target
                if isinstance(value, dict) and value.get("__type__") == "Identifier":
                    val_name = value.get("name", "").lower()
                    if val_name in self._pointer_vars:
                        # Pointer-to-pointer copy (e.g., tmp => p1 inside subroutine)
                        self._emit(f"{tgt_name} = {val_name};")
                    else:
                        # Pointer to target: p => a → p = &a;
                        self._emit(f"{tgt_name} = &{val_name};")
                else:
                    # Complex RHS expression — use _expr_str
                    self._emit(f"{tgt_name} = &({self._expr_str(value)});")
            else:
                # Array pointer: parr => arr(lo:hi) — copy slice
                if isinstance(value, dict) and value.get("__type__") == "Identifier":
                    val_name = value.get("name", "").lower()
                    val_dims = self._get_var_dim(val_name)
                    total = 1
                    param_vals = getattr(self, '_param_values', {})
                    for d in val_dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                                lo = self._resolve_dim_bound(d[0], param_vals)
                                hi = self._resolve_dim_bound(d[1], param_vals)
                                if lo[0] and hi[0]:
                                    sz = hi[1] - lo[1] + 1
                                else:
                                    sz = 1
                            elif len(d) == 1:
                                resolved = self._resolve_dim_bound(d[0], param_vals)
                                sz = resolved[1] if resolved[0] and d[0] != ":" else 1
                            else:
                                sz = 1
                            total *= sz
                    offset = 0  # Fortran 1-based index → C 0-based: offset = first_index - 1
                    lo = 1
                    if total > 0:
                        self._emit(f"{tgt_name}.assign(&{val_name}[{offset}], &{val_name}[{offset}] + {total});")
                    else:
                        self._emit(f"{tgt_name}.assign(1, {self._expr_str(value)});")
                elif isinstance(value, dict) and value.get("__type__") == "ArrayRef":
                    # Array section: parr => arr(lo:hi)
                    val_name = value.get("name", "").lower()
                    indices = value.get("indices", [])
                    if indices and len(indices) >= 1:
                        idx0 = indices[0]
                        if isinstance(idx0, list) and len(idx0) >= 2:
                            # arr(lo:hi) - array section with range
                            lo = idx0[0].get("value", 1) if isinstance(idx0[0], dict) else 1
                            hi_node = idx0[1]
                            if isinstance(hi_node, dict):
                                hi = hi_node.get("value", 1)
                            else:
                                # No explicit upper bound (e.g., a(lo:)) — use declared upper bound
                                val_dims = self._get_var_dim(val_name)
                                if val_dims and len(val_dims) >= 1:
                                    d0 = val_dims[0]
                                    if isinstance(d0, list):
                                        if len(d0) >= 2:
                                            hi = int(d0[1])  # [lo, hi] format
                                        elif len(d0) == 1:
                                            # [size] format — upper bound = size (lo=1 by default)
                                            hi = int(d0[0])
                                        else:
                                            hi = int(lo)
                                    else:
                                        hi = int(lo)
                                else:
                                    hi = int(lo)
                            offset = int(lo) - 1  # 0-based C offset
                            count = int(hi) - int(lo) + 1
                            self._emit(f"{tgt_name}.assign(&{val_name}[{offset}], &{val_name}[{offset}] + {count});")
                        elif isinstance(idx0, dict):
                            # arr(i) - single element
                            lo = idx0.get("value", 1)
                            offset = int(lo) - 1
                            self._emit(f"{tgt_name}.assign(1, {val_name}[{offset}]);")
                        else:
                            self._emit(f"{tgt_name}.assign(&{val_name}[0], &{val_name}[0] + 1);")
                    else:
                        self._emit(f"{tgt_name}.assign(&{val_name}[0], &{val_name}[0] + 1);")
                else:
                    self._emit(f"{tgt_name}.assign(1, {self._expr_str(value)});")
        else:
            # Fallback for non-POINTER pointer assignments (Cray pointer style)
            val_name = value.get("name", "").lower() if isinstance(value, dict) else ""
            if not val_name:
                return
            dims = self._get_var_dim(val_name)
            total = 1
            param_vals = getattr(self, '_param_values', {})
            for d in dims:
                if isinstance(d, list) and len(d) > 0:
                    if len(d) >= 2 and d[1] != ":" and d[1] is not None:
                        lo = self._resolve_dim_bound(d[0], param_vals)
                        hi = self._resolve_dim_bound(d[1], param_vals)
                        if lo[0] and hi[0]:
                            sz = hi[1] - lo[1] + 1
                        else:
                            sz = 1
                    elif len(d) == 1:
                        resolved = self._resolve_dim_bound(d[0], param_vals)
                        sz = resolved[1] if resolved[0] and d[0] != ":" else 1
                    else:
                        sz = 1
                    total *= sz
            if total > 0:
                self._emit(f"{tgt_name}.assign(&{val_name}[{0}], &{val_name}[{0}] + {total});")
            else:
                self._emit(f"{tgt_name}.assign(1, {self._expr_str(value)});")

    def _emit_nullify(self, stmt: dict):
        """Emit NULLIFY statement: clear the pointer vector or set pointer to nullptr."""
        name = stmt.get("name", "").lower()
        if name:
            if name in self._pointer_vars and not self._get_var_dim(name):
                # Scalar pointer: nullify(p) → p = nullptr;
                self._emit(f"{name} = nullptr;")
            elif name in self._pointer_vars and self._get_var_dim(name):
                # F90 POINTER array: reset to empty
                self._emit(f"{name} = {{}};")
            else:
                self._emit(f"{name}.clear();")
                self._emit(f"{name}.shrink_to_fit();")

    def _resolve_generic_call(self, stmt: dict, specific_procs: list) -> bool:
        """Resolve a generic interface call to a specific procedure based on arg types.
        Returns True if resolved and call was emitted, False otherwise."""
        args = stmt.get("args", [])
        if not args or not specific_procs:
            return False

        # Determine argument types by looking up local variable types
        arg_types = self._resolve_generic_arg_types(args)

        # Match against each specific procedure's parameter types
        resolved = self._match_generic_procedure(specific_procs, args, arg_types)
        if resolved:
            proc_name = resolved
            proc_lower = proc_name.lower()
            sym = self._abi_name(proc_name) if proc_lower in self._module_proc_map else self._mangle_name(proc_name)
            arg_strs = []
            for a in args:
                arg_strs.append(f"&{self._expr_str(a)}")
            self._emit(f"{sym}({', '.join(arg_strs)});")
            return True

        return False

    def _resolve_generic_arg_types(self, args: list) -> list:
        """Determine the C++ type of each argument for generic interface resolution.
        Handles Identifiers (via _local_var_types) and Literals (via lit_type)."""
        arg_types = []
        for a in args:
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                aname = a.get("name", "").lower()
                atype = self._local_var_types.get(aname, "")
                arg_types.append(atype)
            elif isinstance(a, dict) and a.get("__type__") == "Literal":
                lit_type = a.get("lit_type", "")
                if lit_type in ("INTEGER",):
                    arg_types.append("f2c_integer")
                elif lit_type in ("REAL", "DOUBLE"):
                    arg_types.append("f2c_real")
                elif lit_type == "LOGICAL":
                    arg_types.append("f2c_logical")
                elif lit_type == "COMPLEX":
                    arg_types.append("f2c_complex")
                elif lit_type == "CHARACTER":
                    arg_types.append("f2c_string")
                else:
                    arg_types.append("")
            else:
                arg_types.append("")
        return arg_types

    def _match_generic_procedure(self, specific_procs: list, args: list, arg_types: list) -> Optional[str]:
        """Match argument types against specific procedures and return the resolved
        procedure name, or None if no match."""
        for proc_name in specific_procs:
            proc_lower = proc_name.lower()
            proc_params = self._subroutine_params.get(proc_lower, [])
            if len(proc_params) != len(args):
                continue
            match = True
            for i, p in enumerate(proc_params):
                # Get the declared type of this parameter
                ptype_map = self._subroutine_decl_types.get(proc_lower, {})
                ptype = ptype_map.get(i, "")
                # If we can't determine the parameter type, skip this candidate
                if not ptype:
                    match = False
                    break
                # Check if arg type matches param type
                if i < len(arg_types) and arg_types[i]:
                    if arg_types[i] != ptype:
                        match = False
                        break
            if match:
                return proc_name

        # If no match by type, fall back: use the first procedure with matching param count
        for proc_name in specific_procs:
            proc_lower = proc_name.lower()
            proc_params = self._subroutine_params.get(proc_lower, [])
            if len(proc_params) == len(args):
                return proc_name

        return None

    def _emit_call(self, stmt: dict):
        name = stmt.get("name", "")
        name_lower = name.lower()
        name_upper = name.upper()
        # Check if this is a call through an external function parameter (callback)
        current_scope = self.current_function
        if current_scope and name_lower in self._external_func_params.get(current_scope, {}):
            ef_info = self._external_func_params[current_scope][name_lower]
            void_ptr = ef_info["void_ptr"]
            ret_type = ef_info["ret_type"]
            n_args = ef_info.get("n_args", len(stmt.get("args", [])))
            void_args = ", ".join(["void*"] * n_args)
            func_ty = f"{ret_type} (*)({void_args})"
            args = stmt.get("args", [])
            call_args = []
            for a in args:
                decl, addr = self._get_arg_temp_decl(a)
                if decl:
                    self._emit(decl)
                call_args.append(addr)
            self._emit(f"reinterpret_cast<{func_ty}>({void_ptr})({', '.join(call_args)});")
            return
        # Handle intrinsic subroutines (skip if user-defined sub overrides)
        if name_upper == "FLUSH" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            for a in args:
                self._emit(f"f2c::flush({self._expr_str(a)});")
            return
        if name_upper == "FREE" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if args:
                self._emit(f"f2c::fortran_free({self._expr_str(args[0])});")
            return
        if name_upper == "GETENV" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if len(args) >= 2:
                self._emit(f"f2c::getenv({self._expr_str(args[0])}, {self._expr_str(args[1])});")
            return
        if name_upper == "GETARG" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if len(args) >= 2:
                self._emit(f"f2c::getarg({self._expr_str(args[0])}, {self._expr_str(args[1])});")
            return
        if name_upper == "EXIT" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            arg_strs = [self._expr_str(a) for a in args]
            self._emit(f"std::exit({', '.join(arg_strs)});")
            return
        if name_upper == "CPU_TIME" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if args:
                self._emit(f"f2c::cpu_time({self._expr_str(args[0])});")
            return
        if name_upper == "ETIME" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if len(args) >= 2:
                arg_strs = []
                for a in args:
                    if isinstance(a, dict) and a.get("__type__") == "Identifier":
                        aname = a["name"].lower()
                        _atype = self._local_var_types.get(aname, "")
                        if "arr<" in _atype or "arr_view<" in _atype:
                            arg_strs.append(f"{_safe_ident(aname)}.data()")
                        elif _atype.endswith("*") or aname in getattr(self, '_ptr_vars', set()):
                            arg_strs.append(_safe_ident(aname))
                        elif "common_ref<" in _atype:
                            arg_strs.append(self._addr_of_var(aname))
                        else:
                            arg_strs.append(f"&{_safe_ident(aname)}")
                    else:
                        arg_strs.append(self._expr_str(a))
                self._emit(f"f2c::etime({', '.join(arg_strs)});")
            return
        if name_upper == "DATE" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if args:
                self._emit(f"f2c::date({self._expr_str(args[0])});")
            return
        if name_upper == "TIME" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if args:
                self._emit(f"f2c::time({self._expr_str(args[0])});")
            return
        if name_upper == "DATE_AND_TIME" and name_upper not in self._known_subroutines:
            self._known_subroutines.add(name_upper)
            args = stmt.get("args", [])
            # Each argument is a void*-compatible address expression.
            # Build the same argument wrappers as the generic external-sub handler.
            call_arg_strs = []
            for a in args:
                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                    aname = a["name"].lower()
                    _atype = self._local_var_types.get(aname, "")
                    if "arr<" in _atype or "arr_view<" in _atype:
                        call_arg_strs.append(f"{_safe_ident(aname)}.data()")
                    elif _atype.endswith("*") or aname in getattr(self, '_ptr_vars', set()):
                        call_arg_strs.append(_safe_ident(aname))
                    elif "common_ref<" in _atype:
                        call_arg_strs.append(self._addr_of_var(aname))
                    else:
                        call_arg_strs.append(f"&{_safe_ident(aname)}")
                elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
                    call_arg_strs.append(f"&{self._expr_str(a)}")
                elif isinstance(a, dict) and a.get("__type__") == "FunctionCall":
                    # e.g. real_clock(1) is parsed as FunctionCall not ArrayRef
                    call_arg_strs.append(f"&{self._expr_str(a)}")
                else:
                    call_arg_strs.append(self._expr_str(a))
            self._emit(f"f2c::date_and_time({', '.join(call_arg_strs)});")
            return
        if name_upper == "IDATE":
            # CALL IDATE(m) — g77 extension, returns month/day/year as INTEGER(3)
            self._known_subroutines.add(name_upper)
            args = stmt.get("args", [])
            if args:
                call_arg_strs = []
                for a in args:
                    if isinstance(a, dict) and a.get("__type__") == "Identifier":
                        aname = a["name"].lower()
                        _atype = self._local_var_types.get(aname, "")
                        if "arr<" in _atype or "arr_view<" in _atype:
                            call_arg_strs.append(f"{_safe_ident(aname)}.data()")
                        else:
                            call_arg_strs.append(f"&{_safe_ident(aname)}")
                    else:
                        call_arg_strs.append(self._expr_str(a))
                self._emit(f"f2c::idate({', '.join(call_arg_strs)});")
            return
        if name_upper == "ITIME":
            # CALL ITIME(t) — g77 extension, returns hour/minute/second as INTEGER(3)
            self._known_subroutines.add(name_upper)
            args = stmt.get("args", [])
            if args:
                call_arg_strs = []
                for a in args:
                    if isinstance(a, dict) and a.get("__type__") == "Identifier":
                        aname = a["name"].lower()
                        _atype = self._local_var_types.get(aname, "")
                        if "arr<" in _atype or "arr_view<" in _atype:
                            call_arg_strs.append(f"{_safe_ident(aname)}.data()")
                        else:
                            call_arg_strs.append(f"&{_safe_ident(aname)}")
                    else:
                        call_arg_strs.append(self._expr_str(a))
                self._emit(f"f2c::itime({', '.join(call_arg_strs)});")
            return
        if name_upper == "RANDOM_NUMBER" and name_upper not in self._known_subroutines:
            args = stmt.get("args", [])
            if args:
                self._emit(f"f2c::random_number({self._expr_str(args[0])});")
            return
        # Check USE rename map for aliased subroutine calls
        use_call_map = getattr(self, '_use_call_rename_map', {})
        if (name_upper not in self._known_subroutines and name_lower not in self._known_subroutines
            and name_upper in use_call_map):
            orig_upper = use_call_map[name_upper]
            if orig_upper in self._known_subroutines:
                name = orig_upper.lower()  # use original name
                name_upper = orig_upper
                name_lower = orig_upper.lower()
        # For undefined subroutines (defined in unconverted Fortran files),
        # emit an extern "C" forward declaration and call with void* ABI.
        # Also check _extern_sub_decls_known to avoid conflicts with
        # declarations already emitted via the known-subroutine path.
        if name_upper not in self._known_subroutines and name_lower not in self._known_subroutines:
            # Check if this name was already declared by the known-subroutine
            # path (e.g., an ENTRY point registered in _global_subroutines
            # via the entries list).
            _maybe_known = getattr(self, '_extern_sub_decls_known', set())
            if self._abi_name(name) in _maybe_known:
                self._known_subroutines.add(name_upper)
                return  # Already declared via known-subroutine path
            # Cross-file forward declarations for known subroutines from other files
            # happen in Phase 1 (lines 1687-1720). If the name was declared there,
            # skip this unknown path to avoid conflicting return types.
            if hasattr(self, '_extern_sub_decls') and self._abi_name(name) in self._extern_sub_decls:
                self._known_subroutines.add(name_upper)
                return
            # Check if this is a generic interface name — resolve to specific procedure
            interface_map = getattr(self, '_interface_map', {})
            if name_upper in interface_map:
                specific_procs = interface_map[name_upper]
                # Try to resolve based on argument types
                resolved = self._resolve_generic_call(stmt, specific_procs)
                if resolved:
                    return  # _resolve_generic_call already emitted the call
            sym_name = self._abi_name(name)
            # Also register in known_subroutines so subsequent calls don't
            # need to re-declare (and so the name is skipped as a local var).
            self._known_subroutines.add(name_upper)
            args = stmt.get("args", [])
            # Build void* argument list (alt-return uses RAX, no void* slot needed)
            n_void_args = len(args)
            void_param_list = ", ".join(["void*"] * n_void_args) if n_void_args else "void"
            alt_labels_list = stmt.get("alternate_return_labels", [])
            has_alt_ret = bool(alt_labels_list)
            # Track extern declarations to avoid duplicates
            if not hasattr(self, '_extern_sub_decls'):
                self._extern_sub_decls = set()
            if not hasattr(self, '_extern_sub_decls_known'):
                self._extern_sub_decls_known = set()
            if sym_name not in self._extern_sub_decls and sym_name not in self._extern_sub_decls_known:
                self._extern_sub_decls.add(sym_name)
                ret_type = "f2c_integer" if has_alt_ret else "void"
                self._emit(f"{ret_type} {sym_name}({void_param_list});")
            # Build call arguments: wrap each as void* or address-of
            call_arg_strs = []
            for a in args:
                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                    aname = a["name"].lower()
                    _atype = self._local_var_types.get(aname, "")
                    if "arr<" in _atype or "arr_view<" in _atype:
                        call_arg_strs.append(f"{_safe_ident(aname)}.data()")
                    elif _atype.endswith("*") or aname in getattr(self, '_ptr_vars', set()):
                        # Already a pointer: pass directly (not &var)
                        call_arg_strs.append(_safe_ident(aname))
                    elif "common_ref<" in _atype:
                        call_arg_strs.append(self._addr_of_var(aname))
                    else:
                        call_arg_strs.append(f"&{_safe_ident(aname)}")
                elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
                    call_arg_strs.append(f"&{self._expr_str(a)}")
                elif isinstance(a, dict) and a.get("__type__") == "FunctionCall":
                    # Fortran CALL Z(IBUF1) is parsed as FunctionCall not ArrayRef
                    # Pass address for ABI compatibility
                    call_arg_strs.append(f"&{self._expr_str(a)}")
                elif isinstance(a, dict) and a.get("__type__") == "Literal":
                    lit_type = a.get("lit_type", "INTEGER")
                    lit_val = self._expr_str(a)
                    if lit_type == "INTEGER":
                        call_arg_strs.append(f"f2c_arg(f2c_integer({lit_val}))")
                    elif lit_type in ("REAL", "DOUBLE"):
                        call_arg_strs.append(f"f2c_arg(f2c_real({lit_val}))")
                    else:
                        call_arg_strs.append(f"f2c_arg({lit_val})")
                elif isinstance(a, dict) and a.get("__type__") == "UnaryOp":
                    # Unary op like -7: wrap in f2c_arg for void* ABI
                    call_arg_strs.append(f"f2c_arg({self._expr_str(a)})")
                elif isinstance(a, dict) and a.get("__type__") == "BinaryOp":
                    # Binary op like NSPL/3: wrap in f2c_arg for void* ABI
                    call_arg_strs.append(f"f2c_arg({self._expr_str(a)})")
                elif isinstance(a, dict):
                    call_arg_strs.append(self._expr_str(a))
                else:
                    call_arg_strs.append(str(a))
            if alt_labels_list:
                alt_ret_var = f"_f2c_alt_ret_{self._tmp_counter}"
                self._tmp_counter += 1
                self._emit("{")
                self.indent_level += 1
                self._emit(f"f2c_integer {alt_ret_var} = {sym_name}({', '.join(call_arg_strs)});")
                for i, lbl in enumerate(alt_labels_list):
                    if lbl in self._do_loop_labels and lbl not in self._do_non_continue_labels:
                        self._emit(f"if ({alt_ret_var} == {i + 1}) goto label_{lbl}_cont;")
                    else:
                        self._emit(f"if ({alt_ret_var} == {i + 1}) goto label_{lbl};")
                self.indent_level -= 1
                self._emit("}")
            else:
                call_str = f"{sym_name}({', '.join(call_arg_strs)});" if call_arg_strs else f"{sym_name}();"
                self._emit(call_str)
            return
        sym_name = self._abi_name(name)
        args = stmt.get("args", [])
        arg_strs = []
        pre_lines = []  # temp var declarations needed before the call
        hidden_len_args = []  # hidden CHARACTER*(*) length args
        # Check which callee params are CHARACTER*(*) to apply ABI handling
        char_star_param_indices = self._char_star_params.get(name.lower(), set())
        for a_idx, a in enumerate(args):
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                arg_name = a["name"].lower()
                # Check if this is an external function parameter being forwarded
                current_scope = self.current_function
                if current_scope and arg_name in self._external_func_params.get(current_scope, {}):
                    ef_info = self._external_func_params[current_scope][arg_name]
                    arg_strs.append(ef_info["void_ptr"])  # forward void* directly
                    continue
                # Check if this identifier is a subroutine/function name declared EXTERNAL
                # (must not be a parameter of the current function)
                if arg_name in self._external_names and arg_name not in self._current_param_names:
                    mangled = self._abi_name(arg_name)
                    arg_strs.append(f"reinterpret_cast<void*>({mangled})")
                    continue
                # Check if this identifier is a function being passed as callback
                # (it was used as a FunctionCall target in the current scope).
                # Exclude known variables/arrays — an array reference like nums(i)
                # inside an ImpliedDo may be parsed as FunctionCall but is not a callback.
                if arg_name in self._current_func_call_names and arg_name not in self._emitted_vars and arg_name not in self._local_var_types:
                    mangled = self._abi_name(arg_name)
                    arg_strs.append(f"reinterpret_cast<void*>({mangled})")
                    continue
                # Check if this is an external function parameter being forwarded
                current_scope = self.current_function
                if current_scope and arg_name in self._external_func_params.get(current_scope, {}):
                    ef_info = self._external_func_params[current_scope][arg_name]
                    arg_strs.append(ef_info["void_ptr"])  # forward void* directly
                    continue
                # If callee expects CHARACTER*(*) at this position (by index),
                # pass the raw data pointer + hidden length for ABI compat
                if a_idx in char_star_param_indices:
                    safe_name = _safe_ident(arg_name)
                    # Check if this argument is itself a char-star-array param being forwarded
                    if arg_name in self._char_star_array_params:
                        arg_strs.append(f"_f2c_base_{arg_name}")
                        hidden_len_args.append(f"_f2c_len_{arg_name}")
                    # Check if this is a local C array (CHARACTER or non-CHARACTER)
                    elif self._get_var_dim(arg_name):
                        _arg_type = self._local_var_types.get(arg_name, "")
                        if "f2c::fstring" in _arg_type:
                            # CHARACTER array: pass first element's data + element capacity
                            arg_strs.append(f"{safe_name}[0].data()")
                            hidden_len_args.append(f"{safe_name}[0].capacity()")
                        elif _arg_type.startswith("f2c::arr<"):
                            # Non-CHARACTER array: pass raw data pointer + element byte size
                            # for ABI compatibility with CHARACTER*(*) dummy
                            arg_strs.append(f"{safe_name}.data()")
                            hidden_len_args.append(f"sizeof({_safe_ident(arg_name)}[0])")
                        else:
                            # Fallback for other array types: pass data pointer + sizeof element
                            arg_strs.append(f"{safe_name}.data()")
                            hidden_len_args.append(f"sizeof({_safe_ident(arg_name)}[0])")
                    else:
                        len_expr = f"{safe_name}.capacity()"
                        hidden_len_args.append(len_expr)
                        # fstring_view needs .data() (not &var) to pass underlying buffer
                        if arg_name in self._local_var_types and self._local_var_types[arg_name] == "f2c::fstring_view":
                            arg_strs.append(f"{safe_name}.data()")
                        else:
                            arg_strs.append(f"&{safe_name}")
                elif arg_name in self._pointer_vars and not self._get_var_dim(arg_name):
                    # Scalar POINTER argument: pass address of pointer variable
                    arg_strs.append(f"&{_safe_ident(arg_name)}")
                else:
                    # For arr/arr_view arguments, always pass .data()
                    _arg_type = self._local_var_types.get(arg_name, "")
                    if "f2c::arr<" in _arg_type or "f2c::arr<" in _arg_type:
                        arg_strs.append(f"{_safe_ident(arg_name)}.data()")
                        continue
                    # Handle type mismatch between argument and callee param
                    callee_param_types = self._subroutine_decl_types.get(name.lower(), {})
                    expected_ctype = callee_param_types.get(a_idx, "")
                    if expected_ctype and arg_name in self._local_var_types:
                        arg_ctype = self._local_var_types[arg_name]
                        if arg_ctype != expected_ctype and expected_ctype not in ("void*", "", "char"):
                            # If argument is a parameter of current function (already a void*),
                            # forward the raw void* pointer directly for ABI compatibility.
                            # Fortran passes addresses as-is with no type checking.
                            if arg_name in self._current_param_names:
                                arg_strs.append(self._param_void_ptrs.get(arg_name, f"_p_{arg_name}"))
                                continue
                            # For larger→smaller: memcpy first N bytes (matches Fortran byte-level read)
                            if arg_ctype in ("f2c_i8", "f2c_double", "f2c_r8") and \
                               expected_ctype in ("f2c_i4", "f2c_r4"):
                                self._tmp_counter += 1
                                tmp_name = f"_f2c_conv_{self._tmp_counter}"
                                pre_lines.append(f"{expected_ctype} {tmp_name}; std::memcpy(&{tmp_name}, &{_safe_ident(arg_name)}, sizeof({expected_ctype}));")
                                arg_strs.append(f"&{tmp_name}")
                            # Handle fstring<N> → fstring<M> character length mismatch
                            elif arg_ctype.startswith("f2c::fstring<") and expected_ctype.startswith("f2c::fstring<"):
                                import re as _re_fs
                                _m_a = _re_fs.match(r"f2c::fstring<(\d+)>", arg_ctype)
                                _m_e = _re_fs.match(r"f2c::fstring<(\d+)>", expected_ctype)
                                if _m_a and _m_e:
                                    _n_a = int(_m_a.group(1))
                                    _n_e = int(_m_e.group(1))
                                    if _n_a < _n_e:
                                        # Actual shorter than expected: pad with zeros
                                        self._tmp_counter += 1
                                        _tp = f"_f2c_char_pad_{self._tmp_counter}"
                                        _sn = _safe_ident(arg_name)
                                        pre_lines.append(f"{expected_ctype} {_tp} = {{}};")
                                        pre_lines.append(f"std::memcpy(&{_tp}, &{_sn}, {_n_a});")
                                        arg_strs.append(f"&{_tp}")
                                    else:
                                        # Actual longer, callee reads fewer chars — safe
                                        arg_strs.append(f"&{_safe_ident(arg_name)}")
                                else:
                                    arg_strs.append(f"&{_safe_ident(arg_name)}")
                            else:
                                # For smaller→larger: pass raw pointer for ABI compatibility.
                                # Fortran passes addresses as-is with no type checking;
                                # callee reads however many bytes expected, even if it
                                # extends beyond the variable in memory.
                                _atype = self._local_var_types.get(arg_name, "")
                                if _atype.endswith("*"):
                                    arg_strs.append(_safe_ident(arg_name))
                                elif "common_ref<" in _atype:
                                    arg_strs.append(self._addr_of_var(arg_name))
                                else:
                                    arg_strs.append(f"&{_safe_ident(arg_name)}")
                        else:
                            addr_name = "_result_val" if arg_name == self.current_function else _safe_ident(arg_name)
                            if arg_name in self._parameter_vars and arg_name in self._local_var_types:
                                ptype = self._local_var_types[arg_name]
                                arg_strs.append(f"const_cast<{ptype}*>(&{addr_name})")
                            elif arg_name in self._vector_vars:
                                arg_strs.append(f"{addr_name}.data()")
                            else:
                                _atype = self._local_var_types.get(arg_name, "")
                                if _atype.endswith("*") or arg_name in getattr(self, '_ptr_vars', set()):
                                    arg_strs.append(_safe_ident(arg_name))
                                elif "common_ref<" in _atype:
                                    arg_strs.append(self._addr_of_var(arg_name))
                                else:
                                    arg_strs.append(f"&{addr_name}")
                    else:
                        addr_name = "_result_val" if arg_name == self.current_function else _safe_ident(arg_name)
                        if arg_name in self._parameter_vars and arg_name in self._local_var_types:
                            ptype = self._local_var_types[arg_name]
                            arg_strs.append(f"const_cast<{ptype}*>(&{addr_name})")
                        elif arg_name in self._vector_vars:
                            arg_strs.append(f"{addr_name}.data()")
                        else:
                            _atype = self._local_var_types.get(arg_name, "")
                            if _atype.endswith("*") or arg_name in getattr(self, '_ptr_vars', set()):
                                arg_strs.append(_safe_ident(arg_name))
                            elif "common_ref<" in _atype:
                                arg_strs.append(self._addr_of_var(arg_name))
                            else:
                                arg_strs.append(f"&{addr_name}")
            elif isinstance(a, dict) and a.get("__type__") == "ArrayRef":
                # Array reference argument: pass address of element directly
                # instead of extracting value into a temp scalar
                arr_name = a.get("name", "").lower()
                indices = a.get("indices", [])
                # Check if this is a character substring (CHARACTER variable with indices)
                is_char_substr = (
                    arr_name in getattr(self, "_module_var_types", {}) and
                    self._module_var_types.get(arr_name, ("", False))[0] == "f2c_string"
                ) or arr_name in getattr(self, "_char_vars", set())
                if is_char_substr and indices:
                    # Character substring: pass address of the first character
                    # Fortran ABI: BULKNB_cards(3:10) passes pointer to char at position 3
                    # indices are nested: [[Lit(3), Lit(10)]] for a range (substring)
                    # or [Lit(3)] for a single element
                    first_idx = indices[0]
                    # Handle range [lo, hi] — use the start of range as the position
                    if isinstance(first_idx, list):
                        first_idx = first_idx[0]
                    if isinstance(first_idx, dict):
                        idx_expr = self._expr_str(first_idx)
                    else:
                        idx_expr = str(first_idx)
                    # The module variable uses f2c::fstring<N> built-in data()
                    # Convert 1-based to 0-based: (idx - 1) for character position
                    safe_name = _safe_ident(arr_name)
                    arg_strs.append(f"&{safe_name}.data()[({idx_expr} - 1)]")
                else:
                    expr_str = self._expr_str(a)
                    if a_idx in char_star_param_indices:
                        # CHARACTER*(*) expected: pass address + hidden length
                        arg_strs.append(f"&{expr_str}")
                        hidden_len_args.append(f"({expr_str}).capacity()")
                    else:
                        arg_strs.append(f"&{expr_str}")
            elif isinstance(a, dict) and a.get("__type__") == "FunctionCall":
                # Fortran parser may emit arr(i) as FunctionCall not ArrayRef
                fn_name = a.get("name", "").lower()
                arr_dims = self._get_var_dim(fn_name)
                if arr_dims:
                    # This is an array reference disguised as FunctionCall
                    # Pass the address of the element directly
                    expr_str = self._expr_str(a)
                    if a_idx in char_star_param_indices:
                        # CHARACTER*(*) expected: pass address + hidden length
                        arg_strs.append(f"&{expr_str}")
                        hidden_len_args.append(f"({expr_str}).capacity()")
                    else:
                        arg_strs.append(f"&{expr_str}")
                else:
                    # Real function call: create temp for the result value
                    expr_str = self._expr_str(a)
                    if a_idx in char_star_param_indices:
                        # Callee expects CHARACTER*(*) at this position.
                        # Keep the auto temp and pass its data + size as hidden length.
                        self._tmp_counter += 1
                        str_tmp = f"_f2c_str_{self._tmp_counter}"
                        pre_lines.append(f"auto {str_tmp} = {expr_str};")
                        len_expr = f"{str_tmp}.size()"
                        hidden_len_args.append(len_expr)
                        arg_strs.append(f"{str_tmp}.data()")
                    else:
                        arg_strs.append(f"f2c_arg({expr_str})")
            elif isinstance(a, dict) and a.get("__type__") == "Literal":
                lit_type = a.get("lit_type", "INTEGER")
                lit_val = self._expr_str(a)
                if a_idx in char_star_param_indices and lit_type == "HOLLERITH":
                    # HOLLERITH literal passed to CHARACTER*(*) param:
                    # create a proper character temporary with the correct content and length
                    self._tmp_counter += 1
                    tmp_name = f"_f2c_str_{self._tmp_counter}"
                    h_str = str(a.get("value", "0"))
                    chars = CppGenerator._hollerith_to_chars(h_str)
                    str_len = len(chars)
                    if str_len < 1: str_len = 1
                    pre_lines.append(f"f2c::fstring<{str_len}> {tmp_name} = \"{chars}\";")
                    hidden_len_args.append(str(str_len))
                    arg_strs.append(f"&{tmp_name}")
                elif a_idx in char_star_param_indices and lit_type != "CHARACTER":
                    # Non-character literal passed to CHARACTER*(*) param
                    # Create a null-like empty string view: nullptr + 0 length
                    self._tmp_counter += 1
                    tmp_name = f"_f2c_arg_{self._tmp_counter}"
                    pre_lines.append(f"void* {tmp_name} = nullptr;")
                    hidden_len_args.append("0")
                    arg_strs.append(f"{tmp_name}")
                elif lit_type == "INTEGER":
                    arg_strs.append(f"f2c_arg(f2c_integer({lit_val}))")
                elif lit_type in ("REAL", "DOUBLE"):
                    arg_strs.append(f"f2c_arg(f2c_real({lit_val}))")
                elif lit_type == "CHARACTER":
                    raw = str(a.get("value", ""))
                    if (raw.startswith("'") and raw.endswith("'")) or (raw.startswith('"') and raw.endswith('"')):
                        str_len = len(raw) - 2
                    else:
                        str_len = len(raw)
                    if str_len < 1: str_len = 1
                    if a_idx in char_star_param_indices:
                        self._tmp_counter += 1
                        tmp_name = f"_f2c_str_{self._tmp_counter}"
                        pre_lines.append(f"f2c::fstring<{str_len}> {tmp_name} = {lit_val};")
                        hidden_len_args.append(str(str_len))
                        arg_strs.append(f"&{tmp_name}")
                    else:
                        arg_strs.append(f"f2c_arg({lit_val})")
                elif lit_type == "HOLLERITH":
                    # Hollerith literal: store bit pattern as f2c_real (matches hollerith_to_real return type)
                    arg_strs.append(f"f2c_arg(f2c_real({lit_val}))")
                else:
                    arg_strs.append(f"f2c_arg(f2c_integer({lit_val}))")
            else:
                # Complex expression or literal: create temp var and pass address
                expr_str = self._expr_str(a)
                # Detect string concatenation (BinaryOp with //)
                is_string_concat = (isinstance(a, dict) and a.get("__type__") == "BinaryOp" and a.get("op", "").upper() == "//")
                # Detect SubstringRef (returns std::string)
                is_substring_ref = isinstance(a, dict) and a.get("__type__") == "SubstringRef"
                # Try to determine the type
                if isinstance(a, dict):
                    atype = a.get("__type__", "")
                    if atype == "UnaryOp":
                        inner = a.get("operand", {})
                        if isinstance(inner, dict):
                            lit_t = inner.get("lit_type", "INTEGER")
                            cpp_t = "f2c_real" if lit_t in ("REAL", "DOUBLE") else "f2c_integer"
                            arg_strs.append(f"f2c_arg({cpp_t}({expr_str}))")
                            continue
                if is_string_concat:
                    self._tmp_counter += 1
                    concat_tmp = f"_f2c_cat_{self._tmp_counter}"
                    pre_lines.append(f"auto {concat_tmp} = {expr_str};")
                    if a_idx in char_star_param_indices:
                        hidden_len_args.append(f"{concat_tmp}.size()")
                        arg_strs.append(f"{concat_tmp}.data()")
                    else:
                        self._tmp_counter += 1
                        str_tmp = f"_f2c_str_{self._tmp_counter}"
                        pre_lines.append(f"std::string {str_tmp}({concat_tmp}.data(), {concat_tmp}.capacity());")
                        arg_strs.append(f"&{str_tmp}")
                elif is_substring_ref:
                    # SubstringRef returns std::string; store as auto temp and pass data+size
                    self._tmp_counter += 1
                    tmp_name = f"_f2c_arg_{self._tmp_counter}"
                    pre_lines.append(f"auto {tmp_name} = {expr_str};")
                    if a_idx in char_star_param_indices:
                        hidden_len_args.append(f"{tmp_name}.size()")
                        arg_strs.append(f"{tmp_name}.data()")
                    else:
                        arg_strs.append(f"&{tmp_name}")
                else:
                    # Try to infer the expression type for proper f2c_arg wrapping
                    _inferred_type = self._infer_expr_type(a)
                    if _inferred_type:
                        arg_strs.append(f"f2c_arg({_inferred_type}({expr_str}))")
                    else:
                        arg_strs.append(f"f2c_arg({expr_str})")
        # Handle alternate return labels (*label syntax)
        # RAX convention: subroutine returns alt index via return value
        alt_returns = stmt.get("alternate_return_labels", [])
        alt_labels = []
        if alt_returns:
            # Use a single int to capture the return value
            alt_var = f"_f2c_alt_ret_{self._tmp_counter}"
            self._tmp_counter += 1
            alt_labels.append((alt_var, alt_returns))
            pre_lines.append(f"int {alt_var};")
        else:
            alt_labels = []

        # Build final arg list in proper order using subroutine params
        callee_params = getattr(self, '_subroutine_params', {}).get(name.lower(), None)
        # Track whether params were found with a genuine definition (either in
        # _subroutine_params or the parse-result fallback), as opposed to the
        # synthetic "no param info available" sentinel.
        _found_real_params = callee_params is not None
        # Fallback: look up params from parse result for cross-file subroutines
        if callee_params is None and name_upper in self._known_subroutines:
            _pr = getattr(self, '_parse_result', None)
            if _pr:
                for _fi in _pr.get("files", []):
                    for _u in _fi.get("units", []):
                        if _u.get("name", "").upper() == name_upper and _u.get("__type__") == "Subroutine":
                            callee_params = _u.get("params", [])
                            _found_real_params = True
                            break
                        # Check entries
                        for _e in _u.get("entries", []):
                            if _e.get("name", "").upper() == name_upper:
                                callee_params = _e.get("params", [])
                                _found_real_params = True
                                break
                        if _found_real_params:
                            break
                    if _found_real_params:
                        break
            if callee_params is None:
                callee_params = []  # Found in known_subroutines but not in parse result
        # Determine if this is a cross-file call (callee defined in another file).
        # For cross-file calls, we must not pass more args than the definition has,
        # because the definition's header declaration is already included.
        _is_cross_file = (name_lower in getattr(self, '_func_def_file', {}) and
                          self._func_def_file.get(name_lower) != self._current_file_id)
        if callee_params is not None and callee_params:
            all_arg_strs = []
            alt_idx = 0
            arg_idx = 0
            for p in callee_params:
                if p.get("type") == "alt_return":
                    alt_idx += 1
                    # Alt-return uses RAX return value, not a void* arg
                else:
                    if arg_idx < len(arg_strs):
                        all_arg_strs.append(arg_strs[arg_idx])
                        arg_idx += 1
                    else:
                        # Check if this missing arg corresponds to an optional parameter
                        if p.get("is_optional", False):
                            # Optional param not passed: use nullptr for ABI compat
                            all_arg_strs.append("nullptr")
                        else:
                            # Pad missing args with zero-initialized temporaries.
                            # C++ cannot reproduce ifort's SIGSEGV behavior here
                            # (ifort runtime prints crash trace to stdout), so
                            # we provide valid zero pointers to keep output flowing.
                            _ptype = p.get("type", "REAL").upper()
                            if _ptype in ("INTEGER",):
                                all_arg_strs.append(f"f2c_arg(f2c_integer(0))")
                            else:
                                all_arg_strs.append(f"f2c_arg(f2c_real(0))")
            # For cross-file calls, the definition doesn't have extra
            # params, so don't extend with remaining args.  For same-file
            # calls, the definition was padded to match call_arg_counts,
            # so remaining args are needed.
            if not _is_cross_file:
                all_arg_strs.extend(arg_strs[arg_idx:])
        else:
            # Fallback: callee not in _known_subroutines, no param info found.
            # Use actual call site args.
            all_arg_strs = arg_strs[:]
            # Cross-file call with 0 declared params (genuinely found in
            # _subroutine_params or parse-result fallback) but >0 call-site
            # args: the definition-side header (generated in a prior cycle)
            # declares 0 params; match it to avoid C++ "too many arguments"
            # error.  Fortran allows this via -fallow-argument-mismatch, and
            # the extra args are simply ignored by the callee.
            if _is_cross_file and _found_real_params and not callee_params:
                all_arg_strs = []

        # Pad with nullptr if function signature has extra params (from calls with more args).
        # Only for same-file calls — cross-file definitions don't have the extra params.
        sub_name = name.lower()
        if not _is_cross_file and callee_params and sub_name in getattr(self, '_call_arg_counts', {}):
            max_call_args = self._call_arg_counts[sub_name]
            declared_non_alt = len([p for p in callee_params if p.get("type") != "alt_return"])
            if max_call_args > declared_non_alt:
                expected_args = len(callee_params) + (max_call_args - declared_non_alt)
                if len(all_arg_strs) < expected_args:
                    all_arg_strs.extend(["nullptr"] * (expected_args - len(all_arg_strs)))

        # Add hidden shape parameters for assumed-shape callee parameters
        shape_args = self._get_shape_args_for_call(name, args, arg_strs)
        all_arg_strs.extend(shape_args)

        # Add hidden CHARACTER*(*) length arguments after regular args
        all_arg_strs.extend(hidden_len_args)

        # Add parent host variable addresses for contained subprogram calls
        host_args = self._get_call_host_args(name)
        all_arg_strs.extend(host_args)

        # Wrap in block scope to avoid goto-jumps-over-init errors
        if pre_lines or alt_labels:
            self._emit("{")
            self.indent_level += 1
        for line in pre_lines:
            self._emit(line)
        # Cross-file declarations are handled by #include in the .h file
        # (see _collect_cross_file_refs and func_def_file).
        # No inline extern needed — it would be scoped inside {} anyway.
        # Same-file calls are visible because the definition is in the
        # same translation unit.
        # Contained subprograms are lambdas — use mangled (uppercase) name
        if name.lower() in self._contained_lambda_names:
            call_expr = f"{self._mangle_name(name)}({', '.join(all_arg_strs)})"
        else:
            call_expr = f"{sym_name}({', '.join(all_arg_strs)})"
        if alt_returns:
            # Capture alt-return index from RAX (return value)
            self._emit(f"{alt_var} = {call_expr};")
        else:
            self._emit(f"{call_expr};")
        # After a subroutine call, update pointees for Cray pointer args
        ptr_vals = set(self._pointee_map.values())
        updated_ptrs = set()  # Track which Cray pointer vars we've already handled
        for a in args:
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                aname = a.get("name", "").lower()
                if aname in ptr_vals:
                    updated_ptrs.add(aname)
                    for pn, pv in self._pointee_map.items():
                        if pv == aname:
                            pt = self._local_var_types.get(pn, "f2c_integer")
                            self._emit(f"{_safe_ident(pn)} = reinterpret_cast<{pt}*>({_safe_ident(aname)});")
        # After a subroutine call, also update pointees when the argument
        # is an EQUIVALENCE base that aliases Cray pointer variables
        # (e.g., INTEGER ptrs(2) EQUIVALENCE(ptrs(1), ptr) where ptr is a
        #  Cray pointer — after call sp(ptrs), ptr may have been modified)
        if hasattr(self, '_equiv_cray_ptr_reverse'):
            for a in args:
                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                    aname = a.get("name", "").lower()
                    if aname in self._equiv_cray_ptr_reverse:
                        for alias_name in self._equiv_cray_ptr_reverse[aname]:
                            if alias_name not in updated_ptrs:
                                for pn, pv in self._pointee_map.items():
                                    if pv == alias_name:
                                        pt = self._local_var_types.get(pn, "f2c_integer")
                                        self._emit(f"{_safe_ident(pn)} = reinterpret_cast<{pt}*>({_safe_ident(alias_name)});")
        # After a subroutine call, also update pointees for Cray pointer vars in COMMON
        # (COMMON variables are shared across call boundaries and may be modified by
        #  the called subroutine even when not passed as arguments)
        for pn, pv in list(self._pointee_map.items()):
            if pv in self._common_var_names:
                pt = self._local_var_types.get(pn, "f2c_integer")
                self._emit(f"{_safe_ident(pn)} = reinterpret_cast<{pt}*>(*reinterpret_cast<f2c_ptr_int*>(&{_safe_ident(pv)}));")
        for alt_var, alt_labels_list in alt_labels:
            for i, lbl in enumerate(alt_labels_list):
                if lbl in self._do_loop_labels and lbl not in self._do_non_continue_labels:
                    self._emit(f"if ({alt_var} == {i + 1}) goto label_{lbl}_cont;")
                else:
                    self._emit(f"if ({alt_var} == {i + 1}) goto label_{lbl};")
        if pre_lines or alt_labels:
            self.indent_level -= 1
            self._emit("}")

    def _collect_var_refs(self, stmt: dict, names: set):
        """Collect variable names referenced in a statement tree."""
        if not isinstance(stmt, dict):
            return
        t = stmt.get("__type__", "")
        if t == "Assignment":
            tgt = stmt.get("target", {})
            if isinstance(tgt, dict):
                n = tgt.get("name", "")
                if n:
                    names.add(n.lower())
            self._collect_expr_var_refs(stmt.get("value", {}), names)
        elif t == "IfBlock":
            for s in stmt.get("then_body", []):
                self._collect_var_refs(s, names)
            for eb in stmt.get("else_if_blocks", []):
                for s in eb.get("then_body", []):
                    self._collect_var_refs(s, names)
            for s in stmt.get("else_body", []):
                self._collect_var_refs(s, names)
        elif t == "DoLoop":
            for s in stmt.get("body", []):
                self._collect_var_refs(s, names)
        elif t == "Call":
            for a in stmt.get("args", []):
                self._collect_expr_var_refs(a, names)
        elif t == "FunctionCall":
            for a in stmt.get("args", []):
                self._collect_expr_var_refs(a, names)
        elif t == "IoStatement" or "io_type" in stmt:
            for item in stmt.get("io_list", []):
                self._collect_expr_var_refs(item, names)

    def _collect_expr_var_refs(self, node, names: set):
        """Collect variable names from an expression subtree."""
        if not isinstance(node, dict):
            return
        t = node.get("__type__", "")
        if t == "Identifier":
            n = node.get("name", "")
            if n:
                names.add(n.lower())
        elif t == "BinaryOp":
            self._collect_expr_var_refs(node.get("left"), names)
            self._collect_expr_var_refs(node.get("right"), names)
        elif t == "ArrayRef":
            n = node.get("name", "")
            if n:
                names.add(n.lower())
            for idx in node.get("indices", []):
                self._collect_expr_var_refs(idx, names)

    def _emit_if(self, stmt: dict):
        # Hoist declarations for implicit variables assigned inside if-branches
        # but also referenced outside that branch, to avoid C++ scope errors.
        branch_names = set()
        for s in stmt.get("then_body", []):
            self._collect_var_refs(s, branch_names)
        for s in stmt.get("else_body", []):
            self._collect_var_refs(s, branch_names)
        for eif in stmt.get("else_if_blocks", []):
            for s in eif.get("then_body", []):
                self._collect_var_refs(s, branch_names)
        for vlow in sorted(branch_names):
            if vlow in self._pending_merge_decls:
                ctype = self._pending_merge_decls.pop(vlow)
                _skw = "static " if self.config.get("saveall", False) else ""
                self._emit(f"{_skw}{ctype} {_safe_ident(vlow)} = {{0}};")
                self._emitted_vars.add(vlow)

        cond = self._expr_str(stmt.get("condition", {}))
        # Strip f2c_logical(...) wrapper — redundant in if() context since
        # f2c_logical::operator bool() is explicit (valid in if), but the
        # wrapper is needed for WRITE output (prints T/F instead of 0/1).
        if cond.startswith("f2c_logical(") and cond.endswith(")"):
            cond = cond[12:-1]
        self._emit(f"if ({cond}) {{")
        self.indent_level += 1
        for s in stmt.get("then_body", []):
            self._emit_statement(s)
        self.indent_level -= 1

        # ELSEIF blocks
        for eif in stmt.get("else_if_blocks", []):
            econd = self._expr_str(eif.get("condition", {}))
            if econd.startswith("f2c_logical(") and econd.endswith(")"):
                econd = econd[12:-1]
            self._emit(f"}} else if ({econd}) {{")
            self.indent_level += 1
            for s in eif.get("then_body", []):
                self._emit_statement(s)
            self.indent_level -= 1

        # ELSE block
        else_body = stmt.get("else_body", [])
        if else_body:
            self._emit("} else {")
            self.indent_level += 1
            for s in else_body:
                self._emit_statement(s)
            self.indent_level -= 1

        self._emit("}")
        # Emit endif_label if present (target for GOTO jumping past the if-block)
        endif_label = stmt.get("endif_label", 0)
        if endif_label and endif_label in self._goto_target_labels:
            if endif_label not in self._used_labels:
                self._used_labels.add(endif_label)
                self._emit(f"label_{endif_label}:")

    def _emit_do(self, stmt: dict):
        var = stmt.get("var_name", "i").lower()
        start = self._expr_str(stmt.get("start", "1"))
        end = self._expr_str(stmt.get("end", "1"))
        step_val = stmt.get("step")
        step = self._expr_str(step_val) if step_val is not None else "1"
        label = stmt.get("label", 0)  # Track label to avoid duplicates in body
        construct_name = stmt.get("construct_name", "")

        # Track label so gotos targeting the loop terminal emit 'continue' not 'goto label_X'
        if label:
            self._do_loop_labels.add(label)

        # Detect whether the terminal statement is a CONTINUE or not.
        # For non-CONTINUE terminals (e.g. "10 j = j + 1"), a goto must
        # execute the terminal, not skip it with 'continue'.
        # For shared-label DO loops (e.g. do 20 ... do 20 ... 20 continue),
        # the label matches a nested DoLoop — recurse into its body.
        # terminal_label_found tracks whether this DoLoop's label matches
        # any body statement. If not, the label is a statement label (e.g.
        # "100 do 200 i = 1, 10") — emit it before the for loop so gotos
        # from outside can jump to the loop start.
        terminal_is_continue = False
        terminal_label_found = False
        if label:
            for s in stmt.get("body", []):
                if isinstance(s, dict) and s.get("label") == label:
                    terminal_label_found = True
                    nt = s.get("node_type", 0)
                    if nt == 19:  # NodeType.CONTINUE
                        terminal_is_continue = True
                    elif nt == 10:  # NodeType.DoLoop — shared label with nested DO
                        # The terminal statement is inside the nested DO's body
                        for inner_s in s.get("body", []):
                            if isinstance(inner_s, dict) and inner_s.get("label") == label:
                                if inner_s.get("node_type") == 19:
                                    terminal_is_continue = True
                                break
                    break
        if label and not terminal_is_continue:
            self._do_non_continue_labels.add(label)

        saved_do_label = self._current_do_label
        if label:
            self._current_do_label = label

        # Determine comparison operator: for negative steps, use >= (Fortran semantics)
        step_negative = False
        if isinstance(step_val, dict):
            if step_val.get("__type__") == "UnaryOp" and step_val.get("op") == "-":
                step_negative = True
            elif step_val.get("__type__") == "Literal" and isinstance(step_val.get("value"), (int, float)):
                step_negative = step_val["value"] < 0
        elif isinstance(step_val, (int, float)):
            step_negative = step_val < 0
        comp_op = ">=" if step_negative else "<="

        # Named loops get an extra scope block with exit/continue labels
        if construct_name:
            self._emit(f"// construct {construct_name}")
            self._emit("{")
            self.indent_level += 1

        # If this DoLoop's label is a statement label (not a terminal label
        # matching any body statement), emit it before the for loop so that
        # gotos from outside the loop can jump to the loop start.
        # Example: "100 do 200 i = 1, 10" where 100 is the statement label
        # and 200 is the terminal label on a body statement.
        if label and not terminal_label_found and label not in self._used_labels and label in self._goto_target_labels:
            self._used_labels.add(label)
            self._emit(f"label_{label}: ;")

        if stmt.get("is_do_while"):
            cond = self._expr_str(stmt.get("while_condition", {}))
            self._emit(f"while ({cond}) {{")
        elif var:
            if var in self._do_vars and var not in self._common_var_names:
                self._emit(f"for (f2c_integer {var} = {start}; {var} {comp_op} {end}; {var} += {step}) {{")
            elif var not in self._emitted_vars and var not in self._local_var_types and var not in self._common_var_names:
                # DO variable not tracked in _do_vars (may have been removed
                # by -= declared logic for implicit I-N range variables).
                # Declare inline to avoid "not declared in this scope" errors.
                self._do_vars.add(var)
                self._emit(f"for (f2c_integer {var} = {start}; {var} {comp_op} {end}; {var} += {step}) {{")
            else:
                self._emit(f"for ({var} = {start}; {var} {comp_op} {end}; {var} += {step}) {{")
        else:
            self._emit("for (;;) {")

        self.indent_level += 1
        for s in stmt.get("body", []):
            # Suppress label emission in body if it matches the loop label
            # (avoids duplicate labels in patterns like "do 10 ... 10 continue").
            # However, for non-CONTINUE terminals, we MUST keep the label so that
            # "goto 10" can jump to the terminal statement and execute it.
            if label and isinstance(s, dict) and s.get("label") == label:
                if terminal_is_continue:
                    nt = s.get("node_type", 0)
                    if nt == 19:  # NodeType.CONTINUE — redundant ';', skip
                        continue
                    elif nt == 10:  # NodeType.DoLoop — shared label, recurse
                        pass  # let it emit normally
            self._emit_statement(s)
        self.indent_level -= 1

        # For named loops, add continue label before closing brace
        if construct_name:
            self._emit(f"f2c_continue_{construct_name}: ;")
        # Emit internal continuation label (before closing brace) for gotos
        # from inside the loop body that target this DO loop terminal.
        # These gotos should continue the loop, not exit it.
        if label and label not in self._emitted_cont_labels and label in self._goto_target_labels and terminal_is_continue:
            self._emitted_cont_labels.add(label)
            # Emit raw label (without _cont) so goto from anywhere in the
            # function can target this DO terminal.  Only emit if not already
            # defined elsewhere (check _used_labels).
            if label not in self._used_labels:
                self._used_labels.add(label)
                self._emit(f"label_{label}: ;")
            self._emit(f"label_{label}_cont: ;")
        self._emit("}")
        if label:
            # External label (after closing brace) for forward gotos from
            # outside the loop that target this label (avoid "crosses init").
            # For non-CONTINUE terminals, the label is already placed on the
            # terminal statement inside the for-loop body — no external label.
            # For CONTINUE terminals with all-gotos-inside converted to 'continue',
            # the external label is also skipped (no jump from outside).
            if not terminal_is_continue:
                if label not in self._used_labels:
                    self._used_labels.add(label)
                    # label is already inside the body; mark used to avoid
                    # duplicate errors from _emit_label elsewhere
            elif label in self._goto_target_labels:
                pass  # CONTINUE: external label not needed (gotos → 'continue' or 'label_N_cont')

        # For named loops, close the outer scope and add exit label
        if construct_name:
            self._emit("}")
            self.indent_level -= 1
            self._emit(f"f2c_exit_{construct_name}: ;")

        if label:
            self._do_loop_labels.discard(label)
            self._do_non_continue_labels.discard(label)
            self._all_do_loop_labels.add(label)
            self._current_do_label = saved_do_label

    def _emit_computed_goto(self, stmt: dict):
        """Emit computed GOTO as a switch statement."""
        labels = stmt.get("labels", [])
        expr = stmt.get("expression", {})
        expr_str = self._expr_str(expr) if isinstance(expr, dict) else str(expr)
        if labels and expr_str:
            self._emit(f"switch ({expr_str}) {{")
            self.indent_level += 1
            for idx, lbl in enumerate(labels):
                if lbl in self._do_loop_labels and lbl == self._current_do_label:
                    if lbl in self._do_non_continue_labels:
                        self._emit(f"case {idx + 1}: goto label_{lbl};")
                    else:
                        self._emit(f"case {idx + 1}: continue;")
                elif lbl in self._do_loop_labels:
                    if lbl in self._do_non_continue_labels:
                        self._emit(f"case {idx + 1}: goto label_{lbl};")
                    else:
                        self._emit(f"case {idx + 1}: goto label_{lbl}_cont;")
                else:
                    self._emit(f"case {idx + 1}: goto label_{lbl};")
            self.indent_level -= 1
            self._emit("}")

    def _collect_all_labels(self, body: list, include_endif_labels: bool = True) -> set:
        """Collect all label values from a statement body (recursive)."""
        labels = set()
        for s in body:
            if not isinstance(s, dict):
                continue
            lbl = s.get("label", 0)
            if lbl:
                labels.add(lbl)
            t = s.get("__type__", "")
            if t == "IfBlock":
                labels.update(self._collect_all_labels(s.get("then_body", []), include_endif_labels))
                labels.update(self._collect_all_labels(s.get("else_body", []), include_endif_labels))
                for eif in s.get("else_if_blocks", []):
                    labels.update(self._collect_all_labels(eif.get("then_body", []), include_endif_labels))
                if include_endif_labels:
                    endif_lbl = s.get("endif_label", 0)
                    if endif_lbl:
                        labels.add(endif_lbl)
            elif t == "DoLoop":
                labels.update(self._collect_all_labels(s.get("body", []), include_endif_labels))
        return labels

    def _collect_labeled_do_vars(self, stmt: dict, vars_set: set):
        """Recursively collect DO loop variables whose loops have terminal labels.
        These need function-scope declaration because they may be referenced
        by goto targets after the loop body."""
        t = stmt.get("__type__", "")
        if t == "DoLoop":
            label = stmt.get("label", 0)
            var = stmt.get("var_name", "")
            if label and var:
                vars_set.add(var.lower())
            for s in stmt.get("body", []):
                if isinstance(s, dict):
                    self._collect_labeled_do_vars(s, vars_set)
        elif t == "IfBlock":
            for s in stmt.get("then_body", []):
                if isinstance(s, dict):
                    self._collect_labeled_do_vars(s, vars_set)
            for eb in stmt.get("else_if_blocks", []):
                for s in eb.get("body", []):
                    if isinstance(s, dict):
                        self._collect_labeled_do_vars(s, vars_set)
            for s in stmt.get("else_body", []):
                if isinstance(s, dict):
                    self._collect_labeled_do_vars(s, vars_set)
        elif t in ("SelectCase", "DoWhileLoop", "ForallConstruct"):
            for s in stmt.get("body", []):
                if isinstance(s, dict):
                    self._collect_labeled_do_vars(s, vars_set)

    def _collect_assign_stmt_vars(self, body: list, assign_vars: set):
        """Recursively collect ASSIGN statement target variable names from body,
        scanning into compound statements (IfBlock, DoLoop, SelectCase)."""
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("is_assign_stmt"):
                tgt = stmt.get("target", {})
                if isinstance(tgt, dict):
                    tgt_name = tgt.get("name", "").lower()
                    if tgt_name:
                        assign_vars.add(tgt_name)
            t = stmt.get("__type__", "")
            if t == "IfBlock":
                self._collect_assign_stmt_vars(stmt.get("then_body", []), assign_vars)
                self._collect_assign_stmt_vars(stmt.get("else_body", []), assign_vars)
                for eif in stmt.get("else_if_blocks", []):
                    self._collect_assign_stmt_vars(eif.get("then_body", []), assign_vars)
            elif t == "DoLoop":
                self._collect_assign_stmt_vars(stmt.get("body", []), assign_vars)
            elif t == "SelectCase":
                for case in stmt.get("cases", []):
                    if isinstance(case, (list, tuple)) and len(case) >= 2:
                        self._collect_assign_stmt_vars(case[1], assign_vars)
                    elif isinstance(case, dict):
                        self._collect_assign_stmt_vars(case.get("body", []), assign_vars)
                default_body = stmt.get("default_body", [])
                if default_body:
                    self._collect_assign_stmt_vars(default_body, assign_vars)

    def _collect_assign_target_labels(self, body: list) -> set:
        """Collect labels that are targets of ASSIGN statements (labels on Continue/statement nodes,
        excluding endif_labels from IfBlock which are never assign targets, and excluding FORMAT
        labels which cannot be assigned goto targets)."""
        all_labels = self._collect_all_labels(body, include_endif_labels=False)
        # Remove FORMAT labels (labels on Format statements — these cannot be assigned goto targets).
        def _collect_fmt_labels(stmts):
            result = set()
            for s in stmts:
                if isinstance(s, dict):
                    if s.get("__type__") == "Format" and s.get("label", 0):
                        result.add(s.get("label"))
                    for key in ("body", "then_body", "else_body"):
                        for child in s.get(key, []):
                            if isinstance(child, dict):
                                result.update(_collect_fmt_labels([child]))
                    for eif in s.get("else_if_blocks", []):
                        if isinstance(eif, dict):
                            result.update(_collect_fmt_labels(eif.get("body", [])))
                    for case in s.get("cases", []):
                        if isinstance(case, dict):
                            result.update(_collect_fmt_labels(case.get("body", [])))
            return result
        return all_labels - _collect_fmt_labels(body)

    def _collect_do_body_labels(self, body: list) -> set:
        """Recursively collect labels that appear inside DO loop bodies.
        Excludes DO terminal labels. These labels cannot be used as assigned
        GOTO targets because jumping to them would cross for-loop init."""
        result = set()
        for s in body:
            if not isinstance(s, dict):
                continue
            if s.get("__type__") == "DoLoop":
                body_labels = self._collect_all_labels(s.get("body", []), include_endif_labels=False)
                terminal = s.get("label", 0)
                if terminal:
                    body_labels.discard(terminal)
                result.update(body_labels)
                result.update(self._collect_do_body_labels(s.get("body", [])))
            elif s.get("__type__") in ("IfBlock", "SelectCase", "DoWhileLoop", "ForallConstruct"):
                for key in ("then_body", "else_body", "body"):
                    result.update(self._collect_do_body_labels(s.get(key, [])))
                for eif in s.get("else_if_blocks", []):
                    if isinstance(eif, dict):
                        result.update(self._collect_do_body_labels(eif.get("body", [])))
        return result

    def _collect_do_terminal_labels(self, body: list) -> set:
        """Pre-collect DO loop terminal labels from the AST body recursively.
        Used for assigned GOTO filtering when the GOTO appears before the
        DO loop in the source (pre-populated before emission starts)."""
        terminals = set()
        for s in body:
            if not isinstance(s, dict):
                continue
            if s.get("__type__") == "DoLoop":
                lbl = s.get("label", 0)
                if lbl:
                    terminals.add(lbl)
                terminals.update(self._collect_do_terminal_labels(s.get("body", [])))
            elif s.get("__type__") in ("IfBlock", "SelectCase", "DoWhileLoop", "ForallConstruct"):
                for key in ("then_body", "else_body", "body"):
                    terminals.update(self._collect_do_terminal_labels(s.get(key, [])))
                for eif in s.get("else_if_blocks", []):
                    if isinstance(eif, dict):
                        terminals.update(self._collect_do_terminal_labels(eif.get("body", [])))
        return terminals

    def _collect_goto_targets(self, body: list) -> set:
        """Recursively collect labels that are referenced by GOTO/computed-GOTO/
        arithmetic-IF/IO-err/IO-end statements. Only these labels need C++ labels
        (label_N:); all others can be safely omitted from generated code."""
        targets = set()
        for s in body:
            if not isinstance(s, dict):
                continue
            t = s.get("__type__", "")

            if t == "Goto":
                lbl = s.get("target_label", 0)
                if lbl:
                    targets.add(lbl)
            elif t == "ComputedGoto":
                for lbl in s.get("labels", []):
                    targets.add(lbl)
            elif t == "ArithmeticIf":
                for key in ("neg_label", "zero_label", "pos_label"):
                    lbl = s.get(key, 0)
                    if lbl:
                        targets.add(lbl)
            elif t == "IoStatement" or "io_type" in s:
                for key in ("err_label", "end_label"):
                    lbl = s.get(key, 0)
                    if lbl:
                        targets.add(lbl)
            elif t == "Call":
                # Alternate return labels (call foo(*10, *20))
                for lbl in s.get("alternate_return_labels", []):
                    if lbl:
                        targets.add(lbl)
            elif t == "IfBlock":
                lbl = s.get("endif_label", 0)
                if lbl:
                    targets.add(lbl)

            # Recurse into compound statement bodies
            if t == "IfBlock":
                targets.update(self._collect_goto_targets(s.get("then_body", [])))
                targets.update(self._collect_goto_targets(s.get("else_body", [])))
                for eif in s.get("else_if_blocks", []):
                    if isinstance(eif, dict):
                        targets.update(self._collect_goto_targets(eif.get("body", [])))
            elif t in ("DoLoop", "DoWhileLoop", "ForallConstruct"):
                targets.update(self._collect_goto_targets(s.get("body", [])))
            elif t == "SelectCase":
                for case in s.get("cases", []):
                    if isinstance(case, dict):
                        targets.update(self._collect_goto_targets(case.get("body", [])))
        return targets

    def _collect_do_continue_labels(self, body: list) -> set:
        """Collect labels of DO loops whose terminal is CONTINUE.
        Gotos targeting these labels are converted to 'continue;' in C++,
        so no label_N: label is needed."""
        labels = set()
        for s in body:
            if not isinstance(s, dict):
                continue
            t = s.get("__type__", "")
            if t == "DoLoop":
                label = s.get("label", 0)
                if label:
                    for bs in s.get("body", []):
                        if isinstance(bs, dict) and bs.get("label") == label:
                            if bs.get("node_type") == 19:  # NodeType.CONTINUE
                                labels.add(label)
                            break
                labels.update(self._collect_do_continue_labels(s.get("body", [])))
            elif t in ("IfBlock",):
                labels.update(self._collect_do_continue_labels(s.get("then_body", [])))
                labels.update(self._collect_do_continue_labels(s.get("else_body", [])))
                for eif in s.get("else_if_blocks", []):
                    if isinstance(eif, dict):
                        labels.update(self._collect_do_continue_labels(eif.get("body", [])))
        return labels

    def _has_assigned_goto(self, body: list) -> bool:
        """Check if any GOTO statement in the body has is_assigned=True."""
        for s in body:
            if not isinstance(s, dict):
                continue
            t = s.get("__type__", "")
            if t == "Goto" and s.get("is_assigned"):
                return True
            if t == "IfBlock":
                if self._has_assigned_goto(s.get("then_body", [])):
                    return True
                if self._has_assigned_goto(s.get("else_body", [])):
                    return True
                for eif in s.get("else_if_blocks", []):
                    if isinstance(eif, dict) and self._has_assigned_goto(eif.get("body", [])):
                        return True
            elif t in ("DoLoop", "DoWhileLoop", "ForallConstruct"):
                if self._has_assigned_goto(s.get("body", [])):
                    return True
            elif t == "SelectCase":
                for case in s.get("cases", []):
                    if isinstance(case, dict) and self._has_assigned_goto(case.get("body", [])):
                        return True
        return False

    def _emit_goto(self, stmt: dict):
        label = stmt.get("target_label", 0)
        if stmt.get("is_assigned"):
            var = stmt.get("label_variable", "").lower()
            allowed = stmt.get("allowed_labels", [])
            if allowed:
                # If the assigned GOTO has an explicit label list, only those
                # labels are valid targets (Fortran standard).
                all_lbls = sorted(set(allowed))
                # When generating an ENTRY function as a separate C++ function,
                # some labels from the parent subroutine may not exist in the
                # entry body (labels defined before the ENTRY point). Filter
                # to only include labels present in the current function body.
                if hasattr(self, '_all_func_labels'):
                    all_lbls = [l for l in all_lbls if l in self._all_func_labels]
            else:
                all_lbls = sorted(self._all_func_labels) if hasattr(self, '_all_func_labels') else []
                # Exclude DO loop terminal labels — jumping to them from after the
                # loop body would cross for-loop scope boundaries (goto crosses init).
                do_labels = getattr(self, '_all_do_loop_labels', self._do_loop_labels)
                all_lbls = [l for l in all_lbls if l not in do_labels]
                # Also exclude labels inside DO loop bodies — assigned GOTO cannot
                # jump into for-loop scope without crossing initialization.
                do_body_lbls = getattr(self, '_do_body_labels', set())
                all_lbls = [l for l in all_lbls if l not in do_body_lbls]
            if var and all_lbls:
                self._emit(f"switch (_f2c_assign_{var}) {{")
                self.indent_level += 1
                for lbl in all_lbls:
                    if lbl in self._do_loop_labels:
                        # DO loop terminal label — use same logic as
                        # regular GOTO (below) for correct code gen.
                        if lbl == self._current_do_label:
                            if lbl in self._do_non_continue_labels:
                                self._emit(f"case {lbl}: goto label_{lbl};")
                            else:
                                self._emit(f"case {lbl}: continue;")
                        else:
                            if lbl in self._do_non_continue_labels:
                                self._emit(f"case {lbl}: goto label_{lbl};")
                            else:
                                self._emit(f"case {lbl}: goto label_{lbl}_cont;")
                    else:
                        self._emit(f"case {lbl}: goto label_{lbl};")
                self._emit("default: break;")
                self.indent_level -= 1
                self._emit("}")
            else:
                self._emit(f"// assigned GOTO (target: {var})")
        elif label:
            # If the goto target is a DO loop terminal label,
            # emit the appropriate jump depending on whether the
            # terminal is CONTINUE (no-op) or a real statement.
            if label in self._do_loop_labels and label == self._current_do_label:
                if label in self._do_non_continue_labels:
                    self._emit(f"goto label_{label};")
                else:
                    self._emit("continue;")
            elif label in self._do_loop_labels:
                # Target is an outer loop's terminal label.
                if label in self._do_non_continue_labels:
                    # Non-CONTINUE terminal: jump to it (execute it, loop continues)
                    self._emit(f"goto label_{label};")
                else:
                    # CONTINUE terminal: jump to internal continuation label
                    # placed before the outer loop's closing brace
                    self._emit(f"goto label_{label}_cont;")
            else:
                self._emit(f"goto label_{label};")

    def _emit_return(self, stmt: dict):
        alt = stmt.get("alternate_index", 0)
        alt_var = stmt.get("alternate_var", "")
        # Only emit alternate return if index is within valid range
        alt_count = 0
        cur_name = self.current_function or ""
        callee_params = getattr(self, '_subroutine_params', {}).get(cur_name, [])
        if callee_params:
            alt_count = sum(1 for p in callee_params if p.get("type") == "alt_return")
        if alt_count > 0:
            if alt > 0 and alt <= alt_count:
                # Literal alternate return index — RAX convention
                self._emit(f"_f2c_alt_ret = {alt};")
            elif alt_var:
                # Variable-based alternate return: emit a switch on the variable
                self._emit(f"switch ({alt_var.lower()}) {{")
                self.indent_level += 1
                for i in range(1, alt_count + 1):
                    if i < alt_count:
                        self._emit(f"case {i}: _f2c_alt_ret = {i}; break;")
                    else:
                        self._emit(f"default: _f2c_alt_ret = {i}; break;")
                self.indent_level -= 1
                self._emit("}")
        if getattr(self, '_is_function', False) and not self._is_char_star_return:
            self._emit("return _result_val;")
        elif alt_count > 0:
            self._emit("return _f2c_alt_ret;")
        elif getattr(self, '_current_subr_entry_int_ret', False):
            self._emit("return 0;")
        else:
            self._emit("return;")

    def _emit_stop(self, stmt: dict):
        msg = stmt.get("message", "")
        if msg:
            try:
                val = int(msg)
                self._emit(f"f2c::stop({val});")
            except ValueError:
                self._emit(f'f2c::stop("{msg}");')
        else:
            # Bare STOP: no message, just exit (both compilers behave the same)
            self._emit("std::exit(0);")

    def _internal_target_expr(self, node) -> str:
        """Convert an internal-file target expression to C++.
        For CHARACTER arrays, returns name[0] instead of name
        since sprintf/write-to-internal requires a single fstring target."""
        if isinstance(node, dict):
            t = node.get("__type__", "")
            if t == "Identifier":
                name = node.get("name", "").lower()
                if name in getattr(self, "_char_vars", set()):
                    dims = self._get_var_dim(name)
                    if dims:
                        return f"{name}[0]"
            elif t == "ArrayRef":
                # Already has indices, _expr_str handles it
                return self._expr_str(node)
            elif t == "SubstringRef":
                return self._expr_str(node)
        return self._expr_str(node)

    def _emit_io(self, stmt: dict):
        io_type = stmt.get("io_type", "WRITE")
        err_label = stmt.get("err_label", 0)
        end_label = stmt.get("end_label", 0)

        def io_value(value):
            if isinstance(value, dict):
                return self._expr_str(value)
            s = str(value)
            # Unit specifiers can be variable names — lowercase
            if s.lstrip('-').isdigit() or s == "*":
                return s
            return _safe_ident(s.lower())

        if io_type == "WRITE":
            unit_raw = stmt.get("unit")
            # "*" means default unit (stdout = 6)
            if unit_raw == "*" or unit_raw is None:
                unit = 6
            else:
                unit = io_value(unit_raw)
            fmt = stmt.get("fmt", "*")
            if stmt.get("fmt_label"):
                fmt = self._format_labels.get(stmt.get("fmt_label"), fmt)
            # Strip outer quotes, convert Hollerith inside, re-quote if converted
            _inner = fmt.strip("'\"") if fmt else ""
            if _inner and _inner != fmt:
                _converted = self._convert_hollerith(_inner)
                if _converted != _inner:
                    fmt = "'" + _converted + "'"
                # else no Hollerith found, keep original fmt
            else:
                fmt = self._convert_hollerith(fmt)
            # IOSTAT variable
            iostat_var = stmt.get("iostat_var", "")
            iostat_suffix = f'.iostat({iostat_var})' if iostat_var else ''
            # REC for direct access
            rec_val = stmt.get("rec", 0)
            rec_suffix = f'.rec({rec_val})' if rec_val else ''
            # If fmt is a bare identifier (not *, not string, not paren format),
            # look up its DATA-initialized Hollerith value for the format.
            if fmt and fmt != "*" and not fmt.startswith("(") and not fmt.startswith("'"):
                data_vals = self._file_data_map.get(fmt.lower(), [])
                if data_vals:
                    dv = data_vals[0]
                    if isinstance(dv, tuple) and dv[0] == "HOLLERITH":
                        chars = self._hollerith_to_chars(dv[1])
                        # e.g. "4H(a) " → chars = "(a) " → fmt = "'(a)'"
                        fmt = "'(" + chars.rstrip() + ")'"
            items = stmt.get("io_list", [])
            internal = stmt.get("internal_file")
            # Only treat as internal file if target is a CHARACTER variable
            if internal and isinstance(internal, dict):
                internal_name = internal.get("name", "")
                if internal_name and internal_name.lower() not in self._char_vars:
                    internal = None  # not a character variable, treat as unit number

            # Don't hoist user-defined function calls from IO lists. Instead,
            # leave them inline in the write chain — the runtime's nested-I/O
            # suppression (f2c_write_depth counter) matches ifort behavior where
            # function-internal WRITE within an I/O statement is suppressed.
            if not internal:
                _extracted_items = []
                for _item in items:
                    _should_extract = False
                    _n_lower = ""
                    if isinstance(_item, dict) and _item.get("__type__") == "FunctionCall":
                        _n_lower = _item.get("name", "").lower()
                        if (not _item.get("is_intrinsic", False)
                                and _item.get("name", "").upper() not in FORTRAN_INTRINSIC_TO_C
                                and not self._get_var_dim(_n_lower)):
                            if _n_lower in getattr(self, '_known_subroutines', set()) or _n_lower in self._func_ret_types:
                                # Check if this is an ELEMENTAL function with array args
                                if _n_lower in self._elemental_funcs:
                                    _el_args = _item.get("args", [])
                                    _el_arr_size = self._find_elemental_array_size(_el_args)
                                    if _el_arr_size > 0:
                                        _should_extract = True  # still extract elemental array calls
                    if _should_extract:
                        # ELEMENTAL function with array args: emit ido loop via temp
                        _call_expr = self._expr_str(_item)
                        _extracted_items.append(
                            f"f2c::ido(1, {_el_arr_size}, "
                            f"[&](f2c_integer _f2c_fi) {{ return {_call_expr}[(_f2c_fi - 1)]; }})"
                        )
                    else:
                        _extracted_items.append(_item)
                items = _extracted_items

            # Hoist single user-defined function call from write I/O list.
            # When a non-intrinsic function is the sole item in a write statement,
            # ifort executes its internal WRITE as an independent I/O statement
            # (not suppressed). Hoisting prevents the runtime's nested-I/O
            # suppression from silencing the function's internal I/O.
            # Multi-item lists keep functions inline for write_stmt_1 compatibility
            # where ifort does suppress inner I/O during a multi-item write.
            if (not internal
                    and len(items) == 1
                    and isinstance(items[0], dict)
                    and items[0].get("__type__") == "FunctionCall"
                    and not items[0].get("is_intrinsic", False)):
                _hoist_item = items[0]
                _hoist_name = _hoist_item.get("name", "").lower()
                if (_hoist_name.upper() not in FORTRAN_INTRINSIC_TO_C
                        and not self._get_var_dim(_hoist_name)
                        and (_hoist_name in getattr(self, '_known_subroutines', set())
                             or _hoist_name in self._func_ret_types)):
                    _tmp_name = f"_f2c_tmp_{self._tmp_counter}"
                    self._tmp_counter += 1
                    _call_expr = self._expr_str(_hoist_item)
                    self._emit(f'auto {_tmp_name} = {_call_expr};')
                    items = [_tmp_name]

            if internal:
                # Internal WRITE: write(char_var, fmt) items
                if fmt == "*":
                    fmt_cpp = ""
                else:
                    fmt_cpp = self._fmt_str(fmt)
                # Determine the target expression
                tgt_str = self._internal_target_expr(internal) if isinstance(internal, dict) else str(internal)
                is_substring = isinstance(internal, dict) and internal.get("__type__") == "SubstringRef"
                is_arrayslice = isinstance(internal, dict) and internal.get("__type__") == "ArrayRef"
                has_implied = any(isinstance(i, dict) and i.get("__type__") == "ImpliedDo" for i in items)

                if (is_substring or is_arrayslice) and not has_implied:
                    # Substring without ImpliedDo: use sprintf_sub runtime helper
                    args_list = [self._write_item_expr(i) for i in items]
                    all_args = ", ".join(args_list)
                    args_suffix = f", {all_args}" if all_args else ""
                    if is_substring:
                        target_node = internal.get("target", {})
                        tgt = self._expr_str(target_node)
                        start = self._expr_str(internal.get("start", 1))
                        end = self._expr_str(internal.get("end", 1))
                        self._emit(f'f2c::sprintf_sub({tgt}, {start}, {end}, "{fmt_cpp}"{args_suffix});')
                    elif is_arrayslice:
                        name = internal.get("name", "").lower()
                        indices = internal.get("indices", [])
                        # indices[0] is [start, end] for a range like buf(2:4)
                        sub = indices[0] if indices else [1, 1]
                        start = self._expr_str(sub[0] if isinstance(sub, list) else sub)
                        end = self._expr_str(sub[1] if isinstance(sub, list) else sub)
                        self._emit(f'f2c::sprintf_sub({name}, {start}, {end}, "{fmt_cpp}"{args_suffix});')
                    return

                if is_substring or is_arrayslice:
                    # Substring/ArrayRef with ImpliedDo: verbose temp-buffer approach
                    # Wrap in a scope block so GOTOs crossing this section don't
                    # trigger "crosses initialization" errors for _f2c_tmp_N and
                    # _f2c_fmt, and to avoid redeclaration of _f2c_fmt when multiple
                    # such sections exist under different labels.
                    self._tmp_counter += 1
                    tmp_name = f"_f2c_tmp_{self._tmp_counter}"
                    self._emit(f'{{')
                    self.indent_level += 1
                    self._emit(f'char {tmp_name}[256] = {{}};')
                    self._emit(f'std::string _f2c_fmt = f2c::first_printf_spec("{fmt_cpp}");')
                    for idx, item in enumerate(items):
                        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                            self._emit(f'{self._ido_expr(item)}.for_each([&](const auto& _v) {{')
                            self._emit(f'    char _f2c_part{idx}[64];')
                            self._emit(f'    snprintf(_f2c_part{idx}, sizeof(_f2c_part{idx}), _f2c_fmt.c_str(), _v);')
                            self._emit(f'    strncat({tmp_name}, _f2c_part{idx}, sizeof({tmp_name}) - strlen({tmp_name}) - 1);')
                            self._emit(f'}});')
                        else:
                            args = self._write_item_expr(item)
                            self._emit(f'char _f2c_part{idx}[64];')
                            self._emit(f'snprintf(_f2c_part{idx}, sizeof(_f2c_part{idx}), _f2c_fmt.c_str(), {args});')
                            self._emit(f'strncat({tmp_name}, _f2c_part{idx}, sizeof({tmp_name}) - strlen({tmp_name}) - 1);')
                    if is_substring:
                        target = internal.get("target", {})
                        start = self._expr_str(internal.get("start", 1))
                        end = self._expr_str(internal.get("end", 1))
                        tgt_cpp = self._expr_str(target)
                        self._emit(f'for (f2c_integer _k = {start}, __j = 0; _k <= {end}; _k++, __j++) {{')
                        self._emit(f'    {tgt_cpp}(_k) = {tmp_name}[__j];')
                        self._emit(f'}}')
                    elif is_arrayslice:
                        name = internal.get("name", "").lower()
                        indices = internal.get("indices", [])
                        sub = indices[0] if indices else [1, 1]
                        start = self._expr_str(sub[0] if isinstance(sub, list) else sub)
                        end = self._expr_str(sub[1] if isinstance(sub, list) else sub)
                        self._emit(f'for (f2c_integer _k = {start}, __j = 0; _k <= {end}; _k++, __j++) {{')
                        self._emit(f'    {name}(_k) = {tmp_name}[__j];')
                        self._emit(f'}}')
                    self.indent_level -= 1
                    self._emit(f'}}')
                else:
                    # Simple target: use clean internal_write chain
                    item_parts = []
                    for item in items:
                        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                            item_parts.append(self._ido_expr(item))
                        else:
                            item_parts.append(self._write_item_expr(item))
                    items_str = ", ".join(item_parts)
                    if fmt == "*":
                        # List-directed internal WRITE: emit list-directed write
                        self._emit(f'f2c::sprintf({tgt_str}), {items_str};')
                    else:
                        self._emit(f'f2c::sprintf({tgt_str}, "{fmt_cpp}"), {items_str};')
                return

            # NAMELIST write: write(unit, nml=group)
            nml_group = stmt.get("nml_group", "")
            if nml_group:
                nml_vars = self._namelist_groups.get(nml_group.lower(), [])
                parts = [f'f2c::write_namelist({unit}, "{nml_group}")']
                for vn in nml_vars:
                    safe_vn = _safe_ident(vn.lower())
                    parts.append(f'.add("{vn}", {safe_vn})')
                self._emit(''.join(parts) + ';')
                return

            # When err_label is set, check iostat after write (the temporary
            # write_builder's destructor runs at ';' and sets iostat_var).
            def _emit_write(prefix, items_str):
                self._emit(f'{prefix}, {items_str};')
                if err_label and iostat_var:
                    self._emit(f'if ({iostat_var} != 0) goto label_{err_label};')
            def _emit_write_noitems(prefix):
                self._emit(f'{prefix};')
                if err_label and iostat_var:
                    self._emit(f'if ({iostat_var} != 0) goto label_{err_label};')

            if not fmt:
                # Unformatted: write(unit).unformatted(), val1, val2, ...
                has_implied = any(isinstance(i, dict) and i.get("__type__") == "ImpliedDo" for i in items)
                if has_implied:
                    item_parts = []
                    for item in items:
                        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                            item_parts.append(self._ido_expr(item))
                        else:
                            item_parts.append(self._write_item_expr(item))
                    items_str = ", ".join(item_parts)
                    _emit_write(f'f2c::write({unit}).unformatted(){rec_suffix}{iostat_suffix}', items_str)
                elif items:
                    items_str = ", ".join(self._write_item_expr(i) for i in items)
                    _emit_write(f'f2c::write({unit}).unformatted(){rec_suffix}{iostat_suffix}', items_str)
                else:
                    _emit_write_noitems(f'f2c::write({unit}).unformatted(){rec_suffix}{iostat_suffix}')
                return

            if fmt == "*":
                # List-directed: f2c::write(unit), a, b, c;
                def _list_item_str(item):
                    """Convert IO list item to string for list-directed write.
                    For arr_view arrays (including EQUIVALENCE aliases),
                    pass directly (write.h handles iteration).
                    For other items, use _write_item_expr (which wraps in ido)."""
                    if (isinstance(item, dict) and item.get("__type__") == "Identifier"):
                        iname = item.get("name", "").lower()
                        dims = self._get_var_dim(iname)
                        if dims and (iname in self._common_var_names or
                                     "arr_view" in self._local_var_types.get(iname, "") or "arr<" in self._local_var_types.get(iname, "")):
                            if iname in self._equiv_write_sizes:
                                return self._write_item_expr(item)
                            return _safe_ident(iname)
                    return self._write_item_expr(item)
                has_implied = any(isinstance(i, dict) and i.get("__type__") == "ImpliedDo" for i in items)
                if has_implied:
                    item_parts = []
                    for item in items:
                        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                            item_parts.append(self._ido_expr(item))
                        else:
                            item_parts.append(_list_item_str(item))
                    items_str = ", ".join(item_parts)
                    _emit_write(f'f2c::write({unit}){iostat_suffix}', items_str)
                elif items:
                    items_str = ", ".join(_list_item_str(i) for i in items)
                    _emit_write(f'f2c::write({unit}){iostat_suffix}', items_str)
                else:
                    _emit_write_noitems(f'f2c::write({unit}){iostat_suffix}')
            else:
                # Formatted: f2c::write(unit, fmt), ... or f2c::write(unit, fmt).advance("NO"), ...
                fmt_cpp = self._fmt_str(fmt)
                advance = (stmt.get("advance") or "").upper()
                has_implied = any(isinstance(i, dict) and i.get("__type__") == "ImpliedDo" for i in items)
                w = f'f2c::write({unit}, "{fmt_cpp}")'
                if rec_suffix: w += rec_suffix
                if iostat_var: w += f'.iostat({iostat_var})'
                if advance == "NO": w += '.advance("NO")'
                if has_implied:
                    item_parts = []
                    for item in items:
                        if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                            item_parts.append(self._ido_expr(item))
                        else:
                            item_parts.append(self._write_item_expr(item))
                    items_str = ", ".join(item_parts)
                    _emit_write(w, items_str)
                else:
                    items_str = ", ".join(self._write_item_expr(i) for i in items)
                    if items_str:
                        _emit_write(w, items_str)
                    else:
                        _emit_write_noitems(w)

        elif io_type == "PRINT":
            fmt = stmt.get("fmt", "*")
            items = stmt.get("io_list", [])
            # Build items_str with implied-DO support
            def _print_item_str(item):
                """Convert PRINT IO list item to string.
                For list-directed PRINT with arr_view/arr arrays, pass directly.
                For other items, delegate to existing logic."""
                if (fmt == "*" and isinstance(item, dict)
                        and item.get("__type__") == "Identifier"):
                    iname = item.get("name", "").lower()
                    dims = self._get_var_dim(iname)
                    if dims and (iname in self._common_var_names or
                                 "arr_view" in self._local_var_types.get(iname, "") or "arr<" in self._local_var_types.get(iname, "")):
                        return _safe_ident(iname)
                return None  # fall through to normal handling
            def _print_items_str(its):
                parts = []
                for i in its:
                    if isinstance(i, dict) and i.get("__type__") == "ImpliedDo":
                        parts.append(self._ido_expr(i))
                    else:
                        # Try arr_view/arr shortcut first
                        _short = _print_item_str(i)
                        if _short is not None:
                            parts.append(_short)
                            continue
                        # Normal handling
                        fn = i.get("name", "") if isinstance(i, dict) else ""
                        if isinstance(i, dict) and i.get("__type__") == "FunctionCall" and fn and fn.upper() in FORTRAN_INTRINSIC_TO_C:
                            # Check if this name is a local array variable (shadowing the intrinsic)
                            if self._get_var_dim(fn.lower()):
                                parts.append(self._write_item_expr(i))
                                continue
                            # Fortran intrinsic: use inline call (returns value directly)
                            sym = FORTRAN_INTRINSIC_TO_C[fn.upper()]
                            args = i.get("args", [])
                            arg_strs = [self._expr_str(a) for a in args]
                            # DBLE on an already-double argument is a no-op.
                            # Skip the call since the runtime has no dble(double).
                            if fn.upper() == "DBLE" and args:
                                a0 = args[0]
                                if isinstance(a0, dict) and a0.get("__type__") == "Identifier":
                                    aname = a0.get("name", "").lower()
                                    atype = self._local_var_types.get(aname, "")
                                    if atype == "f2c_double":
                                        parts.append(arg_strs[0])
                                        continue
                            # SIZEOF on arr/arr_view: total bytes = element_count * sizeof(element)
                            if fn.upper() == "SIZEOF" and args:
                                first_arg = args[0]
                                if isinstance(first_arg, dict) and first_arg.get("__type__") == "Identifier":
                                    aname = first_arg.get("name", "").lower()
                                    vtype = self._local_var_types.get(aname, "")
                                    if "arr<" in vtype or "arr_view<" in vtype:
                                        _et = self._arr_element_type(vtype)
                                        parts.append(f"({_safe_ident(aname)}.size() * sizeof({_et}))")
                                        continue
                            # Handle multi-arg min/max: wrap in {} for initializer_list
                            if sym in ("std::min", "std::max") and len(arg_strs) > 2:
                                parts.append(f"{sym}({{{', '.join(arg_strs)}}})")
                            else:
                                parts.append(f"{sym}({', '.join(arg_strs)})")
                        elif (fn.lower() in self._elemental_funcs
                              and fn.lower() in getattr(self, '_func_ret_types', {})):
                            # ELEMENTAL function with array args: extract via ido
                            _el_args = i.get("args", [])
                            _el_arr_size = self._find_elemental_array_size(_el_args)
                            if _el_arr_size > 0:
                                _call_expr = self._expr_str(i)
                                parts.append(
                                    f"f2c::ido(1, {_el_arr_size}, "
                                    f"[&](f2c_integer _f2c_fi) {{ return {_call_expr}[(_f2c_fi - 1)]; }})"
                                )
                            else:
                                # Not an elemental array call — leave inline
                                parts.append(self._expr_str(i))
                        else:
                            # Leave non-elemental function calls inline in the write
                            # chain so the runtime's nested-I/O suppression applies.
                            parts.append(self._write_item_expr(i))
                return ", ".join(parts)
            # Resolve format label references (same as WRITE)
            if stmt.get("fmt_label"):
                fmt = self._format_labels.get(stmt.get("fmt_label"), fmt)
            # Convert Hollerith format: (3hXuW) → (XuW)
            fmt = self._convert_hollerith(fmt)
            # If fmt is a bare identifier, resolve Hollerith DATA
            if fmt and fmt != "*" and not fmt.startswith("(") and not fmt.startswith("'"):
                data_vals = self._file_data_map.get(fmt.lower(), [])
                if data_vals:
                    dv = data_vals[0]
                    if isinstance(dv, tuple) and dv[0] == "HOLLERITH":
                        chars = self._hollerith_to_chars(dv[1])
                        fmt = "'(" + chars.rstrip() + ")'"
            if fmt == "*":
                if items:
                    self._emit(f'f2c::write(6), {_print_items_str(items)};')
                else:
                    self._emit(f'f2c::write(6);')
            elif not fmt:
                # Empty format, no label — list-directed
                if items:
                    self._emit(f'f2c::write(6), {_print_items_str(items)};')
                else:
                    self._emit(f'f2c::write(6);')
            elif fmt.startswith("'") or fmt.startswith('"'):
                # Quoted format string
                fmt_cpp = self._fmt_str(fmt)
                # Check if fmt_cpp is a pure string (no format specifiers) → list-directed print
                import re as _fmt_re
                # Only match format specifiers like I3, F10.3, E12.5, 3X, A, etc.
                has_fmt_spec = bool(_fmt_re.search(r'\d*[ifedlg]\d*|\d+x', fmt_cpp, _fmt_re.IGNORECASE))
                if not has_fmt_spec and '/' not in fmt_cpp and ',' not in fmt_cpp:
                    # Pure string from Hollerith — emit as formatted write with
                    # the original Hollerith format (e.g. "3HXuW") so the runtime
                    # parser correctly handles Hollerith content that resembles
                    # format edit descriptors (e.g. 'X' in "XuW").
                    self._emit(f'f2c::write(6, "{fmt}");')
                else:
                    items_str = _print_items_str(items)
                    if items_str:
                        self._emit(f'f2c::write(6, "{fmt_cpp}"), {items_str};')
                    else:
                        self._emit(f'f2c::write(6, "{fmt_cpp}");')
            elif fmt.startswith("("):
                # Unquoted format spec (from label) — keep parentheses
                fmt_cpp = fmt
                items_str = _print_items_str(items)
                if items_str:
                    self._emit(f'f2c::write(6, "{fmt_cpp}"), {items_str};')
                else:
                    self._emit(f'f2c::write(6, "{fmt_cpp}");')
            else:
                # Variable format or function-call format — fmt is an identifier
                fmt_var = fmt.lower()
                fmt_expr = stmt.get("fmt_expr")
                # Check if fmt is a function call expression (from fmt_expr)
                if fmt_expr and isinstance(fmt_expr, dict) and fmt_expr.get("__type__") == "FunctionCall":
                    # Use _expr_str which properly handles ABI calling conventions,
                    # especially for CHARACTER-returning functions (hidden result buffer).
                    fn_result = self._expr_str(fmt_expr)
                    items_str = _print_items_str(items)
                    if items_str:
                        self._emit(f'f2c::write(6, {fn_result}.data()), {items_str};')
                    else:
                        self._emit(f'f2c::write(6, {fn_result}.data());')
                elif fmt.upper() in self._known_subroutines:
                    # Known function name but no expression — emit as comment
                    self._emit(f"// PRINT format is function {fmt_var}, args not available")
                    items_str = _print_items_str(items)
                    if items_str:
                        self._emit(f'f2c::write(6, "{fmt_var}"), {items_str};')
                    else:
                        self._emit(f'f2c::write(6, "{fmt_var}");')
                else:
                    items_str = _print_items_str(items)
                    if items_str:
                        self._emit(f'f2c::write(6, {fmt_var}.data()), {items_str};')
                    else:
                        self._emit(f'f2c::write(6, {fmt_var}.data());')

        elif io_type == "OPEN":
            fname = stmt.get("file", "")
            newunit_var = stmt.get("newunit", "")
            unit_raw = stmt.get("unit")
            if newunit_var:
                # NEWUNIT= specifier: auto-assign a unit number
                parts = [f'f2c::open().newunit({newunit_var})']
            elif unit_raw is None or unit_raw == "*":
                parts = [f'f2c::open(6)']
            else:
                unit = io_value(unit_raw)
                parts = [f'f2c::open({unit})']
            status = stmt.get("status", "")
            access = stmt.get("access", "")
            form = stmt.get("form", "")
            blank = stmt.get("blank", "")
            recl = stmt.get("recl", "")
            action = stmt.get("action", "")
            position = stmt.get("position", "")
            delim = stmt.get("delim", "")
            open_iostat = stmt.get("iostat_var", "")
            if fname:
                if isinstance(fname, dict):
                    fexpr = self._expr_str(fname)
                    parts.append(f'.file({fexpr})')
                elif str(fname).lower() in getattr(self, "_char_vars", set()):
                    parts.append(f'.file({fname})')
                else:
                    parts.append(f'.file("{fname}")')
            if action: parts.append(f'.action("{action}")')
            if status: parts.append(f'.status("{status}")')
            if delim: parts.append(f'.delim("{delim}")')
            if access: parts.append(f'.access("{access}")')
            if form: parts.append(f'.form("{form}")')
            if blank: parts.append(f'.blank("{blank}")')
            if stmt.get("pad", ""): parts.append(f'.pad("{stmt["pad"]}")')
            if position: parts.append(f'.position("{position}")')
            if recl:
                # gfortran: RECL in bytes; ifort etc: RECL in 4-byte words → multiply by 4
                if "gfortran" not in self.fortran_compiler:
                    parts.append(f'.recl(({recl}) * 4)')
                else:
                    parts.append(f'.recl({recl})')
            if open_iostat: parts.append(f'.iostat({open_iostat})')
            self._emit(''.join(parts) + ';')

        elif io_type == "CLOSE":
            unit = io_value(stmt.get("unit", 1))
            status = stmt.get("status", "")
            if status:
                self._emit(f'f2c::close({unit}).status("{status}");')
            else:
                self._emit(f'f2c::close({unit});')

        elif io_type == "REWIND":
            unit_raw = stmt.get("unit")
            if unit_raw is None: unit_raw = 1
            unit = io_value(unit_raw)
            self._emit(f'f2c::rewind({unit});')

        elif io_type == "BACKSPACE":
            unit = io_value(stmt.get("unit", 1))
            self._emit(f'f2c::backspace({unit});')

        elif io_type == "ENDFILE":
            unit = io_value(stmt.get("unit", 1))
            self._emit(f'f2c::endfile({unit});')

        elif io_type == "INQUIRE":
            unit_raw = stmt.get("unit")
            file_val = stmt.get("file", "")
            err_label_v = stmt.get("err_label", 0)
            if file_val:
                if isinstance(file_val, dict):
                    # Variable reference — no quotes
                    fname = _safe_ident(file_val.get("name", "?").lower())
                    chain = f'f2c::inquire_file({fname})'
                else:
                    # String literal — wrap in quotes
                    chain = f'f2c::inquire_file("{file_val}")'
            elif unit_raw is not None:
                chain = f'f2c::inquire({io_value(unit_raw)})'
            else:
                self._emit("// INQUIRE: no unit or file")
                return
            # Boolean/INTEGER specifiers
            for spec_attr, spec_key in [
                ("exist_var", "exist"), ("opened_var", "opened"),
                ("named_var", "named"), ("number_var", "number"),
                ("recl_var", "recl"), ("nextrec_var", "nextrec"),
            ]:
                vn = stmt.get(spec_attr)
                if vn and isinstance(vn, dict):
                    chain += f'.{spec_key}({vn.get("name","?").lower()})'
            # String/CHARACTER specifiers
            for spec_attr, spec_key in [
                ("name_var", "name"), ("sequential_var", "sequential"),
                ("direct_var", "direct"), ("access_var", "access"),
                ("blank_var", "blank"), ("formatted_var", "formatted"),
                ("form_var", "form"),
            ]:
                vn = stmt.get(spec_attr)
                if vn and isinstance(vn, dict):
                    chain += f'.{spec_key}({vn.get("name","?").lower()}.data(), {vn.get("name","?").lower()}.capacity())'
            self._emit(f"{chain};")

        elif io_type == "READ":
            unit = io_value(stmt.get("unit") or 5)
            internal_file = stmt.get("internal_file")
            fmt = stmt.get("fmt", "*")
            if stmt.get("fmt_label"):
                fmt = self._format_labels.get(stmt.get("fmt_label"), fmt)
            fmt = self._convert_hollerith(fmt)
            # If fmt is a bare identifier, resolve Hollerith DATA
            if fmt and fmt != "*" and not fmt.startswith("(") and not fmt.startswith("'"):
                data_vals = self._file_data_map.get(fmt.lower(), [])
                if data_vals:
                    dv = data_vals[0]
                    if isinstance(dv, tuple) and dv[0] == "HOLLERITH":
                        chars = self._hollerith_to_chars(dv[1])
                        fmt = "'(" + chars.rstrip() + ")'"
            iostat_var = stmt.get("iostat_var", "")
            iostat_suffix = f'.iostat({iostat_var})' if iostat_var else ''
            rec_val = stmt.get("rec", 0)
            rec_suffix = f'.rec({rec_val})' if rec_val else ''
            pos_val = stmt.get("pos", 0)
            pos_suffix = f'.pos({pos_val})' if pos_val else ''
            items = stmt.get("io_list", [])
            # For READ with implied-DO items, expand them inline so read
            # values go directly into the target variables (not temp copies)
            item_parts = []
            for item in items:
                if isinstance(item, dict) and item.get("__type__") == "ImpliedDo":
                    item_parts.extend(self._read_expand_implied_do(item))
                else:
                    item_parts.append(self._expr_str(item))
            items_str = ", ".join(item_parts)
            items_part = f", {items_str}" if items_str else ""
            _has_err = bool(err_label or end_label)
            if internal_file:
                # Disambiguate internal vs file read: if the unit variable
                # is not a CHARACTER variable, it's a file read (not internal).
                _is_char_unit = False
                if isinstance(internal_file, dict):
                    _iname = internal_file.get("name", "").lower()
                    if _iname in self._char_vars:
                        _is_char_unit = True
                elif isinstance(internal_file, str):
                    if internal_file.lower() in self._char_vars:
                        _is_char_unit = True
                if not _is_char_unit and isinstance(internal_file, (dict, str)):
                    # INTEGER unit variable → treat as file read, not internal
                    internal_file = None
            if internal_file:
                # Internal file READ: read_str(buf, fmt), items;
                tgt_str = self._internal_target_expr(internal_file) if isinstance(internal_file, dict) else str(internal_file)
                if _has_err:
                    self._emit("{")
                    if fmt == "*":
                        self._emit(f'auto _f2c_rd = f2c::read_str({tgt_str});')
                    elif not fmt:
                        self._emit(f'auto _f2c_rd = f2c::read_str({tgt_str});')
                    else:
                        fmt_cpp = self._fmt_str(fmt)
                        self._emit(f'auto _f2c_rd = f2c::read_str({tgt_str}, "{fmt_cpp}");')
                    if iostat_var:
                        self._emit(f'_f2c_rd.iostat({iostat_var});')
                    self._emit(f'_f2c_rd{items_part};')
                    if err_label:
                        self._emit(f'if (!_f2c_rd.ok()) goto label_{err_label};')
                    if end_label:
                        self._emit(f'if (_f2c_rd.was_eof() || (_f2c_rd.fp && feof(_f2c_rd.fp))) goto label_{end_label};')
                    self._emit("}")
                else:
                    if fmt == "*":
                        self._emit(f'f2c::read_str({tgt_str}){iostat_suffix}{items_part};')
                    elif not fmt:
                        self._emit(f'f2c::read_str({tgt_str}){iostat_suffix}{items_part};')
                    else:
                        fmt_cpp = self._fmt_str(fmt)
                        self._emit(f'f2c::read_str({tgt_str}, "{fmt_cpp}"){iostat_suffix}{items_part};')
                return
            # NAMELIST read: read(unit, nml=group, iostat=ios)
            nml_group = stmt.get("nml_group", "")
            if nml_group:
                nml_vars = self._namelist_groups.get(nml_group.lower(), [])
                parts = [f'f2c::read_namelist({unit}, "{nml_group}")']
                for vn in nml_vars:
                    safe_vn = _safe_ident(vn.lower())
                    parts.append(f'.add("{vn}", {safe_vn})')
                if iostat_var:
                    parts.append(f'.iostat({iostat_var})')
                self._emit(''.join(parts) + ';')
                return

            elif _has_err:
                # File read with err=/end=: capture read_builder to check ok()
                self._emit("{")
                if fmt == "*" or not fmt:
                    self._emit(f'auto _f2c_rd = f2c::read({unit});')
                    if not fmt:
                        self._emit(f'_f2c_rd.unformatted();')
                else:
                    fmt_cpp = self._fmt_str(fmt)
                    self._emit(f'auto _f2c_rd = f2c::read({unit}, "{fmt_cpp}");')
                if rec_val:
                    self._emit(f'_f2c_rd{rec_suffix};')
                if pos_val:
                    self._emit(f'_f2c_rd{pos_suffix};')
                if iostat_var:
                    self._emit(f'_f2c_rd.iostat({iostat_var});')
                if items_part:
                    self._emit(f'_f2c_rd{items_part};')
                else:
                    # No data items: still need to consume a record for
                    # proper end=/err= detection (e.g. read(5,'()',end=20))
                    self._emit('_f2c_rd._consume_record();')
                if err_label:
                    self._emit(f'if (!_f2c_rd.ok()) goto label_{err_label};')
                if end_label:
                    self._emit(f'if (_f2c_rd.was_eof() || (_f2c_rd.fp && feof(_f2c_rd.fp))) goto label_{end_label};')
                self._emit("}")
            elif not fmt:
                # Unformatted: read(unit) val1, val2, ...
                self._emit(f'f2c::read({unit}){rec_suffix}{pos_suffix}.unformatted(){iostat_suffix}{items_part};')
            elif fmt == "*":
                # List-directed
                self._emit(f'f2c::read({unit}){rec_suffix}{pos_suffix}{iostat_suffix}{items_part};')
            else:
                fmt_cpp = self._fmt_str(fmt)
                self._emit(f'f2c::read({unit}, "{fmt_cpp}"){rec_suffix}{pos_suffix}{iostat_suffix}{items_part};')

    def _read_expand_implied_do(self, item: dict) -> list:
        """Expand a READ ImpliedDo into a list of expression strings with
        literal index values substituted. This ensures read values go
        directly into the target variables instead of temp copies."""
        var = item.get("var", "i").lower()
        start = self._expr_str(item.get("start", 1))
        end = self._expr_str(item.get("end", 1))
        body = item.get("body")
        try:
            s_val = int(start) if start.lstrip('-').isdigit() else None
            e_val = int(end) if end.lstrip('-').isdigit() else None
        except (ValueError, AttributeError):
            return [self._ido_expr(item)]  # fallback: use ido
        if s_val is None or e_val is None:
            return [self._ido_expr(item)]
        step = item.get("step")
        step_val = int(self._expr_str(step)) if step else 1
        results = []
        for idx in range(s_val, e_val + 1, step_val):
            # Substitute the loop variable in the body expression
            if isinstance(body, dict):
                # For simple body, get expression and replace var
                expr = self._expr_str(body)
                # Simple token replacement of var name
                import re
                expr = re.sub(r'\b' + re.escape(var) + r'\b', str(idx), expr)
                results.append(expr)
            elif isinstance(body, list):
                for b in body:
                    expr = self._expr_str(b)
                    import re
                    expr = re.sub(r'\b' + re.escape(var) + r'\b', str(idx), expr)
                    results.append(expr)
        return results

    def _emit_implied_do(self, item: dict, unit: int, fmt: str = None):
        """Emit f2c::ido() for implied-DO instead of expanding into for loops."""
        do_var = item.get("var", "i").lower()
        start = self._expr_str(item.get("start", 1))
        end = self._expr_str(item.get("end", 1))
        step = item.get("step")
        body = item.get("body")

        # Build the body expression as a lambda
        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            # Nested: pass do_var for value-capture in inner lambdas
            body_str = self._ido_expr(body, [do_var])
        elif isinstance(body, list):
            # Multiple body items
            parts = [self._ido_expr(b, [do_var]) if isinstance(b, dict) and b.get("__type__") == "ImpliedDo"
                     else self._expr_str(b) for b in body]
            body_str = f"std::make_tuple({', '.join(p for p in parts if p)})"
        else:
            body_str = self._expr_str(body)

        if step:
            step_str = self._expr_str(step)
            ido_call = f"f2c::ido({start}, {end}, {step_str}, [&](f2c_integer {do_var}) {{ return {body_str}; }})"
        else:
            ido_call = f"f2c::ido({start}, {end}, [&](f2c_integer {do_var}) {{ return {body_str}; }})"

        # Emit as part of write statement
        if fmt:
            self._emit(f'f2c::write({unit}, "{self._fmt_str(fmt)}"), {ido_call};')
        else:
            self._emit(f'f2c::write({unit}), {ido_call};')

    def _ido_expr(self, item: dict, outer_vars: list = None) -> str:
        """Generate f2c::ido() expression string for nested implied-DO.
        outer_vars: list of outer loop variable names that need value-capture
                    to avoid dangling references in nested lambdas.
        """
        if outer_vars is None:
            outer_vars = []
        do_var = item.get("var", "i").lower()
        start = self._expr_str(item.get("start", 1))
        end = self._expr_str(item.get("end", 1))
        step = item.get("step")
        body = item.get("body")

        if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
            # Nested: pass outer_vars + current do_var for value-capture
            body_str = self._ido_expr(body, outer_vars + [do_var])
        elif isinstance(body, list):
            parts = [self._ido_expr(b, outer_vars + [do_var]) if isinstance(b, dict) and b.get("__type__") == "ImpliedDo"
                     else self._expr_str(b) for b in body]
            body_str = f"std::make_tuple({', '.join(p for p in parts if p)})"
        else:
            body_str = self._expr_str(body)

        # If body just returns the loop variable itself (e.g., (i,i=2,3)),
        # emit a plain for-loop that modifies the outer variable directly
        if body_str == do_var:
            step_val = self._expr_str(step) if step else "1"
            # Check if the loop variable is a COMMON-block variable (common_ref).
            # common_ref<T> doesn't support static_cast<common_ref<T>>(int)
            # in ido_ref's for_each, so emit a direct for-loop instead.
            if do_var in getattr(self, '_common_var_names', set()):
                return f"f2c::ido_ref({start}, {end}, {step_val}, *({do_var}._ptr))"
            return f"f2c::ido_ref({start}, {end}, {step_val}, {do_var})"

        # Build capture: [&] for refs, but outer_vars by value to avoid dangling
        if outer_vars:
            capture = "[&, " + ", ".join(outer_vars) + "]"
        else:
            capture = "[&]"

        if step:
            step_str = self._expr_str(step)
            return f"f2c::ido({start}, {end}, {step_str}, {capture}(f2c_integer {do_var}) {{ return {body_str}; }})"
        else:
            return f"f2c::ido({start}, {end}, {capture}(f2c_integer {do_var}) {{ return {body_str}; }})"

    def _emit_type_declaration(self, stmt: dict):
        """Emit a C++ struct for a Fortran TYPE :: name ... END TYPE declaration."""
        name = stmt.get("name", "")
        members = stmt.get("members", [])
        is_sequence = stmt.get("is_sequence", False)

        if not name:
            return

        # Skip emission if this type was already emitted in the header
        # (the header carries all derived type definitions for ABI visibility)
        derived_defs = getattr(self, '_derived_type_defs', {})
        if name.lower() in derived_defs:
            return

        self._emit(f"struct {name} {{")
        self.indent_level += 1
        for m in members:
            mtype = m.get("var_type", "INTEGER")
            mkind = m.get("kind", 0)
            mname = m.get("name", "")
            mname = _safe_ident(mname)
            mdims = m.get("dimension", [])
            minit = m.get("initial_value", None)
            mchar_len = m.get("char_len", 0)
            is_pointer = m.get("is_pointer", False)

            # Determine the C++ field type
            if mkind:
                kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                            "REAL": {4: "REAL*4", 8: "REAL*8", 16: "REAL*16"},
                            "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                            "COMPLEX": {4: "COMPLEX*8", 8: "COMPLEX*16", 16: "COMPLEX*32"}}
                mapped = kind_map.get(mtype, {}).get(mkind)
                if mapped:
                    mtype = mapped
            if mtype == "CHARACTER" and mchar_len > 0:
                ctype = f"f2c::fstring<{mchar_len}>"
            elif mtype == "CHARACTER":
                ctype = "char"
            else:
                ctype = self._c_type(mtype)

            # Handle POINTER array members: real, pointer :: data(:) → f2c::ptr_array<f2c_real>
            if is_pointer and mdims:
                ctype = f"f2c::ptr_array<{ctype}>"
                dim_str = ""
                init_str = ""
                field_str = f"{ctype} {mname}"
                self._emit(f"{field_str};")
                continue

            # Handle array members: flags(3) → f2c_integer flags[3]
            dim_str = ""
            if mdims:
                dim_strs = []
                for d in mdims:
                    if isinstance(d, list) and len(d) == 1:
                        dim_strs.append(str(d[0]))
                    elif isinstance(d, list) and len(d) == 2:
                        if isinstance(d[0], int) and isinstance(d[1], int):
                            dim_strs.append(str(d[1] - d[0] + 1))
                        elif isinstance(d[1], int):
                            dim_strs.append(str(d[1]))
                        else:
                            dim_strs.append(str(d[1]))
                    else:
                        dim_strs.append(str(d))
                dim_str = "[" + "][".join(dim_strs) + "]"

            # Handle initial value
            init_str = ""
            if minit is not None:
                if isinstance(minit, dict):
                    if minit.get("__type__") == "FunctionCall":
                        args = minit.get("args", [])
                        val_strs = []
                        for arg in args:
                            if isinstance(arg, dict) and arg.get("__type__") == "BinaryOp" and arg.get("op") == "=":
                                val_strs.append(self._expr_str(arg.get("right")))
                            else:
                                val_strs.append(self._expr_str(arg))
                        init_str = "{" + ", ".join(val_strs) + "}"
                    elif minit.get("__type__") == "Literal":
                        init_str = "{" + self._expr_str(minit) + "}"
                    elif minit.get("__type__") == "ArrayConstructor":
                        vals = minit.get("values", [])
                        val_strs = [self._expr_str(v) for v in vals]
                        init_str = "{" + ", ".join(val_strs) + "}"
                else:
                    init_str = "{" + str(minit) + "}"

            field_str = f"{ctype} {mname}{dim_str}"
            if init_str:
                field_str += f" = {init_str}"
            self._emit(f"{field_str};")

        self.indent_level -= 1
        self._emit("};")
        self._emit()

    def _emit_declaration(self, stmt: dict, skip_names: set = None, data_map: dict = None,
                          save_names: set = None, unit: dict = None):
        """Emit C++ variable declarations, skipping parameter names. Merges DATA initializers.
        save_names: set of variable names that need 'static' storage (Fortran SAVE).
        unit: the program unit dict for resolving IMPLICIT typing rules."""
        var_type = stmt.get("var_type", "")
        # COMMON: variables are already emitted at file scope — skip
        if var_type == "COMMON":
            return
        # EXTERNAL: collect subroutine names, no variable declaration needed
        if var_type == "EXTERNAL":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if vname:
                    self._external_names.add(vname)
                    # Restore declared type if it was recorded from a preceding declaration
                    if vname in self._known_func_declared_types:
                        self._local_var_types[vname] = self._known_func_declared_types[vname]
            return
        if var_type == "PARAMETER":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "")
                if not vname or vname.lower() in skip_names:
                    continue
                vlow = vname.lower()
                # Use explicit type if available, otherwise implicit rules
                vi_explicit_type = vi.get("var_type", "")
                if vi_explicit_type:
                    c_type = self._c_type(vi_explicit_type)
                else:
                    c_type = self._get_implicit_type({"body": []}, vname)
                value = vi.get("initial_value", 0)
                # Handle CHARACTER PARAMETER: value like 'helLo' → fstring<N>
                if vi_explicit_type == "CHARACTER" or (isinstance(value, dict) and
                    value.get("lit_type") == "CHARACTER"):
                    val_str = self._expr_str(value)
                    char_len = vi.get("char_len", 0) or len(val_str) - 2  # strip quotes
                    if char_len < 1:
                        char_len = 1
                    safe_vlow = _safe_ident(vlow)
                    char_type = f"f2c::fstring<{char_len}>"
                    self._emit(f"{char_type} {safe_vlow} = {val_str};")
                    self._local_var_types[vlow] = char_type
                # Handle HOLLERITH PARAMETER for INTEGER type: 4hSTAT → int bit pattern
                elif isinstance(value, dict) and value.get("lit_type") == "HOLLERITH":
                    h_str = str(value.get("value", "0"))
                    int_size = self._hollerith_int_size(c_type)
                    int_str = CppGenerator._hollerith_to_f2c_call(h_str, int_size, c_type)
                    self._emit(f"constexpr {c_type} {_safe_ident(vlow)} = {int_str};")
                    self._local_var_types[vlow] = c_type
                else:
                    expr_str = self._expr_str(value)
                    # COMPLEX literal type must match the target variable type.
                    # A plain (re, im) literal defaults to f2c_complex (float components),
                    # but when assigned to an f2c_dcomplex target it should be f2c_dcomplex.
                    if (isinstance(value, dict) and value.get("lit_type") == "COMPLEX"
                            and "f2c_dcomplex" in c_type):
                        expr_str = expr_str.replace("f2c_complex{", "f2c_dcomplex{", 1)
                    # Collect variable references from the expression AST to detect
                    # dependencies on non-constexpr PARAMETERs (e.g., n4 used by n5).
                    if self._has_non_constexpr_dep(value):
                        is_constexpr = False
                    elif "::" in expr_str:
                        is_constexpr = False
                    elif c_type in ("f2c_dcomplex", "f2c_complex", "f2c::f2c_dcomplex", "f2c::f2c_complex"):
                        is_constexpr = False
                    else:
                        is_constexpr = True
                    kw = "constexpr " if is_constexpr else ""
                    if not is_constexpr:
                        self._non_constexpr_params.add(vlow)
                    self._emit(f"{kw}{c_type} {_safe_ident(vlow)} = {expr_str};")
                    self._local_var_types[vlow] = c_type
                self._emitted_vars.add(vlow)
                self._parameter_vars.add(vlow)
            return
        elif not var_type:
            c_type = self._c_type("REAL")
        else:
            # Handle kind-suffixed types: INTEGER*2, REAL*4, etc.
            kind = stmt.get("kind", 0)
            if kind:
                kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                            "REAL": {4: "REAL*4", 8: "REAL*8", 16: "REAL*16"},
                            "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                            "COMPLEX": {4: "COMPLEX*8", 8: "COMPLEX*16", 16: "COMPLEX*32"}}
                mapped = kind_map.get(var_type, {}).get(kind)
                if mapped:
                    var_type = mapped
            c_type = self._c_type(var_type)
        if skip_names is None:
            skip_names = set()
        if data_map is None:
            data_map = {}
        if save_names is None:
            save_names = set()
        char_len = stmt.get("length", 0)  # declaration-level fallback
        # Track character variable names for IO list spacing
        if var_type == "CHARACTER":
            for vi in stmt.get("variables", []):
                self._char_vars.add(vi.get("name", "").lower())
        for vi in stmt.get("variables", []):
            vname = vi.get("name", "").lower()
            if vname in skip_names:
                continue
            # Skip already-emitted variables (e.g. REAL a,b + DIMENSION a(3))
            if vname in self._emitted_vars:
                continue
            dims = vi.get("dimension", [])
            # Skip: variable name matches EXTERNAL function — no local variable needed
            if vname in self._external_names:
                self._local_var_types[vname] = c_type if var_type not in ("", "IMPLICIT") else "f2c_integer"
                continue
            # Skip: bare-type variable name used as FunctionCall target in this
            # scope (e.g. INTEGER CORWDS used as CORWDS(I,J) — this declares
            # the return type of an external function, not a local variable).
            # Only applies when there is NO dimension — dimensioned arrays like
            # IDATA(24) used as IDATA(I) are array refs, not function calls.
            _func_call_names = getattr(self, '_current_func_call_names', set())
            if vname in _func_call_names and not dims:
                self._local_var_types[vname] = c_type if var_type not in ("", "IMPLICIT") else "f2c_integer"
                continue
            # Skip: variable name matches a known function/subroutine defined in this file
            # BUT for EXTERNAL names, record the declared type for ABI type-mismatch handling
            # ALSO skip if this is DIMENSION-only (no explicit type) — the function/subroutine
            # name takes precedence.  For explicit type declarations (e.g. DOUBLE PRECISION DKL),
            # the local variable declaration takes precedence over the external function name.
            if vname.upper() in self._known_subroutines:
                if vname in self._external_names:
                    # External function: record type but skip variable declaration
                    self._local_var_types[vname] = c_type
                    continue
                elif var_type and var_type not in ("", "COMMON", "PARAMETER", "SAVE", "IMPLICIT", "EXTERNAL", "DIMENSION"):
                    # Explicit type declaration: local variable takes precedence
                    pass  # fall through to emit the declaration
                elif dims:
                    # Variable has dimension info: it's a local array declaration,
                    # not a function reference. Emit the declaration regardless.
                    pass  # fall through to emit the declaration
                else:
                    # Save the declared type in case an EXTERNAL declaration follows later
                    self._known_func_declared_types[vname] = c_type
                    continue
            # DIMENSION-only declaration (no explicit type): record dimensions and
            # fall through to emit with implicit type (e.g., i-n → INTEGER, rest → REAL).
            if not var_type and dims:
                self._declared_dims[vname] = dims
            # Skip pointee variables (their declaration is handled by PointerStmt)
            if vname in self._pointee_map:
                pointee_dims = self._pointee_dims.get(vname, dims)
                if pointee_dims:
                    self._declared_dims[vname] = pointee_dims
                else:
                    self._declared_dims[vname] = dims
                # Determine C type from var_type or implicit rules
                vi_type = vi.get("var_type", "")
                if not vi_type:
                    vi_type = var_type if var_type not in ("COMMON", "SAVE") else ""
                if not vi_type:
                    if unit is not None:
                        vi_type = self._get_implicit_type(unit, vname)
                        # Convert C type back to Fortran type
                        vi_type = "INTEGER" if "int" in vi_type.lower() else "REAL"
                    else:
                        first = vname[0].lower() if vname else ''
                        vi_type = "INTEGER" if first in 'ijklmn' else "REAL"
                if vi_type == "CHARACTER":
                    # Compute character length for pointee string type
                    vi_char_len = vi.get("char_len", 0) or char_len
                    if vi_char_len <= 0:
                        vi_char_len = 1
                    c_type = f"f2c::fstring<{vi_char_len}>"
                else:
                    c_type = self._c_type(vi_type)
                self._local_var_types[vname] = c_type
                # Don't add to _emitted_vars — PointerStmt handler emits the pointee pointer
                continue
            # Cray pointer variables: always emit as f2c_ptr_int (pointer-sized integer)
            # regardless of their Fortran type declaration (e.g., "real*8 ptr").
            ptr_vals = set(self._pointee_map.values())
            if vname in ptr_vals:
                c_type = "f2c_ptr_int"
                self._emitted_vars.add(vname)
                self._local_var_types[vname] = c_type
                self._declared_dims.pop(vname, None)
                init_str = " = {0}"
                self._emit(f"f2c_ptr_int {_safe_ident(vname)}{init_str};")
                continue
            # For COMMON, determine per-variable type using Fortran implicit rules
            if var_type == "COMMON":
                if unit is not None:
                    c_type = self._get_implicit_type(unit, vname)
                else:
                    first = vname[0].lower() if vname else ''
                    c_type = self._c_type("INTEGER") if first in 'ijklmn' else self._c_type("REAL")
            elif var_type == "SAVE":
                # SAVE with no explicit type: use Fortran implicit rules
                if unit is not None:
                    c_type = self._get_implicit_type(unit, vname)
                else:
                    first = vname[0].lower() if vname else ''
                    c_type = self._c_type("INTEGER") if first in 'ijklmn' else self._c_type("REAL")
            elif not var_type:
                # DIMENSION-only (no explicit type): use Fortran implicit rules
                if unit is not None:
                    c_type = self._get_implicit_type(unit, vname)
                else:
                    first = vname[0].lower() if vname else ''
                    c_type = self._c_type("INTEGER") if first in 'ijklmn' else self._c_type("REAL")
            # Per-variable character length takes priority
            vi_char_len = vi.get("char_len", 0) or char_len
            # Get inline initializer (e.g. INTEGER var / 321 /)
            inline_init = vi.get("initial_value")
            # Get DATA initializer values for this variable
            init_vals = data_map.get(vname.lower(), [])
            init_str = ""
            is_static = (vname.lower() in save_names) or self.config.get("saveall", False)
            if inline_init is not None and inline_init != "None":
                # Inline initialization from declaration
                is_static = True
                if isinstance(inline_init, dict) and inline_init.get("__type__") == "Literal":
                    raw = inline_init.get("value", 0)
                    if isinstance(raw, str) and raw.startswith("'"):
                        init_str = " = " + self._fort_string_to_cpp(raw)
                    elif isinstance(raw, str) and raw[0].isdigit() and 'H' in raw.upper():
                        # Hollerith constant: 4HPOOL → encode as integer bit pattern
                        if 'char' not in c_type.lower() and 'fstring' not in c_type.lower():
                            int_size = self._hollerith_int_size(c_type)
                            init_str = " = " + CppGenerator._hollerith_to_f2c_call(raw, int_size, c_type)
                        else:
                            h_text = raw[raw.upper().index('H') + 1:]
                            init_str = ' = "' + h_text + '"'
                    else:
                        init_str = " = " + self._expr_str(inline_init)
                else:
                    # Handle dict-like inline_init (e.g. FunctionCall for struct constructor or intrinsic)
                    if isinstance(inline_init, dict) and inline_init.get("__type__") == "FunctionCall":
                        args = inline_init.get("args", [])
                        # Check if this is a struct constructor (args with = operator) or intrinsic function
                        is_constructor = args and all(isinstance(a, dict) and a.get("__type__") == "BinaryOp" and a.get("op") == "=" for a in args)
                        if is_constructor:
                            val_strs = [self._expr_str(a.get("right")) for a in args]
                            init_str = " = {" + ", ".join(val_strs) + "}"
                        else:
                            init_str = " = " + self._expr_str(inline_init)
                    elif isinstance(inline_init, dict) and inline_init.get("__type__") == "ArrayConstructor":
                        vals = inline_init.get("values", [])
                        val_strs = [self._expr_str(v) for v in vals]
                        init_str = " = {" + ", ".join(val_strs) + "}"
                    else:
                        init_str = " = " + self._expr_str(inline_init)
            elif init_vals:
                # Fortran DATA: one-time initialization
                # For CHARACTER types, pass DATA value directly to fstring<N>
                if var_type == "CHARACTER":
                    is_static = True
                    first_val = init_vals[0]
                    if len(init_vals) > 1 and dims:
                        # Array with multiple DATA values: build braced init list
                        val_strs = []
                        for v in init_vals:
                            if isinstance(v, tuple) and v[0] == "HOLLERITH":
                                val_strs.append('"' + self._hollerith_to_chars(v[1]) + '"')
                            elif isinstance(v, str) and v.startswith('"'):
                                val_strs.append(v)
                            else:
                                val_strs.append(str(v))
                        init_str = " = {" + ", ".join(val_strs) + "}"
                    elif isinstance(first_val, tuple) and first_val[0] == "HOLLERITH":
                        chars = self._hollerith_to_chars(first_val[1])
                        init_str = " = \"" + chars + "\""
                    elif isinstance(first_val, str) and first_val.startswith('"'):
                        init_str = " = " + first_val
                    else:
                        init_str = " = " + ", ".join(str(v) for v in init_vals[:1])
                else:
                    is_static = True
                    first_val = init_vals[0]
                    # If implicit type is REAL but DATA value is integer, prefer INTEGER
                    if isinstance(first_val, int) and c_type == self._c_type("REAL"):
                        c_type = self._c_type("INTEGER")
                    if len(init_vals) > 1 and dims:
                        # Array with multiple DATA values: build braced init list
                        val_strs = []
                        for v in init_vals:
                            if isinstance(v, tuple) and v[0] == "HOLLERITH":
                                int_size = self._hollerith_int_size(c_type)
                                val_strs.append(CppGenerator._hollerith_to_f2c_call(v[1], int_size, c_type))
                            else:
                                val_strs.append(self._data_value_to_cpp(v, c_type))
                        init_str = " = {" + ", ".join(val_strs) + "}"
                    elif isinstance(first_val, tuple) and first_val[0] == "HOLLERITH":
                        int_size = self._hollerith_int_size(c_type)
                        init_str = " = " + CppGenerator._hollerith_to_f2c_call(first_val[1], int_size, c_type)
                    else:
                        init_str = " = " + self._data_value_to_cpp(first_val, c_type)
            elif var_type == "COMMON":
                is_static = True
                init_str = " = {0}"
            elif var_type == "CHARACTER":
                init_str = " = {}"
            elif var_type.upper().startswith("TYPE("):
                # Derived type: use empty initializer to preserve struct default values
                init_str = " = {}"
            else:
                init_str = " = {0}"
            static_kw = "static " if is_static else ""
            constexpr_kw = "constexpr " if False else ""
            type_str = f"{static_kw}{constexpr_kw}{c_type}"
            self._emitted_vars.add(vname)
            # Track variable type for call-site type mismatch detection
            # Skip for arr types (already set by the arr declaration path)
            if c_type and vname and vname != '_' and "arr<" not in self._local_var_types.get(vname, ""):
                self._local_var_types[vname] = c_type
            # Handle negative or zero char_len (parser couldn't determine length)
            # Use init value length as fallback, or default to 1
            if vi_char_len <= 0:
                # Try to determine length from init value
                inferred_len = 1
                if init_str and init_str.startswith(" = \""):
                    # Count characters in the string literal (between quotes)
                    inner = init_str[4:-1]  # strip ' = "' and trailing '"'
                    inferred_len = len(inner)
                effective_char_len = max(inferred_len, 1)
            else:
                effective_char_len = vi_char_len

            if var_type == "CHARACTER":
                # Use pre-recorded dimensions (from an earlier DIMENSION-only decl)
                char_dims = dims if dims else self._declared_dims.get(vname, [])
                # Always use fstring<N> for CHARACTER variables with string init
                if init_str and init_str.startswith(" = \"") and not char_dims:
                    # Use declared character length, not DATA value length
                    # (Fortran truncates/pads to declared length)
                    self._emit(f"static f2c::fstring<{effective_char_len}> {_safe_ident(vname)}{init_str};")
                elif init_str and init_str.startswith(" = \"") and char_dims:
                    # CHARACTER array with string init value
                    dim_strs = []
                    param_vals = getattr(self, '_param_values', {})
                    for d in char_dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":":
                                lo = self._resolve_dim_bound(d[0], param_vals)
                                hi = self._resolve_dim_bound(d[1], param_vals)
                                if lo[0] and hi[0]:
                                    sz = hi[1] - lo[1] + 1
                                    dim_strs.append(str(sz))
                                else:
                                    dim_strs.append(f"({hi[1]}) - ({lo[1]}) + 1")
                            else:
                                val = d[0]
                                if isinstance(val, int):
                                    dim_strs.append(str(val))
                                else:
                                    resolved = self._resolve_dim_bound(val, param_vals)
                                    if resolved[0]:
                                        dim_strs.append(str(resolved[1]))
                                    else:
                                        dim_strs.append("1")
                    if dim_strs:
                        brackets = "".join(f"[{s}]" for s in dim_strs)
                        # Array needs brace-enclosed initializer for all elements
                        # (Fortran initializes ALL elements, C++ only initializes the first)
                        val = init_str[4:-1] if init_str.startswith(' = "') else init_str
                        # Try to determine the total array size to replicate the init value
                        total_size = 1
                        try:
                            for s in dim_strs:
                                total_size *= int(s)
                        except (ValueError, TypeError):
                            total_size = 0
                        if total_size > 1:
                            vals = ", ".join([f'"{val}"'] * total_size)
                            self._emit(f"static f2c::fstring<{effective_char_len}> {_safe_ident(vname)}{brackets} = {{{vals}}};")
                        else:
                            self._emit(f"static f2c::fstring<{effective_char_len}> {_safe_ident(vname)}{brackets} = {{\"{val}\"}};")
                    else:
                        self._emit(f"static f2c::fstring<{effective_char_len}> {_safe_ident(vname)}[1]{init_str};")
                    self._declared_dims[vname.lower()] = char_dims
                elif init_str and init_str.startswith(" = {") and init_str != " = {}" and char_dims:
                    # Array with braced init list (multiple DATA values)
                    dim_strs = []
                    param_vals = getattr(self, '_param_values', {})
                    for d in char_dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":":
                                lo = self._resolve_dim_bound(d[0], param_vals)
                                hi = self._resolve_dim_bound(d[1], param_vals)
                                if lo[0] and hi[0]:
                                    sz = hi[1] - lo[1] + 1
                                    dim_strs.append(str(sz))
                                else:
                                    dim_strs.append(f"({hi[1]}) - ({lo[1]}) + 1")
                            else:
                                val = d[0]
                                if isinstance(val, int):
                                    dim_strs.append(str(val))
                                else:
                                    resolved = self._resolve_dim_bound(val, param_vals)
                                    if resolved[0]:
                                        dim_strs.append(str(resolved[1]))
                                    else:
                                        dim_strs.append("1")
                    if dim_strs:
                        args = ", ".join(dim_strs)
                        ndim = len(dim_strs)
                        arr_type = f"f2c::arr<f2c::fstring<{effective_char_len}>, {ndim}>"
                        # Emit declaration + separate assignment for init
                        self._emit(f"{arr_type} {_safe_ident(vname)}({args});")
                        # Strip leading " = " from init_str if present
                        _assign = init_str
                        if _assign.startswith(" = "):
                            _assign = _assign[3:]
                        self._emit(f"{_safe_ident(vname)} = {_assign};")
                    else:
                        self._emit(f"f2c::fstring<{effective_char_len}> {_safe_ident(vname)}[1]{init_str};")
                    self._declared_dims[vname.lower()] = char_dims
                elif char_dims:
                    dim_strs = []
                    param_vals = getattr(self, '_param_values', {})
                    for d in char_dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":":
                                lo = self._resolve_dim_bound(d[0], param_vals)
                                hi = self._resolve_dim_bound(d[1], param_vals)
                                if lo[0] and hi[0]:
                                    sz = hi[1] - lo[1] + 1
                                    dim_strs.append(str(sz))
                                else:
                                    dim_strs.append(f"({hi[1]}) - ({lo[1]}) + 1")
                            else:
                                val = d[0]
                                if isinstance(val, int):
                                    dim_strs.append(str(val))
                                else:
                                    resolved = self._resolve_dim_bound(val, param_vals)
                                    if resolved[0]:
                                        dim_strs.append(str(resolved[1]))
                                    else:
                                        dim_strs.append("1")
                    if dim_strs:
                        ndim = len(dim_strs)
                        if ndim >= 1:
                            args = ", ".join(dim_strs)
                            arr_type = f"f2c::arr<f2c::fstring<{effective_char_len}>, {ndim}>"
                            self._emit(f"{arr_type} {_safe_ident(vname)}({args});")
                        else:
                            self._emit(f"f2c::fstring<{effective_char_len}> {_safe_ident(vname)};")
                    else:
                        self._emit(f"f2c::fstring<{effective_char_len}> {_safe_ident(vname)};")
                    self._declared_dims[vname.lower()] = char_dims
                else:
                    self._emit(f"f2c::fstring<{effective_char_len}> {_safe_ident(vname)} = {{}};")
            # Update local_var_types with the correct type
            if var_type == "CHARACTER":
                if char_dims:
                    ndim = len(char_dims)
                    self._local_var_types[vname] = f"f2c::arr<f2c::fstring<{effective_char_len}>, {ndim}>"
                else:
                    self._local_var_types[vname] = f"f2c::fstring<{effective_char_len}>"
            # CHARACTER handling done; skip generic array/fallback paths below
            if var_type == "CHARACTER":
                continue
            # Check POINTER/TARGET attributes
            attrs = stmt.get("attributes", [])
            is_pointer = "POINTER" in [a.upper() if isinstance(a, str) else "" for a in attrs]
            is_target = "TARGET" in [a.upper() if isinstance(a, str) else "" for a in attrs]
            if is_pointer:
                self._pointer_vars.add(vname)
            if is_target:
                self._target_vars.add(vname)
            
            if dims:
                # Check if this is an ALLOCATABLE or deferred-shape array
                is_allocatable = "ALLOCATABLE" in [a.upper() if isinstance(a, str) else "" for a in attrs]
                
                # Detect deferred-shape / allocatable dims: [":"] or [[":"]]
                is_deferred = False
                for d in dims:
                    if isinstance(d, list) and len(d) == 1 and d[0] == ":":
                        is_deferred = True
                    elif isinstance(d, list) and len(d) >= 2 and d[1] == ":":
                        is_deferred = True
                
                if is_allocatable:
                    # ALLOCATABLE: use f2c::arr with correct rank
                    _rank = len(dims) if dims else 1
                    _arr_type = f"f2c::arr<{c_type}, {_rank}>"
                    self._emit(f"f2c::arr<{c_type}, {_rank}> {_safe_ident(vname)};")
                    self._local_var_types[vname] = _arr_type
                    self._declared_dims[vname.lower()] = dims
                    self._vector_vars.add(vname)
                    continue
                elif is_deferred and is_pointer:
                    # F90 POINTER array: non-owning view into target data
                    self._emit(f"f2c::ptr_array<{type_str}> {_safe_ident(vname)};")
                    self._declared_dims[vname.lower()] = dims
                    self._vector_vars.add(vname)
                    self._pointer_vars.add(vname)
                elif is_deferred:
                    # Deferred-shape (not allocatable, not pointer): use f2c::arr
                    _rank = len(dims) if dims else 1
                    _arr_type = f"f2c::arr<{c_type}, {_rank}>"
                    self._emit(f"{_arr_type} {_safe_ident(vname)};")
                    self._local_var_types[vname] = _arr_type
                    self._declared_dims[vname.lower()] = dims
                    self._vector_vars.add(vname)
                    continue
                else:
                    dim_strs = []
                    param_vals = getattr(self, '_param_values', {})
                    for d in dims:
                        if isinstance(d, list) and len(d) > 0:
                            if len(d) >= 2 and d[1] != ":":
                                lo = self._resolve_dim_bound(d[0], param_vals)
                                hi = self._resolve_dim_bound(d[1], param_vals)
                                if lo[0] and hi[0]:
                                    # Both resolved to integers: compute at generation time
                                    sz = hi[1] - lo[1] + 1
                                    dim_strs.append(str(sz))
                                else:
                                    # Emit C++ expression for compile-time evaluation
                                    dim_strs.append(f"({hi[1]}) - ({lo[1]}) + 1")
                            else:
                                val = d[0]
                                # Extract value from Literal dict if needed
                                if isinstance(val, dict) and val.get("__type__") == "Literal":
                                    val = val.get("value", 0)
                                if isinstance(val, int):
                                    dim_strs.append(str(val))
                                elif isinstance(val, str) and val == "*":
                                    dim_strs.append("1")
                                elif isinstance(val, str) and val == ":":
                                    dim_strs.append("1")
                                else:
                                    # Try to resolve as PARAMETER constant first
                                    resolved = self._resolve_dim_bound(val, param_vals)
                                    if resolved[0]:
                                        dim_strs.append(str(resolved[1]))
                                    else:
                                        # Use lower-cased expression string for C++
                                        dim_strs.append(str(val).lower())
                        elif isinstance(d, int):
                            dim_strs.append(str(d))
                        elif isinstance(d, str):
                            dim_strs.append(d)
                    if dim_strs:
                        if len(dim_strs) > 1:
                            # Check total element count to avoid stack overflow
                            _total_elems = 1
                            try:
                                for s in dim_strs:
                                    _total_elems *= int(s)
                            except (ValueError, TypeError):
                                _total_elems = 0
                            # Use arr for multi-D arrays
                            if init_vals:
                                _arr_type = f"f2c::arr<{c_type}, {len(dim_strs)}>"
                                _sn = _safe_ident(vname)
                                _vals = init_str[3:] if init_str.startswith(" = ") else init_str
                                _dim_args = ", ".join(dim_strs)
                                if _vals:
                                    # At file scope, use temporary C array + pointer constructor
                                    if not self.current_function:
                                        self._emit(f"static constexpr {c_type} _f2c_tmp_{_sn}[] = {_vals};")
                                        self._emit(f"{_arr_type} {_sn}(_f2c_tmp_{_sn}, {{{_dim_args}}});")
                                    else:
                                        _static_kw2 = "static " if is_static else ""
                                        _skip_init2 = (is_static and init_str == " = {0}")
                                        self._emit(f"{_static_kw2}{_arr_type} {_sn}({_dim_args});")
                                        if _vals and not _skip_init2:
                                            self._emit(f"{_sn} = {_vals};")
                                else:
                                    _static_kw2 = "static " if (is_static and self.current_function) else ""
                                    self._emit(f"{_static_kw2}{_arr_type} {_sn}({_dim_args});")
                                self._local_var_types[_sn] = _arr_type
                            elif _total_elems > 0 and _total_elems < 262144:
                                # All multi-D arrays use f2c::arr<T, N>
                                _nd = len(dim_strs)
                                _static_kw2 = "static " if (is_static and self.current_function) else ""
                                if _nd == 2:
                                    self._emit(f"{_static_kw2}f2c::arr<{c_type}, 2> {_safe_ident(vname)}({dim_strs[0]}, {dim_strs[1]});")
                                    self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}, 2>"
                                elif _nd == 3:
                                    self._emit(f"{_static_kw2}f2c::arr<{c_type}, 3> {_safe_ident(vname)}({dim_strs[0]}, {dim_strs[1]}, {dim_strs[2]});")
                                    self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}, 3>"
                                else:
                                    # 4+ dims: use f2c::arr<T, N> with proper rank, flat operator() access
                                    _dim_args = ", ".join(dim_strs)
                                    self._emit(f"{_static_kw2}f2c::arr<{c_type}, {_nd}> {_safe_ident(vname)}({_dim_args});")
                                    self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}, {_nd}>"
                            else:
                                # Large or variable-sized array: use f2c::arr
                                _nd = len(dim_strs)
                                _static_kw2 = "static " if (is_static and self.current_function) else ""
                                _dim_args = ", ".join(dim_strs)
                                self._emit(f"{_static_kw2}f2c::arr<{c_type}, {_nd}> {_safe_ident(vname)}({_dim_args});")
                                self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}, {_nd}>"
                                self._vector_vars.add(vname)
                        elif len(dim_strs) == 1:
                            dim_expr = dim_strs[0]
                            _sn1 = _safe_ident(vname)
                            # Check if this variable was originally multi-dimensional but got
                            # flattened to 1D by EQUIVALENCE expansion.  If so, emit a flat
                            # buffer + a 2D/3D wrapper over its data pointer.
                            _is_equiv_md = (hasattr(self, '_equiv_orig_dims')
                                            and vname in self._equiv_orig_dims)
                            if _is_equiv_md:
                                _orig_md = self._equiv_orig_dims[vname]
                                _resolved = []
                                for _od in _orig_md:
                                    if isinstance(_od, list) and len(_od) >= 2:
                                        try:
                                            _resolved.append(str(int(_od[1]) - int(_od[0]) + 1))
                                        except (ValueError, TypeError):
                                            _resolved.append("0")
                                    elif isinstance(_od, list) and len(_od) >= 1:
                                        try:
                                            _resolved.append(str(int(_od[0])))
                                        except (ValueError, TypeError):
                                            _resolved.append("0")
                                    else:
                                        try:
                                            _resolved.append(str(int(_od)))
                                        except (ValueError, TypeError):
                                            _resolved.append("0")
                                _n_dim = len(_resolved)
                                if _n_dim >= 2:
                                    _flat_name = f"_f2c_equiv_{_sn1}"
                                    _equiv_flat_kw = "static " if (is_static and self.current_function) else ""
                                    self._emit(f"{_equiv_flat_kw}f2c::arr<{c_type}> {_flat_name}({dim_expr});")
                                    self._emit(f"f2c::arr<{c_type}, {_n_dim}> {_sn1}({_flat_name}.data(), std::array<int, {_n_dim}>{{{', '.join(_resolved)}}});")
                                    # Skip init_str unless it contains actual DATA values
                                    # (not just default zero init) for static arrays
                                    _skip_init = (is_static and self.current_function and init_str == " = {0}")
                                    if init_str.startswith(" = {") and is_static and self.current_function and not _skip_init:
                                        self._static_arr_inits.append(f"{_flat_name} = {init_str[3:]};")
                                    elif init_str.startswith(" = ") and is_static and self.current_function and not _skip_init:
                                        self._static_arr_inits.append(f"{_flat_name} = {init_str[3:]};")
                                    elif init_str.startswith(" = {") and not _skip_init and not is_static:
                                        # Skip pure zero-init (= {0}) — the arr constructor already
                                        # zero-initializes, and initializer_list assignment on a 1D
                                        # arr would resize to 1 element, corrupting the buffer.
                                        if not init_str.startswith(" = {0}"):
                                            self._emit(f"{_flat_name} = {init_str[3:]};")
                                    self._local_var_types[_sn1] = f"f2c::arr<{c_type}, {_n_dim}>"
                                    if vname not in self._declared_dims:
                                        self._declared_dims[vname] = list(_orig_md)
                                else:
                                    # Fall through to normal 1D emission
                                    _is_equiv_md = False
                            if not _is_equiv_md:
                                _static_kw = "static " if (is_static and self.current_function) else ""
                                _skip_init = (is_static and self.current_function and init_str == " = {0}")
                                if init_str.startswith(" = {") and not self.current_function:
                                    _vals1 = init_str[3:]
                                    self._emit(f"{_static_kw}static constexpr {c_type} _f2c_tmp_{_sn1}[] = {_vals1};")
                                    self._emit(f"{_static_kw}f2c::arr<{c_type}> {_sn1}(_f2c_tmp_{_sn1}, {{{dim_expr}}});")
                                else:
                                    self._emit(f"{_static_kw}f2c::arr<{c_type}> {_sn1}({dim_expr});")
                                    # Skip redundant '= {0}' — arr constructor already zero-initializes
                                    if init_str.startswith(" = {0}") and not is_static:
                                        pass
                                    elif init_str.startswith(" = {") and not _skip_init and not is_static:
                                        self._emit(f"{_sn1} = {init_str[3:]};")
                                    elif init_str.startswith(" = {") and is_static and self.current_function:
                                        self._static_arr_inits.append(f"{_sn1} = {init_str[3:]};")
                                    elif init_str.startswith(" = ") and not _skip_init and not is_static:
                                        self._emit(f"{_sn1} = {init_str[3:]};")
                                    elif init_str.startswith(" = ") and is_static and self.current_function:
                                        self._static_arr_inits.append(f"{_sn1} = {init_str[3:]};")
                                self._local_var_types[_sn1] = f"f2c::arr<{c_type}>"
                        else:
                            self._emit(f"{static_kw}f2c::arr<{c_type}> {_safe_ident(vname)}(1);")
                            self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}>"
                            _skip_init = (is_static and self.current_function and init_str == " = {0}")
                            if init_str.startswith(" = {") and not _skip_init:
                                self._emit(f"{_safe_ident(vname)} = {init_str[3:]};")
                    else:
                        self._emit(f"{static_kw}f2c::arr<{c_type}> {_safe_ident(vname)}(1);")
                        self._local_var_types[_safe_ident(vname)] = f"f2c::arr<{c_type}>"
                        _skip_init = (is_static and init_str == " = {0}")
                        if init_str.startswith(" = {") and not _skip_init:
                            self._emit(f"{_safe_ident(vname)} = {init_str[3:]};")
                    self._declared_dims[vname.lower()] = dims
            elif var_type == "CHARACTER":
                # Already emitted via f2c::fstring<N> above — skip generic fallback
                pass
            elif is_pointer and not dims:
                # Scalar POINTER: emit as C++ pointer initialized to nullptr
                self._emit(f"{c_type}* {_safe_ident(vname)} = nullptr;")
                self._emitted_vars.add(vname)
                self._local_var_types[vname] = f"{c_type}*"
                continue
            else:
                # Skip if this is an EXTERNAL function name (not a local variable)
                if vname.lower() in self._external_names:
                    continue
                self._emit(f"{type_str} {_safe_ident(vname)}{init_str};")

    def _emit_pointer_stmt(self, stmt: dict):
        """Emit C++ declarations for Cray POINTER statements."""
        for pair in stmt.get("pairs", []):
            ptr_name = pair.get("pointer", "").lower()
            pointee_name = pair.get("pointee", "").lower()
            dims = pair.get("dims", [])

            # Check if the pointer variable was already emitted before this call
            # (e.g., as an EQUIVALENCE alias reference that shares memory with
            #  an array element holding the pointer address)
            ptr_previously_emitted = ptr_name in self._emitted_vars

            # Emit the pointer variable (always f2c_ptr_int - pointer-sized, holds addresses)
            # Skip if it's a COMMON variable (already declared as reference)
            # Skip if it's a subroutine parameter (already declared via cast)
            if ptr_name not in self._emitted_vars and ptr_name not in self._common_var_names:
                # Also skip if already declared (e.g. as subroutine parameter)
                if ptr_name not in self._local_var_types:
                    self._emit(f"f2c_ptr_int {_safe_ident(ptr_name)};")
                    self._emitted_vars.add(ptr_name)
                    self._local_var_types[ptr_name] = "f2c_ptr_int"

            # Determine the pointee's C type from previously registered info
            pointee_type = self._local_var_types.get(pointee_name, "f2c_integer")

            # Emit the pointee declaration
            if pointee_name not in self._emitted_vars:
                if dims:
                    # Array pointee with dimensions: use f2c::arr in view mode.
                    # Rank = number of dimensions (e.g., [["*"]] → 1D, [[12], [1]] → 2D)
                    rank = len(dims)
                    if rank == 1:
                        arr_type = f"f2c::arr<{pointee_type}>"
                    else:
                        arr_type = f"f2c::arr<{pointee_type}, {rank}>"
                    self._local_var_types[pointee_name] = arr_type
                    # Build dimension expression for construction: extract explicit sizes
                    dim_exprs = []
                    all_explicit = True
                    for d in dims:
                        if isinstance(d, list) and len(d) >= 1:
                            val = d[0]
                            if isinstance(val, int):
                                dim_exprs.append(str(val))
                            elif isinstance(val, str) and val.lstrip('-').isdigit():
                                dim_exprs.append(val)
                            else:
                                # Assumed-size or symbolic: use default constructor + _bind
                                all_explicit = False
                                break
                        else:
                            all_explicit = False
                            break
                    if all_explicit and dim_exprs:
                        # Use non-owning constructor: arr(ptr, {dim1, dim2, ...})
                        # The actual binding is done below after declaration
                        self._emit(f"{arr_type} {_safe_ident(pointee_name)};")
                    else:
                        # Unknown dims (assumed-size * or symbolic): default construct, bind later
                        self._emit(f"{arr_type} {_safe_ident(pointee_name)};")
                else:
                    # Scalar pointee: use raw pointer as before
                    self._emit(f"{pointee_type}* {_safe_ident(pointee_name)} = nullptr;")
                self._emitted_vars.add(pointee_name)

            # Compute pointer value expression (common or local pointer)
            if ptr_name in self._common_var_names:
                ptr_val = f"*reinterpret_cast<f2c_ptr_int*>(&{_safe_ident(ptr_name)})"
            else:
                ptr_val = _safe_ident(ptr_name)

            # Build dimension expressions for construction
            dim_exprs = []
            all_explicit = True
            if dims:
                for d in dims:
                    if isinstance(d, list) and len(d) >= 1:
                        val = d[0]
                        if isinstance(val, int):
                            dim_exprs.append(str(val))
                        elif isinstance(val, str) and val.lstrip('-').isdigit():
                            dim_exprs.append(val)
                        else:
                            all_explicit = False
                            break
                    else:
                        all_explicit = False
                        break

            # If the pointer is a COMMON variable, initialize pointee from it
            # (COMMON vars are references, not regular variables, so no assignment
            #  statement exists to trigger the pointee auto-update in _emit_assignment)
            if ptr_name in self._common_var_names:
                arr_type = self._local_var_types.get(pointee_name, "")
                if "arr<" in arr_type:
                    ptr_cast = f"reinterpret_cast<{pointee_type}*>({ptr_val})"
                    if all_explicit and dim_exprs:
                        self._emit(f"{_safe_ident(pointee_name)} = {arr_type}({ptr_cast}, {{{', '.join(dim_exprs)}}});")
                    else:
                        self._emit(f"{_safe_ident(pointee_name)}._bind({ptr_cast});")
                else:
                    self._emit(f"{_safe_ident(pointee_name)} = reinterpret_cast<{pointee_type}*>({ptr_val});")
            # If the pointer is already declared (e.g. subroutine parameter or
            # EQUIVALENCE alias), initialize pointee from the pointer's value.
            elif ptr_name in self._local_var_types and (ptr_previously_emitted or ptr_name not in self._emitted_vars):
                arr_type = self._local_var_types.get(pointee_name, "")
                if "arr<" in arr_type:
                    ptr_cast = f"reinterpret_cast<{pointee_type}*>({_safe_ident(ptr_name)})"
                    if all_explicit and dim_exprs:
                        self._emit(f"{_safe_ident(pointee_name)} = {arr_type}({ptr_cast}, {{{', '.join(dim_exprs)}}});")
                    else:
                        self._emit(f"{_safe_ident(pointee_name)}._bind({ptr_cast});")
                else:
                    self._emit(f"{_safe_ident(pointee_name)} = reinterpret_cast<{pointee_type}*>({_safe_ident(ptr_name)});")

            # Record pointee dimensions for expression flattening
            if dims:
                self._declared_dims[pointee_name] = dims

    def _emit_function_call(self, stmt: dict):
        name = stmt.get("name", "")
        # Check if this is actually an array reference disguised as FunctionCall
        name_lower = name.lower()
        arr_dims = self._get_var_dim(name_lower)
        if arr_dims:
            # This is an array reference, not a function call
            rst = self._expr_str(stmt)
            if rst:
                self._emit(f"{rst};")
            return
        # Check if this is a call through an external function parameter (callback)
        current_scope = self.current_function
        if current_scope and name_lower in self._external_func_params.get(current_scope, {}):
            ef_info = self._external_func_params[current_scope][name_lower]
            void_ptr = ef_info["void_ptr"]
            ret_type = ef_info["ret_type"]
            n_args = ef_info.get("n_args", len(stmt.get("args", [])))
            void_args = ", ".join(["void*"] * n_args)
            func_ty = f"{ret_type} (*)({void_args})"
            # Generate temp vars for args and call through function pointer
            args = stmt.get("args", [])
            call_args = []
            for a in args:
                decl, addr = self._get_arg_temp_decl(a)
                if decl:
                    self._emit(decl)
                call_args.append(addr)
            self._emit(f"reinterpret_cast<{func_ty}>({void_ptr})({', '.join(call_args)});")
            return
        c_func = FORTRAN_INTRINSIC_TO_C.get(name.upper(), "")
        if not c_func:
            # User-defined function: use ABI-mangled name
            c_func = self._abi_name(name)

        # ── Intrinsic handler registry: generic dispatch ──
        # Handlers return a complete C++ statement string (with semicolon).
        handler = self._intrinsic_registry.find(name.upper())
        if handler and handler.can_handle(self, stmt):
            call_stmt = handler.emit_call(self, stmt)
            if call_stmt is not None:
                self._emit(call_stmt)
                return

        # Build arg list from call site (default path)
        call_args = [self._expr_str(a) for a in stmt.get("args", [])]
        # Pad missing args if callee expects more than caller provides
        if not FORTRAN_INTRINSIC_TO_C.get(name.upper()):
            callee_params = getattr(self, '_subroutine_params', {}).get(name_lower, [])
            if callee_params:
                n_declared = len([p for p in callee_params if p.get("type") != "alt_return"])
                while len(call_args) < n_declared:
                    call_args.append("nullptr")
        args = ", ".join(call_args)
        # For user-defined functions, add hidden shape parameters for assumed-shape args
        shape_args_extra = []
        if not FORTRAN_INTRINSIC_TO_C.get(name.upper()):
            # Emit extern forward declaration for cross-file user-defined functions
            # (not defined in the current file, not declared local).
            _file_local_upper_fc = getattr(self, '_file_local_subs', set())
            if name.upper() not in _file_local_upper_fc and name.lower() not in self._contained_lambda_names:
                if not hasattr(self, '_extern_func_decls'):
                    self._extern_func_decls = set()
                if name_lower not in self._extern_func_decls:
                    self._extern_func_decls.add(name_lower)
                    n_args_fc = len(stmt.get("args", []))
                    _n_char_fc = len([a for a in stmt.get("args", []) if isinstance(a, dict) and a.get("__type__") == "Identifier" and a.get("name","").lower() in self._char_vars])
                    void_params = ", ".join(["void*"] * n_args_fc) if n_args_fc else "void"
            shape_args_extra = self._get_shape_args_for_call(name, stmt.get("args", []), [])
            if shape_args_extra:
                if args:
                    args += ", " + ", ".join(shape_args_extra)
                else:
                    args = ", ".join(shape_args_extra)
        self._emit(f"{c_func}({args});")
        # After a subroutine call, update pointees for Cray pointer args that were modified
        if not FORTRAN_INTRINSIC_TO_C.get(name.upper()):
            for a in stmt.get("args", []):
                if isinstance(a, dict) and a.get("__type__") == "Identifier":
                    aname = a.get("name", "").lower()
                    for pn, pv in list(self._pointee_map.items()):
                        if pv == aname:
                            pt = self._local_var_types.get(pn, "f2c_integer")
                            self._emit(f"{_safe_ident(pn)} = reinterpret_cast<{pt}*>({_safe_ident(aname)});")

    def _infer_expr_type(self, node) -> str:
        """Try to infer the C++ type name for an expression node.

        Returns e.g. 'f2c_integer', 'f2c_real', or '' if unknown.
        Used to wrap f2c_arg() calls with the correct type for ABI compatibility.
        """
        if not isinstance(node, dict):
            return ""
        ntype = node.get("__type__", "")
        if ntype == "Literal":
            lit_type = node.get("lit_type", "INTEGER")
            if lit_type == "INTEGER":
                return "f2c_integer"
            elif lit_type in ("REAL", "DOUBLE"):
                return "f2c_real"
            elif lit_type == "LOGICAL":
                return "f2c_logical"
            return ""
        if ntype == "UnaryOp":
            inner = node.get("operand", {})
            return self._infer_expr_type(inner)
        if ntype == "BinaryOp":
            left = node.get("left", {})
            right = node.get("right", {})
            left_type = self._infer_expr_type(left)
            right_type = self._infer_expr_type(right)
            # If both operands have the same type, use it
            if left_type and left_type == right_type:
                return left_type
            # If one is integer and the other is unknown, use integer
            if left_type == "f2c_integer" and not right_type:
                return "f2c_integer"
            if right_type == "f2c_integer" and not left_type:
                return "f2c_integer"
            # If one side is a variable, check its type
            for side in (left, right):
                if isinstance(side, dict) and side.get("__type__") == "Identifier":
                    vn = side.get("name", "").lower()
                    vt = self._local_var_types.get(vn, "")
                    if "f2c_integer" in vt or vt in ("int32_t", "int64_t", "int"):
                        return "f2c_integer"
                    if "f2c_real" in vt or vt in ("float", "double"):
                        return "f2c_real"
            return left_type or right_type or ""
        if ntype == "Identifier":
            vn = node.get("name", "").lower()
            vt = self._local_var_types.get(vn, "")
            if "f2c_integer" in vt or vt in ("int32_t", "int64_t", "int"):
                return "f2c_integer"
            if "f2c_real" in vt or vt in ("float", "double"):
                return "f2c_real"
            return ""
        return ""

    def _is_char_expression(self, node) -> bool:
        """Check if an AST expression node is of character type."""
        if not isinstance(node, dict):
            return False
        ntype = node.get("__type__", "")
        if ntype == "StringLit":
            return True
        if ntype == "Literal":
            return node.get("lit_type") == "CHARACTER"
        if ntype in ("VariableRef", "Identifier"):
            # Look up the variable name in our declarations
            vname = node.get("name", "").lower()
            return vname in self._char_vars
        if ntype == "FunctionCall":
            # Assume function calls return non-character for now
            return False
        return False

    # ── Expression helpers ────────────────────────────────────

    def _fmt_1based(self, idx_expr: str, lb, name: str = "") -> str:
        """Convert a Fortran-based index expr to 1-based for operator().
        lb may be int (numeric lower bound) or str/expr (symbolic).
        operator() subtracts _lb[dim] internally, so when _lb matches the
        Fortran lower bound (via set_lbound), the raw index works directly.
        Otherwise, add (1-lb) offset to convert to 1-based for default _lb=1.
        """
        if isinstance(lb, int):
            if lb == 1 or name.lower() in self._has_explicit_lb:
                return idx_expr
            offset = 1 - lb
            if offset > 0:
                return f"({idx_expr} + {offset})"
            if offset < 0:
                return f"({idx_expr} - {-offset})"
            return idx_expr  # offset == 0
        # Symbolic lb: keep general (expr + 1 - lb)
        return f"({idx_expr} + 1 - {lb})"

    def _infer_fortran_var_type(self, aname: str) -> str:
        """Infer C++ scalar type from Fortran variable name using available type info.

        Checks _common_var_types_info, _local_var_types, _fortran_types,
        and _unit_var_types (types from Fortran declarations in the current unit)
        before falling back to IMPLICIT rules.
        """
        # Check COMMON variable type info (original Fortran type)
        cvinfo = getattr(self, '_common_var_types_info', {})
        if aname in cvinfo:
            _vt_name = cvinfo[aname][0].upper()
            if "INTEGER" in _vt_name or "LOGICAL" in _vt_name:
                return "f2c_integer"
            if "REAL" in _vt_name or "DOUBLE" in _vt_name:
                return "f2c_real"
        # Check _local_var_types for array container types or direct type
        lvt = self._local_var_types.get(aname, "")
        if lvt:
            et = self._arr_element_type(lvt)
            if et != lvt:
                return et
            if "f2c_integer" in lvt or "int" in lvt.lower():
                return "f2c_integer"
            if "f2c_real" in lvt or "float" in lvt or "double" in lvt:
                return "f2c_real"
        # Check _unit_var_types (Fortran type declarations from the current unit)
        _uvt = getattr(self, '_unit_var_types', {})
        if aname in _uvt:
            return _uvt[aname]
        # Check _fortran_types (may not be initialized — use getattr)
        _ftypes = getattr(self, '_fortran_types', {})
        if aname in _ftypes:
            _ft = _ftypes[aname].upper()
            if "INTEGER" in _ft or "LOGICAL" in _ft:
                return "f2c_integer"
            if "REAL" in _ft or "DOUBLE" in _ft:
                return "f2c_real"
        # Check _external_var_types (EXTERNAL names with explicit type declarations)
        _evt = getattr(self, '_external_var_types', {})
        if aname in _evt:
            _ev = _evt[aname]
            if "f2c_integer" in _ev or "int" in _ev.lower():
                return "f2c_integer"
            if "f2c_real" in _ev or "float" in _ev or "double" in _ev:
                return "f2c_real"
            return _ev
        # Fallback: check unit-level IMPLICIT rules before default
        _ir = getattr(self, '_implicit_rules', {})
        if aname:
            _first = aname[0].lower()
            _ir_type = _ir.get(_first, "")
            if _ir_type:
                return self._c_type(_ir_type)
        # Default Fortran implicit rules: I-N → integer, rest → real
        return "f2c_real" if self._is_real_var_name(aname) else "f2c_integer"

    def _fmt_str(self, fmt: str, label: int = 0) -> str:
        """Convert a Fortran format string to C++ format string.
        Strips outer quotes and unescapes Fortran doubled quotes ('' → ').

        When the format has embedded fixed-format continuation breaks
        (``_string_lits`` in the Format dict), splits the format string
        at those boundaries and inserts a F2C_FMT_PAD preprocessor macro
        so that gfortran builds include column-72 padding while ifort
        builds do not.
        """
        s = fmt
        # Check for fixed-format padding split
        str_lits = self._format_lits.get(label)
        if str_lits and len(str_lits) >= 2:
            return self._fmt_str_split(s, str_lits)
        # Standard: strip quotes and escape
        return self._fmt_str_single(s)

    def _fmt_str_single(self, s: str) -> str:
        """Process a format string: strip outer quotes, unescape, escape for C++."""
        if len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]:
            s = s[1:-1]
        s = s.replace("''", "'").replace('""', '"')
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return s

    def _fmt_str_split(self, fmt_full: str, str_lits: list[str]) -> str:
        """Build a preprocessor-split format string.

        Replaces the single space between adjacent STRING_LIT tokens with
        ``F2C_FMT_PAD``, a preprocessor macro that expands to 3 spaces for
        gfortran (72-column fixed-form padding) and empty for ifort.
        """
        # The format_string (fmt_full) has adjacent string tokens joined by a
        # single space.  We split at each join point and insert F2C_FMT_PAD.
        # Strategy: find each str_lits[i] in fmt_full, then find the space
        # (from parts.append(" ")) that follows it, and replace with the macro.
        result = fmt_full
        # Walk the tokens in reverse to avoid offset issues.
        for lit in reversed(list(str_lits)):
            # Find the single-space join after this string literal.
            # The format string has the literal followed by " " before the next.
            # Example: "...LOSS DIFFUSION..." → "...LOSS" F2C_FMT_PAD "..." 
            idx = result.rfind(lit)
            if idx >= 0:
                idx2 = idx + len(lit)
                # The parts.append(" ") inserted exactly ONE space.
                # Replace it with the macro.
                if idx2 < len(result) and result[idx2] == ' ':
                    result = result[:idx2] + '" F2C_FMT_PAD "' + result[idx2 + 1:]
        return self._fmt_str_single(result)
        # Strip exactly one pair of outer quotes (not all leading/trailing quotes)
        if len(s) >= 2 and s[0] in ("'", '"') and s[-1] == s[0]:
            s = s[1:-1]
        # Unescape Fortran doubled quotes: '' → '  and  "" → "
        s = s.replace("''", "'").replace('""', '"')
        # Escape special characters for C++ string literals
        s = s.replace("\\", "\\\\").replace('"', '\\"')
        return s

    def _get_arg_temp_decl(self, arg_node) -> tuple:
        """Generate temp variable declaration for a function call argument.

        Returns (declaration_line, address_expression).
        Uses the correct C++ type based on the AST node's literal type.
        """
        tmp_name = f"_f2c_tmp_{self._tmp_counter}"
        self._tmp_counter += 1
        # Handle array identifier: pass address of first element directly
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "Identifier":
            aname = arg_node.get("name", "").lower()
            dims = self._get_var_dim(aname)
            if dims and len(dims) > 0:
                return ("", f"&{_safe_ident(aname)}[0]")
            # Scalar identifier: use declared type from current scope
            vtype = self._local_var_types.get(aname, "")
            if not vtype:
                first = aname[0].lower() if aname else ''
                vtype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            # For fstring<N> variables, pass address directly (no temp needed).
            # A temp copy would slice the fstring type; the entry/callee must
            # reinterpret the void* back to the same fstring layout.
            if vtype.startswith("f2c::fstring"):
                return ("", f"&{_safe_ident(aname)}")
            # For common_ref<T> variables, pass the address of the underlying T
            # directly (not the common_ref object address).
            if "common_ref<" in vtype:
                return ("", self._addr_of_var(aname))
            # Pass address directly (no temp copy needed).
            # Scalar variables / parameters / pointees are always lvalues;
            # passing &temp breaks LOC()-based address computation and
            # prevents the callee from modifying the actual variable.
            expr_str = self._expr_str(arg_node)
            return ("", f"&({expr_str})")
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "Literal":
            lit_type = arg_node.get("lit_type", "INTEGER")
            lit_val = self._expr_str(arg_node)
            if lit_type == "INTEGER":
                return f"f2c_integer {tmp_name}; {tmp_name} = {lit_val};", f"&{tmp_name}"
            elif lit_type in ("REAL", "DOUBLE"):
                return f"f2c_real {tmp_name}; {tmp_name} = {lit_val};", f"&{tmp_name}"
            elif lit_type == "CHARACTER":
                raw = str(arg_node.get("value", ""))
                str_len = len(raw) - 2 if raw.startswith("'") else len(raw)
                if str_len < 1:
                    str_len = 1
                return f"f2c::fstring<{str_len}> {tmp_name} = {lit_val};", f"&{tmp_name}"
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "ArrayConstructor":
            vals = arg_node.get("values", [])
            items = ", ".join(self._expr_str(v) for v in vals)
            # Determine element type from values
            elem_type = "f2c_integer"
            for v in vals:
                if isinstance(v, dict):
                    lt = v.get("lit_type", "")
                    if lt == "REAL" or lt == "DOUBLE":
                        elem_type = "f2c_real"
                    elif lt == "CHARACTER":
                        elem_type = "f2c::fstring<1>"
            tmp_arr = f"_f2c_tmp_{self._tmp_counter}"
            self._tmp_counter += 1
            decl = f"{elem_type} {tmp_arr}[] = {{{items}}};"
            return (decl, f"&{tmp_arr}[0]")
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "UnaryOp":
            operand = arg_node.get("operand", {})
            op = arg_node.get("op", "")
            # Determine type from operand
            vtype = "f2c_integer"  # default for INTEGER literals
            if isinstance(operand, dict):
                otype = operand.get("__type__", "")
                if otype == "Literal":
                    lit_type = operand.get("lit_type", "INTEGER")
                    if lit_type == "INTEGER":
                        vtype = "f2c_integer"
                    elif lit_type in ("REAL", "DOUBLE"):
                        vtype = "f2c_real"
                    elif lit_type == "LOGICAL":
                        vtype = "f2c_logical"
                elif otype == "Identifier":
                    aname = operand.get("name", "").lower()
                    vtype = self._local_var_types.get(aname, "")
                    if not vtype:
                        first = aname[0].lower() if aname else ''
                        vtype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            expr_str = self._expr_str(arg_node)
            return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "BinaryOp":
            # Binary expression (e.g. pa * pb): determine result type from operands
            left = arg_node.get("left", {})
            right = arg_node.get("right", {})
            vtype = self._resolve_binary_op_type(left, right)
            expr_str = self._expr_str(arg_node)
            return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "ArrayRef":
            # Array reference used as argument (e.g., CALL SUB(A(3))).
            # Pass the address of the array element directly — the element has
            # a stable address for all declared arrays (locals, COMMON, statics).
            # Do NOT create a temp copy, which would lose reference semantics.
            expr_str = self._expr_str(arg_node)
            return "", f"&{expr_str}"
        if isinstance(arg_node, dict) and arg_node.get("__type__") == "FunctionCall":
            # Function call used as argument (e.g., CALL SUB(FOO(X))).
            # The parser may produce FunctionCall for array refs (e.g. TWO(I2)).
            aname = arg_node.get("name", "").lower()
            arr_dims = self._get_var_dim(aname)
            if arr_dims:
                # Disguised array reference (parser couldn't distinguish).
                # Pass the address of the array element directly — the element has
                # a stable address for all declared arrays (locals, COMMON, statics).
                # Do NOT create a temp copy, which would lose reference semantics.
                expr_str = self._expr_str(arg_node)
                return "", f"&{expr_str}"
            # Real function call: create temp for the result value
            func_ret = self._global_func_ret_types.get(aname, "")
            if not func_ret:
                # Not a globally-defined function. Check locally-declared variable
                # type (e.g. EXTERNAL INTEGER COMPLF stores "f2c_integer" in
                # _unit_var_types from FORTRAN type declarations).
                _uvt = getattr(self, '_unit_var_types', {})
                func_ret = _uvt.get(aname, "")
            if not func_ret:
                # Also check _local_var_types (used in _emit_program for EXTERNAL
                # declarations with explicit types).
                func_ret = self._local_var_types.get(aname, "")
            if func_ret:
                vtype = func_ret
            else:
                first = aname[0].lower() if aname else ''
                # Check unit-level IMPLICIT rules before default fallback
                _ir = getattr(self, '_implicit_rules', {})
                _ir_type = _ir.get(first, "")
                if _ir_type:
                    vtype = self._c_type(_ir_type)
                else:
                    vtype = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            expr_str = self._expr_str(arg_node)
            return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"

        # Fallback for any other expression type (SubstringRef, FunctionCall,
        # MemberAccess, etc.): evaluate via _expr_str and determine type via
        # _infer_expr_type.
        expr_str = self._expr_str(arg_node)
        vtype = self._infer_expr_type(arg_node)
        if not vtype:
            vtype = "f2c_integer"  # safe default
        return f"{vtype} {tmp_name}; {tmp_name} = {expr_str};", f"&{tmp_name}"

    def _resolve_binary_op_type(self, left: dict, right: dict) -> str:
        """Determine the C++ type of a BinaryOp expression from its operands."""
        def _get_node_type(n: dict) -> str:
            nt = n.get("__type__", "") if isinstance(n, dict) else ""
            if nt == "Literal":
                lt = n.get("lit_type", "INTEGER")
                if lt in ("REAL", "DOUBLE"):
                    return "f2c_real"
                return "f2c_integer"
            if nt == "Identifier":
                aname = n.get("name", "").lower()
                vt = self._local_var_types.get(aname, "")
                if vt:
                    return vt
                first = aname[0].lower() if aname else ''
                return "f2c_integer" if first in 'ijklmn' else "f2c_real"
            if nt == "UnaryOp":
                return self._resolve_binary_op_type(n.get("operand", {}), {})
            if nt == "BinaryOp":
                return self._resolve_binary_op_type(n.get("left", {}), n.get("right", {}))
            if nt == "FunctionCall":
                return self._get_func_call_type(n)
            return "f2c_integer"
        lt = _get_node_type(left)
        rt = _get_node_type(right)
        if "real" in lt.lower() or "real" in rt.lower() or "double" in lt.lower() or "double" in rt.lower():
            return "f2c_real"
        return "f2c_integer"

    def _get_func_call_type(self, node: dict) -> str:
        """Determine the return type of a function call expression."""
        name = node.get("name", "").lower()
        # Check known return types from function definitions
        known_types = self._func_ret_types
        if name in known_types:
            return known_types[name]
        # Character-returning intrinsic: TRIM returns a (trimmed) character string
        if name == "trim":
            return "CHARACTER"
        # Fall back to implicit typing
        first = name[0] if name else 'i'
        return "f2c_integer" if first in 'ijklmn' else "f2c_real"

    def _get_call_host_args(self, callee_name: str) -> list:
        """Get parent host variable address expressions for a contained subprogram call.

        Now returns empty since contained subprograms are lambdas with [&] capture.
        """
        return []

    def _get_shape_args_for_call(self, callee_name: str, call_args: list, arg_strs_orig: list) -> list:
        """Build shape argument expressions for a call to callee_name.

        Scans callee's parameters for assumed-shape dimensions and computes
        the corresponding sizes from the call arguments.

        Returns a list of string expressions like ['5', '2', '3'].
        """
        callee_lower = callee_name.lower()
        callee_params = getattr(self, '_subroutine_params', {}).get(callee_lower, [])
        if not callee_params:
            return []

        # Need to find the callee unit AST to scan its body for dim info.
        # The unit might be in the file hierarchy or in a module's contains.
        callee_unit = None
        for _src_info in getattr(self, '_file_units', []):
            if isinstance(_src_info, dict) and _src_info.get("name", "").lower() == callee_lower:
                callee_unit = _src_info
                break
            for _c in _src_info.get("contains", []):
                if _c.get("name", "").lower() == callee_lower:
                    callee_unit = _c
                    break
            if callee_unit:
                break

        # Collect dimension info for callee's parameters from its body
        _callee_param_dims: dict[str, list] = {}
        if callee_unit:
            for _s in callee_unit.get("body", []):
                if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                    for _vi in _s.get("variables", []):
                        if isinstance(_vi, dict):
                            _vn = _vi.get("name", "").lower()
                            _dd = _vi.get("dimension", [])
                            if _vn and _dd:
                                _callee_param_dims[_vn] = _dd

        shape_args = []
        param_idx = 0
        arg_idx = 0
        for p in callee_params:
            if p.get("type") == "alt_return":
                param_idx += 1
                continue
            pname = p.get("name", "").lower()
            pdims = _callee_param_dims.get(pname, [])
            # Check if any dimension is assumed-shape
            has_assumed = any(self._is_assumed_shape_dim(d) for d in pdims)
            if has_assumed and arg_idx < len(call_args):
                arg = call_args[arg_idx]
                # For each assumed-shape dimension of this parameter, compute size
                for di, d in enumerate(pdims):
                    if self._is_assumed_shape_dim(d):
                        sz = self._compute_array_size_expr_at_call(arg, pname, di)
                        shape_args.append(sz)
            elif has_assumed:
                # Argument missing — default to 1
                for di, d in enumerate(pdims):
                    if self._is_assumed_shape_dim(d):
                        shape_args.append("1")
            param_idx += 1
            arg_idx += 1
        return shape_args

    def _compute_array_size_expr_at_call(self, arg_node, param_name: str, dim_idx: int) -> str:
        """Compute the size expression for argument arg_node at a call site.
        arg_node is the AST node of the argument.
        param_name is the callee parameter name (for forwarding shape params).
        dim_idx is the 0-based dimension index.
        """
        if not isinstance(arg_node, dict):
            return "1"
        ntype = arg_node.get("__type__", "")
        if ntype == "Identifier":
            aname = arg_node.get("name", "").lower()
            # If this argument is itself an assumed-shape param of the current function,
            # forward its shape param
            if aname in self._assumed_shape_params:
                sp = self._assumed_shape_params[aname]
                if dim_idx < len(sp):
                    return sp[dim_idx]
            # Otherwise, compute from the variable's declared dimensions
            return self._compute_array_size_expr(aname, dim_idx)
        if ntype == "MemberAccess":
            # Access like obj%field — try field name
            member = arg_node.get("member", "").lower()
            return self._compute_array_size_expr(member, dim_idx)
        return "1"

    def _find_elemental_array_size(self, args: list) -> int:
        """Check if any argument to an ELEMENTAL function is an array.
        Returns the size of the first array argument found, or 0 if none.
        """
        for a in args:
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                aname = a.get("name", "").lower()
                dims = self._get_var_dim(aname)
                if dims and len(dims) > 0:
                    d = dims[0]
                    if isinstance(d, list) and len(d) > 0:
                        sz = d[0]
                        if isinstance(sz, int) and sz > 0:
                            return sz
                        # If dimension is symbolic (e.g., PARAMETER), try to resolve
                        if isinstance(sz, str) and sz in self._param_values:
                            return int(self._param_values[sz])
        return 0

    def _emit_elemental_loop(self, name: str, args: list, array_size: int) -> str:
        """Emit a loop for an ELEMENTAL function call with array arguments.
        Returns the name of the temp result array.
        """
        # Use ABI entry point for direct void* calling
        abi_name = self._abi_name(name) if name.lower() in self._module_proc_map else (name.lower() + "_")
        # Determine return type (respect IMPLICIT rules via _infer_fortran_var_type)
        func_type = self._func_ret_types.get(name.lower(), "")
        if not func_type:
            func_type = self._infer_fortran_var_type(name.lower())
        self._tmp_counter += 1
        li = self._tmp_counter
        tmp_result = f"_f2c_el_{li}"
        # Emit temp result array
        self._emit(f"{func_type} {tmp_result}[{array_size}] = {{0}};")
        # Emit loop
        self._emit(f"for (f2c_integer _f2c_i{li} = 0; _f2c_i{li} < {array_size}; _f2c_i{li}++) {{")
        call_arg_strs = []
        for j, a in enumerate(args):
            if isinstance(a, dict) and a.get("__type__") == "Identifier":
                an = a.get("name", "").lower()
                dims = self._get_var_dim(an)
                if dims and len(dims) > 0:
                    # Array arg: index element in the loop
                    call_arg_strs.append(f"&{_safe_ident(an)}[_f2c_i{li}]")
                else:
                    # Scalar arg: create temp
                    self._tmp_counter += 1
                    tj = self._tmp_counter
                    decl, addr = self._get_arg_temp_decl(a)
                    if decl:
                        self._emit(f"    {decl}")
                    call_arg_strs.append(addr)
            else:
                # Non-identifier arg (literal, expression): create temp
                self._tmp_counter += 1
                tj = self._tmp_counter
                decl, addr = self._get_arg_temp_decl(a)
                if decl:
                    self._emit(f"    {decl}")
                call_arg_strs.append(addr)
        # Add hidden shape parameters for assumed-shape callee parameters
        shape_args = self._get_shape_args_for_call(name, args, [])
        call_arg_strs.extend(shape_args)
        self._emit(f"    {tmp_result}[_f2c_i{li}] = {abi_name}({', '.join(call_arg_strs)});")
        self._emit(f"}}")
        return tmp_result

    def _is_char_star_array_param(self, name: str) -> bool:
        """Check if name is a CHARACTER*(*) array parameter (like character*(*) name(*))."""
        return name.lower() in getattr(self, '_char_star_array_params', set())

    @staticmethod
    def _arr_element_type(vtype: str) -> str:
        """Extract scalar element type from f2c::arr<T,N> or f2c::arr<T> type string.
        Handles nested template types like f2c::arr<f2c::fstring<N>> correctly."""
        if not vtype.startswith("f2c::arr<"):
            return vtype
        inner = vtype[len("f2c::arr<"):]
        depth = 1
        for i, ch in enumerate(inner):
            if ch == '<':
                depth += 1
            elif ch == '>':
                depth -= 1
                if depth == 0:
                    result = inner[:i].strip()
                    # Strip dimension count for multi-D arrays: f2c::arr<T,N> → T
                    comma = result.find(",")
                    if comma > 0:
                        result = result[:comma].strip()
                    return result
        return inner  # fallback

    def _arr_view_param_decl(self, pname: str, ptype: str, param_dims: dict,
                              param_names: set = None) -> Optional[Tuple[str, str]]:
        """Generate arr_view declaration for array parameter.
        
        Returns (decl_line, arrview_type_str) or None if dimensions are not usable.
        Accepts both numeric constants and symbolic dimension names (e.g. m, n)
        that refer to other parameters — the caller must ensure those symbols
        are in scope before emitting the declaration.
        Assumed-size (*) or deferred-shape (:) dimensions are replaced with 0
        (stride is computed from the first dimension only; last-* dim is unused
        in column-major operator() formulas).
        Character types are excluded — character array params need raw pointer
        for fstring::write_substr() and other character-specific operations.
        """
        if "fstring" in ptype:
            return None
        pname_low = pname.lower()
        dims = param_dims.get(pname_low, [])
        if not dims:
            return None
        dim_strs = []
        _has_assumed = False
        for d in dims:
            if isinstance(d, list) and len(d) > 0:
                is_assumed = False
                if len(d) >= 2 and d[1] in ("*", ":", None):
                    is_assumed = True
                if len(d) == 1 and d[0] in ("*", ":"):
                    is_assumed = True
                if is_assumed:
                    _has_assumed = True
                    # Use 0 for assumed-size dim — operator() formula doesn't
                    # need the last dimension's size (stride comes from d1).
                    dim_strs.append("0")
                    continue
                sz = self._array_dim_size(d, pname)
                if sz.lstrip('-').isdigit() or (param_names is not None and sz.lower() in param_names):
                    dim_strs.append(sz.lower())
                else:
                    return None
            elif isinstance(d, int):
                dim_strs.append(str(d))
            else:
                return None
        if not dim_strs:
            return None
        n_dim = len(dim_strs)
        # f2c::arr only supports operator() up to 3D (1D, 2D, 3D).
        # Higher-dimensional arrays need raw pointer access.
        if n_dim > 3:
            return None
        # Multi-D arrays with assumed dims: only use f2c::arr view if the
        # first dimension has a known constant size (needed for column-major
        # stride in operator()). If the first dim itself is assumed (':', '*'),
        # fall back to raw pointer since _dims[0]=0 would zero out the stride.
        if _has_assumed and n_dim > 1:
            if dim_strs[0] == "0":
                return None
        n_dim = len(dim_strs)
        dim_arg = "{" + ", ".join(dim_strs) + "}"
        if n_dim == 1:
            av_type = f"f2c::arr<{ptype}>"
        else:
            av_type = f"f2c::arr<{ptype}, {n_dim}>"
        decl = f"{av_type} {_safe_ident(pname_low)}(static_cast<{ptype}*>(_p_{pname}), std::array<int, {n_dim}>{dim_arg})"
        return decl, av_type

    def _expr_str(self, node) -> str:
        """Convert an AST expression node to C++ string."""
        if node is None:
            return "0"
        if isinstance(node, (int, float)):
            return str(node)
        if isinstance(node, str):
            # Lowercase bare identifier strings (dimension bounds like "N")
            if node and (node[0].isalpha() or node[0] == '_'):
                return node.lower()
            return node
        if not isinstance(node, dict):
            return str(node)

        ntype = node.get("__type__", "")
        if ntype == "Identifier":
            name = node.get("name", "?").lower()
            # Inside a function, the function name (or result variable) refers to the result variable
            if self.current_function and name == self.current_function:
                if self.current_function in self._array_return_funcs:
                    # Array result: use the pointer variable name directly
                    return _safe_ident(name)
                return "_result_val"
            if self.current_result_name and name == self.current_result_name:
                _fname = self.current_function.lower() if self.current_function else ""
                if _fname and _fname in self._array_return_funcs:
                    # Array result: use the pointer variable name directly
                    return _safe_ident(name)
                return "_result_val"
            # Resolve USE-renamed identifiers to original module names
            use_map = getattr(self, '_use_rename_map', {})
            if name in use_map:
                name = use_map[name]
            # Scalar pointees: dereference the pointer when used in expressions
            if name in self._pointee_map and name not in self._pointee_dims:
                return f"*{_safe_ident(name)}"
            # Optional parameters: dereference the pointer (checked via present_() before use)
            if name in self._optional_param_ptrs:
                return f"*{_safe_ident(name)}"
            # Fortran 90 scalar POINTER: dereference to get target value
            if name in self._pointer_vars and not self._get_var_dim(name):
                return f"*{_safe_ident(name)}"
            return _safe_ident(name)
        elif ntype == "Literal":
            val = node.get("value", 0)
            lit_type = node.get("lit_type", "INTEGER")
            raw = node.get("raw", "")
            if lit_type == "INTEGER" and raw:
                return raw
            if lit_type == "CHARACTER":
                # Fortran CHARACTER literals
                raw = str(val)
                if raw.startswith("'") and raw.endswith("'"):
                    inner = raw[1:-1]
                    # Single character: use char literal (avoids pointer-arithmetic
                    # pitfalls with str + fstring)
                    if len(inner) == 1:
                        c = inner[0]
                        if c == "'":
                            return r"'\''"
                        return f"'{c}'"
                    # Multi-character: produce C++ string literal
                    inner = inner.replace("''", "'")
                    inner = inner.replace("\\", "\\\\")
                    inner = inner.replace('"', '\\"')
                    return f'"{inner}"'
                return raw
            elif lit_type == "LOGICAL":
                return "f2c_logical(-1)" if val else "f2c_logical(0)"
            elif lit_type == "REAL":
                sval = str(val)
                # Strip Fortran kind suffix (_sp, _dp, etc.)
                uscore = sval.find("_")
                if uscore > 0:
                    sval = sval[:uscore]
                # With --real8, f2c_real is double, so use bare literal (no f suffix)
                if self.real_width == 8:
                    return sval
                return sval + "f"
            elif lit_type == "DOUBLE":
                sval = str(val)
                # Strip Fortran kind suffix (_sp, _dp, etc.)
                uscore = sval.find("_")
                if uscore > 0:
                    sval = sval[:uscore]
                return sval
            elif lit_type == "COMPLEX":
                # Complex literal: value is (re, im) tuple/list (may be list after JSON round-trip)
                if isinstance(val, (tuple, list)) and len(val) == 2:
                    re_str = self._expr_str(val[0]) if isinstance(val[0], (dict, str)) else str(val[0])
                    im_str = self._expr_str(val[1]) if isinstance(val[1], (dict, str)) else str(val[1])
                    # Determine complex type from component literal types, not real_width.
                    # With --real8, a default COMPLEX promotes to COMPLEX*16, but an explicit
                    # COMPLEX*8 stays single-precision.  Check whether any component is a DOUBLE
                    # (D-notation) literal — if so, emit f2c_dcomplex; otherwise f2c_complex.
                    is_double = False
                    for comp in (val[0], val[1]):
                        if isinstance(comp, dict) and comp.get("lit_type") == "DOUBLE":
                            is_double = True
                            break
                    ctype = "f2c_dcomplex" if is_double else "f2c_complex"
                    return ctype + "{" + re_str + ", " + im_str + "}"
                return str(val)
            elif lit_type == "HOLLERITH":
                # Hollerith constant: interpret bytes as bit pattern via constexpr template
                h_str = str(val)
                chars = self._hollerith_to_chars(h_str)
                # Escape special C++ string literal characters
                escaped = chars.replace('\\', '\\\\').replace('"', '\\"')
                return f'f2c::hollerith<f2c_real>("{escaped}")'
            elif lit_type == "INTEGER":
                sval = str(val)
                # Strip Fortran kind suffix (_i4, _i8, etc.)
                uscore = sval.find("_")
                if uscore > 0:
                    sval = sval[:uscore]
                return sval
            else:
                return str(val)
        elif ntype == "ArrayRef":
            name = node.get("name", "").lower()
            name_raw = name
            name = _safe_ident(name)
            indices = node.get("indices", [])
            rank = len(self._get_var_dim(name_raw))
            # CHARACTER*(*) array param: generate element-level fstring_view
            if self._is_char_star_array_param(name_raw) and rank and len(indices) <= rank:
                idx_strs = []
                for i, idx in enumerate(indices):
                    if idx is not None:
                        lb = self._dim_lower_bound(i, name_raw)
                        if isinstance(idx, list) and len(idx) == 2:
                            idx_strs.append(f"({self._expr_str(idx[0])} - {lb})")
                        else:
                            idx_strs.append(f"({self._expr_str(idx)} - {lb})")
                if len(idx_strs) == 1:
                    return f"f2c::fstring_view(_f2c_base_{name} + {idx_strs[0]}*_f2c_len_{name}, _f2c_len_{name})"
                # Multi-D char-star array: flatten to linear offset
                dims = self._get_var_dim(name_raw)
                flat_parts = []
                stride_parts = []
                for i, idx_s in enumerate(idx_strs):
                    if not stride_parts:
                        flat_parts.append(idx_s)
                    else:
                        stride_expr = " * ".join(stride_parts)
                        flat_parts.append(f"{idx_s} * ({stride_expr})")
                    if i < len(dims):
                        sz_str = self._dim_stride_str(dims[i], name_raw)
                        if sz_str != "1":
                            stride_parts.append(sz_str)
                return f"f2c::fstring_view(_f2c_base_{name} + ({' + '.join(flat_parts)})*_f2c_len_{name}, _f2c_len_{name})"
            if name_raw in getattr(self, "_char_vars", set()) and rank and len(indices) <= rank:
                idx_strs = []
                for i, idx in enumerate(indices):
                    if idx is not None:
                        lb = self._dim_lower_bound(i, name)
                        # Handle range [lo, hi] or [lo, hi, stride] - use lower bound
                        if isinstance(idx, list) and len(idx) >= 2:
                            idx_strs.append(f"({self._expr_str(idx[0])} - {lb})")
                        else:
                            idx_strs.append(f"({self._expr_str(idx)} - {lb})")
                if len(idx_strs) > 1:
                    # Check for arr-based char arrays — use operator()
                    _vtype = self._local_var_types.get(name_raw, "")
                    if "arr<" in _vtype or "arr_view" in _vtype:
                        _adj = []
                        for i, idx in enumerate(indices):
                            raw_idx = self._expr_str(idx[0]) if isinstance(idx, list) and len(idx) >= 2 else self._expr_str(idx)
                            lb = self._dim_lower_bound(i, name_raw)
                            _adj.append(self._fmt_1based(raw_idx, lb, name_raw))
                        return f"{name}({', '.join(_adj)})"
                    dims = self._get_var_dim(name_raw)
                    flat_parts = []
                    stride_parts = []
                    for i, idx_s in enumerate(idx_strs):
                        if not stride_parts:
                            flat_parts.append(idx_s)
                        else:
                            stride_expr = " * ".join(stride_parts)
                            flat_parts.append(f"{idx_s} * ({stride_expr})")
                        if i < len(dims):
                            sz_str = self._dim_stride_str(dims[i], name_raw)
                            if sz_str != "1":
                                stride_parts.append(sz_str)
                    return f"{name}[{' + '.join(flat_parts)}]"
                # 1D arr/arr_view: use operator() with 1-based index
                _vtype = self._local_var_types.get(name_raw, "")
                if ("arr<" in _vtype or "arr_view" in _vtype) and len(idx_strs) == 1:
                    _idx = self._expr_str(indices[0]) if not (isinstance(indices[0], list) and len(indices[0]) >= 2) else self._expr_str(indices[0][0])
                    _lb = self._dim_lower_bound(0, name_raw)
                    _adj = self._fmt_1based(_idx, _lb, name_raw)
                    return f"{name}({_adj})"
                return f"{name}[{idx_strs[0]}]"
            if name.lower() in getattr(self, "_char_vars", set()):
                # Flatten range indices: if an index is [lo, hi], expand to lo, hi
                flat_indices = []
                for idx in indices:
                    if isinstance(idx, list) and len(idx) >= 1:
                        flat_indices.append(idx[0])  # lo
                        if len(idx) >= 2:
                            flat_indices.append(idx[1])  # hi
                    else:
                        flat_indices.append(idx)
                if len(flat_indices) >= 2:
                    start = self._expr_str(flat_indices[0])
                    end = self._expr_str(flat_indices[1]) if flat_indices[1] is not None else ""
                    # Single character range: use operator() instead of substr
                    if end and start == end:
                        return f"{name}({start})"
                    return f"{name}.substr_from({start})" if not end else f"{name}.substr({start}, {end})"
                if len(flat_indices) == 1:
                    return f"{name}({self._expr_str(flat_indices[0])})"
            # Convert Fortran-based to 0-based using per-dimension lower bound
            idx_strs = []
            dims = self._get_var_dim(name_raw)
            for i, idx in enumerate(indices):
                if idx is not None:
                    lb = self._dim_lower_bound(i, name_raw)
                    # Handle range [lo, hi] or [lo, hi, stride] - use lower bound
                    if isinstance(idx, list) and len(idx) >= 2:
                        idx_strs.append(f"({self._expr_str(idx[0])} - {lb})")
                    else:
                        e = self._expr_str(idx)
                        # Skip redundant -0 wrapper when lb==0
                        if lb == 0:
                            idx_strs.append(e)
                        else:
                            idx_strs.append(f"({e} - {lb})")
            # For ND column-major array wrappers, use Fortran-style multi-index
            # operator() expects 1-based indices; compute directly from Fortran
            # source indices (expr - lb + 1) to avoid (2-1)+1 round-trip.
            # Each dimension has its own lower bound.
            if len(idx_strs) > 1:
                var_type = self._local_var_types.get(name_raw, "")
                if ("common_arr2d" in var_type or "arr_view" in var_type or "arr<" in var_type or "col_arr2d" in var_type) and len(idx_strs) == 2:
                    idx1 = self._expr_str(indices[0]) if not (isinstance(indices[0], list) and len(indices[0]) >= 2) else self._expr_str(indices[0][0])
                    idx2 = self._expr_str(indices[1]) if not (isinstance(indices[1], list) and len(indices[1]) >= 2) else self._expr_str(indices[1][0])
                    lb0 = self._dim_lower_bound(0, name_raw)
                    lb1 = self._dim_lower_bound(1, name_raw)
                    adj0 = self._fmt_1based(idx1, lb0, name_raw)
                    adj1 = self._fmt_1based(idx2, lb1, name_raw)
                    return f"{name}({adj0}, {adj1})"
                if ("common_arr3d" in var_type or "arr_view" in var_type or "arr<" in var_type or "col_arr3d" in var_type) and len(idx_strs) == 3:
                    idx1 = self._expr_str(indices[0]) if not (isinstance(indices[0], list) and len(indices[0]) >= 2) else self._expr_str(indices[0][0])
                    idx2 = self._expr_str(indices[1]) if not (isinstance(indices[1], list) and len(indices[1]) >= 2) else self._expr_str(indices[1][0])
                    idx3 = self._expr_str(indices[2]) if not (isinstance(indices[2], list) and len(indices[2]) >= 2) else self._expr_str(indices[2][0])
                    lb0 = self._dim_lower_bound(0, name_raw)
                    lb1 = self._dim_lower_bound(1, name_raw)
                    lb2 = self._dim_lower_bound(2, name_raw)
                    adj0 = self._fmt_1based(idx1, lb0, name_raw)
                    adj1 = self._fmt_1based(idx2, lb1, name_raw)
                    adj2 = self._fmt_1based(idx3, lb2, name_raw)
                    return f"{name}({adj0}, {adj1}, {adj2})"
            # Always flatten multi-D arrays to column-major for Fortran ABI compat
            if dims and len(idx_strs) > 1:
                # Flatten to linear index (column-major) using string-based stride
                # Fortran column-major: a(i,j) → offset = (i-1) + (j-1)*d1
                flat_parts = []
                stride_parts = []
                for i, idx in enumerate(idx_strs):
                    if not stride_parts:
                        flat_parts.append(f"({idx})")
                    else:
                        stride_expr = " * ".join(stride_parts)
                        flat_parts.append(f"({idx}) * ({stride_expr})")
                    if i < len(dims):
                        sz_str = self._dim_stride_str(dims[i], name_raw)
                        if sz_str != "1":
                            stride_parts.append(sz_str)
                    else:
                        pass  # assumed-size: zero stride for trailing dims
                return f"{name}[{' + '.join(flat_parts)}]"
            # For 1D f2c::arr/arr_view, use 1-based operator() instead of 0-based operator[]
            if len(idx_strs) == 1:
                _vtype = self._local_var_types.get(name_raw, "")
                if "arr<" in _vtype or "arr_view" in _vtype:
                    _idx0 = self._expr_str(indices[0]) if not (isinstance(indices[0], list) and len(indices[0]) >= 2) else self._expr_str(indices[0][0])
                    _lb0 = self._dim_lower_bound(0, name_raw)
                    _adj0 = self._fmt_1based(_idx0, _lb0, name_raw)
                    return f"{name}({_adj0})"
            return f"{name}[{'][' .join(idx_strs)}]"
        elif ntype == "MemberAccess":
            target = node.get("target", {})
            member = node.get("member", "")
            target_str = self._expr_str(target)
            return f"{target_str}.{member}"
        elif ntype == "MemberArrayRef":
            # Member array access: s%flags(1) → s.flags[0]
            target_name = node.get("target_name", "")
            member = node.get("member", "")
            indices = node.get("indices", [])
            idx_strs = []
            for i, idx in enumerate(indices):
                if idx is not None:
                    lb = 1  # Fortran default lower bound
                    if isinstance(idx, list) and len(idx) >= 2:
                        idx_strs.append(f"({self._expr_str(idx[0])} - {lb})")
                    else:
                        idx_strs.append(f"({self._expr_str(idx)} - {lb})")
            return f"{target_name}.{member}[{'][' .join(idx_strs)}]"
        elif ntype == "FunctionCall":
            name = node.get("name", "").lower()
            _safe_name = _safe_ident(name)
            # Check if this is actually an array reference disguised as FunctionCall
            # (e.g. DIMENSION INDEX(5) → INDEX(J) parsed as FunctionCall, not ArrayRef)
            arr_dims = self._get_var_dim(name)
            if arr_dims:
                args = node.get("args", [])
                name_raw = node.get("name", "")
                # If this uses operator() (f2c::arr type), emit 1-based call
                _vtype = self._local_var_types.get(name, "")
                if "arr<" in _vtype or "arr_view" in _vtype:
                    _adj = []
                    for i, idx in enumerate(args):
                        raw_idx = self._expr_str(idx)
                        lb = self._dim_lower_bound(i, name)
                        _adj.append(self._fmt_1based(raw_idx, lb, name))
                    return f"{_safe_name}({', '.join(_adj)})"
                # Handle CHARACTER*(*) array parameters
                if self._is_char_star_array_param(name):
                    rank = len(arr_dims)
                    if rank and len(args) <= rank:
                        idx_strs = []
                        for i, idx in enumerate(args):
                            if idx is not None:
                                lb = self._dim_lower_bound(i, name)
                                idx_strs.append(f"({self._expr_str(idx)} - {lb})")
                        if len(idx_strs) == 1:
                            return f"f2c::fstring_view(_f2c_base_{name} + {idx_strs[0]}*_f2c_len_{name}, _f2c_len_{name})"
                        dims = arr_dims
                        flat_parts = []
                        stride_parts = []
                        for i, idx_s in enumerate(idx_strs):
                            if not stride_parts:
                                flat_parts.append(idx_s)
                            else:
                                stride_expr = " * ".join(stride_parts)
                                flat_parts.append(f"{idx_s} * ({stride_expr})")
                            if i < len(dims):
                                sz_str = self._dim_stride_str(dims[i], name)
                                if sz_str != "1":
                                    stride_parts.append(sz_str)
                        return f"f2c::fstring_view(_f2c_base_{name} + ({' + '.join(flat_parts)})*_f2c_len_{name}, _f2c_len_{name})"
                # Otherwise flatten to column-major linear index
                idx_strs = []
                for i, idx in enumerate(args):
                    if idx is not None:
                        lb = self._dim_lower_bound(i, name)
                        idx_strs.append(f"({self._expr_str(idx)} - {lb})")
                if len(idx_strs) > 1:
                    flat_parts = []
                    stride_parts = []
                    for i, idx_s in enumerate(idx_strs):
                        if not stride_parts:
                            flat_parts.append(idx_s)
                        else:
                            stride_expr = " * ".join(stride_parts)
                            flat_parts.append(f"{idx_s} * ({stride_expr})")
                        if i < len(arr_dims):
                            sz_str = self._dim_stride_str(arr_dims[i], name)
                            if sz_str != "1":
                                stride_parts.append(sz_str)
                    return f"{_safe_name}[{' + '.join(flat_parts)}]"
                return f"{_safe_name}[{idx_strs[0]}]"
            # Statement function → lambda call
            if name in self._stmt_funcs:
                args = node.get("args", [])
                arg_strs = [self._expr_str(a) for a in args]
                return f"{_safe_ident(name)}({', '.join(arg_strs)})"
            # KIND intrinsic: evaluate at transpile time
            if name.upper() == "KIND" and node.get("args"):
                arg0 = node["args"][0]
                if isinstance(arg0, dict) and arg0.get("__type__") == "Literal":
                    lit_type = arg0.get("lit_type", "")
                    if lit_type == "REAL":
                        return str(self.real_width)
                    elif lit_type == "DOUBLE":
                        return "8"
                    elif lit_type == "INTEGER":
                        return str(self.int_width)
                    elif lit_type == "CHARACTER":
                        return "1"
                    else:
                        return str(self.int_width)  # default
                elif isinstance(arg0, dict) and arg0.get("__type__") == "Identifier":
                    # Look up the type of the identifier to determine kind
                    aname = arg0.get("name", "").lower()
                    ftype = self._local_var_types.get(aname, "")
                    if ftype in ("f2c_real", "float"):
                        return str(self.real_width)
                    elif ftype in ("f2c_dcomplex", "double", "f2c_dcomplex"):
                        return "8"
                    elif ftype in ("f2c_integer", "int32_t", "int64_t"):
                        return str(self.int_width)
                    elif "string" in ftype or "char" in ftype:
                        return "1"
                    # Try the analyze symbol table
                    if aname in getattr(self, '_fortran_types', {}):
                        ftype2 = getattr(self, '_fortran_types', {})[aname].upper()
                        if "REAL" in ftype2:
                            return str(self.real_width)
                        elif "DOUBLE" in ftype2:
                            return "8"
                        elif "INTEGER" in ftype2:
                            return str(self.int_width)
                        elif "CHARACTER" in ftype2 or "CHAR" in ftype2:
                            return "1"
                    # Fallback: look up in global symbol table
                    for sym in self._global_symbols:
                        if sym.get("name", "").lower() == aname:
                            stype = sym.get("type", "").upper()
                            if "REAL" in stype:
                                return str(self.real_width)
                            elif "DOUBLE" in stype:
                                return "8"
                            elif "INTEGER" in stype:
                                return str(self.int_width)
                            elif "CHARACTER" in stype or "CHAR" in stype:
                                return "1"
                            break
                    return str(self.int_width)  # fallback
                return str(self.int_width)  # fallback
            # SELECTED_INT_KIND: evaluate at transpile time
            if name.upper() == "SELECTED_INT_KIND" and node.get("args"):
                arg0 = node["args"][0]
                if isinstance(arg0, dict) and arg0.get("__type__") == "Literal":
                    try:
                        n = int(arg0.get("value", 0))
                        # selected_int_kind returns:
                        # 1 for |digits| ≤ 2 → kind 1
                        # 2 for |digits| ≤ 4 → kind 2
                        # 3 for |digits| ≤ 9 → kind 4
                        # 4 for |digits| ≤ 18 → kind 8
                        if n <= 2:
                            return "1"
                        elif n <= 4:
                            return "2"
                        elif n <= 9:
                            return "4"
                        else:
                            return "8"
                    except (ValueError, TypeError):
                        pass
                return str(self.int_width)  # fallback
            if name.upper() == "TRIM" and node.get("args"):
                return f"{self._expr_str(node.get('args', [])[0])}.trim().to_string()"
            if name.upper() == "LEN" and node.get("args"):
                arg0 = node.get("args")[0]
                if isinstance(arg0, dict) and arg0.get("__type__") == "Identifier":
                    aname = arg0.get("name", "").lower()
                    if aname in getattr(self, '_char_vars', set()) or aname in self._current_char_params:
                        return f"{aname}.capacity()"
            if name.upper() == "LEN_TRIM" and node.get("args"):
                arg0 = node.get("args")[0]
                if isinstance(arg0, dict) and arg0.get("__type__") == "Identifier":
                    aname = arg0.get("name", "").lower()
                    return f"f2c::len_trim({aname})"
                return f"f2c::len_trim({self._expr_str(arg0)})"

            # ── Intrinsic handler registry: check for special-case overrides ──
            handler = self._intrinsic_registry.find(name.upper())
            if handler and handler.can_handle(self, node):
                result = handler.emit_expr(self, node)
                if result is not None:
                    return result

            c_func = FORTRAN_INTRINSIC_TO_C.get(name.upper(), "")
            args = node.get("args", [])
            arg_strs = [self._expr_str(a) for a in args]
            # Known intrinsic: generate inline call (e.g. f2c::sum(a), f2c::maxloc(a))
            if c_func:
                # SIZEOF on arr/arr_view: total bytes = element_count * sizeof(element)
                if name.upper() == "SIZEOF" and args:
                    first_arg = args[0]
                    if isinstance(first_arg, dict) and first_arg.get("__type__") == "Identifier":
                        aname = first_arg.get("name", "").lower()
                        vtype = self._local_var_types.get(aname, "")
                        if "arr<" in vtype or "arr_view<" in vtype:
                            _et = self._arr_element_type(vtype)
                            return f"({_safe_ident(aname)}.size() * sizeof({_et}))"
                # SIZE on an assumed-shape parameter → use hidden shape param
                if name.upper() == "SIZE" and args:
                    first_arg = args[0]
                    if isinstance(first_arg, dict) and first_arg.get("__type__") == "Identifier":
                        aname = first_arg.get("name", "").lower()
                        shape_params = self._assumed_shape_params.get(aname, [])
                        if shape_params:
                            # Determine which dimension
                            dim = 1
                            if len(args) >= 2:
                                dim_arg = args[1]
                                if isinstance(dim_arg, dict) and dim_arg.get("__type__") == "Literal":
                                    try:
                                        dim = int(dim_arg.get("value", 1))
                                    except (ValueError, TypeError):
                                        pass
                            dim_idx = dim - 1
                            if dim_idx < len(shape_params):
                                return shape_params[dim_idx]
                # DBLE on an already-double argument is a no-op.  Skip the call
                # since the runtime only has dble(float) and dble(integer), not
                # dble(double) — and f2c_real == f2c_double when F2C_REAL_IS_DOUBLE.
                if name.upper() == "DBLE" and args:
                    a0 = args[0]
                    if isinstance(a0, dict) and a0.get("__type__") == "Identifier":
                        aname = a0.get("name", "").lower()
                        atype = self._local_var_types.get(aname, "")
                        # f2c_double is always double regardless of -i8/-r8 flags
                        if atype == "f2c_double":
                            return arg_strs[0]
                return f"{c_func}({', '.join(arg_strs)})"
            # DEC-style comma substring: CHARACTER_VAR(start, end) → CHARACTER_VAR.substr(start, end)
            # Fortran extension: chrx(2,4) is equivalent to chrx(2:4) for CHARACTER variables
            if (name in getattr(self, "_char_vars", set())
                    and not self._get_var_dim(name)
                    and len(args) == 2):
                return f"{name}.substr({arg_strs[0]}, {arg_strs[1]})"
            # If not a known intrinsic or user function, treat as array reference
            known_func = name.upper() in getattr(self, '_known_subroutines', set())
            if not known_func:
                # Check if this is a pointer-based array (has * dims) → flatten
                arr_dims = self._get_var_dim(name)
                needs_flatten_fn = False
                if arr_dims and len(arg_strs) > 1:
                    # Skip flattening for f2c::arr types — operator() handles it
                    _ftype = self._local_var_types.get(name.lower(), "")
                    if "arr<" in _ftype or "arr_view" in _ftype:
                        needs_flatten_fn = False
                    else:
                        for d in arr_dims:
                            if isinstance(d, list) and len(d) > 0:
                                if d[0] == "*" or d[0] == ":":
                                    needs_flatten_fn = True
                                    break
                                if isinstance(d[0], str) and not d[0].lstrip('-').isdigit():
                                    needs_flatten_fn = True
                                    break
                if needs_flatten_fn:
                    # Column-major flattening for pointer-based arrays
                    flat_parts = []
                    stride_parts = []
                    for i, a in enumerate(arg_strs):
                        lb = self._dim_lower_bound(i, name)
                        idx = f"({a} - {lb})"
                        if not stride_parts:
                            flat_parts.append(idx)
                        else:
                            stride_expr = " * ".join(stride_parts)
                            flat_parts.append(f"{idx} * ({stride_expr})")
                        if i < len(arr_dims):
                            sz_str = self._dim_stride_str(arr_dims[i], name)
                            if sz_str != "1":
                                stride_parts.append(sz_str)
                    return f"{name}[{' + '.join(flat_parts)}]"
                # For arr_view/arr or col_arr2d/3d arrays, use ND syntax
                # arg_strs are Fortran-based indices (may use ido loop variables
                # with non-1 lower bounds); operator() expects 1-based.
                name_low = name.lower()
                var_type = self._local_var_types.get(name_low, "")
                if ("common_arr2d" in var_type or "arr_view" in var_type or "arr<" in var_type or "col_arr2d" in var_type) and len(arg_strs) == 2:
                    arg0 = arg_strs[0]
                    arg1 = arg_strs[1]
                    lb0 = self._dim_lower_bound(0, name_low)
                    lb1 = self._dim_lower_bound(1, name_low)
                    adj0 = self._fmt_1based(arg0, lb0, name_low)
                    adj1 = self._fmt_1based(arg1, lb1, name_low)
                    return f"{name}({adj0}, {adj1})"
                if ("common_arr3d" in var_type or "arr_view" in var_type or "arr<" in var_type or "col_arr3d" in var_type) and len(arg_strs) == 3:
                    arg0 = arg_strs[0]
                    arg1 = arg_strs[1]
                    arg2 = arg_strs[2]
                    lb0 = self._dim_lower_bound(0, name_low)
                    lb1 = self._dim_lower_bound(1, name_low)
                    lb2 = self._dim_lower_bound(2, name_low)
                    adj0 = self._fmt_1based(arg0, lb0, name_low)
                    adj1 = self._fmt_1based(arg1, lb1, name_low)
                    adj2 = self._fmt_1based(arg2, lb2, name_low)
                    return f"{name}({adj0}, {adj1}, {adj2})"
                # 1D arr/arr_view: use 1-based operator()
                if ("arr<" in var_type or "arr_view" in var_type) and len(arg_strs) == 1:
                    arg0 = arg_strs[0]
                    lb0 = self._dim_lower_bound(0, name_low)
                    adj0 = self._fmt_1based(arg0, lb0, name_low)
                    return f"{name}({adj0})"
                # Check for struct constructor: TypeName(args) → TypeName{args}
                derived_names = getattr(self, '_derived_type_names', set())
                if name in derived_names:
                    arg_strs = [self._expr_str(a) for a in args]
                    return f"{name}{{{', '.join(arg_strs)}}}"
                # If no declared dimensions, it's a function call not an array ref
                if not arr_dims:
                    # Generic interface resolution: map generic name → specific procedure
                    interface_map = getattr(self, '_interface_map', {})
                    if name.upper() in interface_map:
                        specific_procs = interface_map[name.upper()]
                        arg_types = self._resolve_generic_arg_types(args)
                        resolved = self._match_generic_procedure(specific_procs, args, arg_types)
                        if resolved:
                            # Use the resolved specific procedure name for ABI lookup
                            name = resolved.lower()
                    current_scope = self.current_function
                    # Check if this is a call through an external function parameter (callback)
                    if current_scope and name in self._external_func_params.get(current_scope, {}):
                        ef_info = self._external_func_params[current_scope][name]
                        void_ptr = ef_info["void_ptr"]
                        ret_type = ef_info["ret_type"]
                        n_args = ef_info.get("n_args", len(args))
                        void_args = ", ".join(["void*"] * n_args)
                        func_ty = f"{ret_type} (*)({void_args})"
                        # For ABI-compatible calls, pass args via void* (need temp vars)
                        call_args = []
                        for i, a in enumerate(arg_strs):
                            orig_arg = args[i] if i < len(args) else {}
                            decl, addr = self._get_arg_temp_decl(orig_arg)
                            self._emit(decl)
                            call_args.append(addr)
                        return f"reinterpret_cast<{func_ty}>({void_ptr})({', '.join(call_args)})"
                    # For ABI-compatible calls, pass args via void* (need temp vars)
                    call_args = []
                    hidden_len_args = []
                    char_star_indices = self._char_star_params.get(name.lower(), set())
                    for i, a in enumerate(arg_strs):
                        orig_arg = args[i] if i < len(args) else {}
                        # Handle CHARACTER*(*) params: pass data pointer + hidden length
                        if i in char_star_indices and isinstance(orig_arg, dict) and orig_arg.get("__type__") == "Identifier":
                            aname = orig_arg.get("name", "").lower()
                            safe_name = _safe_ident(aname)
                            if aname in self._char_star_array_params:
                                call_args.append(f"_f2c_base_{aname}")
                                hidden_len_args.append(f"_f2c_len_{aname}")
                            elif self._get_var_dim(aname):
                                _arg_type = self._local_var_types.get(aname, "")
                                if "f2c::fstring" in _arg_type:
                                    call_args.append(f"{safe_name}[0].data()")
                                    hidden_len_args.append(f"{safe_name}[0].capacity()")
                                elif _arg_type.startswith("f2c::arr<"):
                                    call_args.append(f"{safe_name}.data()")
                                    hidden_len_args.append(f"sizeof({safe_name}[0])")
                                else:
                                    call_args.append(f"{safe_name}.data()")
                                    hidden_len_args.append(f"sizeof({safe_name}[0])")
                            else:
                                hidden_len_args.append(f"{safe_name}.capacity()")
                                call_args.append(f"&{safe_name}")
                        else:
                            decl, addr = self._get_arg_temp_decl(orig_arg)
                            self._emit(decl)
                            call_args.append(addr)
                    # Pad missing args if callee expects more than caller provides
                    # (mimics Fortran's lenient implicit-interface behavior; extra args
                    # get uninitialized dummies to match Fortran's ABI behavior of
                    # passing whatever garbage is on the stack/register)
                    if not FORTRAN_INTRINSIC_TO_C.get(name.upper()):
                        callee_params = getattr(self, '_subroutine_params', {}).get(name.lower(), [])
                        if callee_params:
                            n_declared = len([p for p in callee_params if p.get("type") != "alt_return"])
                            while len(call_args) < n_declared:
                                call_args.append("nullptr")
                    # Add parent host variable addresses for contained subprogram calls
                    host_args = self._get_call_host_args(name)
                    call_args.extend(host_args)
                    # Add hidden shape parameters for assumed-shape callee parameters
                    shape_args = self._get_shape_args_for_call(name, args, call_args)
                    call_args.extend(shape_args)
                    all_call_args = call_args + hidden_len_args
                    # For CHARACTER-returning functions, add hidden result buffer
                    func_ret_c_type = self._func_ret_types.get(name.lower(), "")
                    is_char_func = func_ret_c_type and (func_ret_c_type == "char" or func_ret_c_type.startswith("f2c::fstring"))
                    if is_char_func:
                        self._tmp_counter += 1
                        ti = self._tmp_counter
                        char_tmp = f"_f2c_ret_{ti}"
                        self._emit(f"{func_ret_c_type} {char_tmp} = {{0}};")
                        full_call_args = [f"&{char_tmp}", f"sizeof({char_tmp})"] + all_call_args
                        abi = self._abi_name(name) if name.lower() not in self._contained_lambda_names else self._mangle_name(name)
                        self._emit(f"{abi}({', '.join(full_call_args)});")
                        return char_tmp
                    # Contained subprograms are lambdas — use mangled (uppercase) name
                    if name.lower() in self._contained_lambda_names:
                        return f"{self._mangle_name(name)}({', '.join(all_call_args)})"
                    abi = self._abi_name(name)
                    # Emit forward declaration for cross-file functions (may be defined
                    # in another converted file or in native Fortran).
                    if not hasattr(self, '_extern_func_decls'):
                        self._extern_func_decls = set()
                    if not hasattr(self, '_extern_func_decls_known'):
                        self._extern_func_decls_known = set()
                    # Skip forward declaration if already declared via header.
                    # Cross-file functions from other files have headers included.
                    if abi in self._extern_func_decls:
                        pass  # Already emitted
                    elif abi in self._extern_func_decls_known:
                        pass  # Already known from header
                    else:
                        # Check if this function has a header from another file
                        _sf_fdf = self._func_def_file.get(name.lower())
                        _has_external_header = (_sf_fdf is not None and
                                                 _sf_fdf != self._current_file_id)
                        # Also check _known_subroutines (registered from cross-file analysis)
                        _sf_upper = name.upper()
                        _is_known_func = (_sf_upper in getattr(self, '_known_subroutines', set()) or
                                          _sf_upper in self._global_subroutines)
                        if _has_external_header or _is_known_func:
                            self._extern_func_decls_known.add(abi)
                        else:
                            self._extern_func_decls.add(abi)
                            ret_type = self._func_ret_types.get(name.lower(), "")
                            if not ret_type:
                                ret_type = self._infer_fortran_var_type(name.lower())
                    # Check for EXTERNAL type mismatch: if this function was declared
                    # with an explicit type in scope (e.g. integer real_func) that differs
                    # from the actual return type, cast the function pointer to simulate
                    # Fortran's ABI register-mismatch behavior (return read from wrong reg).
                    if name in self._external_names:
                        declared_type = self._local_var_types.get(name, "")
                        actual_type = self._func_ret_types.get(name, "")
                        if declared_type and actual_type and declared_type != actual_type:
                            n_args = len(all_call_args)
                            void_args = ", ".join(["void*"] * n_args)
                            fn_ptr_type = f"{declared_type}(*)({void_args})"
                            return f"reinterpret_cast<{fn_ptr_type}>({abi})({', '.join(all_call_args)})"
                    return f"{abi}({', '.join(all_call_args)})"
                # Check if this is a character*(*) array param (e.g., character*(*) strings(*))
                if self._is_char_star_array_param(name):
                    idx_strs = [f"({a} - {self._dim_lower_bound(i, name)})" for i, a in enumerate(arg_strs)]
                    if len(idx_strs) > 1:
                        dims = self._get_var_dim(name)
                        flat_parts = []
                        stride_parts = []
                        for i, idx in enumerate(idx_strs):
                            if not stride_parts:
                                flat_parts.append(idx)
                            else:
                                stride_expr = " * ".join(stride_parts)
                                flat_parts.append(f"{idx} * ({stride_expr})")
                            if i < len(dims):
                                sz_str = self._dim_stride_str(dims[i], name)
                                if sz_str != "1":
                                    stride_parts.append(sz_str)
                        return f"f2c::fstring_view(_f2c_base_{name} + ({' + '.join(flat_parts)})*_f2c_len_{name}, _f2c_len_{name})"
                    return f"f2c::fstring_view(_f2c_base_{name} + {idx_strs[0]}*_f2c_len_{name}, _f2c_len_{name})"
                # 1-D array or multi-D array: flatten to linear index for Fortran ABI compat
                idx_strs = [f"({a} - {self._dim_lower_bound(i, name)})" for i, a in enumerate(arg_strs)]
                if len(idx_strs) > 1:
                    dims = self._get_var_dim(name)
                    flat_parts = []
                    stride_parts = []
                    for i, idx in enumerate(idx_strs):
                        if not stride_parts:
                            flat_parts.append(idx)
                        else:
                            stride_expr = " * ".join(stride_parts)
                            flat_parts.append(f"{idx} * ({stride_expr})")
                        if i < len(dims):
                            sz_str = self._dim_stride_str(dims[i], name)
                            if sz_str != "1":
                                stride_parts.append(sz_str)
                    return f"{name}[{' + '.join(flat_parts)}]"
                return f"{name}[{'][' .join(idx_strs)}]"
            # Handle ELEMENTAL functions with array arguments (element-wise application)
            if name.lower() in self._elemental_funcs:
                elem_size = self._find_elemental_array_size(args)
                if elem_size > 0:
                    return self._emit_elemental_loop(name, args, elem_size)
            # Handle multi-arg min/max: wrap in {} for initializer_list
            if c_func in ("std::min", "std::max") and len(arg_strs) > 2:
                return f"{c_func}({{{', '.join(arg_strs)}}})"
            # User-defined function: pass args via void* ABI convention
            if name.upper() in getattr(self, '_known_subroutines', set()):
                # Handle ELEMENTAL functions with array arguments
                if name.lower() in self._elemental_funcs:
                    elem_size = self._find_elemental_array_size(args)
                    if elem_size > 0:
                        return self._emit_elemental_loop(name, args, elem_size)
                # Contained subprograms are lambdas — use mangled (uppercase) name
                if name.lower() in self._contained_lambda_names:
                    c_func = self._mangle_name(name)
                else:
                    c_func = self._abi_name(name)
                call_args = []
                hidden_len_args = []
                char_star_indices = self._char_star_params.get(name.lower(), set())
                for i, a in enumerate(arg_strs):
                    orig_arg = args[i] if i < len(args) else {}
                    # Handle CHARACTER*(*) params: pass data pointer + hidden length
                    if i in char_star_indices and isinstance(orig_arg, dict) and orig_arg.get("__type__") == "Identifier":
                        aname = orig_arg.get("name", "").lower()
                        safe_name = _safe_ident(aname)
                        if aname in self._char_star_array_params:
                            call_args.append(f"_f2c_base_{aname}")
                            hidden_len_args.append(f"_f2c_len_{aname}")
                        elif self._get_var_dim(aname):
                            _arg_type = self._local_var_types.get(aname, "")
                            if "f2c::fstring" in _arg_type:
                                call_args.append(f"{safe_name}[0].data()")
                                hidden_len_args.append(f"{safe_name}[0].capacity()")
                            elif _arg_type.startswith("f2c::arr<"):
                                call_args.append(f"{safe_name}.data()")
                                hidden_len_args.append(f"sizeof({safe_name}[0])")
                            else:
                                call_args.append(f"{safe_name}.data()")
                                hidden_len_args.append(f"sizeof({safe_name}[0])")
                        else:
                            hidden_len_args.append(f"{safe_name}.capacity()")
                            call_args.append(f"&{safe_name}")
                    else:
                        decl, addr = self._get_arg_temp_decl(orig_arg)
                        self._emit(decl)
                        call_args.append(addr)
                # Pad missing args if callee expects more than caller provides
                callee_params = getattr(self, '_subroutine_params', {}).get(name.lower(), [])
                if callee_params:
                    n_declared = len([p for p in callee_params if p.get("type") != "alt_return"])
                    while len(call_args) < n_declared:
                        call_args.append("nullptr")
                # Add parent host variable addresses for contained subprogram calls
                host_args = self._get_call_host_args(name)
                call_args.extend(host_args)
                # Add hidden shape parameters for assumed-shape callee parameters
                shape_args = self._get_shape_args_for_call(name, args, call_args)
                call_args.extend(shape_args)
                all_call_args = call_args + hidden_len_args
                # For CHARACTER-returning functions, add hidden result buffer
                _ret_c_type = self._func_ret_types.get(name.lower(), "")
                _is_char_func = _ret_c_type and (_ret_c_type == "char" or _ret_c_type.startswith("f2c::fstring"))
                if _is_char_func:
                    self._tmp_counter += 1
                    _ti = self._tmp_counter
                    _char_tmp = f"_f2c_ret_{_ti}"
                    self._emit(f"{_ret_c_type} {_char_tmp} = {{}};")
                    _full_args = [f"&{_char_tmp}", f"sizeof({_char_tmp})"] + all_call_args
                    self._emit(f"{c_func}({', '.join(_full_args)});")
                    return _char_tmp
                # Check for EXTERNAL type mismatch in the lower path too
                if name in self._external_names:
                    declared_type = self._local_var_types.get(name, "")
                    actual_type = self._func_ret_types.get(name, "")
                    if declared_type and actual_type and declared_type != actual_type:
                        n_args = len(all_call_args)
                        void_args = ", ".join(["void*"] * n_args)
                        fn_ptr_type = f"{declared_type}(*)({void_args})"
                        return f"reinterpret_cast<{fn_ptr_type}>({c_func})({', '.join(all_call_args)})"
                # Emit forward declaration for cross-file function calls (not local to this file).
                # Check by scanning current file's units (incl. module-contained procedures).
                if not hasattr(self, '_extern_func_decls'):
                    self._extern_func_decls = set()
                _name_low = name.lower()
                _is_local = False
                if not _is_local:
                    for _u in getattr(self, '_file_units', []):
                        _uname = _u.get("name", "").lower()
                        if _uname == _name_low:
                            _is_local = True
                            break
                        if _u.get("__type__") == "Module":
                            for _sub in _u.get("contains", []):
                                if _sub.get("name", "").lower() == _name_low:
                                    _is_local = True
                                    break
                        # Check entry points (embedded Subroutine nodes in Function body)
                        if _u.get("__type__") == "Function":
                            for _stmt in _u.get("body", []):
                                if isinstance(_stmt, dict) and _stmt.get("__type__") == "Subroutine":
                                    if _stmt.get("name", "").lower() == _name_low:
                                        _is_local = True
                                        break
                        if _is_local:
                            break
                        # Check contained subprograms (function/subroutine contained)
                        for _sub in _u.get("contains", []):
                            if _sub.get("name", "").lower() == _name_low:
                                _is_local = True
                                break
                # Contained lambdas are local (defined in current scope)
                if name.lower() in self._contained_lambda_names:
                    _is_local = True
                if c_func not in self._extern_func_decls and not _is_local:
                    self._extern_func_decls.add(c_func)
                    _ret_type = self._func_ret_types.get(name.lower(), "f2c_integer")
                    _void_n = len(all_call_args)
                    _void_params = ", ".join(["void*"] * _void_n) if _void_n else "void"
                return f"{c_func}({', '.join(all_call_args)})"
            return f"{c_func}({', '.join(arg_strs)})"
        elif ntype == "SubstringRef":
            target = self._expr_str(node.get("target"))
            start = self._expr_str(node.get("start", 1))
            end = self._expr_str(node.get("end", 1))
            # Use fstring::substr() for read access
            return f"({target}.substr({start}, {end}))"
        elif ntype == "BinaryOp":
            left_node = node.get("left")
            right_node = node.get("right")
            left = self._expr_str(left_node)
            right = self._expr_str(right_node)
            op = node.get("op", "+")
            # Map Fortran operators to C++
            op_map = {".EQ.": "==", ".NE.": "!=", ".LT.": "<", ".LE.": "<=",
                      ".GT.": ">", ".GE.": ">=", ".AND.": "&&", ".OR.": "||",
                      ".EQV.": "==", ".NEQV.": "!=", ".NOT.": "!", "/=": "!="}
            c_op = op_map.get(op.upper(), op)
            # When comparing, convert HOLLERITH literals to the appropriate
            # representation based on the other operand's type:
            #   - Other side is string/CHARACTER → emit HOLLERITH as C string
            #   - Other side is integer → emit HOLLERITH as integer literal
            #   - Other side is real or unknown → keep hollerith_to_real
            _cmp_ops = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                        ".EQV.", ".NEQV.", "/=", "==", "<", "<=", ">", ">=", "!="}
            if op.upper() in _cmp_ops or op in ("==", "<", "<=", ">", ">=", "!="):
                # Helper: resolve variable name from an AST node
                def _get_node_name(n):
                    nt = n.get("__type__", "") if isinstance(n, dict) else ""
                    if nt == "Identifier":
                        return n.get("name", "").lower()
                    if nt == "ArrayRef":
                        return n.get("name", "").lower()
                    if nt == "FunctionCall":
                        return n.get("name", "").lower()
                    if nt == "MemberAccess":
                        return n.get("member", "").lower()
                    return ""
                # Check left side: if right is HOLLERITH, determine type from left
                if isinstance(right_node, dict) and right_node.get("__type__") == "Literal" and right_node.get("lit_type") == "HOLLERITH":
                    other_name = _get_node_name(left_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and ("string" in other_type.lower() or "fstring" in other_type.lower() or other_type == "char"):
                        chars = CppGenerator._hollerith_to_chars(str(right_node.get("value", "0")))
                        right = '"' + chars + '"'
                    elif other_type and "integer" in other_type.lower():
                        int_size = self._hollerith_int_size(other_type)
                        right = CppGenerator._hollerith_to_f2c_call(str(right_node.get("value", "0")), int_size, other_type)
                    # else: keep hollerith_to_real (default from _expr_str)
                # Check right side: if left is HOLLERITH, determine type from right
                if isinstance(left_node, dict) and left_node.get("__type__") == "Literal" and left_node.get("lit_type") == "HOLLERITH":
                    other_name = _get_node_name(right_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and ("string" in other_type.lower() or "fstring" in other_type.lower() or other_type == "char"):
                        chars = CppGenerator._hollerith_to_chars(str(left_node.get("value", "0")))
                        left = '"' + chars + '"'
                    elif other_type and "integer" in other_type.lower():
                        int_size = self._hollerith_int_size(other_type)
                        left = CppGenerator._hollerith_to_f2c_call(str(left_node.get("value", "0")), int_size, other_type)
                    # else: keep hollerith_to_real (default from _expr_str)
                # CHARACTER literal compared with real target: wrap with hollerith_to_real
                if isinstance(right_node, dict) and right_node.get("__type__") == "Literal" and right_node.get("lit_type") == "CHARACTER":
                    other_name = _get_node_name(left_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and ("real" in other_type.lower() or "double" in other_type.lower()):
                        raw = str(right_node.get("value", ""))
                        inner = ""
                        if raw.startswith("'") and raw.endswith("'"):
                            inner = raw[1:-1]
                            inner = inner.replace("''", "'")
                        elif raw.startswith('"') and raw.endswith('"'):
                            inner = raw[1:-1]
                            inner = inner.replace('""', '"')
                        if inner:
                            escaped = inner.replace('\\', '\\\\').replace('"', '\\"')
                            right = f'f2c::hollerith<f2c_real>("{escaped}")'
                if isinstance(left_node, dict) and left_node.get("__type__") == "Literal" and left_node.get("lit_type") == "CHARACTER":
                    other_name = _get_node_name(right_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and ("real" in other_type.lower() or "double" in other_type.lower()):
                        raw = str(left_node.get("value", ""))
                        inner = ""
                        if raw.startswith("'") and raw.endswith("'"):
                            inner = raw[1:-1]
                            inner = inner.replace("''", "'")
                        elif raw.startswith('"') and raw.endswith('"'):
                            inner = raw[1:-1]
                            inner = inner.replace('""', '"')
                        if inner:
                            escaped = inner.replace('\\', '\\\\').replace('"', '\\"')
                            left = f'f2c::hollerith<f2c_real>("{escaped}")'
                # When comparing a .to_string() result (from TRIM intrinsic) against
                # a single CHARACTER literal, promote the char literal to a C++ string
                # literal.  std::string != char does not compile.
                def _is_single_char_lit(s: str) -> bool:
                    return (len(s) == 3 and s.startswith("'") and s.endswith("'")
                            and s[1] != "'") or s == r"'\''"
                if _is_single_char_lit(right) and ".to_string()" in left:
                    inner = right[1:-1] if len(right) == 3 else "'"
                    right = f'"{inner}"'
                if _is_single_char_lit(left) and ".to_string()" in right:
                    inner = left[1:-1] if len(left) == 3 else "'"
                    left = f'"{inner}"'
                # When comparing complex values, ensure the literal type matches the
                # variable type. f2c_complex (float-based) vs f2c_dcomplex (double-based)
                # can't be compared directly in C++.
                if isinstance(right_node, dict) and right_node.get("__type__") == "Literal" and right_node.get("lit_type") == "COMPLEX":
                    other_name = _get_node_name(left_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and "f2c_dcomplex" in other_type:
                        right = right.replace("f2c_complex{", "f2c_dcomplex{", 1)
                if isinstance(left_node, dict) and left_node.get("__type__") == "Literal" and left_node.get("lit_type") == "COMPLEX":
                    other_name = _get_node_name(right_node)
                    other_type = self._local_var_types.get(other_name, "") if other_name else ""
                    if other_type and "f2c_dcomplex" in other_type:
                        left = left.replace("f2c_complex{", "f2c_dcomplex{", 1)
            # Check for operator overloading: operator(+), operator(*), etc.
            # Only apply when at least one operand is a variable of derived (struct)
            # type — identified by looking up _local_var_types.
            if op in "+-*/":
                interface_map = getattr(self, '_interface_map', {})
                iface_key = f"operator({op})"
                iface_key_up = iface_key.upper()
                if iface_key_up in interface_map:
                    derived_names = getattr(self, '_derived_type_names', set())
                    # Check if either operand is a variable whose type is a derived type
                    def _is_derived_operand(n):
                        if not isinstance(n, dict):
                            return False
                        nt = n.get("__type__", "")
                        # Plain identifier: look up its type
                        if nt == "Identifier":
                            aname = n.get("name", "").lower()
                            return (aname in derived_names or
                                    getattr(self, '_local_var_types', {}).get(aname, "") in derived_names or
                                    aname in getattr(self, '_derived_type_names', set()))
                        # Also check if the variable's type name is derived
                        if nt == "MemberAccess":
                            # Member access targets a scalar member — NOT a struct op
                            # UNLESS the member itself is a struct (rare, skip for now)
                            return False
                        return False
                    left_is_derived = _is_derived_operand(left_node)
                    right_is_derived = _is_derived_operand(right_node)
                    if left_is_derived or right_is_derived:
                        procs = interface_map[iface_key_up]
                        if procs:
                            proc = procs[0].lower()
                            abi_name = self._abi_name(proc)
                            # Generate temp variables for ABI-compatible void* call
                            call_args = []
                            for orig_arg in [left_node, right_node]:
                                if isinstance(orig_arg, dict):
                                    decl, addr = self._get_arg_temp_decl(orig_arg)
                                    if decl:
                                        self._emit(decl)
                                    call_args.append(addr)
                                else:
                                    call_args.append(f"&{left if orig_arg is left_node else right}")
                            return f"{abi_name}({', '.join(call_args)})"
            if op == "**":
                # Match Fortran integer-power semantics (binary exponentiation)
                # Use pow_int for integer exponents, std::pow for real/complex exponents
                # Check both integer literals AND integer-typed variable/identifier exponents
                right_node = node.get("right")
                is_int_exp = False
                if isinstance(right_node, dict):
                    if right_node.get("__type__") == "Literal" and right_node.get("lit_type") == "INTEGER":
                        is_int_exp = True
                    elif right_node.get("__type__") == "Identifier":
                        rname = right_node.get("name", "").lower()
                        rtype = self._local_var_types.get(rname, "")
                        # Types like "f2c_integer" or "int" indicate integer exponents
                        if "f2c_integer" in rtype or rtype == "int":
                            is_int_exp = True
                if is_int_exp:
                    return f"f2c::pow_int({left}, {right})"
                else:
                    return f"f2c::pow({left}, {right})"
            if op == "//":
                # Fortran string concatenation: wrap string literals in std::string
                # to enable "abc" + "def" which is invalid in plain C++
                l_wrapped = f"std::string({left})" if left.startswith('"') else left
                r_wrapped = f"std::string({right})" if right.startswith('"') else right
                # Single-char Fortran literals ('x') become C++ char via _expr_str.
                # Wrapping them avoids char+char → int for "//" concatenation.
                if left.startswith("'") and left.endswith("'"):
                    l_wrapped = f"std::string(1, {left})"
                if right.startswith("'") and right.endswith("'"):
                    r_wrapped = f"std::string(1, {right})"
                return f"({l_wrapped} + {r_wrapped})"
            # Relational/logical operators produce LOGICAL in Fortran.
            # Check if either operand is a Fortran array — if so, wrap in arr_view
            # so the operator works element-wise (e.g. arr1d<T> > scalar).
            def _is_array_node(n):
                if isinstance(n, dict) and n.get("__type__") == "Identifier":
                    nm = n.get("name", "").lower()
                    return bool(self._get_var_dim(nm))
                return False
            has_arr = _is_array_node(left_node) or _is_array_node(right_node)
            if has_arr:
                wrap_map = {}
                for side, orig, expr in [("left", left_node, left), ("right", right_node, right)]:
                    if _is_array_node(orig):
                        nm = orig.get("name", "").lower()
                        fnm = _safe_ident(nm)
                        raw_type = self._local_var_types.get(nm, "f2c_real")
                        # Skip wrapper for f2c::arr types — unified arr uses Eigen::Map internally
                        if "arr<" in raw_type or "col_arr" in raw_type:
                            # Just record to prevent fallthrough to else
                            pass
                        elif "fstring" in raw_type or "arr_view" in raw_type:
                            _start = raw_type.find('<')
                            _end = raw_type.find(',')
                            if _end < 0:
                                _end = raw_type.find('>')
                            vtype = raw_type[_start+1:_end].strip() if _start >= 0 and _end > _start else "f2c_real"
                            vtype = vtype.replace('static ', '')
                            arr_ptr = f"{fnm}.data()"
                        else:
                            vtype = raw_type
                            arr_ptr = fnm
                        # Only emit wrapper for non-arr types
                        if not ("arr<" in raw_type or "col_arr" in raw_type):
                            dims = self._get_var_dim(nm)
                            self._tmp_counter += 1
                            ci = self._tmp_counter
                            if len(dims) >= 2:
                                d1 = self._array_dim_size(dims[0], fnm)
                                d2 = self._array_dim_size(dims[1], fnm)
                                self._emit(f"f2c::arr<{vtype}, 2> _aw_{nm}_{ci}({arr_ptr}, {{{d1}, {d2}}});")
                                wrap_map[side] = f"_aw_{nm}_{ci}"
                            else:
                                d1 = self._array_dim_size(dims[0], fnm)
                                self._emit(f"f2c::arr<{vtype}> _aw_{nm}_{ci}({arr_ptr}, {{{d1}}});")
                                wrap_map[side] = f"_aw_{nm}_{ci}"
                        else:
                            wrap_map[side] = expr
                    else:
                        wrap_map[side] = expr
                left = wrap_map["left"]
                right = wrap_map["right"]
                return f"({left} {c_op} {right})"
            # Floating-point == / != → tolerance-based comparison to match
            # Fortran semantics. Fortran compilers may evaluate the same
            # expression differently across contexts (literal vs variable
            # exponent, etc.), so exact bit-level comparison is unreliable.
            if c_op in ("==", "!="):
                def _is_fp_expr(n: dict) -> bool:
                    """Check if an expression node has floating-point type."""
                    if not isinstance(n, dict):
                        return False
                    nt = n.get("__type__", "")
                    if nt == "Literal":
                        return n.get("lit_type", "") in ("REAL", "DOUBLE", "COMPLEX")
                    if nt == "Identifier":
                        vn = n.get("name", "").lower()
                        vt = self._local_var_types.get(vn, "")
                        if not vt:
                            return False
                        tl = vt.lower()
                        return (tl.startswith("f2c_r") or  # f2c_r4, f2c_r8, f2c_real
                                "complex" in tl or          # f2c_complex, f2c_dcomplex
                                tl in ("float", "double"))
                    if nt == "UnaryOp":
                        return _is_fp_expr(n.get("operand", {}))
                    if nt == "BinaryOp":
                        return _is_fp_expr(n.get("left", {})) or _is_fp_expr(n.get("right", {}))
                    if nt == "FunctionCall":
                        rtype = self._get_func_call_type(n).lower()
                        # Check if this FunctionCall is actually an array reference
                        # (parser produces FunctionCall for array access when the
                        # name was not explicitly declared before use).
                        # Array elements of CHARACTER type should not trigger FP comparison.
                        _fc_name = n.get("name", "").lower()
                        if _fc_name and self._get_var_dim(_fc_name) and _fc_name in getattr(self, '_char_vars', set()):
                            return False
                        return any(t in rtype for t in ("real", "double", "float", "complex"))
                    return False
                has_fp = (isinstance(left_node, dict) and _is_fp_expr(left_node)) or \
                         (isinstance(right_node, dict) and _is_fp_expr(right_node))
                if has_fp:
                    eps = "1.0e-6f" if self.real_width == 4 else "1.0e-12"
                    if c_op == "==":
                        return f"f2c_logical(f2c::abs({left} - {right}) < {eps})"
                    else:  # "!="
                        return f"f2c_logical(f2c::abs({left} - {right}) >= {eps})"
            # Wrap in f2c_logical so WRITE prints T/F instead of 0/1.
            _log_ops = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                         ".EQV.", ".NEQV.", "/=", "==", "<", "<=", ">", ">="}
            if op.upper() in _log_ops:
                return f"f2c_logical({left} {c_op} {right})"
            return f"({left} {c_op} {right})"
        elif ntype == "UnaryOp":
            operand = self._expr_str(node.get("operand"))
            op = node.get("op", "-")
            if op.upper() == ".NOT.":
                return f"!({operand})"
            return f"({op}{operand})"

        if ntype == "ImpliedDo":
            # Return body expression for snprintf args (simplified)
            body = node.get("body")
            if isinstance(body, dict):
                return self._expr_str(body)
            if isinstance(body, list) and body:
                return ", ".join(self._expr_str(b) for b in body)

        return "/*?*/"

    @staticmethod
    def _convert_hollerith(fmt: str) -> str:
        """Convert Hollerith format specifiers like (3hXuW) to 'XuW'.
        Only converts simple (non-nested) formats — nested groups like 2(3hdef)
        are left for the runtime Hollerith handler to process.

        Formats with commas (mixed edit descriptors + Hollerith) are also
        left for the runtime handler since Hollerith content characters may
        collide with format edit descriptor letters (e.g. 1Ha -> 'a' which
        looks like the 'A' format descriptor). The runtime write.h already
        handles nH correctly via its H-format parser.

        Uses iterative replacement to handle multiple Hollerith constants
        in a single format string (the old greedy regex only matched the
        first one, leaving subsequent nH tokens intact and breaking the
        format)."""
        import re
        if not re.search(r'\d+[hH]', fmt):
            return fmt  # No Hollerith pattern, return unchanged
        # If format has commas, it has multiple edit descriptors — skip
        # conversion to avoid Hollerith content being misinterpreted as
        # format edit descriptors (e.g. 1Ha -> 'a' is parsed as 'A').
        # The runtime write.h handles nH format specifiers correctly.
        if ',' in fmt:
            return fmt
        # Count parentheses: if nested, skip conversion (let runtime handle it)
        depth = 0
        for ch in fmt:
            if ch == '(': depth += 1
            elif ch == ')': depth -= 1
            if depth > 1:
                return fmt  # Nested parentheses — don't convert
        # Iteratively replace each Hollerith constant one at a time.
        # This handles multiple nH tokens correctly, unlike a single
        # greedy regex which would consume everything after the first match.
        result = fmt
        while True:
            m = re.search(r'(\d+)[hH]', result)
            if not m:
                break
            count = int(m.group(1))
            start = m.start()
            after_h = m.end()
            if after_h + count > len(result):
                break  # malformed, bail
            chars = result[after_h:after_h + count]
            # Replace the entire "nH<characters>" with just the characters
            result = result[:start] + chars + result[after_h + count:]
        # Only strip ONE outer pair of parentheses
        if result.startswith('(') and result.endswith(')'):
            inner = result[1:-1]
        else:
            inner = result
        has_fmt = bool(re.search(r'\d+[ifedalgx]|[ifedalg]\d+', inner, re.IGNORECASE))
        if inner and not has_fmt and '/' not in inner and ',' not in inner:
            # If inner is purely a number (from Hollerith like 1H1 → 1),
            # it's not a valid Fortran format on its own. The runtime
            # write.h already handles nH format specifiers correctly,
            # so return the original format with parens intact.
            if inner.lstrip('-').isdigit():
                return result  # preserve original (1H1) form
            return f"'{inner}'"
        return result

    def _collect_format_labels(self, body: list) -> dict[int, str]:
        """Recursively collect FORMAT labels from body and nested scopes (DoLoop, IfBlock, etc.)."""
        fmt_labels = {}
        for s in body:
            if isinstance(s, dict) and s.get("__type__") == "Format" and s.get("label", 0):
                fmt_labels[s["label"]] = s.get("format_string", "")
                # Store string token list for fixed-format padding (gfortran vs ifort)
                slits = s.get("_string_lits")
                if slits and isinstance(slits, list) and len(slits) >= 2:
                    self._format_lits[s["label"]] = slits
            # Recurse into nested scopes that contain Format statements
            if isinstance(s, dict):
                st = s.get("__type__", "")
                if st == "DoLoop":
                    sub = s.get("body", [])
                    if sub:
                        fmt_labels.update(self._collect_format_labels(sub))
                elif st == "IfBlock":
                    for sub in [s.get("then_body", []), s.get("else_body", [])]:
                        if sub:
                            fmt_labels.update(self._collect_format_labels(sub))
                    for ei in s.get("else_if_blocks", []):
                        if isinstance(ei, dict):
                            ei_body = ei.get("body", [])
                            if ei_body:
                                fmt_labels.update(self._collect_format_labels(ei_body))
                elif st == "SelectCase":
                    for case in s.get("cases", []):
                        if isinstance(case, (list, tuple)) and len(case) >= 2:
                            case_body = case[1] if isinstance(case[1], list) else []
                            if case_body:
                                fmt_labels.update(self._collect_format_labels(case_body))
                    default_body = s.get("default_body", [])
                    if default_body:
                        fmt_labels.update(self._collect_format_labels(default_body))
                elif st in ("WhereConstruct", "ForallConstruct"):
                    for sub in [s.get("body", []), s.get("elsewhere_body", [])]:
                        if sub:
                            fmt_labels.update(self._collect_format_labels(sub))
        return fmt_labels

    @staticmethod
    def _hollerith_to_int_str(h_str: str, int_size: int = 8) -> str:
        """Convert Hollerith string like '4H(a) ' to a C++ integer literal.
        Packs the H characters into a little-endian integer.
        int_size controls max bytes (4 for 32-bit, 8 for 64-bit)."""
        import re
        m = re.match(r'(\d+)H(.*)', h_str, re.IGNORECASE)
        if not m:
            return '0'
        count = int(m.group(1))
        chars = m.group(2)[:count]
        # Pad with spaces on the right
        chars = chars.ljust(count, ' ')
        # Truncate or pad to int_size bytes
        chars = chars[:int_size].ljust(int_size, ' ')
        # Pack little-endian: first char = LSB
        val = 0
        for i in range(int_size):
            val |= ord(chars[i]) << (i * 8)
        return str(val)

    @staticmethod
    def _hollerith_to_chars(h_str: str) -> str:
        """Extract the character content from a Hollerith string like '4H(a) ' -> '(a) '"""
        import re
        m = re.match(r'(\d+)H(.*)', h_str, re.IGNORECASE)
        if not m:
            return ''
        count = int(m.group(1))
        chars = m.group(2)[:count]
        return chars.ljust(count, ' ')

    @staticmethod
    def _unwrap_array_type(ctype: str) -> str:
        """Strip f2c::arr<...> wrapper to get the element type, e.g.
        'f2c::arr<f2c_integer>' -> 'f2c_integer'."""
        import re
        m = re.match(r'f2c::arr<(.+)>$', ctype)
        if m:
            return m.group(1).split(',')[0].strip()
        return ctype

    @staticmethod
    def _hollerith_to_f2c_call(h_str: str, int_size: int, c_type: str = "f2c_integer") -> str:
        """Convert Hollerith string like '4HGVRF' to f2c::hollerith<{c_type}>("...") call.
        Pads the characters to int_size bytes with spaces so the compile-time
        constexpr template produces the same bit pattern as Fortran.
        Unwraps f2c::arr<...> wrapper automatically.
        Escapes special characters for C++ string literals."""
        c_type = CppGenerator._unwrap_array_type(c_type)
        import re
        m = re.match(r'(\d+)H(.*)', h_str, re.IGNORECASE)
        if not m:
            h_str = h_str.strip()
            return f'f2c::hollerith<{c_type}>("{h_str}")'
        count = int(m.group(1))
        chars = m.group(2)[:count]
        # Pad with spaces on the right to int_size bytes (Fortran convention)
        chars = chars[:int_size].ljust(int_size, ' ')
        # Escape special characters for C++ string literal
        chars = chars.replace('\\', '\\\\').replace('"', '\\"')
        return f'f2c::hollerith<{c_type}>("{chars}")'

    @staticmethod
    def _hollerith_int_size_static(c_type: str) -> int:
        """Determine integer byte size from C++ type name for Hollerith packing."""
        ct = c_type.lower()
        if 'f2c_i4' in ct or 'int32_t' in ct:
            return 4
        elif 'f2c_i2' in ct or 'int16_t' in ct:
            return 2
        elif 'f2c_i1' in ct or 'int8_t' in ct:
            return 1
        else:
            return 8  # f2c_integer, f2c_i8, int64_t

    def _hollerith_int_size(self, c_type: str) -> int:
        """Determine integer byte size from C++ type name for Hollerith packing.
        Respects the configured integer width."""
        ct = c_type.lower()
        if 'f2c_i4' in ct or 'int32_t' in ct:
            return 4
        elif 'f2c_i2' in ct or 'int16_t' in ct:
            return 2
        elif 'f2c_i1' in ct or 'int8_t' in ct:
            return 1
        elif 'f2c_i8' in ct or 'int64_t' in ct:
            return 8
        elif 'f2c_integer' in ct or 'f2c_ptr_int' in ct:
            return self.int_width  # Respect configured integer width
        else:
            return 8

    def _hollerith_or_char_str(self, val_node, is_char_context):
        """For HOLLERITH Literal AST nodes in a CHARACTER context, return a C++ string literal.
        Otherwise, delegate to _expr_str."""
        if is_char_context:
            # Handle tuple format from data_map: ("HOLLERITH", "4H****")
            if (isinstance(val_node, (tuple, list)) and len(val_node) == 2
                    and val_node[0] == "HOLLERITH"):
                h_str = str(val_node[1])
                chars = CppGenerator._hollerith_to_chars(h_str)
                return '"' + chars + '"'
            # Handle dict format from AST Literal nodes
            if (isinstance(val_node, dict)
                    and val_node.get("__type__") == "Literal"
                    and val_node.get("lit_type") == "HOLLERITH"):
                h_str = str(val_node.get("value", "0"))
                chars = CppGenerator._hollerith_to_chars(h_str)
                return '"' + chars + '"'
        return self._expr_str(val_node)

    def _resolve_data_node(self, node: dict):
        """Extract (raw, lit_type) from a DATA value dict node.
        If node is an Identifier referring to a PARAMETER, resolves to its integer value.
        If node is DataRepeatCount, resolves the inner value."""
        if node.get("__type__") == "Identifier":
            name_low = node.get("name", "").lower()
            pv = getattr(self, '_param_values', {})
            if name_low in pv:
                return (pv[name_low], "INTEGER")
            return (0, "")
        if node.get("__type__") == "DataRepeatCount":
            # Expand the inner value (expansion to multiple values handled elsewhere)
            inner = node.get("value", {})
            return self._resolve_data_node(inner)
        raw = node.get("value", 0)
        lit_type = node.get("lit_type", "")
        return (raw, lit_type)

    @staticmethod
    def _expand_data_repeat_counts(values: list, param_values: dict) -> list:
        """Expand DataRepeatCount nodes in a DATA value list using param_values."""
        expanded = []
        for v in values:
            if isinstance(v, dict) and v.get("__type__") == "DataRepeatCount":
                count_name = v.get("count_name", "").lower()
                count = int(param_values.get(count_name, 1))
                val_node = v.get("value", v)
                for _ in range(count):
                    expanded.append(val_node)
            else:
                expanded.append(v)
        return expanded

    def _data_value_to_cpp(self, raw, ctype: str) -> str:
        """Convert a DATA raw value to C++ literal, handling HOLLERITH tuples and complex literals."""
        if isinstance(raw, tuple) and len(raw) == 2 and raw[0] == "HOLLERITH":
            h_str = raw[1]
            chars = CppGenerator._hollerith_to_chars(h_str)
            # If target is integer type, emit integer literal sized to the target type
            if 'char' not in ctype.lower() and 'fstring' not in ctype.lower():
                int_size = self._hollerith_int_size(ctype)
                return CppGenerator._hollerith_to_f2c_call(h_str, int_size, ctype)
            else:
                # String type: emit as C string literal
                return '"' + chars + '"'
        # Handle complex literal (re, im) tuple/list (may be list after JSON round-trip)
        # Elements can be numbers or strings (PARAMETER identifiers)
        if isinstance(raw, (tuple, list)) and len(raw) == 2:
            # Skip HOLLERITH tuples (handled above)
            if not (isinstance(raw[0], str) and raw[0] == "HOLLERITH"):
                return ctype + "{" + str(raw[0]) + ", " + str(raw[1]) + "}"
        return str(raw)

    @staticmethod
    def _fmt_to_printf(fmt: str) -> str:
        """Convert single Fortran format spec like '(i4)' to printf '%4d'."""
        import re
        inner = fmt.strip("'\"() ")
        m = re.match(r'^(\d*)([ifedalgx])(\d*)', inner, re.IGNORECASE)
        if m:
            c_char = {'i':'d','f':'f','e':'e','d':'e','a':'s','l':'d','g':'g','x':'s'}.get(m.group(2).lower(),'g')
            width = m.group(3) or ''
            return f'%{width}{c_char}'
        return '%g'

    def _convert_format(self, fmt_str: str) -> str:
        """Convert Fortran FORMAT string to C printf format (simplified)."""
        if not fmt_str or fmt_str == "*":
            return '"%g\\n"'
        # Strip quotes
        fmt_str = fmt_str.strip("'\"")
        # Basic conversions: I → %d, F → %f, E → %e, A → %s, X → space
        result = []
        i = 0
        while i < len(fmt_str):
            c = fmt_str[i]
            if c == "(":
                result.append('"')
            elif c == ")":
                result.append('"')
            elif c == ",":
                result.append(" ")
            elif c.upper() == "I":
                result.append("%d")
            elif c.upper() == "F":
                result.append("%f")
            elif c.upper() == "E":
                result.append("%e")
            elif c.upper() == "A":
                result.append("%s")
            elif c.upper() == "X":
                result.append(" ")
            elif c.isdigit():
                # Skip width specifiers for now
                pass
            else:
                result.append(c)
            i += 1
        return '"' + "".join(result) + '\\n"'

    # ── Name mangling ─────────────────────────────────────────

    def _mangle_name(self, name: str) -> str:
        """Return uppercase name — resolved by cross-platform macro in .h."""
        return name.upper()

    def _abi_name(self, name: str) -> str:
        """Return ABI-compatible mangled name matching the target Fortran compiler.

        For module-contained procedures, includes the module prefix
        (e.g., '__module_MOD_proc' for gfortran).
        For non-module procedures, uses 'proc_' (lowercase + underscore).
        """
        name_low = name.lower()
        mod = self._module_proc_map.get(name_low, "")
        if mod:
            return f"F2C_ABI_MODULE({mod}, {name_low})"
        return f"F2C_ABI_PROC({name_low})"

    def _output_filename(self, source_path: str, ext: str) -> str:
        """Generate output filename from source path, preserving subdirectory structure.
        
        If the source path contains a /source/ component, the relative path
        after /source/ is preserved (e.g., mis/alg.f → mis/alg.cpp).
        Otherwise falls back to flat basename.
        """
        import os
        normalized = source_path.replace(os.sep, '/')
        if '/source/' in normalized:
            rel = normalized.split('/source/', 1)[1]
            base = os.path.splitext(rel)[0]
            return f"{base}{ext}"
        # Fallback: flat filename (legacy behavior)
        base = os.path.splitext(os.path.basename(source_path))[0]
        return f"{base}{ext}"

    # ── Fallback generation for unparsed files ──────────────────

    def _fallback_for_error_file(self, file_info: dict, source_path: str) -> None:
        """For files that failed to parse: scan with regex to extract
        subroutine/function names and generate extern 'C' forward declarations
        so the header can be included by C++ code that calls these routines."""
        import os
        if not os.path.isfile(source_path):
            return
        with open(source_path, 'r', errors='replace') as f:
            text = f.read()
        # Collect unique subroutine/function names
        names = []
        seen = set()
        for match in _RE_FALLBACK_SUB.finditer(text):
            n = match.group(1).lower()
            if n not in seen:
                seen.add(n)
                names.append(("subroutine", n))
        for match in _RE_FALLBACK_FUNC_TYPED.finditer(text):
            n = match.group(1).lower()
            if n not in seen:
                seen.add(n)
                names.append(("function", n))
        # Also try bare FUNCTION keyword regex
        for match in re.finditer(r'^\s*function\s+(\w+)\s*\(', text, re.I | re.M):
            n = match.group(1).lower()
            if n not in seen:
                seen.add(n)
                names.append(("function", n))
        # Store as fake units so _generate_header can produce declarations
        fake_units = []
        for ptype, name in names:
            fake_units.append({
                "__type__": "Subroutine" if ptype == "subroutine" else "Function",
                "name": name, "params": [], "body": [], "contains": [],
            })
        file_info["units"] = fake_units
        self._emit('// Fallback declarations for unparsed Fortran file')
        for ptype, name in names:
            safe = _safe_ident(name)
            if ptype == "subroutine":
                self._emit(f'void F2C_ABI_PROC({safe})();')
            else:
                self._emit(f'f2c_integer F2C_ABI_PROC({safe})();')
            self._known_subroutines.add(safe.upper())

    # Regex for scanning COMMON declarations in raw Fortran source
    _RE_COMMON_SLASH = re.compile(
        r'^\s*common\s*/\s*(\w+)\s*/\s*([^!\n]*)', re.I | re.M)

    def _merge_fallback_common_blocks(self, parse_result: dict) -> None:
        """Scan error files' raw source for COMMON blocks and merge into
        accumulated sizes so common_blocks.cpp includes ALL blocks, even
        from files that failed to parse.
        
        Estimates block size by counting comma-separated variables (8 bytes
        each under --int8 --real8, which is the standard test configuration).
        The longest declaration across ALL files (including fallback files)
        determines the final buffer size in common_blocks.cpp."""
        import os
        for file_info in parse_result.get("files", []):
            if file_info.get("status") != "error":
                continue
            source_path = file_info.get("source_path", file_info.get("path", ""))
            if not os.path.isfile(source_path):
                continue
            with open(source_path, 'r', errors='replace') as f:
                text = f.read()
            # Find COMMON /NAME/ var1, var2, ... declarations
            for m in self._RE_COMMON_SLASH.finditer(text):
                bname = m.group(1).lower()
                varlist = m.group(2).strip()
                # Count comma-separated variables
                var_count = 1
                if varlist:
                    var_count = len([v for v in varlist.split(',') if v.strip()])
                # Estimate size: 8 bytes per variable (--int8 --real8 config)
                estimated_size = max(var_count * 8, 8)
                accum = getattr(self, '_accumulated_common_sizes', {})
                if bname not in accum or estimated_size > accum[bname]:
                    accum[bname] = estimated_size
                    self._accumulated_common_sizes = accum
            # Rebuild _common_block_info to include fallback blocks
            accum = getattr(self, '_accumulated_common_sizes', {})
            if accum:
                for bname, size in list(accum.items()):
                    if bname not in self._common_block_info:
                        self._common_block_info[bname] = {
                            'sym': self._common_block_name(bname),
                            'total_size': size,
                        }

    def _scan_bd_initialized_commons(self, parse_result: dict) -> set:
        """Scan all units for BLOCK DATA subprograms and return the set of
        COMMON block names that are initialized (have DATA statements)."""
        bd_blocks: set[str] = set()
        for fi in parse_result.get("files", []):
            for unit in fi.get("units", []):
                if unit.get("__type__") != "BlockData":
                    continue
                body = unit.get("body", [])
                # Look for DATA statements in the BlockData body
                has_data = any(
                    isinstance(s, dict) and s.get("__type__") == "DataStmt"
                    for s in body
                )
                if not has_data:
                    continue
                # Collect COMMON block names from this BlockData
                for stmt in body:
                    if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                        bname = stmt.get("common_name", "").lower()
                        if bname:
                            bd_blocks.add(bname)
        return bd_blocks

    def _scan_converted_common_blocks(self, parse_result: dict) -> set:
        """Scan all PROGRAM/SUBROUTINE/FUNCTION units and return the set of
        COMMON block names referenced by them (to detect which blocks may
        need strong symbol override when converted to C++)."""
        import os
        converted: set[str] = set()
        for fi in parse_result.get("files", []):
            if fi.get("status") == "error":
                continue
            for unit in fi.get("units", []):
                utype = unit.get("__type__", "")
                if utype not in ("Program", "Subroutine", "Function"):
                    continue
                for stmt in unit.get("body", []):
                    if isinstance(stmt, dict) and stmt.get("var_type") == "COMMON":
                        bname = stmt.get("common_name", "").lower()
                        if bname:
                            converted.add(bname)
        return converted

    def _filter_strong_blocks(self, strong_blocks: set, bd_blocks: set) -> set:
        """Filter to only COMMON blocks that likely need a strong override.
        
        A COMMON block needs a strong override when:
        1. It is NOT BD-initialized (those need weak for BD data to take priority)
        2. Its generator-computed total_size matches what Fortran would compute
           (within 10% margin) - otherwise the strong symbol would have the wrong
           size and corrupt BSS layout for all subsequent symbols.
        
        Since the generator may mis-compute sizes for some blocks (factor 2x on
        implicit types), we only include blocks where the size is > 100 bytes
        AND the block appears in converted files AND we have high confidence
        in the size (no DOUBLE PRECISION implicit rules that cause 2x errors).
        
        For safety, only include blocks where total_size is in [101, 20000]
        AND the number of variables is small enough that array dimensions
        dominate the size (making mis-sizing unlikely).
        """
        result: set[str] = set()
        for bname in strong_blocks:
            if bname in bd_blocks:
                continue
            binfo = self._common_block_info.get(bname, {})
            total = binfo.get('total_size', 0)
            # Only include blocks that are clearly large (likely have arrays)
            # but not so large that a 2x error becomes catastrophic.
            # Blocks < 200 bytes are scalar-only and work fine with weak symbols.
            # Blocks with 2x size error would have sizes > 20000 for some NASTRAN blocks.
            if 200 < total < 20000:
                result.add(bname)
        return result

    # ── Shared file generators ─────────────────────────────────

    def _generate_header(self, file_info: dict, analyze_result: dict,
                         external_headers: set = None) -> str:
        """Generate a C++ header with ABI entries and C++ wrapper declarations.
        
        Args:
            file_info: metadata for the current file being generated
            analyze_result: cross-file analysis results
            external_headers: set of header filenames from other files whose
                functions are called by this file (cross-file includes)
        """
        source_path = file_info.get("source_path", file_info.get("path", ""))
        base = source_path.replace("/", "_").replace(".", "_").replace("-", "_").upper()
        lines = [
            f"// Generated by deepf2c from: {source_path}",
            f"#ifndef F2C_{base}_H",
            f"#define F2C_{base}_H",
            "",
            '#include "runtime/common.h"',
            '#include "runtime/abi_mangle.h"',
            "",
        ]
        # Include headers from external files that define functions called by this file
        if external_headers:
            for _eh in sorted(external_headers):
                lines.append(f'#include "{_eh}"')
            lines.append("")
        units = file_info.get("units", [])

        # Emit derived type (struct) definitions before the extern "C" block
        derived_defs = getattr(self, '_derived_type_defs', {})
        if derived_defs:
            lines.append("// Derived type definitions")
            for tn in sorted(derived_defs.keys()):
                stmt = derived_defs[tn]
                tname = stmt.get("name", tn)
                members = stmt.get("members", [])
                lines.append(f"struct {tname} {{")
                for m in members:
                    mtype = m.get("var_type", "INTEGER")
                    mkind = m.get("kind", 0)
                    mname = m.get("name", "")
                    mname = _safe_ident(mname)
                    mdims = m.get("dimension", [])
                    minit = m.get("initial_value", None)
                    mchar_len = m.get("char_len", 0)
                    is_pointer = m.get("is_pointer", False)

                    # Determine the C++ field type
                    if mkind:
                        kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                    "REAL": {4: "REAL*4", 8: "REAL*8", 16: "REAL*16"},
                                    "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                    "COMPLEX": {4: "COMPLEX*8", 8: "COMPLEX*16", 16: "COMPLEX*32"}}
                        mapped = kind_map.get(mtype, {}).get(mkind)
                        if mapped:
                            mtype = mapped
                    if mtype == "CHARACTER" and mchar_len > 0:
                        ctype = f"f2c::fstring<{mchar_len}>"
                    elif mtype == "CHARACTER":
                        ctype = "char"
                    else:
                        ctype = self._c_type(mtype)

                    # Handle POINTER array members: real, pointer :: data(:) → f2c::ptr_array<f2c_real>
                    if is_pointer and mdims:
                        ctype = f"f2c::ptr_array<{ctype}>"
                        lines.append(f"    {ctype} {mname};")
                        continue

                    # Handle array members: flags(3) → f2c_integer flags[3]
                    dim_str = ""
                    if mdims:
                        dim_strs = []
                        for d in mdims:
                            if isinstance(d, list) and len(d) == 1:
                                dim_strs.append(str(d[0]))
                            elif isinstance(d, list) and len(d) == 2:
                                if isinstance(d[0], int) and isinstance(d[1], int):
                                    dim_strs.append(str(d[1] - d[0] + 1))
                                elif isinstance(d[1], int):
                                    dim_strs.append(str(d[1]))
                                else:
                                    dim_strs.append(str(d[1]))
                            else:
                                dim_strs.append(str(d))
                        dim_str = "[" + "][".join(dim_strs) + "]"

                    # Handle initial value
                    init_str = ""
                    if minit is not None:
                        if isinstance(minit, dict):
                            if minit.get("__type__") == "FunctionCall":
                                args = minit.get("args", [])
                                val_strs = []
                                for arg in args:
                                    if isinstance(arg, dict) and arg.get("__type__") == "BinaryOp" and arg.get("op") == "=":
                                        val_strs.append(self._expr_str(arg.get("right")))
                                    else:
                                        val_strs.append(self._expr_str(arg))
                                init_str = "{" + ", ".join(val_strs) + "}"
                            elif minit.get("__type__") == "Literal":
                                init_str = "{" + self._expr_str(minit) + "}"
                            elif minit.get("__type__") == "ArrayConstructor":
                                vals = minit.get("values", [])
                                val_strs = [self._expr_str(v) for v in vals]
                                init_str = "{" + ", ".join(val_strs) + "}"
                        else:
                            init_str = "{" + str(minit) + "}"

                    field_str = f"{ctype} {mname}{dim_str}"
                    if init_str:
                        field_str += f" = {init_str}"
                    lines.append(f"    {field_str};")
                lines.append("};")
                lines.append("")

        funcs = [(u.get("name",""), u.get("__type__","")) for u in units
                 if u.get("__type__") in ("Subroutine", "Function") and u.get("name")]
        # Also add module-contained subprograms (subroutine/function contained
        # are lambdas, not standalone ABI functions)
        for u in units:
            if u.get("__type__") in ("Module",):
                for sub in u.get("contains", []):
                    sname = sub.get("name", "")
                    stype = sub.get("__type__", "")
                    if sname and stype in ("Subroutine", "Function"):
                        funcs.append((sname, stype))
        if funcs:
            lines.append("// ABI entry points (extern \"C\", void* convention)")
            lines.append("extern \"C\" {")
            for name, utype in funcs:
                # Look up unit in top-level or module contains
                unit = next((u for u in units if u.get("name") == name), None)
                if unit is None:
                    for u in units:
                        if u.get("__type__") in ("Module", "Subroutine", "Function"):
                            unit = next((s for s in u.get("contains", []) if s.get("name") == name), None)
                            if unit:
                                break
                params = unit.get("params", []) if unit else []
                ret_type = unit.get("return_type", "") if unit else ""
                if not ret_type and unit:
                    ret_type = _scan_function_body_return_type(unit, name)
                if not ret_type:
                    first = name[0].lower() if name else ''
                    ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
                param_strs = []
                alt_count_hdr = 0
                hidden_len_params = []
                # Collect dimension info from unit body for assumed-shape detection
                _hdr_param_dims: dict[str, list] = {}
                if unit:
                    for _s in unit.get("body", []):
                        if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                            for _vi in _s.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    _dd = _vi.get("dimension", [])
                                    if _vn and _dd:
                                        _hdr_param_dims[_vn] = _dd
                for p in params:
                    if p.get("type") == "alt_return":
                        alt_count_hdr += 1
                        # Alt-return uses RAX return value
                    else:
                        pname = p.get("name", "x")
                        param_strs.append("void* _p_" + pname)
                        # Add shape params for assumed-shape dimensions
                        pname_low = pname.lower()
                        pdims = _hdr_param_dims.get(pname_low, [])
                        for di, d in enumerate(pdims):
                            if CppGenerator._is_assumed_shape_dim(d):
                                param_strs.append(f"f2c_integer _shape_{pname}_{di + 1}")
                        # Check if this param is CHARACTER*(*) — scan unit body
                        if unit:
                            for _s in unit.get("body", []):
                                if isinstance(_s, dict) and _s.get("__type__") == "Declaration" and _s.get("var_type") == "CHARACTER":
                                    for _vi in _s.get("variables", []):
                                        if isinstance(_vi, dict) and _vi.get("name", "").lower() == pname.lower():
                                            _cl = _vi.get("char_len", 0) or _s.get("length", 0)
                                            # Only add hidden len for assumed-length (*), not bare CHARACTER (CHARACTER*1 implied)
                                            if _cl < 0:
                                                hidden_len_params.append(f"f2c_len _f2c_len_{pname}")
                # Add extra params if calls pass more args than declared (for ABI compatibility)
                call_arg_counts_hdr = getattr(self, '_call_arg_counts', {})
                if name.lower() in call_arg_counts_hdr:
                    actual_max_hdr = call_arg_counts_hdr[name.lower()]
                    # Count how many real (non-alt_return) params we already have
                    p_idx_hdr = sum(1 for p in params if p.get("type") != "alt_return")
                    while p_idx_hdr + alt_count_hdr < actual_max_hdr:
                        p_idx_hdr += 1
                        param_strs.append(f"void* _p_extra_{p_idx_hdr}")
                pstr = ", ".join(param_strs + hidden_len_params) if (param_strs or hidden_len_params) else ""
                abi_name = self._abi_name(name)
                if utype == "Subroutine":
                    if alt_count_hdr > 0:
                        lines.append(f"f2c_integer {abi_name}({pstr});")
                    else:
                        lines.append(f"void {abi_name}({pstr});")
                elif ret_type.upper().startswith("CHARACTER"):
                    # Hidden result buffer for CHARACTER
                    lines.append(f"void {abi_name}(void* _result, size_t _result_len" + (f", {pstr}" if pstr else "") + ");")
                else:
                    # Check if function result is an array (needs hidden result param)
                    _is_arr_ret = False
                    _res_name = (unit.get("result_name", "") if unit else "").lower()
                    if _res_name and unit:
                        for _s in unit.get("body", []):
                            if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                                for _vi in _s.get("variables", []):
                                    if isinstance(_vi, dict) and _vi.get("name", "").lower() == _res_name:
                                        if _vi.get("dimension", []):
                                            _is_arr_ret = True
                                        break
                    if _is_arr_ret:
                        # Array-valued function: hidden result pointer
                        lines.append(f"void {abi_name}(void* _result" + (f", {pstr}" if pstr else "") + ");")
                    else:
                        # Direct return for scalars
                        c_ret = self._c_type(ret_type)
                        lines.append(f"{c_ret} {abi_name}({pstr});")
            # Build parent declaration type maps for per-entry return types
            _hdr_parent_ret_types = {}  # varname → fort_type
            for u in units:
                for _s in u.get("body", []):
                    if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                        vt = _s.get("var_type", "")
                        if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA", ""):
                            continue
                        for _vi in _s.get("variables", []):
                            if isinstance(_vi, dict):
                                _vn = _vi.get("name", "").lower()
                                if _vn:
                                    _hdr_parent_ret_types[_vn] = vt

            # Add entry point declarations
            for u in units:
                utype = u.get("__type__", "")
                for entry in u.get("entries", []):
                    ename = entry.get("name", "")
                    if not ename:
                        continue
                    eparams = entry.get("params", [])
                    # Determine per-entry return type
                    _e_ret_type = "void"
                    if utype == "Function":
                        _e_ret = u.get("return_type", "")
                        if not _e_ret:
                            _fn = u.get("name", "")
                            _e_ret = "INTEGER" if _fn and _fn[0].lower() in 'ijklmn' else "REAL"
                        if ename.lower() in _hdr_parent_ret_types:
                            _et = _hdr_parent_ret_types[ename.lower()]
                            if _et not in ("", "IMPLICIT", "SAVE"):
                                _e_ret = _et
                        _e_c_ret = self._c_type(_e_ret)
                        if _e_ret.upper().startswith("CHARACTER"):
                            import re as _re
                            _m = _re.match(r'CHARACTER\*(\d+)', _e_ret.upper())
                            if _m:
                                _e_c_ret = f"f2c::fstring<{_m.group(1)}>"
                            else:
                                _e_c_ret = "char"
                    else:
                        # Subroutine ENTRY points may be called as functions
                        # (e.g., I = FACSF(UNIVC) in ffread.f).  Use f2c_integer
                        # as the default return type to support both subroutine
                        # and function calling conventions.
                        _e_c_ret = "f2c_integer"
                    eparam_strs = []
                    e_alt_count = 0
                    for p in eparams:
                        if p.get("type") == "alt_return":
                            e_alt_count += 1
                            # Alt-return uses RAX return value
                        else:
                            eparam_strs.append("void* _p_" + p.get("name", "x"))
                    # Add extra params if calls pass more args than declared (for ABI compatibility)
                    e_call_arg_counts = getattr(self, '_call_arg_counts', {})
                    if ename.lower() in e_call_arg_counts:
                        e_actual_max = e_call_arg_counts[ename.lower()]
                        e_p_idx = sum(1 for p in eparams if p.get("type") != "alt_return")
                        while e_p_idx + e_alt_count < e_actual_max:
                            e_p_idx += 1
                            eparam_strs.append(f"void* _p_extra_{e_p_idx}")
                    epstr = ", ".join(eparam_strs) if eparam_strs else ""
                    _e_hdr_ret = "f2c_integer" if (_e_c_ret == "void" and e_alt_count > 0) else _e_c_ret
                    lines.append(f"{_e_hdr_ret} {self._abi_name(ename)}({epstr});")
            # Add entry point declarations for Subroutine nodes inside Function body
            for u in units:
                if u.get("__type__") == "Function":
                    _f_rt = u.get("return_type", "REAL")
                    if not _f_rt:
                        _f_result_name = u.get("result_name", "").lower()
                        if _f_result_name:
                            for _fs in u.get("body", []):
                                if isinstance(_fs, dict) and _fs.get("__type__") == "Declaration" and _fs.get("var_type") not in ("", "IMPLICIT", "SAVE"):
                                    for _fvi in _fs.get("variables", []):
                                        if isinstance(_fvi, dict) and _fvi.get("name", "").lower() == _f_result_name:
                                            _f_rt = _fs.get("var_type", "REAL")
                                            break
                                    if _f_rt:
                                        break
                    if not _f_rt:
                        _f_name = u.get("name", "")
                        _f_first = _f_name[0].lower() if _f_name else ''
                        if _f_first in 'ijklmn':
                            _f_rt = "INTEGER"
                        else:
                            _f_rt = "REAL"
                    _f_crt = self._c_type(_f_rt)
                    if _f_rt.upper().startswith("CHARACTER"):
                        import re as _re
                        _m = _re.match(r'CHARACTER\*(\d+)', _f_rt.upper())
                        if _m:
                            _f_crt = f"f2c::fstring<{_m.group(1)}>"
                        else:
                            _f_crt = "char"
                    # Build per-entry parent declaration type map
                    _f_entry_ret_types = {}
                    for _s in u.get("body", []):
                        if isinstance(_s, dict) and _s.get("__type__") == "Declaration":
                            vt = _s.get("var_type", "")
                            if vt in ("COMMON", "PARAMETER", "IMPLICIT", "SAVE", "DATA", ""):
                                continue
                            for _vi in _s.get("variables", []):
                                if isinstance(_vi, dict):
                                    _vn = _vi.get("name", "").lower()
                                    if _vn:
                                        _f_entry_ret_types[_vn] = vt
                    for stmt in u.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                            ename = stmt.get("name", "")
                            if not ename:
                                continue
                            # Per-entry return type
                            _e_crt = _f_crt
                            if ename.lower() in _f_entry_ret_types:
                                _et = _f_entry_ret_types[ename.lower()]
                                if _et not in ("", "IMPLICIT", "SAVE"):
                                    if _et.upper().startswith("CHARACTER"):
                                        import re as _re
                                        _m = _re.match(r'CHARACTER\*(\d+)', _et.upper())
                                        if _m:
                                            _e_crt = f"f2c::fstring<{_m.group(1)}>"
                                        else:
                                            _e_crt = "char"
                                    else:
                                        _e_crt = self._c_type(_et)
                            eparams = stmt.get("params", [])
                            eparam_strs = ["void* _p_" + p.get("name", "x") for p in eparams]
                            # Add hidden length params for CHARACTER*(*) entry params
                            _ehidden_len = []
                            _pnames = [p.get("name", "").lower() for p in eparams]
                            for _es in u.get("body", []):
                                if isinstance(_es, dict) and _es.get("__type__") == "Declaration" and _es.get("var_type") == "CHARACTER":
                                    for _evi in _es.get("variables", []):
                                        if isinstance(_evi, dict) and _evi.get("name", "").lower() in _pnames:
                                            _ecl = _evi.get("char_len", 0) or _es.get("length", 0)
                                            if _ecl <= 0:
                                                _ehidden_len.append(f"f2c_len _f2c_len_{_evi.get('name', '').lower()}")
                            epstr = ", ".join(eparam_strs + _ehidden_len) if (eparam_strs or _ehidden_len) else ""
                            lines.append(f"{_e_crt} {self._abi_name(ename)}({epstr});")
            lines.append("}")
            lines.append("")

            # C++ convenience wrappers for FUNCTIONs (with proper return types)
            # Skip CHARACTER*(*) functions: ABI entry returns void via hidden buffer
            func_units = []
            for fname, futype in funcs:
                if futype != "Function":
                    continue
                funit = next((u for u in units if u.get("name") == fname), None)
                if not funit:
                    continue
                fret = funit.get("return_type", "")
                if not fret:
                    fret = _scan_function_body_return_type(funit, fname)
                if not fret:
                    first = fname[0].lower() if fname else ''
                    fret = "INTEGER" if first in 'ijklmn' else "REAL"
                _fret_up = fret.upper().replace(" ", "")
                if _fret_up.startswith("CHARACTER") and "*" in _fret_up and "*(*)" in _fret_up:
                    continue  # Skip CHARACTER*(*): can't wrap as scalar return
                func_units.append((fname, funit))
            if func_units:
                lines.append("// C++ convenience wrappers (with return values)")
                for name, unit in func_units:
                    ret_type = unit.get("return_type", "")
                    if not ret_type:
                        ret_type = _scan_function_body_return_type(unit, name)
                    if not ret_type:
                        first = name[0].lower() if name else ''
                        ret_type = "INTEGER" if first in 'ijklmn' else "REAL"
                    c_ret = self._c_type(ret_type)
                    if ret_type.upper().startswith("CHARACTER"):
                        import re as _re
                        m = _re.match(r'CHARACTER\*(\d+)', ret_type.upper())
                        if m:
                            c_ret = f"f2c::fstring<{int(m.group(1))}>"
                        else:
                            c_ret = "char"
                    params = unit.get("params", [])
                    # Collect dimension info from body declarations
                    hdr_param_dims: dict[str, list] = {}
                    hdr_param_types: dict[str, str] = {}
                    for stmt in unit.get("body", []):
                        if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                            vt = stmt.get("var_type", "")
                            kind = stmt.get("kind", 0)
                            if kind:
                                _kind_map = {"INTEGER": {1: "INTEGER*1", 2: "INTEGER*2", 4: "INTEGER*4", 8: "INTEGER*8"},
                                             "REAL": {4: "REAL*4", 16: "REAL*16", 8: "REAL*8"},
                                             "LOGICAL": {2: "LOGICAL*2", 4: "LOGICAL*4"},
                                             "COMPLEX": {4: "COMPLEX*8", 32: "COMPLEX*32", 8: "COMPLEX*16"}}
                                mapped = _kind_map.get(vt, {}).get(kind)
                                if mapped:
                                    vt = mapped
                            for vi in stmt.get("variables", []):
                                if isinstance(vi, dict):
                                    vn = vi.get("name", "").lower()
                                    dd = vi.get("dimension", [])
                                    if vn and dd:
                                        hdr_param_dims[vn] = dd
                                    if vt and vt not in ("", "IMPLICIT", "EXTERNAL"):
                                        hdr_param_types[vn] = vt
                    typed = []
                    tmpl_params = []
                    char_template_idx = 0
                    for p in params:
                        pname = p.get("name", "x")
                        pname_low = pname.lower()
                        vt = hdr_param_types.get(pname_low, "")
                        if vt == "CHARACTER":
                            cl = 0
                            for stmt in unit.get("body", []):
                                if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                                    for vi2 in stmt.get("variables", []):
                                        if isinstance(vi2, dict) and vi2.get("name", "").lower() == pname_low:
                                            cl = vi2.get("char_len", 0)
                                            break
                            if cl > 0:
                                ptype = f"f2c::fstring<{cl}>"
                            else:
                                # Assumed-length CHARACTER*(*): template
                                char_template_idx += 1
                                tmpl_params.append(f"size_t _C{char_template_idx}")
                                ptype = f"f2c::fstring<_C{char_template_idx}>"
                        elif vt:
                            ptype = self._c_type(vt)
                        else:
                            ptype = self._get_implicit_type(unit, pname)
                        if pname_low in hdr_param_dims:
                            typed.append(f"void* {pname}")
                        else:
                            typed.append(f"{ptype} {pname}")
                    wrapper_params = ", ".join(typed) if typed else ""
                    upper = name.upper()
                    abi_name = self._abi_name(name)
                    if tmpl_params:
                        lines.append(f"template<{', '.join(tmpl_params)}>")
                    lines.append(f"inline {c_ret} {upper}({wrapper_params}) {{")
                    if ret_type.upper().startswith("CHARACTER"):
                        lines.append(f"    {c_ret} _result;")
                        call_args = ["&_result"]
                        # Hidden string length after result, before params
                        import re as _re2
                        m2 = _re2.match(r'CHARACTER\*(\d+)', ret_type.upper())
                        if m2:
                            call_args.append(str(int(m2.group(1))))
                        else:
                            call_args.append("1")  # bare CHARACTER = *1
                        for p in params:
                            call_args.append(f"&{p.get('name', 'x')}")
                        lines.append(f"    {abi_name}({', '.join(call_args)});")
                        lines.append(f"    return _result;")
                    else:
                        # Scalar or array: call ABI entry directly and return its value
                        call_args = []
                        for p in params:
                            pn = p.get('name', 'x')
                            if pn.lower() in hdr_param_dims:
                                call_args.append(pn)  # pointer, pass directly
                            else:
                                call_args.append(f"&{pn}")
                        lines.append(f"    return {abi_name}({', '.join(call_args)});")
                    lines.append(f"}}")
                lines.append("")
        lines.append(f"#endif // F2C_{base}_H")
        return "\n".join(lines)

    def _generate_common_blocks_h(self) -> str:
        """Generate common_blocks.h with extern \"C\" char arrays.
        
        Each COMMON block gets an extern \"C\" char[] symbol matching the
        Fortran linker convention (name → name_).  The char array is the
        shared memory region that C++ and gfortran object files both link to.
        """
        lines = [
            "// Generated by deepf2c — COMMON block extern declarations",
            "#pragma once",
            '#include <cstdint>',
            "",
        ]
        for bname, binfo in self._common_block_info.items():
            sym = binfo.get('sym', f'{bname}_')
            total = binfo.get('total_size', 0)
            lines.append(f"// COMMON /{bname}/ ({total} bytes)")
            lines.append('extern "C" {')
            lines.append(f"    extern char {sym}[{total}];")
            lines.append("} // extern \"C\"")
            lines.append("")
        return "\n".join(lines)

    def _generate_common_blocks_cpp(self, extern_only: bool = False,
                                     bd_blocks: set = None,
                                     strong: bool = False) -> str:
        """Generate common_blocks.cpp with COMMON block buffer definitions.
        
        When strong=False (default): emits __attribute__((weak)) for ALL blocks
        (original behavior). BD-initialized blocks coexist with Fortran BLOCK DATA
        because the weak symbol is overridden by the BD file's .data symbol.
        
        When strong=True: emits strong B (BSS) symbols for NON-BD blocks only.
        These strong symbols override both the weak definition in common_blocks.cpp
        AND Fortran COMMON (C) symbols, ensuring the correct full COMMON size.
        
        Args:
            extern_only: If True, emit only extern declarations (no definition).
            bd_blocks: Set of COMMON block names that have BLOCK DATA initializers.
            strong: If True, emit strong definitions for non-BD blocks only.
        """
        if bd_blocks is None:
            bd_blocks = set()
        lines = [
            "// Generated by deepf2c — COMMON block definitions",
            '#include "common_blocks.h"',
            "",
            'extern "C" {',
        ]
        for bname, binfo in self._common_block_info.items():
            sym = binfo.get('sym', f'{bname}_')
            total = binfo.get('total_size', 0)
            if not total:
                continue
            is_bd = bname in bd_blocks
            if strong:
                # Strong file: only emit non-BD blocks (BD blocks stay weak)
                if is_bd:
                    continue
            # Skip if extern_only
            lines.append(f"    // COMMON /{bname}/ ({total} bytes)")
            if not extern_only:
                if strong:
                    # Strong B symbol — overrides both weak and Fortran COMMON (C)
                    lines.append(f"    char {sym}[{total}];")
                else:
                    # Weak definition — overridden by BD data and strong anchors
                    lines.append(f"    char __attribute__((weak)) {sym}[{total}] = {{0}};")
        lines.append("} // extern \"C\"")
        lines.append("")
        # Count actual definitions (not just comments/externs)
        def_line_count = sum(1 for l in lines if l.strip() and not l.strip().startswith("//") and not l.strip().startswith("#") and not l.strip() == 'extern "C" {' and not l.strip() == "} // extern \"C\"" and not l.strip() == "")
        if def_line_count < 1:
            return ""
        return "\n".join(lines)

    def _generate_abi_config_h(self) -> str:
        """Generate abi_config.h with configurable Fortran type typedefs."""
        return """// Generated by deepf2c — ABI configuration
// ═══════════════════════════════════════════════════════════════
// Fortran type widths can be changed via compiler flags.
// Adjust the typedefs below to match your Fortran compilation:
//
//   gfortran -fdefault-real-8    → using f2c_real = double;
//   gfortran -fdefault-integer-8 → using f2c_integer = int64_t;
//   ifort -r8                    → using f2c_real = double;
//   ifort -i8                    → using f2c_integer = int64_t;
// ═══════════════════════════════════════════════════════════════
#pragma once
#include <cstdint>

// ── Platform export macros ──
#if defined(_WIN32) || defined(_WIN64)
  #ifdef F2C_EXPORTS
    #define F2C_API __declspec(dllexport)
  #else
    #define F2C_API __declspec(dllimport)
  #endif
#else
  #define F2C_API __attribute__((visibility("default")))
#endif

// ── Fortran type aliases (adjust to match compiler flags) ──
// Default: matches gfortran/ifort defaults on x86_64 Linux

using f2c_integer = int32_t;     // INTEGER, INTEGER*4
using f2c_i2      = int16_t;     // INTEGER*2
using f2c_i8      = int64_t;     // INTEGER*8
using f2c_real    = float;       // REAL, REAL*4
using f2c_r8      = double;      // REAL*8 (always 8 bytes)
using f2c_double  = double;      // DOUBLE PRECISION (may be long double with -fdefault-real-8)
using f2c_logical = int32_t;     // LOGICAL
using f2c_l1      = int8_t;      // LOGICAL*1
using f2c_l2      = int16_t;     // LOGICAL*2

// Complex types (Fortran memory layout: {real, imag})
struct f2c_complex  { f2c_real r, i; };
struct f2c_dcomplex { f2c_double r, i; };

// ── Intrinsic function wrappers ──
namespace f2c {

inline f2c_real sign_real(f2c_real a, f2c_real b)   { return b >= 0 ? fabsf(a) : -fabsf(a); }
inline f2c_double sign_double(f2c_double a, f2c_double b) { return b >= 0 ? fabs(a) : -fabs(a); }
inline f2c_integer sign_int(f2c_integer a, f2c_integer b) { return b >= 0 ? abs(a) : -abs(a); }
inline f2c_real dim_real(f2c_real a, f2c_real b)       { return a > b ? a - b : 0.0f; }
inline f2c_double dim_double(f2c_double a, f2c_double b) { return a > b ? a - b : 0.0; }
inline f2c_integer dim_int(f2c_integer a, f2c_integer b) { return a > b ? a - b : 0; }
inline f2c_integer mod_int(f2c_integer a, f2c_integer b) { return a % b; }
inline f2c_integer nint(f2c_real a) { return (f2c_integer)(a >= 0 ? a + 0.5f : a - 0.5f); }

} // namespace f2c
"""

    def _generate_column_major_h(self) -> str:
        """Generate column_major.h."""
        return """// Generated by deepf2c — Column-major array access macros
#pragma once

// Fortran uses column-major order. These macros enable
// 1-based indexing with column-major layout.

#define F2C_IDX2(i, j, d1) (((j)-1)*(d1) + ((i)-1))
#define F2C_IDX3(i, j, k, d1, d2) (((k)-1)*(d1)*(d2) + ((j)-1)*(d1) + ((i)-1))
"""
