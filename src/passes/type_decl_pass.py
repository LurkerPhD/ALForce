"""
TypeDeclPass — collect explicit type declarations per unit.

Populates ``ctx.type_decls``: {(file_id, unit_name): {var_name_lower: CppType}}
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List, Set, Optional

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.cpp_ir.cpp_types import (
    CppType, CppArrayType, CppStringType,
    CppNamedType,
)
from src.cpp_ir.nodes import CppStructDef
from src.type_mapping import (
    fortran_to_cpp_type, TypeMappingFlags, derived_type_member_to_cpp_member,
)
from src.ast_nodes import FortranType
from src.hir.nodes import (
    HirDeclaration, HirStructureDef,
    HirInterfaceBlock,
)


class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units."""

    name = "type-decl"
    description = "Collect explicit type declarations per unit"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "mixed_build", "module_vars"}
    produces: Set[str] = {"type_decls", "struct_defs", "interface_map",
                          "bind_c_interface_names", "bind_c_interface_params"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        type_decls: Dict[tuple, Dict[str, CppType]] = {}
        all_struct_defs: Dict[str, List[CppStructDef]] = {}
        interface_map: Dict[str, List[str]] = {}
        bind_c_names: Dict[str, str] = {}
        bind_c_params: Dict[str, list] = {}

        # ── Derived-type layout authority ──────────────────────────────
        # A struct that a module-level variable is typed by (directly or via
        # a nested derived-type member) is cross-unit shared: deepf2c emits
        # the variable as a ``f2c::fortran_array`` descriptor mirror whose
        # element stride is the NATIVE compiler's span, so the element
        # struct's field offsets must mirror the Fortran ABI regardless of
        # the session mode (a converted PROGRAM in the session does NOT make
        # the module variable native-owned — gap_derived_type_alloc_
        # component_layout).  Structs referenced only by unit-local
        # variables keep the session layout (ctx.mixed_build).
        abi_struct_names = self._module_var_struct_names(ctx)
        abi_struct_names = self._struct_nested_closure(ctx, abi_struct_names)

        for hu in ctx.hir_units:
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(int_width=file_flags.int_width,
                                     real_width=file_flags.real_width,
                                     compiler=file_flags.compiler,
                                     mixed_build=ctx.mixed_build)
            key = (hu.file_id, hu.name)
            declared = self._scan_hir_unit_decls(hu, flags)

            if declared:
                type_decls[key] = declared

            # Collect STRUCTURE/TYPE definitions per file
            file_structs = self._collect_hir_structs(hu, flags,
                                                     abi_struct_names, ctx)
            if file_structs:
                fid = hu.file_id
                if fid not in all_struct_defs:
                    all_struct_defs[fid] = []
                all_struct_defs[fid].extend(file_structs)

            # Collect INTERFACE blocks
            self._collect_hir_interfaces(hu, interface_map, bind_c_names,
                                         bind_c_params)

        ctx.type_decls = type_decls
        ctx.struct_defs = all_struct_defs
        ctx.interface_map = interface_map
        ctx.bind_c_interface_names = bind_c_names
        ctx.bind_c_interface_params = bind_c_params
        return PassResult.success(input_data)

    def _scan_hir_unit_decls(self, hu, flags: TypeMappingFlags) -> Dict[str, CppType]:
        """Scan a HIR unit body for Declaration statements and build type map."""
        declared: Dict[str, CppType] = {}
        self._scan_hir_body(hu.body, declared, flags)
        for child in getattr(hu, 'contains', []):
            child_decls = self._scan_hir_unit_decls(child, flags)
            for k, v in child_decls.items():
                if k not in declared:
                    declared[k] = v
        return declared

    def _scan_hir_body(self, body: list, declared: Dict[str, CppType],
                        flags: TypeMappingFlags) -> None:
        for stmt in body:
            if not isinstance(stmt, HirDeclaration):
                continue
            var_type = stmt.var_type

            # Meta statements carry a keyword, not a Fortran type — except
            # DIMENSION, whose variables still register as array symbols
            # (with no type of their own; the type comes from a separate
            # type statement or implicit rules).
            if stmt.is_meta and var_type != "DIMENSION":
                continue

            effective_vt = "" if var_type == "DIMENSION" else var_type
            has_explicit_type = effective_vt not in ("",)

            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                ft = sym.fortran_type \
                    if has_explicit_type and sym.fortran_type else effective_vt
                dims = sym.dimensions
                new_type = self._decl_type_for(
                    sym, ft, stmt.kind, stmt.length, flags)
                if dims and new_type is not None:
                    new_type = self._wrap_decl_dims(new_type, dims)
                self._merge_declared_type(
                    declared, vname, new_type, dims, has_explicit_type)

    def _decl_type_for(self, sym, ft, kind, length, flags) -> Optional[CppType]:
        """Resolve one declaration variable's CppType from its Fortran type."""
        cl = sym.is_assumed_char if hasattr(sym, 'is_assumed_char') else False
        if not ft:
            return None
        if ft.startswith("CHARACTER"):
            char_len = sym.cpp_type.length \
                if hasattr(sym.cpp_type, 'length') else (0 if cl else 1)
            if isinstance(char_len, int) and char_len > 0:
                return CppStringType(length=char_len)
            return CppStringType(length=0)
        if ft.upper().startswith("TYPE(") and ft.upper().endswith(")"):
            # Derived-type reference: normalize to the lowercase C++ struct
            # name (matching the HirStructureDef name emitted for the type).
            return CppNamedType(name=ft[5:-1].strip().lower())
        ft_obj = FortranType.from_decl(ft, kind, length if not cl else -1)
        return fortran_to_cpp_type(ft_obj, flags)

    @staticmethod
    def _wrap_decl_dims(new_type, dims) -> CppType:
        """Wrap a scalar CppType in a CppArrayType from dimension info.

        ``d.dim_expr`` is the symbolic *upper-bound* expression when
        ``d.upper`` is unset (e.g. ``A(0:meldts-1)`` → dim_expr ``meldts-1``);
        the extent is the bound difference plus one, ``(upper)-(lower)+1``
        (F2018 8.5.8.3), matching ``_array_layout`` in decl_resolution/
        param_resolution — never the raw upper expression alone.
        """
        ext_strs = []
        lb_strs = []
        is_assumed = False
        for d in dims:
            ub = str(d.upper) if d.upper is not None \
                else (d.dim_expr if d.dim_expr else "0")
            lb = str(d.lower) if d.lower is not None else "1"
            if d.upper is None and d.dim_expr and lb != "1":
                # Symbolic upper expression with non-1 lower bound:
                # extent = (upper_expr) - (lb) + 1.
                ext_strs.append(f"({ub.lower()})-({lb})+1")
            else:
                ext_strs.append(ub.lower())
            lb_strs.append(lb)
            if d.upper is None and (not d.dim_expr or d.dim_expr == "*"):
                is_assumed = True
        return CppArrayType(element_type=new_type, extents=ext_strs,
                            lower_bounds=lb_strs, is_assumed_size=is_assumed)

    def _merge_declared_type(self, declared, vname, new_type, dims,
                             has_explicit_type) -> None:
        """Merge a computed type into the declared map (array wraps/updates)."""
        existing = declared.get(vname)
        if existing is None:
            declared[vname] = new_type
            return
        if new_type is None:
            return
        if not has_explicit_type and isinstance(new_type, CppArrayType):
            if not isinstance(existing, CppArrayType) and dims:
                ext_info = []
                for d in dims:
                    ub = str(d.upper) if d.upper is not None \
                        else (d.dim_expr if d.dim_expr else "0")
                    lb = str(d.lower) if d.lower is not None else "1"
                    if d.upper is None and d.dim_expr and lb != "1":
                        # Symbolic upper with non-1 lower: same
                        # (upper)-(lower)+1 rule as _wrap_decl_dims.
                        ub = f"({ub})-({lb})+1"
                    ext_info.append(
                        (ub.lower(), lb, d.upper is None and not d.dim_expr))
                declared[vname] = CppArrayType(
                    element_type=existing,
                    extents=[ei[0] for ei in ext_info],
                    lower_bounds=[ei[1] for ei in ext_info],
                    is_assumed_size=any(ei[2] for ei in ext_info),
                )
        elif has_explicit_type and isinstance(existing, CppArrayType) \
                and not dims:
            pass
        elif has_explicit_type:
            declared[vname] = new_type

    def _collect_hir_structs(self, hu, flags: TypeMappingFlags,
                             abi_struct_names: Set[str],
                             ctx=None) -> List[CppStructDef]:
        """Scan a HIR unit for Structure/Type definitions and produce CppStructDef nodes.

        ``abi_struct_names`` are structs typed by module-level variables
        (cross-unit shared, see run()): their layout must mirror the Fortran
        ABI even when the session converted a PROGRAM, so they are mapped
        with ``mixed_build=True``.  All other structs keep the session
        layout (``flags.mixed_build``).
        """
        result = []
        for stmt in hu.body:
            if not isinstance(stmt, HirStructureDef):
                continue
            sflags = flags
            if (not flags.mixed_build and stmt.name
                    and stmt.name.lower() in abi_struct_names):
                sflags = TypeMappingFlags(int_width=flags.int_width,
                                          real_width=flags.real_width,
                                          compiler=flags.compiler,
                                          mixed_build=True)
            # A member bound may be a PARAMETER symbol (`real :: a(1:n)`),
            # which must fold to its value here: the struct is emitted into a
            # header where `n` is not in scope (F14).
            resolve_bound = self._bound_resolver(ctx)
            members = [
                derived_type_member_to_cpp_member(m, sflags, resolve_bound)
                for m in stmt.members
            ]
            result.append(CppStructDef(name=stmt.name, members=members))

        for child in getattr(hu, 'contains', []):
            result.extend(self._collect_hir_structs(child, flags,
                                                    abi_struct_names, ctx))
        return result

    @staticmethod
    def _fold_int(value, gs=None):
        """Fold a PARAMETER's ``init_value`` to an int, or None.

        ``init_value`` is an HIR expression (usually ``HirLiteral``), not a
        Python scalar, so the constant-folding authority is consulted rather
        than poking at the node — the same path kind/length resolution uses.
        """
        if value is None or isinstance(value, bool):
            return None
        if isinstance(value, int):
            return value
        try:
            from src.hir.const_expr import eval_kind_constant
            got = eval_kind_constant(value, gs)
            return got if isinstance(got, int) and not isinstance(got, bool) \
                else None
        except Exception:
            return None

    @staticmethod
    def _bound_resolver(ctx):
        """Fold a symbolic dimension bound to its integer value.

        Looks the name up in ``ctx.global_symbols`` and accepts only an
        INTEGER PARAMETER with a known numeric value — the same restriction
        the rest of the pipeline applies to specification expressions
        (F2018 8.5.8.2).  Returns ``None`` for anything else so the member
        mapper keeps its previous behaviour rather than inventing a value.
        """
        if ctx is None:
            return None
        gs = getattr(ctx, 'global_symbols', None)
        if gs is None:
            return None

        def resolve(name: str):
            sym = gs.get(str(name).strip().lower())
            if sym is None or not getattr(sym, 'is_parameter', False):
                return None
            return TypeDeclPass._fold_int(getattr(sym, 'init_value', None), gs)

        return resolve

    def _module_var_struct_names(self, ctx) -> Set[str]:
        """Struct names a module-level variable is typed by (cross-unit shared).

        Module variables are emitted as ``f2c::fortran_array`` descriptor
        mirrors whose element stride is the native compiler's span (see
        ModuleUsePass._record_module_var), so their element struct's layout
        must match the native ABI.  Reads the authority ``ctx.module_vars``
        (produced by ModuleUsePass) — no re-derivation from the HIR.
        """
        names: Set[str] = set()

        def _walk(t: CppType) -> None:
            if isinstance(t, CppNamedType):
                if t.name:
                    names.add(t.name.lower())
            elif isinstance(t, CppArrayType):
                _walk(t.element_type)

        for info_list in (ctx.module_vars or {}).values():
            for info in info_list:
                _walk(info.get("cpp_type"))
        return names

    def _struct_nested_closure(self, ctx, seed: Set[str]) -> Set[str]:
        """Close ``seed`` over nested derived-type members.

        A struct whose member is another derived type references that
        struct's definition, so if the outer struct mirrors the ABI its
        nested member structs must too (their offsets are read inside the
        outer layout).  Scans the same HIR units run() maps.
        """
        nested: Dict[str, List[str]] = {}
        for hu in ctx.hir_units:
            self._collect_struct_nesting(hu, nested)
        result = set(seed)
        changed = True
        while changed:
            changed = False
            for sname, deps in nested.items():
                if sname not in result:
                    continue
                for dep in deps:
                    if dep not in result:
                        result.add(dep)
                        changed = True
        return result

    def _collect_struct_nesting(self, hu, nested: Dict[str, List[str]]) -> None:
        """Record ``{struct_name: [nested derived-type member names]}`` for a HIR unit."""
        for stmt in hu.body:
            if not isinstance(stmt, HirStructureDef):
                continue
            deps: List[str] = []
            for m in stmt.members:
                vt = (m.var_type or "").upper()
                if vt.startswith("TYPE(") and vt.endswith(")"):
                    deps.append(vt[5:-1].strip().lower())
            nested.setdefault(stmt.name.lower(), []).extend(deps)
        for child in getattr(hu, 'contains', []):
            self._collect_struct_nesting(child, nested)

    def _collect_hir_interfaces(self, hu, result: Dict[str, List[str]],
                                bind_c_names: Dict[str, str],
                                bind_c_params: Dict[str, list]) -> None:
        """Scan a HIR unit for InterfaceBlock statements."""
        for stmt in hu.body:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            for proc, cname in (stmt.bind_c_names or {}).items():
                bind_c_names[proc] = cname
            for proc, params in (stmt.bind_c_params or {}).items():
                bind_c_params[proc] = params
            if stmt.name and stmt.procedures:
                result[stmt.name] = stmt.procedures
            elif stmt.procedures:
                # Nameless interface (no generic name).  BIND(C) procedures
                # are the only ones lowered as bare C-symbol calls, so only
                # those register by procedure name — call sites / forward
                # declarations resolve them to the C ABI (MYSTRAN
                # UNIX_TIME.f03 declares INTERFACE FUNCTION C_TIME(TLOC)
                # BIND(C, NAME='time') ...).  Plain interface blocks
                # (explicit interfaces for external Fortran procedures)
                # stay out of interface_map: their call sites keep the
                # Fortran ABI (F2C_ABI_PROC + f2c_arg), matching how their
                # definitions are emitted.
                for p in stmt.procedures:
                    if p.lower() in (stmt.bind_c_names or {}):
                        result.setdefault(p, []).append(p)
        for child in getattr(hu, 'contains', []):
            self._collect_hir_interfaces(child, result, bind_c_names,
                                         bind_c_params)
