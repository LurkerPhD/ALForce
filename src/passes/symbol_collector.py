"""
Symbol collection pass.

Walks ``ctx.hir_units`` (typed HIR nodes) and populates the
global symbol table.  No longer reads the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Any

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation, DiagnosticSeverity
from src.cpp_ir.cpp_types import CppFundamentalType
from src.hir.nodes import (
    HirSymbol, HirDim, HirCommonBlock, HirCommonMember,
    HirUnitKind, HirDeclaration, HirCrayPointerStmt, HirEntry,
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


def _cpp_type_to_fort(tp) -> str:
    """Best-effort Fortran type string from a CppType (for COMMON layout)."""
    ct = tp
    if isinstance(ct, CppArrayType):
        ct = ct.element_type
    if isinstance(ct, CppStringType):
        return f"CHARACTER*{ct.length}" if ct.length > 1 else "CHARACTER"
    if isinstance(ct, CppFundamentalType) and ct.name:
        name_map = {
            "f2c_integer": "INTEGER", "f2c_i8": "INTEGER", "f2c_i4": "INTEGER",
            "f2c_real": "REAL", "f2c_double": "DOUBLE PRECISION",
            "f2c_logical": "LOGICAL", "f2c_complex": "COMPLEX",
            "f2c_dcomplex": "DOUBLE COMPLEX",
        }
        return name_map.get(ct.name, "")
    return ""
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)
from src.type_mapping import fortran_to_cpp_type, fortran_type_str_to_cpp, TypeMappingFlags
from src.cpp_ir.emitter import emit_abi_func_name


class SymbolCollectorPass(Pass):
    """Collect all symbols from HIR units into a global symbol table.

    This pass:
    1. Walks all HIR units
    2. Extracts variable declarations (type, dimensions, COMMON, SAVE, etc.)
    3. Extracts subroutine/function signatures
    4. Builds COMMON block layouts (preliminary — sizes refined later)
    5. Populates ``ctx.global_symbols`` and ``ctx.common_blocks``

    Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
    """

    name = "symbol-collect"
    description = "Collect Fortran symbols into global symbol table"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"global_symbols", "common_blocks", "_cray_pointer_map"}

    def __init__(self):
        self._symbols = None  # bound to ctx.global_symbols (ScopedSymbolTable) in run()
        self._common_blocks: Dict[str, HirCommonBlock] = {}
        self._dc = DiagnosticCollector()
        self._cray_pointer_map: Dict[str, str] = {}  # pointee → pointer
        self._extra_common_syms: Dict[tuple, HirSymbol] = {}  # (block_name, vname) for duplicated names

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # Program-unit scoped symbol table (scope 0 = global, one scope per
        # program unit).  Local variables go into their unit's scope so a
        # same-named variable in an unrelated unit cannot overwrite their
        # type/array-ness (flat-table pollution, see scope_nested).
        self._symbols = ctx.global_symbols
        self._common_blocks = {}
        self._cray_pointer_map = {}
        self._extra_common_syms = {}
        self._dc = DiagnosticCollector()

        flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            name_suffix=ctx.name_suffix,
            compiler=ctx.fortran_compiler,
        )

        for hu in ctx.hir_units:
            self._collect_from_hir_unit(hu, flags)

        # Collection done — clear the current-unit pointer so cross-unit
        # passes read from the global scope (scope 0) until a per-unit
        # pass sets the current unit again.
        self._symbols.set_current_unit(None)

        # Merge COMMON blocks
        self._merge_common_blocks()

        # Write back to context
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

        return PassResult.success(input_data, diagnostics=self._dc)

    # ── HIR-based unit collection ───────────────────────────

    def _collect_from_hir_unit(self, hu, flags: TypeMappingFlags):
        """Collect symbols from a single HIR unit."""
        uname = hu.name.lower() if hu.name else ""

        # ── Program-unit scope ──
        # Local declarations below go into this unit's scope so an unrelated
        # unit's same-named variable cannot overwrite their type/array-ness
        # (flat-table pollution, see scope_nested).  Subroutine/function/
        # ENTRY names, COMMON members and EXTERNAL names are cross-unit and
        # live in the global scope (scope 0).
        if uname and hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION,
                                 HirUnitKind.PROGRAM, HirUnitKind.MODULE):
            self._symbols.enter_scope(uname)

        # ── Register unit symbols ──
        if hu.kind == HirUnitKind.SUBROUTINE:
            self._symbols.register_function(uname)
            if self._symbols.lookup_global(uname) is None:
                self._symbols.declare_global(uname, HirSymbol(
                    name=uname, cpp_name=emit_abi_func_name(uname),
                    is_elemental=hu.is_elemental,
                ))
            elif hu.is_elemental:
                self._symbols.lookup_global(uname).is_elemental = True
            for p in hu.params:
                if p.name and not p.is_alternate_return:
                    plow = p.name.lower()
                    if self._symbols.lookup_current(plow) is None:
                        self._symbols.declare_current(plow, HirSymbol(name=plow, cpp_name=plow, is_dummy=True))
            for entry in hu.entries:
                ename = entry.name.lower()
                if ename:
                    self._symbols.register_function(ename)
                    self._symbols.declare_global(ename, HirSymbol(name=ename, cpp_name=emit_abi_func_name(ename)))
                for ep in entry.params:
                    if ep.name and not ep.is_alternate_return:
                        eplow = ep.name.lower()
                        if self._symbols.lookup_current(eplow) is None:
                            self._symbols.declare_current(
                                eplow, HirSymbol(name=eplow, cpp_name=eplow, is_dummy=True))

        elif hu.kind == HirUnitKind.FUNCTION:
            ret_type_name = _cpp_type_name(hu.return_type) if hu.return_type else ""
            self._symbols.register_function(uname)
            if self._symbols.lookup_global(uname) is None:
                self._symbols.declare_global(uname, HirSymbol(
                    name=uname, cpp_name=emit_abi_func_name(uname),
                    fortran_type=ret_type_name,
                    cpp_type=hu.return_type,
                    is_elemental=hu.is_elemental,
                ))
            elif hu.is_elemental:
                self._symbols.lookup_global(uname).is_elemental = True
            for p in hu.params:
                if p.name and not p.is_alternate_return:
                    plow = p.name.lower()
                    if self._symbols.lookup_current(plow) is None:
                        self._symbols.declare_current(plow, HirSymbol(name=plow, cpp_name=plow, is_dummy=True))
            for entry in hu.entries:
                ename = entry.name.lower()
                if ename and self._symbols.lookup_global(ename) is None:
                    self._symbols.register_function(ename)
                    self._symbols.declare_global(ename, HirSymbol(
                        name=ename, cpp_name=emit_abi_func_name(ename),
                        fortran_type=ret_type_name,
                        cpp_type=hu.return_type,
                    ))
                for ep in entry.params:
                    if ep.name and not ep.is_alternate_return:
                        eplow = ep.name.lower()
                        if self._symbols.lookup_current(eplow) is None:
                            self._symbols.declare_current(
                                eplow, HirSymbol(name=eplow, cpp_name=eplow, is_dummy=True))

        # ── Collect PARAMETER values for dim resolution ──
        if not hasattr(self, '_param_values'):
            self._param_values = {}
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and (
                stmt.var_type == "PARAMETER" or
                "PARAMETER" in [a.upper() for a in stmt.attributes]
            ):
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    init_val = sym.init_value
                    if init_val is not None:
                        from src.hir.nodes import HirLiteral
                        if isinstance(init_val, HirLiteral) and init_val.lit_type == "INTEGER":
                            val = init_val.value
                            if isinstance(val, (int, float)):
                                self._param_values[vname] = int(val)

        # ── Collect IMPLICIT rules ──
        self._implicit_rules = {}
        for _c in range(ord('a'), ord('z') + 1):
            _letter = chr(_c)
            self._implicit_rules[_letter] = "INTEGER" if _letter in 'ijklmn' else "REAL"
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "IMPLICIT":
                self._implicit_rules.update(stmt.implicit_rules)

        # ── Pre-register EXTERNAL symbols (global scope — cross-unit) ──
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if vname and self._symbols.lookup_global(vname) is None:
                        self._symbols.declare_global(vname, HirSymbol(name=vname, cpp_name=vname))

        # ── Process body declarations ──
        self._unit_dim_vars: set = set()
        self._unit_declared_vars: set = set()
        for stmt in hu.body:
            self._collect_hir_declaration(stmt, flags)

        # ── Cray pointer statements ──
        for stmt in hu.body:
            if not isinstance(stmt, HirCrayPointerStmt):
                continue
            for pair in stmt.pairs:
                pname = pair.pointee_name.lower()
                ptr_name = pair.pointer_name.lower()
                dims_raw = pair.pointee_dims
                hdims = []
                if dims_raw:
                    for d in dims_raw:
                        if isinstance(d, list):
                            inner = d[0] if d else None
                            if isinstance(inner, int):
                                hdims.append(HirDim(lower=1, upper=inner))
                            elif isinstance(inner, str) and inner != "*":
                                hdims.append(HirDim(lower=None, upper=None, dim_expr=inner))
                            else:
                                hdims.append(HirDim(lower=None, upper=None))
                        elif isinstance(d, int):
                            hdims.append(HirDim(lower=1, upper=d))
                if ptr_name:
                    if ptr_name not in self._symbols:
                        self._symbols[ptr_name] = HirSymbol(
                            name=ptr_name, cpp_name=ptr_name,
                            cpp_type=CppFundamentalType("f2c_i8", 8),
                        )
                    elif ptr_name in self._symbols:
                        self._symbols[ptr_name].cpp_type = CppFundamentalType("f2c_i8", 8)
                if pname and ptr_name:
                    self._cray_pointer_map[pname] = ptr_name
                if pname and pname not in self._symbols:
                    self._unit_dim_vars.add(pname)
                    self._symbols[pname] = HirSymbol(
                        name=pname, cpp_name=pname,
                        is_array=True, dimensions=hdims,
                    )
                elif pname:
                    self._unit_dim_vars.add(pname)
                    sym = self._symbols[pname]
                    sym.is_array = True
                    if hdims:
                        sym.dimensions = hdims
                    elem_type = sym.cpp_type
                    if elem_type and not isinstance(elem_type, CppArrayType) and hdims:
                        extents = [str(d.upper) if d.upper else "0" for d in hdims]
                        sym.cpp_type = CppArrayType(element_type=elem_type, extents=extents)

        # ── Recurse into CONTAINS ──
        for child in getattr(hu, 'contains', []):
            self._collect_from_hir_unit(child, flags)

    def _collect_hir_declaration(self, stmt, flags: TypeMappingFlags):
        """Extract symbols from a HIR Declaration statement."""
        if not isinstance(stmt, HirDeclaration):
            return
        var_type = stmt.var_type
        common_name = stmt.common_name
        kind = stmt.kind
        length = stmt.length
        attributes = stmt.attributes

        if var_type == "PARAMETER":
            return  # handled by separate pass

        if var_type == "COMMON":
            block_name = common_name or "_BLANK_"
            if block_name not in self._common_blocks:
                self._common_blocks[block_name] = HirCommonBlock(
                    name=common_name, cpp_name=emit_abi_func_name(common_name) if common_name else "__BLNK__",
                )
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                self._unit_declared_vars.add(vname)
                hdims = sym.dimensions if sym.is_array else []
                # Resolve type from explicit declaration or implicit rules.
                # sym.fortran_type may be the declaration's var_type (e.g. "COMMON")
                # rather than an actual Fortran type — treat those as non-informative.
                ft_raw = (sym.fortran_type or "").upper() if hasattr(sym, 'fortran_type') else ""
                if ft_raw in ("", "COMMON", "DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER"):
                    ft_sym = ""
                else:
                    ft_sym = ft_raw
                cpp_type = None
                imp_type = ""
                if ft_sym and ft_sym not in ("", "INTEGER", "REAL"):
                    from src.ast_nodes import FortranType
                    from src.type_mapping import fortran_to_cpp_type
                    ft_obj = FortranType.from_decl(ft_sym, stmt.kind, stmt.length)
                    cpp_type = fortran_to_cpp_type(ft_obj, flags)
                if cpp_type is None:
                    imp_type = self._implicit_rules.get(vname[0], "REAL")
                    if imp_type == "INTEGER":
                        cpp_type = CppFundamentalType("f2c_integer", flags.int_width)
                    elif imp_type == "COMPLEX":
                        cpp_type = CppFundamentalType("f2c_complex", flags.real_width * 2)
                    elif imp_type in ("DOUBLE PRECISION", "DOUBLE"):
                        cpp_type = CppFundamentalType("f2c_double", 8)
                    elif imp_type == "LOGICAL":
                        cpp_type = CppFundamentalType("f2c_logical", flags.int_width)
                    else:
                        cpp_type = CppFundamentalType("f2c_real", flags.real_width)
                # Register in global symbols — COMMON members are cross-unit.
                # Two views:
                #   * global scope: the merged layout symbol (storage sizing)
                #   * current unit scope: this unit's own declaration (it may
                #     declare the member with different dims/types than the
                #     merged layout; unit lookups resolve to this one)
                gexist = self._symbols.lookup_global(vname)
                cur = self._symbols.lookup_current(vname)
                # A unit-scope explicit type declaration (e.g. `character*8 cc`
                # before `common /g/ cc`) is authoritative for the member type.
                _eff_cpp = cpp_type
                _eff_ft = ft_sym or imp_type
                if cur is not None and cur.cpp_type is not None:
                    _eff_cpp = cur.cpp_type
                    _eff_ft = _cpp_type_to_fort(cur.cpp_type) or _eff_ft
                if cur is not None and cur.fortran_type:
                    _eff_ft = cur.fortran_type
                if gexist is None:
                    gexist = HirSymbol(
                        name=vname, cpp_name=vname,
                        fortran_type=_eff_ft,
                        cpp_type=_eff_cpp,
                        storage_class="COMMON",
                        common_name=common_name,
                        is_common=True,
                        is_array=len(hdims) > 0,
                        dimensions=hdims,
                    )
                    self._symbols.declare_global(vname, gexist)
                else:
                    gexist.storage_class = "COMMON"
                    gexist.common_name = common_name
                    gexist.is_common = True
                    if gexist.cpp_type is None:
                        gexist.cpp_type = _eff_cpp
                    if hdims and not gexist.dimensions:
                        gexist.is_array = True
                        gexist.dimensions = hdims

                if cur is None:
                    cur = HirSymbol(
                        name=vname, cpp_name=vname,
                        fortran_type=_eff_ft,
                        cpp_type=_eff_cpp,
                        storage_class="COMMON",
                        common_name=common_name,
                        is_common=True,
                        is_array=len(hdims) > 0,
                        dimensions=hdims,
                    )
                    self._symbols.declare_current(vname, cur)
                else:
                    cur.is_common = True
                    cur.common_name = common_name
                    if cur.cpp_type is None:
                        cur.cpp_type = _eff_cpp
                    if hdims:
                        cur.is_array = True
                        cur.dimensions = hdims

                existing = gexist
                # Register in common block structure
                # Derive ft (fortran type string for size computation) from the
                # best available source: existing symbol > cpp_type > ft_sym > imp_type
                if existing is not None and existing.fortran_type:
                    ft = existing.fortran_type
                elif existing is not None and existing.cpp_type:
                    cn = existing.cpp_type.name if hasattr(existing.cpp_type, 'name') else ""
                    ft = "INTEGER" if cn in ('f2c_integer', 'f2c_i8', 'f2c_i4', 'f2c_i2', 'int', 'long') else "REAL"
                else:
                    ft = ft_sym or imp_type or "INTEGER"
                offset = self._common_blocks[block_name].size
                element_size = self._fort_size(ft, flags)
                total = element_size
                for d in hdims:
                    size = (d.upper - d.lower + 1) if (d.upper is not None and d.lower is not None) else 1
                    if size < 1:
                        size = 1
                    total *= int(size)
                common_cpp_type = existing.cpp_type if existing is not None else cpp_type
                self._common_blocks[block_name].members.append(HirCommonMember(
                    name=vname,
                    cpp_type=common_cpp_type,
                    offset=offset,
                    is_array=sym.is_array,
                    dimensions=hdims,
                ))
                self._common_blocks[block_name].size += total

        elif var_type == "EXTERNAL":
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._unit_declared_vars.add(vname)
                    # EXTERNAL names are cross-unit call targets → global scope
                    _ex = self._symbols.lookup_global(vname)
                    if _ex is None:
                        self._symbols.declare_global(
                            vname, HirSymbol(name=vname, cpp_name=vname, is_external=True))
                    else:
                        _ex.is_external = True

        elif var_type == "SAVE":
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._unit_declared_vars.add(vname)
                    existing = self._symbols.get(vname)
                    if existing:
                        existing.is_save = True
                    else:
                        self._symbols[vname] = HirSymbol(name=vname, cpp_name=vname, is_save=True)

        elif var_type in ("IMPLICIT", "NAMELIST"):
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    self._add_or_update_symbol(vname)

        else:
            # Regular type declaration (INTEGER, REAL, CHARACTER, TYPE, DIMENSION, etc.)
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                self._unit_declared_vars.add(vname)
                ft = sym.fortran_type or var_type
                # Handle TYPE(name) declarations
                if ft.startswith("TYPE(") and ft.endswith(")"):
                    type_name = ft[5:-1].strip().lower()
                    cpp_type = CppNamedType(name=type_name)
                else:
                    # Map type to CppType
                    cpp_type = sym.cpp_type
                    if cpp_type is None and ft and ft.upper() not in ("DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER"):
                        from src.ast_nodes import FortranType
                        from src.type_mapping import fortran_to_cpp_type
                        ft_obj = FortranType.from_decl(ft, kind, length)
                        cpp_type = fortran_to_cpp_type(ft_obj, flags)
                if cpp_type is None:
                    imp_type = self._implicit_rules.get(vname[0]) if vname else "REAL"
                    if imp_type == "INTEGER":
                        cpp_type = CppFundamentalType("f2c_integer", flags.int_width)
                    elif imp_type == "COMPLEX":
                        cpp_type = CppFundamentalType("f2c_complex", flags.real_width * 2)
                    elif imp_type in ("DOUBLE PRECISION", "DOUBLE"):
                        cpp_type = CppFundamentalType("f2c_double", 8)
                    elif imp_type == "LOGICAL":
                        cpp_type = CppFundamentalType("f2c_logical", flags.int_width)
                    else:
                        cpp_type = CppFundamentalType("f2c_real", flags.real_width)

                existing = self._symbols.get(vname)
                if existing is None:
                    self._symbols[vname] = HirSymbol(
                        name=vname, cpp_name=vname,
                        fortran_type=ft if ft != var_type else "",
                        cpp_type=cpp_type,
                        is_array=sym.is_array,
                        dimensions=sym.dimensions if sym.is_array else [],
                        is_save="SAVE" in [a.upper() for a in attributes],
                        is_f90_pointer="POINTER" in [a.upper() for a in attributes],
                        is_f90_target="TARGET" in [a.upper() for a in attributes],
                    )
                else:
                    _is_explicit_ft = ft and ft.upper() not in (
                        "", "DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER", "IMPLICIT")
                    if ft and _is_explicit_ft and (not existing.fortran_type or existing.is_common):
                        existing.fortran_type = ft
                    _type_was_set = cpp_type and (
                        existing.cpp_type is None
                        or (existing.is_common and _is_explicit_ft)
                        or _is_explicit_ft)
                    if _type_was_set:
                        existing.cpp_type = cpp_type
                    if sym.is_array and not existing.is_array and not (existing.is_common and not _is_explicit_ft):
                        existing.is_array = True
                        existing.dimensions = sym.dimensions
                    if "SAVE" in [a.upper() for a in attributes]:
                        existing.is_save = True
                    if "POINTER" in [a.upper() for a in attributes]:
                        existing.is_f90_pointer = True
                    if "TARGET" in [a.upper() for a in attributes]:
                        existing.is_f90_target = True
                    # Sync explicit type/array-ness to the global COMMON layout
                    # symbol (the unit-scope declaration is authoritative for
                    # the member's type, e.g. `character*8 cc` + `common /g/ cc`).
                    if existing.is_common:
                        _gsym = self._symbols.lookup_global(vname)
                        if _gsym is not None and _gsym is not existing:
                            if existing.cpp_type is not None:
                                _gsym.cpp_type = existing.cpp_type
                            if existing.is_array:
                                _gsym.is_array = True
                                _gsym.dimensions = existing.dimensions
                            if existing.fortran_type:
                                _gsym.fortran_type = existing.fortran_type

    def _add_or_update_symbol(self, name: str, **kwargs):
        if name in self._symbols:
            for k, v in kwargs.items():
                setattr(self._symbols[name], k, v)
        else:
            self._symbols[name] = HirSymbol(name=name, cpp_name=name, **kwargs)

    @staticmethod
    def _fort_size(ftype: str, flags: TypeMappingFlags) -> int:
        if ftype == "INTEGER":
            return flags.int_width
        if ftype == "REAL":
            return flags.real_width
        if ftype in ("DOUBLE PRECISION", "DOUBLE"):
            return 8
        if ftype == "COMPLEX":
            return flags.real_width * 2
        if ftype == "LOGICAL":
            return flags.int_width
        if ftype == "CHARACTER":
            return 1
        if ftype.startswith("CHARACTER*"):
            import re
            m = re.search(r'\*(\d+)', ftype)
            return int(m.group(1)) if m else 1
        return flags.int_width

    # ── Old AST-based methods (kept only during transition) ──

    def _collect_unit(self, unit: dict, file_id: str, flags: TypeMappingFlags):
        """Legacy: kept only for reference. Not called when hir_units is used."""
        pass

    def _collect_declaration(self, stmt: dict, file_id: str, flags: TypeMappingFlags):
        """Legacy: kept only for reference."""
        pass


# ═══════════════════════════════════════════════════════════════
# Old AST-based COMMON, type resolution, and dimension helpers
# (kept for reference during migration)
# ═══════════════════════════════════════════════════════════════

    @staticmethod
    def _dim_to_hir(dims: list, param_values: dict = None) -> List[HirDim]:
        """Convert raw dimension list to HirDim list. Legacy stub."""
        return []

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
            # Collect members from symbols — only the global scope holds the
            # merged layout; unit scopes hold per-unit declarations.
            members: List[HirCommonMember] = []
            for sym_name, sym in self._symbols.items_global():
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
