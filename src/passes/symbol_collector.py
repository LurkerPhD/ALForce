"""
Symbol collection pass.

Walks ``ctx.hir_units`` (typed HIR nodes) and populates the
global symbol table.  No longer reads the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, Optional, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.hir.nodes import (
    HirSymbol, HirDim,
    HirUnitKind, HirDeclaration, HirCrayPointerStmt,
)
from src.ast_nodes import FortranType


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
    CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.cpp_ir.emitter import emit_abi_func_name


class SymbolCollectorPass(Pass):
    """Collect all symbols from HIR units into a global symbol table.

    This pass:
    1. Walks all HIR units
    2. Extracts variable declarations (type, dimensions, COMMON, SAVE, etc.)
    3. Extracts subroutine/function signatures
    4. Populates ``ctx.global_symbols`` (unit-scoped) and ``ctx._cray_pointer_map``

    COMMON block layout (byte offsets / sizes) is the single responsibility
    of ``CommonLayoutPass`` — this pass only registers member symbols.

    Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
    """

    name = "symbol-collect"
    description = "Collect Fortran symbols into global symbol table"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"global_symbols", "_cray_pointer_map"}

    def __init__(self):
        self._symbols = None  # bound to ctx.global_symbols (ScopedSymbolTable) in run()
        self._dc = DiagnosticCollector()
        self._cray_pointer_map: Dict[tuple, str] = {}  # (unit, pointee) → pointer

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        # Program-unit scoped symbol table (scope 0 = global, one scope per
        # program unit).  Local variables go into their unit's scope so a
        # same-named variable in an unrelated unit cannot overwrite their
        # type/array-ness (flat-table pollution, see scope_nested).
        self._symbols = ctx.global_symbols
        self._cray_pointer_map = {}
        self._dc = DiagnosticCollector()

        flags = TypeMappingFlags(
            int_width=ctx.int_width,
            real_width=ctx.real_width,
            name_suffix=ctx.name_suffix,
            compiler=ctx.fortran_compiler,
        )

        for hu in ctx.hir_units:
            self._collect_from_hir_unit(hu, flags)

        # ── Phase 2: annotate per-unit usage ──
        # Runs AFTER every unit's declarations and procedure names are
        # registered, so the flat-lookup guard in _annotate_unit_usage sees
        # cross-unit symbols (a later file's SUBROUTINE, a host variable, ...)
        # and never mints a bogus is_external scope symbol for them.
        def _annotate(hu):
            self._symbols.set_current_unit(hu.name.lower() if hu.name else None)
            self._annotate_unit_usage(hu)
            for child in getattr(hu, 'contains', []):
                _annotate(child)
        for hu in ctx.hir_units:
            _annotate(hu)

        # Collection done — clear the current-unit pointer so cross-unit
        # passes read from the global scope (scope 0) until a per-unit
        # pass sets the current unit again.
        self._symbols.set_current_unit(None)

        # Write back to context
        ctx._cray_pointer_map = dict(self._cray_pointer_map)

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
        #
        # BLOCK DATA is a program unit too: its type declarations (e.g.
        # ``CHARACTER UFM*23`` before ``COMMON /XMSSG/ UFM``) must land in
        # its OWN scope, not the global one — otherwise the COMMON branch's
        # ``declare_current`` falls through to scope 0 and clobbers the
        # authoritative merged member type with the implicit type (e.g. the
        # implicit REAL for a name starting with U).
        if uname and hu.kind in (HirUnitKind.SUBROUTINE, HirUnitKind.FUNCTION,
                                 HirUnitKind.PROGRAM, HirUnitKind.MODULE,
                                 HirUnitKind.BLOCK_DATA):
            self._symbols.enter_scope(uname)

        # ── Register unit symbols ──
        if hu.kind == HirUnitKind.SUBROUTINE:
            if self._symbols.lookup_global(uname) is None:
                self._symbols.declare_global(uname, HirSymbol(
                    name=uname, cpp_name=emit_abi_func_name(uname),
                    is_procedure=True,
                    is_elemental=hu.is_elemental,
                ))
            else:
                _glob = self._symbols.lookup_global(uname)
                _glob.is_procedure = True
                if hu.is_elemental:
                    _glob.is_elemental = True
            for p in hu.params:
                if p.name and not p.is_alternate_return:
                    plow = p.name.lower()
                    if self._symbols.lookup_current(plow) is None:
                        self._symbols.declare_current(plow, HirSymbol(name=plow, cpp_name=plow, is_dummy=True))
            for entry in hu.entries:
                ename = entry.name.lower()
                if ename:
                    self._symbols.declare_global(ename, HirSymbol(name=ename, cpp_name=emit_abi_func_name(ename), is_procedure=True))
                for ep in entry.params:
                    if ep.name and not ep.is_alternate_return:
                        eplow = ep.name.lower()
                        if self._symbols.lookup_current(eplow) is None:
                            self._symbols.declare_current(
                                eplow, HirSymbol(name=eplow, cpp_name=eplow, is_dummy=True))

        elif hu.kind == HirUnitKind.FUNCTION:
            ret_type_name = _cpp_type_name(hu.return_type) if hu.return_type else ""
            if self._symbols.lookup_global(uname) is None:
                self._symbols.declare_global(uname, HirSymbol(
                    name=uname, cpp_name=emit_abi_func_name(uname),
                    fortran_type=ret_type_name,
                    cpp_type=hu.return_type,
                    is_procedure=True,
                    is_elemental=hu.is_elemental,
                ))
            else:
                _glob = self._symbols.lookup_global(uname)
                _glob.is_procedure = True
                if hu.is_elemental:
                    _glob.is_elemental = True
            for p in hu.params:
                if p.name and not p.is_alternate_return:
                    plow = p.name.lower()
                    if self._symbols.lookup_current(plow) is None:
                        self._symbols.declare_current(plow, HirSymbol(name=plow, cpp_name=plow, is_dummy=True))
            for entry in hu.entries:
                ename = entry.name.lower()
                if ename and self._symbols.lookup_global(ename) is None:
                    self._symbols.declare_global(ename, HirSymbol(
                        name=ename, cpp_name=emit_abi_func_name(ename),
                        fortran_type=ret_type_name,
                        cpp_type=hu.return_type,
                        is_procedure=True,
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
        dummy_names = {hp.name.lower() for hp in hu.params
                       if hp.name and not hp.is_alternate_return}
        for stmt in hu.body:
            self._collect_hir_declaration(stmt, flags, dummy_names=dummy_names)

        # ── EXTERNAL is a per-unit declaration ──
        # An EXTERNAL dummy argument is a procedure (function pointer), not a
        # typed variable.  The unit-scope symbol (a dummy param or a type
        # declaration such as `integer fun`) shadows the global EXTERNAL symbol
        # in innermost-first lookups, so propagate the flag onto it — ABI
        # classification and param resolution then see the external nature
        # regardless of declaration order.
        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration) and stmt.var_type == "EXTERNAL":
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not vname:
                        continue
                    _local = self._symbols.lookup_current(vname)
                    if _local is not None:
                        _local.is_external = True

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
                    # Key by (unit, pointee): the same pointee name can exist in
                    # several program units (e.g. `a` in different subroutines),
                    # and each scope's symbol must be annotated independently.
                    self._cray_pointer_map[(uname, pname)] = ptr_name
                if pname and pname not in self._symbols:
                    self._symbols[pname] = HirSymbol(
                        name=pname, cpp_name=pname,
                        is_array=True, dimensions=hdims,
                    )
                elif pname:
                    sym = self._symbols[pname]
                    sym.is_array = True
                    if hdims:
                        sym.dimensions = hdims
                    elem_type = sym.cpp_type
                    if elem_type and not isinstance(elem_type, CppArrayType) and hdims:
                        extents = [str(d.upper) if d.upper else "0" for d in hdims]
                        sym.cpp_type = CppArrayType(element_type=elem_type, extents=extents)

        # ── Annotate usage of this unit's scope symbols ──
        # ``used_as_function`` / ``used_as_variable`` record how each name is
        # used inside THIS unit.  This is the single authoritative source the
        # lowering declaration guard consumes; it must never recompute a
        # per-unit call-target / shadowed-variable set from the HIR.
        # (Moved to a post-collection phase in run() so all units' declarations
        #  and procedure names exist before usage is annotated.)

        # ── Recurse into CONTAINS ──
        for child in getattr(hu, 'contains', []):
            self._collect_from_hir_unit(child, flags)

    def _annotate_unit_usage(self, hu):
        """Mark scope symbols with how this unit uses each name.

        ``used_as_function``: the name is called as a function/subroutine in
        this unit.  A name with no unit-scope symbol (implicit external call,
        e.g. ``X = EXT(...)`` without a declaration or EXTERNAL) gets an
        ``is_external`` scope symbol so it is recognized as a procedure.
        ``used_as_variable``: the name is referenced as a variable in this
        unit (assignment target, array ref, I/O item, ...).
        """
        from src.passes.hir_utils import collect_func_calls, collect_hir_var_names
        from src.abi.mangle import safe_ident as _safe_ident

        call_names: Set[str] = set()
        for s in hu.body:
            collect_func_calls(s, call_names)
        for cname in sorted(call_names):
            sym = self._symbols.lookup_current(cname)
            if sym is None:
                # Do NOT mint an is_external scope symbol for a name that is
                # already defined anywhere (host variable, global procedure,
                # COMMON member, ...) — e.g. a CONTAINS subprogram calling a
                # host array element ``a(1)`` which the HIR models as a call.
                # Such a scope symbol would shadow the real definition in
                # ``gs.get()`` flat fallback and break array lowering.
                if self._symbols.get(cname) is not None:
                    continue
                # Implicit external call target: keep is_external=False —
                # is_external is reserved for explicit EXTERNAL declarations
                # (global scope).  A plain ABI call (F2C_ABI_PROC) with a
                # forward declaration handles it.
                sym = HirSymbol(name=cname, cpp_name=_safe_ident(cname))
                self._symbols.declare_current(cname, sym)
            sym.used_as_function = True

        for vname in sorted(collect_hir_var_names(hu.body)):
            sym = self._symbols.lookup_current(vname)
            if sym is not None:
                sym.used_as_variable = True

    def _collect_hir_declaration(self, stmt, flags: TypeMappingFlags,
                                 dummy_names: Set[str] = frozenset()):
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
            # Blank (unnamed) COMMON block members carry no Fortran name, but
            # their canonical block key is "_BLANK_" — store that on the symbol
            # so cross-unit consumers (common_hir bindings) resolve blank
            # members the same way as named ones.
            stored_common_name = common_name or "_BLANK_"
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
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
                    ft_obj = FortranType.from_decl(ft_sym, stmt.kind, stmt.length)
                    cpp_type = fortran_to_cpp_type(ft_obj, flags)
                if cpp_type is None:
                    imp_type = self._implicit_rules.get(vname[0], "REAL")
                    if imp_type == "INTEGER":
                        cpp_type = CppFundamentalType("f2c_integer", flags.int_width)
                    elif imp_type == "COMPLEX":
                        # Bare COMPLEX follows the real width: f2c_dcomplex
                        # under -r8, f2c_complex otherwise (delegates to the
                        # single type-mapping source of truth).
                        cpp_type = fortran_to_cpp_type(FortranType.from_decl("COMPLEX", 0, 0), flags)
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
                        common_name=stored_common_name,
                        is_common=True,
                        is_array=len(hdims) > 0,
                        dimensions=hdims,
                    )
                    self._symbols.declare_global(vname, gexist)
                else:
                    gexist.storage_class = "COMMON"
                    gexist.common_name = stored_common_name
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
                        common_name=stored_common_name,
                        is_common=True,
                        is_array=len(hdims) > 0,
                        dimensions=hdims,
                    )
                    self._symbols.declare_current(vname, cur)
                else:
                    cur.is_common = True
                    cur.common_name = stored_common_name
                    if cur.cpp_type is None:
                        cur.cpp_type = _eff_cpp
                    if hdims:
                        cur.is_array = True
                        cur.dimensions = hdims

        elif var_type == "EXTERNAL":
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname:
                    # EXTERNAL dummy arguments are procedures passed in by the
                    # caller (function pointers) — a unit-local role, NOT a
                    # project-global procedure.  Only non-param EXTERNAL names
                    # are cross-unit call targets → global scope.
                    if vname in dummy_names:
                        _local = self._symbols.lookup_current(vname)
                        if _local is not None:
                            _local.is_external = True
                        continue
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
                ft = sym.fortran_type or var_type
                # Handle TYPE(name) declarations
                if ft.startswith("TYPE(") and ft.endswith(")"):
                    type_name = ft[5:-1].strip().lower()
                    cpp_type = CppNamedType(name=type_name)
                else:
                    # Map type to CppType
                    cpp_type = sym.cpp_type
                    if cpp_type is None and ft and ft.upper() not in ("DIMENSION", "SAVE", "EXTERNAL", "NAMELIST", "PARAMETER"):
                        ft_obj = FortranType.from_decl(ft, kind, length)
                        cpp_type = fortran_to_cpp_type(ft_obj, flags)
                if cpp_type is None:
                    imp_type = self._implicit_rules.get(vname[0]) if vname else "REAL"
                    if imp_type == "INTEGER":
                        cpp_type = CppFundamentalType("f2c_integer", flags.int_width)
                    elif imp_type == "COMPLEX":
                        # Bare COMPLEX follows the real width: f2c_dcomplex
                        # under -r8, f2c_complex otherwise (delegates to the
                        # single type-mapping source of truth).
                        cpp_type = fortran_to_cpp_type(FortranType.from_decl("COMPLEX", 0, 0), flags)
                    elif imp_type in ("DOUBLE PRECISION", "DOUBLE"):
                        cpp_type = CppFundamentalType("f2c_double", 8)
                    elif imp_type == "LOGICAL":
                        cpp_type = CppFundamentalType("f2c_logical", flags.int_width)
                    else:
                        cpp_type = CppFundamentalType("f2c_real", flags.real_width)

                # A declaration always lands in the current unit's scope, even
                # when the same name already exists globally (e.g. a COMMON
                # member declared by another unit) — otherwise this unit's own
                # declaration would only update the global symbol and its scope
                # lookup would fall back to an implicit type.
                existing = self._symbols.lookup_current(vname)
                if existing is None:
                    existing = HirSymbol(name=vname, cpp_name=vname)
                    self._symbols.declare_current(vname, existing)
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
                if sym.is_array and not existing.is_array:
                    existing.is_array = True
                    existing.dimensions = sym.dimensions
                if "SAVE" in [a.upper() for a in attributes]:
                    existing.is_save = True
                if "POINTER" in [a.upper() for a in attributes]:
                    existing.is_f90_pointer = True
                if "TARGET" in [a.upper() for a in attributes]:
                    existing.is_f90_target = True
                if "ALLOCATABLE" in [a.upper() for a in attributes]:
                    existing.is_allocatable = True
                if "PRIVATE" in [a.upper() for a in attributes]:
                    existing.is_private = True
                if "PUBLIC" in [a.upper() for a in attributes]:
                    existing.is_public = True
                for _a in attributes:
                    _au = _a.upper()
                    if _au.startswith("INTENT("):
                        existing.intent = _au[7:-1] if _au.endswith(")") else _au[7:]
                        break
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

    # ── Old AST-based methods (kept only during transition) ──




# ═══════════════════════════════════════════════════════════════
# Old AST-based COMMON, type resolution, and dimension helpers
# (kept for reference during migration)
# ═══════════════════════════════════════════════════════════════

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
