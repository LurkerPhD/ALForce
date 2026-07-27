"""
Symbol collection pass.

Walks the Fortran AST (dict-based, from parse.json) and populates
the global symbol table.  This is the first HIR pass — it does NOT
modify the AST, only collects information.

This is the canonical symbol collection path — the old semantic
analyzer has been removed (architecture audit C-3).
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation, DiagnosticSeverity
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import (
    HirSymbol, HirDim, HirCommonBlock, HirCommonMember,
    HirUnitKind,
)
from src.cpp_ir.cpp_types import CppFundamentalType, CppArrayType, CppStringType


def _cpp_type_name(tp) -> str:
    """Get a string representation for any CppType."""
    if tp is None:
        return ""
    if isinstance(tp, CppFundamentalType):
        return tp.name
    if isinstance(tp, CppArrayType):
        base = _cpp_type_name(tp.element_type)
        if tp.extents:
            return f"{base}({'x'.join(tp.extents)})"
        return f"{base}(*)"
    if isinstance(tp, CppStringType):
        return f"character(len={tp.length})"
    return str(tp)
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
)
from src.type_mapping import fortran_to_cpp_type, fortran_type_str_to_cpp, TypeMappingFlags


class SymbolCollectorPass(Pass):
    """Collect all symbols from Fortran AST into a global symbol table.

    This pass:
    1. Walks all program units in parse.json format
    2. Extracts variable declarations (type, dimensions, COMMON, SAVE, etc.)
    3. Extracts subroutine/function signatures
    4. Builds COMMON block layouts (preliminary — sizes refined later)
    5. Populates ``ctx.global_symbols`` and ``ctx.common_blocks``

    Input:  parse_result dict (from parse.json)
    Output: same parse_result dict, unmodified (side effect on ctx)
    """

    name = "symbol-collect"
    description = "Collect Fortran symbols into global symbol table"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"global_symbols", "common_blocks", "_cray_pointer_map"}

    def __init__(self):
        self._symbols: Dict[str, HirSymbol] = {}
        self._common_blocks: Dict[str, HirCommonBlock] = {}
        self._dc = DiagnosticCollector()
        self._cray_pointer_map: Dict[str, str] = {}  # pointee → pointer
        self._extra_common_syms: Dict[tuple, HirSymbol] = {}  # (block_name, vname) for duplicated names

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        self._symbols = {}
        self._common_blocks = {}
        self._cray_pointer_map = {}
        self._extra_common_syms = {}
        self._dc = DiagnosticCollector()

        flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            name_suffix=ctx.name_suffix,
        )

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            units = finfo.get("units", [])
            for unit in units:
                self._collect_unit(unit, file_id, flags)

        # Merge COMMON blocks
        self._merge_common_blocks()

        # Write back to context
        ctx.global_symbols = self._symbols
        ctx._cray_pointer_map = dict(self._cray_pointer_map)
        ctx.common_blocks = {
            name: {
                "name": cb.name,
                "cpp_name": cb.cpp_name,
                "size": cb.size,
                "members": [
                    {"name": m.name, "type": _cpp_type_name(m.cpp_type),
                     "offset": m.offset}
                    for m in cb.members
                ],
                "files": cb.referenced_files,
            }
            for name, cb in self._common_blocks.items()
        }

        return PassResult.success(input_data)

    # ── Unit-level collection ─────────────────────────────────

    def _eval_param_expr(self, node) -> Optional[int]:
        """Evaluate a PARAMETER initializer expression to an integer if possible."""
        if node is None:
            return None
        if isinstance(node, (int, float)):
            return int(node)
        if not isinstance(node, dict):
            try:
                return int(node)
            except (ValueError, TypeError):
                return None
        tt = node.get("__type__", "")
        if tt == "Literal" and node.get("lit_type") in ("INTEGER",):
            val = node.get("value")
            return int(val) if isinstance(val, (int, float)) else None
        if tt == "Literal":
            return None
        if tt == "Identifier":
            name = node.get("name", "").lower()
            pv = getattr(self, '_param_values', {})
            return pv.get(name)
        if tt == "UnaryOp":
            op = node.get("op", "").upper()
            operand = self._eval_param_expr(node.get("operand"))
            if operand is None:
                return None
            if op == "-":
                return -operand
            if op == "+":
                return operand
            return None
        if tt == "BinaryOp":
            left = self._eval_param_expr(node.get("left"))
            right = self._eval_param_expr(node.get("right"))
            if left is None or right is None:
                return None
            op = node.get("op", "").strip()
            if op == "+":
                return left + right
            if op == "-":
                return left - right
            if op == "*":
                return left * right
            if op == "/":
                return left // right if right != 0 else None
            if op == "**":
                return left ** right
            return None
        return None

    def _collect_unit(self, unit: dict, file_id: str, flags: TypeMappingFlags):
        """Collect symbols from a single program unit."""
        utype = unit.get("__type__", "")
        uname = unit.get("name", "")

        if utype == "Subroutine":
            is_elemental = unit.get("is_elemental", False)
            if uname.lower() not in self._symbols:
                self._symbols[uname.lower()] = HirSymbol(
                    name=uname.lower(), cpp_name=uname.lower() + "_",
                    is_elemental=is_elemental,
                )
            elif is_elemental:
                self._symbols[uname.lower()].is_elemental = True
            for p in unit.get("params", []):
                if isinstance(p, dict) and p.get("type") == "variable":
                    pname = p.get("name", "")
                    if pname:
                        plow = pname.lower()
                        if plow not in self._symbols:
                            self._symbols[plow] = HirSymbol(
                                name=plow, cpp_name=plow,
                            )
            for entry in unit.get("entries", []):
                ename = entry.get("name", "")
                if ename:
                    self._symbols[ename.lower()] = HirSymbol(
                        name=ename.lower(), cpp_name=ename.lower() + "_",
                    )
        elif utype == "Function":
            ret_type = unit.get("return_type", "")
            ret_kind = unit.get("return_kind", 0)
            is_elemental = unit.get("is_elemental", False)
            if uname.lower() not in self._symbols:
                self._symbols[uname.lower()] = HirSymbol(
                    name=uname.lower(), cpp_name=uname.lower() + "_",
                    fortran_type=ret_type,
                    cpp_type=self._fort_to_cpp(ret_type, ret_kind, flags),
                    is_elemental=is_elemental,
                )
            elif is_elemental:
                self._symbols[uname.lower()].is_elemental = True
            for p in unit.get("params", []):
                if isinstance(p, dict) and p.get("type") == "variable":
                    pname = p.get("name", "")
                    if pname:
                        plow = pname.lower()
                        if plow not in self._symbols:
                            self._symbols[plow] = HirSymbol(
                                name=plow, cpp_name=plow,
                            )
            # Also register ENTRY point params from Subroutine nodes in the body
            for stmt in unit.get("body", []):
                if isinstance(stmt, dict) and stmt.get("__type__") == "Subroutine":
                    ename = stmt.get("name", "").lower()
                    # Register the entry function name as a function symbol
                    if ename and ename not in self._symbols:
                        self._symbols[ename] = HirSymbol(
                            name=ename, cpp_name=ename + "_",
                            fortran_type=ret_type,
                            cpp_type=self._fort_to_cpp(ret_type, ret_kind, flags),
                        )
                    for ep in stmt.get("params", []):
                        if isinstance(ep, dict) and ep.get("type") in ("variable", "param"):
                            epname = ep.get("name", "")
                            if epname and epname.lower() not in self._symbols:
                                self._symbols[epname.lower()] = HirSymbol(
                                    name=epname.lower(), cpp_name=epname.lower(),
                                )

        # Recurse into CONTAINS
        for child in unit.get("contains", []):
            self._collect_unit(child, file_id, flags)

        # ── Process body declarations (collect PARAMETER first for dim resolution)
        body = unit.get("body", [])
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration":
                is_param = ("PARAMETER" in [a.upper() for a in stmt.get("attributes", [])]
                            or stmt.get("var_type") == "PARAMETER")
                if not is_param:
                    continue
                if not hasattr(self, '_param_values'):
                    self._param_values = {}
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if not vname:
                        continue
                    init_val = vi.get("initial_value")
                    val = self._eval_param_expr(init_val)
                    if isinstance(val, (int, float)):
                        self._param_values[vname] = int(val)

        # Collect IMPLICIT rules for type resolution
        # Start with defaults (F77: I-N → INTEGER, A-H/O-Z → REAL)
        self._implicit_rules = {}
        for _c in range(ord('a'), ord('z') + 1):
            _letter = chr(_c)
            if _letter in 'ijklmn':
                self._implicit_rules[_letter] = "INTEGER"
            else:
                self._implicit_rules[_letter] = "REAL"
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "IMPLICIT":
                ir = stmt.get("implicit_rules", {})
                if isinstance(ir, dict):
                    self._implicit_rules.update(ir)

        # Pre-register function params as symbols BEFORE body declarations
        # (so EXTERNAL declarations on params can see them)
        for stmt in body:
            if isinstance(stmt, dict) and stmt.get("__type__") == "Declaration" and stmt.get("var_type") == "EXTERNAL":
                for vi in stmt.get("variables", []):
                    vname = vi.get("name", "").lower()
                    if vname and vname not in self._symbols:
                        self._symbols[vname] = HirSymbol(name=vname, cpp_name=vname)

        # Track variables that had DIMENSION-only declarations in THIS unit,
        # so the type declaration path doesn't inherit array info from symbols
        # set by DIMENSION in a DIFFERENT program unit (global symbol table issue).
        self._unit_dim_vars: set = set()
        # Track variables that were explicitly declared in THIS unit (via COMMON,
        # type declaration, SAVE, EXTERNAL) — used to prevent DIMENSION-only
        # declarations from polluting symbols established by a different unit.
        self._unit_declared_vars: set = set()
        for stmt in body:
            self._collect_declaration(stmt, file_id, flags)
            # Also handle Cray pointer statements
            if isinstance(stmt, dict) and stmt.get("__type__") == "PointerStmt":
                for pair in stmt.get("pairs", []):
                    pname = pair.get("pointee", "").lower()
                    ptr_name = pair.get("pointer", "").lower()
                    dims_raw = pair.get("dims", [])
                    hdims = []
                    if dims_raw:
                        for d in dims_raw:
                            if isinstance(d, list):
                                # Multi-dimensional: d = ["N"] or ["*"] or [10]
                                inner = d[0] if d else None
                                if isinstance(inner, int):
                                    hdims.append(HirDim(lower=1, upper=inner))
                                elif isinstance(inner, str) and inner != "*":
                                    # Symbolic dimension like maxproc
                                    hdims.append(HirDim(lower=None, upper=None, dim_expr=inner))
                                else:
                                    hdims.append(HirDim(lower=None, upper=None))  # "*" → assumed-size
                            elif isinstance(d, int):
                                hdims.append(HirDim(lower=1, upper=d))
                    # Register Cray pointer variable as INTEGER (address-sized)
                    if ptr_name:
                        if ptr_name not in self._symbols:
                            self._symbols[ptr_name] = HirSymbol(
                                name=ptr_name, cpp_name=ptr_name,
                                cpp_type=CppFundamentalType("f2c_i8", 8),
                            )
                        elif ptr_name in self._symbols and self._symbols[ptr_name].cpp_type is None:
                            # Cray pointer already registered (e.g. from params) but
                            # without a proper type — update to address-sized integer.
                            self._symbols[ptr_name].cpp_type = CppFundamentalType("f2c_i8", 8)
                    # Record Cray pointer→pointee mapping
                    if pname and ptr_name:
                        self._cray_pointer_map[pname] = ptr_name
                    if pname and pname not in self._symbols:
                        self._unit_dim_vars.add(pname)
                        self._symbols[pname] = HirSymbol(
                            name=pname, cpp_name=pname,
                            is_array=True, dimensions=hdims,
                            # Don't set cpp_type — let ImplicitResolverPass apply
                            # correct Fortran implicit typing rules (I-N → INTEGER,
                            # others → REAL). Hardcoding f2c_integer here would
                            # override implicit REAL for names starting with A-H.
                        )
                    elif pname:
                        self._unit_dim_vars.add(pname)
                        # Pointee already exists — upgrade to array with proper dimensions
                        sym = self._symbols[pname]
                        sym.is_array = True
                        if hdims:
                            sym.dimensions = hdims
                        # Also update cpp_type to array type
                        elem_type = sym.cpp_type
                        if elem_type and not isinstance(elem_type, CppArrayType):
                            if hdims:
                                extents = [str(d.upper) if d.upper else "0" for d in hdims]
                                sym.cpp_type = CppArrayType(
                                    element_type=elem_type,
                                    extents=extents)
                            else:
                                sym.cpp_type = CppArrayType(
                                    element_type=elem_type or CppFundamentalType("f2c_integer", flags.int_width),
                                    extents=["0"])

    def _collect_declaration(self, stmt: dict, file_id: str,
                              flags: TypeMappingFlags):
        """Extract symbols from a single declaration statement."""
        if not isinstance(stmt, dict) or stmt.get("__type__") != "Declaration":
            return

        var_type = stmt.get("var_type", "")
        common_name = stmt.get("common_name", "")
        kind = stmt.get("kind", 0)
        length = stmt.get("length", 0)
        attributes = stmt.get("attributes", [])

        if var_type == "PARAMETER":
            return  # handled by a separate pass

        if var_type == "COMMON":
            block_name = common_name or "_BLANK_"
            if block_name not in self._common_blocks:
                self._common_blocks[block_name] = HirCommonBlock(
                    name=block_name,
                    cpp_name=self._common_cpp_name(block_name, flags),
                )
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if not vname:
                    continue
                # If this variable name already belongs to a DIFFERENT common block,
                # it's a separate entity (same name, different COMMON storage).
                # Don't overwrite the existing symbol; track it separately.
                if vname in self._symbols and self._symbols[vname].is_common \
                   and self._symbols[vname].common_name \
                   and self._symbols[vname].common_name != block_name:
                    ft = vi.get("type", "")
                    if not ft:
                        if self._implicit_rules:
                            ft = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                        else:
                            ft = "INTEGER" if vname and vname[0] in 'ijklmn' else "REAL"
                    dims_raw = vi.get("dimension", [])
                    dims = self._parse_dims(dims_raw, getattr(self, '_param_values', {}))
                    cl = vi.get("char_len", 0) or length
                    cpp_type = self._decl_to_cpp(ft, kind, cl, dims, flags)
                    extra_sym = HirSymbol(name=vname, cpp_name=vname, cpp_type=cpp_type,
                                          fortran_type=ft, is_array=len(dims) > 0,
                                          dimensions=dims, is_common=True,
                                          common_name=block_name)
                    self._extra_common_syms[(block_name, vname)] = extra_sym
                    self._unit_declared_vars.add(vname)
                else:
                    # Preserve existing type/array info from prior REAL/INTEGER declarations
                    if vname in self._symbols:
                        sym = self._symbols[vname]
                        # Update array dimensions from COMMON declaration if present
                        # (e.g. INTEGER vals + COMMON /com/ vals(2) → vals is array of 2)
                        dims_raw = vi.get("dimension", [])
                        if dims_raw:
                            dims = self._parse_dims(dims_raw, getattr(self, '_param_values', {}))
                            sym.is_array = len(dims) > 0
                            if dims:
                                sym.dimensions = dims
                                # Update cpp_type to array type if currently scalar
                                if sym.cpp_type and not isinstance(sym.cpp_type, CppArrayType):
                                    extents = [str(d.upper) if d.upper else "0" for d in dims]
                                    sym.cpp_type = CppArrayType(element_type=sym.cpp_type, extents=extents)
                    else:
                        ft = vi.get("type", "")
                        # Apply implicit typing for COMMON members without explicit types
                        if not ft:
                            # Use explicit IMPLICIT rules if present, else apply Fortran default
                            if self._implicit_rules:
                                ft = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                            else:
                                ft = "INTEGER" if vname and vname[0] in 'ijklmn' else "REAL"
                        dims_raw = vi.get("dimension", [])
                        dims = self._parse_dims(dims_raw, getattr(self, '_param_values', {}))
                        cl = vi.get("char_len", 0) or length
                        cpp_type = self._decl_to_cpp(ft, kind, cl, dims, flags)
                        sym = HirSymbol(name=vname, cpp_name=vname, cpp_type=cpp_type,
                                        fortran_type=ft, is_array=len(dims) > 0,
                                        dimensions=dims)
                    sym.is_common = True
                    sym.common_name = block_name
                    self._symbols[vname] = sym
                    self._unit_declared_vars.add(vname)
            return

        if var_type == "EXTERNAL":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if vname:
                    if vname in self._symbols:
                        self._symbols[vname].is_common = False
                        self._symbols[vname].is_external = True
                        # Set cpp_type from implicit rules if not already set
                        if self._symbols[vname].cpp_type is None:
                            ftype = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                            self._symbols[vname].cpp_type = self._fort_to_cpp(ftype, 0, flags)
                    else:
                        ftype = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                        cpp_type = self._fort_to_cpp(ftype, 0, flags)
                        self._symbols[vname] = HirSymbol(
                            name=vname, cpp_name=vname,
                            is_external=True,
                            cpp_type=cpp_type,
                        )
                    self._unit_declared_vars.add(vname)
            return

        if var_type == "SAVE":
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                if not vname:
                    continue
                if vname in self._symbols:
                    self._symbols[vname].is_save = True
                else:
                    # Create symbol with implicit type
                    ir_type_name = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                    self._symbols[vname] = HirSymbol(
                        name=vname, cpp_name=vname,
                        is_save=True,
                        cpp_type=self._fort_to_cpp(ir_type_name, 0, flags),
                    )
                self._unit_declared_vars.add(vname)
            return

        if not var_type or var_type in ("IMPLICIT", "NAMELIST", "DIMENSION"):
            # Standalone DIMENSION statement: dim num(7) → create or update
            for vi in stmt.get("variables", []):
                vname = vi.get("name", "").lower()
                dims_raw = vi.get("dimension", [])
                if vname and dims_raw:
                    dims = self._parse_dims(dims_raw, getattr(self, '_param_values', {}))
                    # Track in per-unit set so type declarations in the same unit
                    # can inherit array info, but declarations in other units don't.
                    self._unit_dim_vars.add(vname)
                    if vname in self._symbols:
                        # Only update the global symbol if the current unit
                        # has already declared this variable (via COMMON, type
                        # declaration, etc.). Otherwise, this DIMENSION-only
                        # declaration is for a LOCAL variable shadowing a
                        # different unit's symbol — don't pollute the global table.
                        if vname in self._unit_declared_vars:
                            sym = self._symbols[vname]
                            sym.is_array = True
                            sym.dimensions = dims
                            elem_type = sym.cpp_type
                            if elem_type is None:
                                # Use implicit rules if symbol has no type yet
                                ir_type_name = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                                elem_type = self._fort_to_cpp(ir_type_name, 0, flags)
                                sym.cpp_type = elem_type
                                if elem_type and not isinstance(elem_type, CppArrayType):
                                    extents = []
                                    lower_bounds = []
                                    for d in dims:
                                        if d.dim_expr == "*":
                                            extents.append("0")
                                            lower_bounds.append("1")
                                        elif d.upper is not None:
                                            _lb = d.lower if d.lower is not None else 1
                                            extents.append(str(d.upper - _lb + 1))
                                            lower_bounds.append(str(_lb))
                                        else:
                                            extents.append(d.dim_expr if d.dim_expr else "1")
                                            lower_bounds.append("1")
                                    is_assumed = any(d.dim_expr == "*" for d in dims)
                                    sym.cpp_type = CppArrayType(element_type=elem_type, extents=extents,
                                                                lower_bounds=lower_bounds,
                                                                is_assumed_size=is_assumed)
                    else:
                        # Create symbol with default type; ImplicitResolverPass will refine
                        ir_type_name = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
                        elem_type = self._fort_to_cpp(ir_type_name, 0, flags)
                        extents = []
                        lower_bounds = []
                        for d in dims:
                            if d.dim_expr == "*":
                                extents.append("0")
                                lower_bounds.append("1")
                            elif d.upper is not None:
                                _lb = d.lower if d.lower is not None else 1
                                extents.append(str(d.upper - _lb + 1))
                                lower_bounds.append(str(_lb))
                            else:
                                extents.append(d.dim_expr if d.dim_expr else "0")
                                lower_bounds.append("1")
                        is_assumed = any(d.dim_expr == "*" for d in dims)
                        sym = HirSymbol(name=vname, cpp_name=vname,
                                        is_array=True, dimensions=dims,
                                        cpp_type=CppArrayType(
                                            element_type=elem_type,
                                            extents=extents,
                                            lower_bounds=lower_bounds,
                                            is_assumed_size=is_assumed))
                        self._symbols[vname] = sym
                        self._unit_declared_vars.add(vname)
            return

        # Regular type declaration
        is_save = "SAVE" in [a.upper() for a in attributes]
        is_param = "PARAMETER" in [a.upper() for a in attributes]
        is_pointer = "POINTER" in [a.upper() for a in attributes]
        is_target = "TARGET" in [a.upper() for a in attributes]
        for vi in stmt.get("variables", []):
            vname = vi.get("name", "").lower()
            if not vname:
                continue
            ft = vi.get("type", var_type) or (var_type if var_type and var_type != "DIMENSION" else "")
            if not ft:
                ft = self._implicit_rules.get(vname[0], "REAL") if vname else "REAL"
            dims_raw = vi.get("dimension", [])
            dims = self._parse_dims(dims_raw, getattr(self, '_param_values', {}))
            cl = vi.get("char_len", 0) or length
            cpp_type = self._decl_to_cpp(ft, kind, cl, dims, flags)

            sym = self._symbols.get(vname, HirSymbol(name=vname, cpp_name=vname))
            # Preserve array flag if already set by PointerStmt or DIMENSION
            # IN THIS UNIT only — the global symbol table is shared across all
            # program units, so we must avoid inheriting array info from symbols
            # that were set by DIMENSION/PointerStmt in a different scope.
            was_array = sym.is_array and vname in self._unit_dim_vars
            had_dims = bool(sym.dimensions) and vname in self._unit_dim_vars
            sym.cpp_type = cpp_type
            sym.fortran_type = ft
            sym.is_array = len(dims) > 0 or was_array
            sym.dimensions = dims if len(dims) > 0 else (sym.dimensions if had_dims else [])
            sym.is_save = sym.is_save or is_save
            sym.is_parameter = is_param
            sym.is_f90_pointer = sym.is_f90_pointer or is_pointer
            sym.is_f90_target = sym.is_f90_target or is_target
            self._symbols[vname] = sym
            self._unit_declared_vars.add(vname)

    # ── Helpers ───────────────────────────────────────────────

    @staticmethod
    def _parse_dims(dims_raw: list, param_values: dict = None) -> List[HirDim]:
        """Convert raw dimension list to HirDim list."""
        if param_values is None:
            param_values = {}
        result = []
        for d in dims_raw:
            if isinstance(d, list):
                if len(d) >= 2:
                    lo = SymbolCollectorPass._resolve_dim(d[0], param_values) if param_values is not None else None
                    hi = SymbolCollectorPass._resolve_dim(d[1], param_values) if param_values is not None else None
                    expr = d[-1] if isinstance(d[-1], str) and (lo is None or hi is None) else ""
                elif len(d) == 1:
                    lo = None
                    hi = SymbolCollectorPass._resolve_dim(d[0], param_values) if param_values is not None else None
                    expr = d[0] if isinstance(d[0], str) and hi is None else ""
                else:
                    lo, hi = None, None
                    expr = ""
            elif isinstance(d, int):
                lo, hi = None, d
                expr = ""
            else:
                lo = SymbolCollectorPass._resolve_dim(d, param_values) if param_values is not None else None
                hi = None
                expr = str(d) if isinstance(d, str) and lo is None else ""
            if expr and lo is None and hi is None:
                result.append(HirDim(dim_expr=expr))
            else:
                # Preserve dim_expr even when lower bound is set (e.g. 0:*, -1:sz-2)
                result.append(HirDim(lower=lo, upper=hi, dim_expr=expr))
        return result

    @staticmethod
    def _resolve_dim(val, param_values: dict) -> Optional[int]:
        """Resolve a dimension bound: int -> int, PARAMETER name -> value, else None."""
        if isinstance(val, int):
            return val
        if isinstance(val, str):
            # Case-insensitive lookup for PARAMETER names
            val_lower = val.lower()
            for k, v in param_values.items():
                if k.lower() == val_lower:
                    return v
            if val in param_values:
                return param_values[val]
        # Try to evaluate arithmetic expression like "6*2*N3Dmax"
        if isinstance(val, str):
            import re
            # Tokenize: numbers, identifiers, operators
            tokens = re.findall(r'\d+|[a-zA-Z_]\w*|[+*/().-]', val)
            if tokens:
                result = SymbolCollectorPass._eval_dim_tokens(tokens, param_values)
                if result is not None:
                    return result
        return None

    @staticmethod
    def _eval_dim_tokens(tokens: list, param_values: dict) -> Optional[int]:
        """Evaluate a simple arithmetic expression token list.
        Supports +, -, *, / on integers and named constants."""
        # Parse and evaluate multiplication/division first
        def _parse_term(toks, i):
            """Parse a term: factor [*/ factor]*"""
            left, i = _parse_factor(toks, i)
            if left is None:
                return None, i
            while i < len(toks):
                op = toks[i]
                if op not in ('*', '/'):
                    break
                right, i = _parse_factor(toks, i + 1)
                if right is None:
                    return None, i
                if op == '*':
                    left = left * right
                elif op == '/':
                    left = left // right if right != 0 else None
                    if left is None:
                        return None, i
            return left, i

        def _parse_factor(toks, i):
            """Parse a factor: number, identifier, or (expr)."""
            if i >= len(toks):
                return None, i
            t = toks[i]
            if t == '(':
                inner, i = _parse_expr(toks, i + 1)
                if inner is None:
                    return None, i
                if i < len(toks) and toks[i] == ')':
                    return inner, i + 1
                return None, i
            if t.isdigit():
                return int(t), i + 1
            if t[0].isalpha() or t[0] == '_':
                return param_values.get(t.lower()), i + 1
            return None, i

        def _parse_expr(toks, i=0):
            """Parse expression: term [+ term]*"""
            left, i = _parse_term(toks, i)
            if left is None:
                return None, i
            while i < len(toks):
                op = toks[i]
                if op not in ('+', '-'):
                    break
                right, i = _parse_term(toks, i + 1)
                if right is None:
                    return None, i
                if op == '+':
                    left = left + right
                elif op == '-':
                    left = left - right
            return left, i

        result, _ = _parse_expr(tokens, 0)
        return result

    @staticmethod
    def _fort_to_cpp(fort_type: str, kind: int,
                      flags: TypeMappingFlags) -> CppType:
        """Map a Fortran type string to CppType."""
        from src.ast_nodes import FortranType
        if not fort_type:
            # Empty type → implicit typing: I-N = INTEGER, others = REAL
            from src.cpp_ir.cpp_types import CppFundamentalType
            return CppFundamentalType("f2c_real", flags.real_width)  # safe default
        ft = FortranType.from_decl(fort_type, kind, 0)
        return fortran_to_cpp_type(ft, flags)

    @staticmethod
    def _decl_to_cpp(fort_type: str, kind: int, char_len: int,
                      dims: List[HirDim],
                      flags: TypeMappingFlags) -> CppType:
        """Map a declaration type to CppType, including CHARACTER length."""
        if fort_type == "CHARACTER" and char_len > 0:
            return CppStringType(length=char_len)
        if fort_type == "CHARACTER" and char_len < 0:
            # CHARACTER*(*) — assumed-length
            return CppStringType(length=0)
        if fort_type == "CHARACTER":
            # bare CHARACTER → character*1
            return CppStringType(length=1)
        return SymbolCollectorPass._fort_to_cpp(fort_type, kind, flags)

    @staticmethod
    def _common_cpp_name(block_name: str, flags: TypeMappingFlags) -> str:
        """Compute C++ name for a COMMON block."""
        if not block_name or block_name == "_BLANK_":
            return "__BLNK__"
        return (block_name + flags.name_suffix).replace("-", "_").lower()

    def _merge_common_blocks(self):
        """Compute COMMON block sizes and assign member offsets.

        Members are sorted by name for deterministic order.
        Byte offsets are assigned sequentially (simplified —
        a proper layout pass handles alignment later).
        """
        for block_name, cb in self._common_blocks.items():
            # Collect members from symbols
            members: List[HirCommonMember] = []
            for sym_name, sym in self._symbols.items():
                if sym.is_common and sym.common_name == block_name:
                    members.append(HirCommonMember(
                        name=sym_name,
                        cpp_type=sym.cpp_type,
                        is_array=sym.is_array,
                        dimensions=sym.dimensions,
                    ))
            # Also include extra common symbols from same-named variables in
            # different common blocks
            for (cb_name, vname), extra_sym in self._extra_common_syms.items():
                if cb_name == block_name:
                    members.append(HirCommonMember(
                        name=vname,
                        cpp_type=extra_sym.cpp_type,
                        is_array=extra_sym.is_array,
                        dimensions=extra_sym.dimensions,
                    ))

            # Sort by name for deterministic layout
            members.sort(key=lambda m: m.name)

            # Assign offsets (simplified)
            offset = 0
            for m in members:
                m.offset = offset
                elem_size = 4  # simplified; proper pass handles this
                if m.cpp_type:
                    if isinstance(m.cpp_type, CppFundamentalType):
                        elem_size = m.cpp_type.size
                    elif isinstance(m.cpp_type, CppStringType):
                        elem_size = m.cpp_type.length
                if m.is_array:
                    arr_size = 1
                    for d in m.dimensions:
                        if d.upper is not None and d.lower is not None:
                            arr_size *= (d.upper - d.lower + 1)
                        elif d.upper is not None:
                            arr_size *= d.upper
                    elem_size *= arr_size
                offset += elem_size

            cb.members = members
            cb.size = offset
