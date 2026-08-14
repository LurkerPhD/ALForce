"""
TypeDeclPass — collect explicit type declarations per unit.

Populates ``ctx.type_decls``: {(file_id, unit_name): {var_name_lower: CppType}}
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult, flags_for_file
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType,
    CppTemplateType, CppNamedType, KIND_PTR_ARRAY,
)
from src.cpp_ir.nodes import CppStructDef, CppStructMember
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags, ptr_array_type_name
from src.ast_nodes import FortranType
from src.abi.types import type_to_string
from src.hir.nodes import (
    HirDeclaration, HirStructureDef, HirStructureMember,
    HirInterfaceBlock, HirUnitKind,
)


class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units."""

    name = "type-decl"
    description = "Collect explicit type declarations per unit"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units"}
    produces: Set[str] = {"type_decls", "struct_defs", "interface_map"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        type_decls: Dict[tuple, Dict[str, CppType]] = {}
        all_struct_defs: Dict[str, List[CppStructDef]] = {}
        interface_map: Dict[str, List[str]] = {}

        for hu in ctx.hir_units:
            file_flags = flags_for_file(ctx, hu.file_id)
            flags = TypeMappingFlags(int_width=file_flags.int_width,
                                     real_width=file_flags.real_width,
                                     compiler=file_flags.compiler)
            key = (hu.file_id, hu.name)
            declared = self._scan_hir_unit_decls(hu, flags)

            if declared:
                type_decls[key] = declared

            # Collect STRUCTURE/TYPE definitions per file
            file_structs = self._collect_hir_structs(hu, flags)
            if file_structs:
                fid = hu.file_id
                if fid not in all_struct_defs:
                    all_struct_defs[fid] = []
                all_struct_defs[fid].extend(file_structs)

            # Collect INTERFACE blocks
            self._collect_hir_interfaces(hu, interface_map)

        ctx.type_decls = type_decls
        ctx.struct_defs = all_struct_defs
        ctx.interface_map = interface_map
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
        """Wrap a scalar CppType in a CppArrayType from dimension info."""
        ext_strs = []
        lb_strs = []
        is_assumed = False
        for d in dims:
            ub = str(d.upper) if d.upper is not None \
                else (d.dim_expr if d.dim_expr else "0")
            lb = str(d.lower) if d.lower is not None else "1"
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

    def _collect_hir_structs(self, hu, flags: TypeMappingFlags) -> List[CppStructDef]:
        """Scan a HIR unit for Structure/Type definitions and produce CppStructDef nodes."""
        result = []
        for stmt in hu.body:
            if not isinstance(stmt, HirStructureDef):
                continue
            members = []
            for m in stmt.members:
                if (m.var_type.upper().startswith("TYPE(")
                        and m.var_type.upper().endswith(")")):
                    # Nested derived-type member: normalize to the lowercase
                    # C++ struct name so it matches the referenced struct.
                    cpp_elem = CppNamedType(
                        name=m.var_type[5:-1].strip().lower())
                else:
                    ft = FortranType.from_decl(m.var_type, m.kind, m.char_len)
                    cpp_elem = fortran_to_cpp_type(ft, flags)
                extents = []
                for d in m.dimension:
                    if isinstance(d, list) and len(d) >= 2:
                        lo, hi = d[0], d[-1]
                        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                            extents.append(str(int(hi) - int(lo) + 1))
                    elif isinstance(d, list) and len(d) == 1:
                        extents.append(str(d[0]))
                    elif isinstance(d, (int, float)):
                        extents.append(str(int(d)))

                if m.is_pointer and extents:
                    elem_name = type_to_string(cpp_elem)
                    ptr_type = CppTemplateType(kind=KIND_PTR_ARRAY,
                                               name=ptr_array_type_name(elem_name))
                    members.append(CppStructMember(
                        name=m.name, type=ptr_type, array_extents=[], init=None,
                    ))
                    continue

                init_str = self._init_value_to_str(m.initial_value)
                members.append(CppStructMember(
                    name=m.name, type=cpp_elem,
                    array_extents=extents, init=init_str,
                ))
            result.append(CppStructDef(name=stmt.name, members=members))

        for child in getattr(hu, 'contains', []):
            result.extend(self._collect_hir_structs(child, flags))
        return result

    def _collect_hir_interfaces(self, hu, result: Dict[str, List[str]]) -> None:
        """Scan a HIR unit for InterfaceBlock statements."""
        for stmt in hu.body:
            if not isinstance(stmt, HirInterfaceBlock):
                continue
            if stmt.name and stmt.procedures:
                result[stmt.name] = stmt.procedures
        for child in getattr(hu, 'contains', []):
            self._collect_hir_interfaces(child, result)

    @staticmethod
    def _init_value_to_str(minit) -> str | None:
        """Convert a TypeMember initial_value to a C++ initializer string."""
        if not minit or not isinstance(minit, dict):
            return None
        tt = minit.get("__type__", "")
        if tt == "Literal":
            val = minit.get("value")
            lit_type = minit.get("lit_type", "")
            if lit_type == "LOGICAL":
                return str(val).lower()
            return str(val)
        elif tt == "ArrayConstructor":
            values = minit.get("values", [])
            parts = []
            for v in values:
                if isinstance(v, dict) and v.get("__type__") == "Literal":
                    pv = v.get("value")
                    lt = v.get("lit_type", "")
                    if lt == "LOGICAL":
                        parts.append(str(pv).lower())
                    else:
                        parts.append(str(pv))
            if parts:
                return "{" + ", ".join(parts) + "}"
        return None
