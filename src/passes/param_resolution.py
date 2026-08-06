"""
Parameter type resolution pass.

Resolves HirParam.cpp_type for every HirUnit BEFORE lowering,
so LowerToCppIRPass doesn't need to do multi-level type fallback.

Reads HirDeclarations in unit body + global_symbols + implicit_types.
Writes hp.cpp_type directly onto each HirParam.
"""

from __future__ import annotations
from typing import Dict

from src.passes.infrastructure import Pass, PassContext, PassResult, is_void_cpp_type
from src.cpp_ir.cpp_types import (CppFundamentalType, CppType,
    CppArrayType)


class ParamTypeResolutionPass(Pass):
    """Resolve HirParam.cpp_type from HIR declarations.

    Input:  ctx.hir_units (typed HIR nodes)
    Output: same (side effect: hu.params[i].cpp_type resolved)
    """

    name = "param-type-resolution"
    description = "Resolve HirParam types before lowering"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "implicit_types"}
    produces: Set[str] = {"hir_units"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        h_units = ctx.hir_units or []
        gs = ctx.global_symbols
        impl_types = ctx.implicit_types or {}

        # file_id is now available directly on each HirUnit via hu.file_id,
        # populated during FortranASTToHIRPass.  No need to read input_data.

        for hu in h_units:
            file_id = hu.file_id
            gs.set_current_unit(hu.name.lower())
            self._resolve_unit_params(hu, file_id, gs, impl_types, ctx)
            # Also resolve params for contained functions
            for child in getattr(hu, 'contains', []):
                gs.set_current_unit(child.name.lower())
                self._resolve_unit_params(child, file_id, gs, impl_types, ctx)

        gs.set_current_unit(None)
        return PassResult.success(input_data)

    def _resolve_unit_params(self, hu, file_id: str, gs: dict,
                             impl_types: dict, ctx: PassContext):
        """Resolve cpp_type for all params of a single HirUnit."""
        # ── Collect explicitly declared variable types from HirDeclarations ──
        # Build a map: var_name → (cpp_type, is_array, dimensions)
        from src.hir.nodes import HirDeclaration
        from src.ast_nodes import FortranType
        from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
        declared_types: Dict[str, CppType] = {}

        for stmt in hu.body:
            if isinstance(stmt, HirDeclaration):
                # Skip EXTERNAL declarations — they declare subroutine/function
                # pointers, not typed variables. The param type is resolved by
                # step 3 (is_external → void*) in the param resolution below.
                if stmt.var_type == 'EXTERNAL':
                    continue
                for sym in stmt.variables:
                    vname = sym.name.lower()
                    if not is_void_cpp_type(sym.cpp_type):
                        dt = sym.cpp_type
                        # Fortran specification statements merge: a type
                        # statement (e.g. DOUBLE PRECISION A) following a
                        # DIMENSION A(1) carries no dimensions on its own
                        # HirSymbol — the array attribute is already merged
                        # onto the scope symbol by SymbolCollector.  Read it
                        # from there so the type statement cannot drop the
                        # DIMENSION attribute.
                        dims = getattr(sym, 'dimensions', [])
                        is_arr = getattr(sym, 'is_array', False)
                        if not (is_arr and dims):
                            _scope_sym = gs.get(vname)
                            if (_scope_sym is not None and _scope_sym.is_array
                                    and _scope_sym.dimensions):
                                is_arr = True
                                dims = _scope_sym.dimensions
                        # Wrap scalar type in CppArrayType if the declaration
                        # has array dimensions (e.g. character*1 x(*) where
                        # cpp_type is CppStringType but the variable is an array).
                        if (is_arr and dims
                                and not isinstance(dt, CppArrayType)):
                            extents = []
                            lower_bounds = []
                            for d in dims:
                                lb = d.lower if d.lower is not None else 1
                                if d.upper is not None:
                                    extents.append(str(d.upper - lb + 1))
                                elif d.dim_expr:
                                    if d.dim_expr in ("*", ":"):
                                        extents.append("0")
                                    elif lb != 1:
                                        _s = gs.get(d.dim_expr)
                                        _name = _s.cpp_name if (_s and _s.cpp_name) else d.dim_expr
                                        extents.append(f"({_name})-({lb})+1")
                                    else:
                                        _s = gs.get(d.dim_expr)
                                        extents.append(_s.cpp_name if (_s and _s.cpp_name) else d.dim_expr)
                                else:
                                    extents.append("0")
                                lower_bounds.append(str(lb))
                            is_assumed = any(d.dim_expr == "*" for d in dims)
                            is_assumed_shape_flag = any(d.dim_expr == ":" for d in dims)
                            dt = CppArrayType(
                                element_type=dt,
                                extents=extents,
                                lower_bounds=lower_bounds,
                                is_assumed_size=is_assumed,
                                is_assumed_shape=is_assumed_shape_flag)
                        elif (isinstance(dt, CppArrayType) and dims
                              and is_arr):
                            if any(d.dim_expr == ":" for d in dims):
                                dt.is_assumed_shape = True
                            if any(d.dim_expr == "*" for d in dims):
                                dt.is_assumed_size = True
                            lbs = []
                            for d in dims:
                                lb = d.lower if d.lower is not None else 1
                                lbs.append(str(lb))
                            if lbs:
                                dt.lower_bounds = lbs
                            _new_extents = list(dt.extents)
                            _changed = False
                            for _ei, _ext in enumerate(_new_extents):
                                _repl = gs.get(_ext.lower()) if _ext else None
                                if _repl and _repl.cpp_name and _repl.cpp_name != _ext:
                                    _new_extents[_ei] = _repl.cpp_name
                                    _changed = True
                            if _changed:
                                dt = CppArrayType(
                                    element_type=dt.element_type, extents=_new_extents,
                                    lower_bounds=list(dt.lower_bounds),
                                    is_view=dt.is_view,
                                    is_assumed_size=dt.is_assumed_size,
                                    is_assumed_shape=dt.is_assumed_shape,
                                )
                        declared_types[vname] = dt
                    elif sym.fortran_type:
                        # DIMENSION-only declarations carry "DIMENSION" as
                        # fortran_type, which is not a real Fortran type.
                        # Look up the element type from global_symbols or
                        # implicit rules instead.  (No scope-symbol dims
                        # fallback needed here: a DIMENSION-only HirSymbol
                        # always carries its own dimensions — the merged
                        # dims are only missing on type statements, which
                        # take the branch above.)
                        if sym.fortran_type in ('DIMENSION', 'COMMON'):
                            gs_sym = gs.get(vname)
                            if gs_sym and gs_sym.cpp_type and not is_void_cpp_type(gs_sym.cpp_type):
                                # Get element type from global symbol (may be CppArrayType wrapper)
                                elem_cpp = gs_sym.cpp_type
                                if isinstance(elem_cpp, CppArrayType):
                                    elem_cpp = elem_cpp.element_type
                                resolved = elem_cpp
                            else:
                                # Fall back to per-unit implicit types
                                unit_impl = impl_types.get((file_id, hu.name), {})
                                imp_type = unit_impl.get(vname)
                                if imp_type is not None:
                                    resolved = imp_type
                                else:
                                    # Default implicit rules
                                    first = vname[0] if vname else 'i'
                                    dflt = "f2c_integer" if first in 'ijklmn' else "f2c_real"
                                    dw = ctx.int_width if first in 'ijklmn' else ctx.real_width
                                    resolved = CppFundamentalType(dflt, dw)
                        else:
                            # Resolve cpp_type from fortran_type string (e.g. "INTEGER", "REAL")
                            # when cpp_type is None. Needed for subroutine params that share
                            # the same param name across multiple subroutines.
                            flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                                     compiler=ctx.fortran_compiler)
                            ft = FortranType.from_decl(sym.fortran_type, stmt.kind, stmt.length)
                            resolved = fortran_to_cpp_type(ft, flags)
                        if not is_void_cpp_type(resolved):
                            # Wrap in CppArrayType if the declaration has array dimensions
                            dims = getattr(sym, 'dimensions', [])
                            if getattr(sym, 'is_array', False) and dims:
                                extents = []
                                lower_bounds = []
                                for d in dims:
                                    lb = d.lower if d.lower is not None else 1
                                    if d.upper is not None:
                                        extents.append(str(d.upper - lb + 1))
                                    elif d.dim_expr:
                                        if d.dim_expr in ("*", ":"):
                                            extents.append("0")
                                        elif lb != 1:
                                            _s = gs.get(d.dim_expr)
                                            _name = _s.cpp_name if (_s and _s.cpp_name) else d.dim_expr
                                            extents.append(f"({_name})-({lb})+1")
                                        else:
                                            _s = gs.get(d.dim_expr)
                                            extents.append(_s.cpp_name if (_s and _s.cpp_name) else d.dim_expr)
                                    else:
                                        extents.append("0")
                                    lower_bounds.append(str(lb))
                                is_assumed = any(d.dim_expr == "*" for d in dims)
                                is_assumed_shape_flag = any(d.dim_expr == ":" for d in dims)
                                resolved = CppArrayType(
                                    element_type=resolved,
                                    extents=extents,
                                    lower_bounds=lower_bounds,
                                    is_assumed_size=is_assumed,
                                    is_assumed_shape=is_assumed_shape_flag)
                            declared_types[vname] = resolved

        # ── Collect implicit types for this unit ──
        unit_implicit = impl_types.get((file_id, hu.name.lower()), {})

        # ── Resolve each param ──
        for hp in hu.params:
            pname = hp.name.lower()
            gs_sym = gs.get(pname)

            # 1) Check explicit declaration in unit body (from HirDeclarations)
            dt = declared_types.get(pname)
            if dt is not None:
                hp.cpp_type = dt
                # F90 POINTER override: use global_symbols cpp_type (DeclResolutionPass
                # rewrote it to scalar_ptr<T> or ptr_array<T>).
                if gs_sym and gs_sym.is_f90_pointer and gs_sym.cpp_type is not None:
                    hp.cpp_type = gs_sym.cpp_type
                continue

            # 2) Check global_symbols for array info (param declared with DIMENSION).
            #    gs_sym resolves against this unit's scope, so its dimensions are
            #    this unit's own DIMENSION declaration.
            if gs_sym and gs_sym.is_array and gs_sym.dimensions:
                elem_type = gs_sym.cpp_type
                if isinstance(elem_type, CppArrayType):
                    elem_type = elem_type.element_type
                if elem_type is None:
                    first_char = pname[0] if pname else 'i'
                    if first_char in 'ijklmn':
                        elem_type = CppFundamentalType("f2c_integer", ctx.int_width)
                    else:
                        elem_type = CppFundamentalType("f2c_real", ctx.real_width)
                local_dims = gs_sym.dimensions
                extents = []
                lower_bounds = []
                for d in local_dims:
                    lb = d.lower if d.lower is not None else 1
                    if d.upper is not None:
                        extents.append(str(d.upper - lb + 1))
                    elif d.dim_expr:
                        if d.dim_expr in ("*", ":"):
                            # Assumed-size or assumed-shape: unknown extent → use "0"
                            extents.append("0")
                        elif lb != 1:
                            _s = gs.get(d.dim_expr)
                            _name = _s.cpp_name if (_s and _s.cpp_name) else d.dim_expr
                            # Symbolic upper bound expression with non-1 lower bound.
                            # Extent = (upper_expr) - lb + 1, e.g. (-1:sz-2) → (sz-2)-(-1)+1
                            extents.append(f"({_name})-({lb})+1")
                        else:
                            _s = gs.get(d.dim_expr)
                            # Symbolic dimension expression (e.g. "sz" for dimension nums(sz))
                            extents.append(_s.cpp_name if (_s and _s.cpp_name) else d.dim_expr)
                    else:
                        extents.append("0")
                    lower_bounds.append(str(lb))
                is_assumed = any(d.dim_expr == "*" for d in local_dims)
                is_assumed_shape_flag = any(d.dim_expr == ":" for d in local_dims)
                hp.cpp_type = CppArrayType(element_type=elem_type, extents=extents,
                                          lower_bounds=lower_bounds,
                                          is_assumed_size=is_assumed,
                                          is_assumed_shape=is_assumed_shape_flag)
                continue

            # 3) EXTERNAL function → void* (function pointer via void* ABI)
            if gs_sym and gs_sym.is_external:
                hp.cpp_type = CppFundamentalType("void", 0)
                continue

            # 4) Call target → void* (function pointer)
            #    The unit's scope symbol records whether this param is called
            #    as a function inside this unit (SymbolCollector annotates it).
            _cur = gs.lookup_current(pname) if gs else None
            if _cur is not None and _cur.used_as_function:
                hp.cpp_type = CppFundamentalType("void", 0)
                continue

            # 5) Check global_symbols for cpp_type (resolved against this unit's
            #    own scope, so a param never inherits another unit's array type)
            if gs_sym and not is_void_cpp_type(gs_sym.cpp_type):
                hp.cpp_type = gs_sym.cpp_type
                continue

            # 6) Check implicit types
            imp_type = unit_implicit.get(pname)
            if imp_type is not None:
                hp.cpp_type = imp_type
                continue

            # 7) Implicit typing: I-N → INTEGER, others → REAL
            first = pname[0] if pname else 'i'
            type_name = "f2c_integer" if first in 'ijklmn' else "f2c_real"
            hp.cpp_type = CppFundamentalType(type_name,
                ctx.int_width if first in 'ijklmn' else ctx.real_width)
