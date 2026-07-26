"""
TypeDeclPass — collect explicit type declarations per unit.

Populates ``ctx.type_decls``: {(file_id, unit_name): {var_name_lower: CppType}}
"""

from __future__ import annotations
from typing import Dict, List

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.cpp_ir.cpp_types import (
    CppType, CppFundamentalType, CppArrayType, CppStringType, CppNamedType,
)
from src.cpp_ir.nodes import CppStructDef, CppStructMember
from src.type_mapping import fortran_to_cpp_type, TypeMappingFlags
from src.ast_nodes import FortranType
from src.abi.types import type_to_string


class TypeDeclPass(Pass):
    """Collect explicit type declarations from all units."""

    name = "type-decl"
    description = "Collect explicit type declarations per unit"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"parse_result"}
    produces: Set[str] = {"type_decls", "struct_defs", "interface_map"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width)
        type_decls: Dict[tuple, Dict[str, CppType]] = {}

        files = input_data.get("files", [])
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            for unit in finfo.get("units", []):
                self._scan_unit(unit, file_id, type_decls, flags)

        ctx.type_decls = type_decls

        # ── Collect derived type / STRUCTURE definitions per file ──
        all_struct_defs: Dict[str, List[CppStructDef]] = {}
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            file_id = finfo.get("id", "")
            file_defs: List[CppStructDef] = []
            for unit in finfo.get("units", []):
                file_defs.extend(self._collect_struct_defs(unit, flags))
            if file_defs:
                all_struct_defs[file_id] = file_defs
        ctx.struct_defs = all_struct_defs

        # ── Collect INTERFACE blocks (generic → specific procedure map) ──
        interface_map: Dict[str, List[str]] = {}
        for finfo in files:
            if finfo.get("status") != "ok":
                continue
            for unit in finfo.get("units", []):
                self._collect_interfaces(unit, interface_map)
        ctx.interface_map = interface_map

        return PassResult.success(input_data)

    def _scan_unit(self, unit: dict, file_id: str,
                    result: Dict[tuple, Dict[str, CppType]],
                    flags: TypeMappingFlags):
        uname = unit.get("name", "implied")
        key = (file_id, uname)
        declared: Dict[str, CppType] = {}

        body = unit.get("body", [])
        for stmt in body:
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "Declaration":
                continue
            self._collect_types(stmt, declared, flags)

        if declared:
            result[key] = declared

        for child in unit.get("contains", []):
            self._scan_unit(child, file_id, result, flags)

    @staticmethod
    def _collect_types(stmt: dict, declared: Dict[str, CppType],
                        flags: TypeMappingFlags):
        var_type = stmt.get("var_type", "")
        kind = stmt.get("kind", 0)
        length = stmt.get("length", 0)

        # Skip statements that carry no type or dimension info
        if var_type in ("PARAMETER", "IMPLICIT", "COMMON", "SAVE",
                         "EXTERNAL", "NAMELIST"):
            return

        # DIMENSION-only statements carry array dimensions but NO type info.
        # Treat them like bare DIMENSION (var_type="") to prevent mapping
        # "DIMENSION" as a Fortran type (which incorrectly gives f2c_integer).
        # Also handle SAVE-like declarations that may have dimension attributes.
        effective_vt = "" if var_type == "DIMENSION" else var_type
        has_explicit_type = effective_vt not in ("",)

        for vi in stmt.get("variables", []):
            vname = vi.get("name", "").lower()
            if not vname:
                continue
            ft = vi.get("type", effective_vt) if has_explicit_type else effective_vt
            dims = vi.get("dimension", [])
            cl = vi.get("char_len", 0) or length

            # Build the new type from this declaration
            if not ft:
                # Bare DIMENSION: no type info, only dimensions
                new_type = None
            elif ft == "CHARACTER" and cl > 0:
                new_type = CppStringType(length=cl)
            elif ft == "CHARACTER" and cl < 0:
                # CHARACTER*(*) — assumed-length
                new_type = CppStringType(length=0)
            elif ft == "CHARACTER":
                # bare CHARACTER → character*1
                new_type = CppStringType(length=1)
            else:
                ft_obj = FortranType.from_decl(ft, kind, cl)
                new_type = fortran_to_cpp_type(ft_obj, flags)

            if dims and new_type is not None:
                elem = new_type
                # Deferred-shape (":") or assumed-size ("*") → use "0" as extent
                ext_strs = []
                lb_strs = []
                is_assumed = False
                for d in dims:
                    if isinstance(d, list):
                        val = "0" if d[-1] in (":", "*") else str(d[-1])
                        # Extract lower bound if specified (e.g. [0, "*"] → lb=0)
                        lb = str(d[0]) if len(d) >= 2 else "1"
                    else:
                        val = "0" if str(d) in (":", "*") else str(d)
                        lb = "1"
                    ext_strs.append(val.lower())
                    lb_strs.append(lb)
                    if str(d[-1] if isinstance(d, list) else d) == "*":
                        is_assumed = True
                new_type = CppArrayType(
                    element_type=elem,
                    extents=ext_strs,
                    lower_bounds=lb_strs,
                    is_assumed_size=is_assumed,
                )
            elif dims and new_type is None:
                # Bare DIMENSION: type unknown — leave unset.
                # SymbolCollectorPass + ImplicitResolverPass + DeclResolutionPass
                # will assign the correct implicit type and wrap in CppArrayType.
                pass

            # ── Merge with existing declaration ──
            existing = declared.get(vname)
            if existing is None:
                declared[vname] = new_type
            elif new_type is not None:
                # Variable already declared — merge info
                # Prefer the version with explicit type (not bare DIMENSION)
                if not has_explicit_type and isinstance(new_type, CppArrayType):
                    # This is a bare DIMENSION: wrap existing type in array if not already
                    if not isinstance(existing, CppArrayType) and dims:
                        def _dim_info(d):
                            if isinstance(d, list):
                                extent = "0" if d[-1] in (":", "*") else str(d[-1])
                                lb = str(d[0]) if len(d) >= 2 else "1"
                                is_assumed_dim = d[-1] == "*"
                            else:
                                extent = "0" if str(d) in (":", "*") else str(d)
                                lb = "1"
                                is_assumed_dim = str(d) == "*"
                            return extent.lower(), lb, is_assumed_dim
                        ext_info = [_dim_info(d) for d in dims]
                        declared[vname] = CppArrayType(
                            element_type=existing,
                            extents=[ei[0] for ei in ext_info],
                            lower_bounds=[ei[1] for ei in ext_info],
                            is_assumed_size=any(ei[2] for ei in ext_info),
                        )
                elif has_explicit_type and isinstance(existing, CppArrayType) and not dims:
                    # Existing has array but new decl is scalar — keep the array type
                    pass  # don't overwrite
                elif has_explicit_type:
                    # New declaration has more specific type info — use it
                    declared[vname] = new_type
            # ── Lowercase extents for case-insensitive Fortran ──
            existing = declared.get(vname)
            if existing and isinstance(existing, CppArrayType):
                existing.extents = [e.lower() if isinstance(e, str) else e for e in existing.extents]
                # else: both are bare DIMENSION, keep existing

    # ═════════════════════════════════════════════════════════════
    # Derived type / STRUCTURE collection
    # ═════════════════════════════════════════════════════════════

    def _collect_struct_defs(self, unit: dict, flags: TypeMappingFlags) -> List[CppStructDef]:
        """Scan a unit for TYPE / STRUCTURE declarations and produce CppStructDef nodes."""
        result = []
        for stmt in unit.get("body", []):
            if not isinstance(stmt, dict):
                continue
            tt = stmt.get("__type__", "")
            if tt not in ("TypeDeclaration", "StructureDeclaration"):
                continue
            name = stmt.get("name", "").lower()
            if not name:
                continue
            members = []
            for m in stmt.get("members", []):
                if not isinstance(m, dict):
                    continue
                mname = m.get("name", "").lower()
                mtype = m.get("var_type", "INTEGER")
                mkind = m.get("kind", 0)
                mdims = m.get("dimension", [])
                minit = m.get("initial_value")
                is_pointer = m.get("is_pointer", False)

                # Pointer member with deferred-shape dimension: use ptr_array<T>
                if is_pointer and mdims:
                    ft = FortranType.from_decl(mtype, mkind, 0)
                    cpp_elem = fortran_to_cpp_type(ft, flags)
                    elem_name = type_to_string(cpp_elem)
                    ptr_type = CppNamedType(name=f"f2c::ptr_array<{elem_name}>")
                    members.append(CppStructMember(
                        name=mname,
                        type=ptr_type,
                        array_extents=[],
                        init=None,  # default-constructs to null
                    ))
                    continue

                ft = FortranType.from_decl(mtype, mkind, 0)
                cpp_ft = fortran_to_cpp_type(ft, flags)
                extents = []
                for d in mdims:
                    if isinstance(d, list) and len(d) >= 2:
                        lo, hi = d[0], d[-1]
                        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
                            extents.append(str(int(hi) - int(lo) + 1))
                    elif isinstance(d, list) and len(d) == 1:
                        extents.append(str(d[0]))
                    elif isinstance(d, (int, float)):
                        extents.append(str(int(d)))
                init_str = self._init_value_to_str(minit)
                members.append(CppStructMember(
                    name=mname,
                    type=cpp_ft,  # element type only; array_extents drives [N] syntax
                    array_extents=extents,
                    init=init_str,
                ))
            result.append(CppStructDef(name=name, members=members))
        for child in unit.get("contains", []):
            result.extend(self._collect_struct_defs(child, flags))
        return result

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
                return str(val).lower()  # True→true, False→false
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

    @staticmethod
    def _collect_interfaces(unit: dict, result: Dict[str, List[str]]):
        """Scan a unit for INTERFACE blocks and populate generic→specific map."""
        for stmt in unit.get("body", []):
            if not isinstance(stmt, dict):
                continue
            if stmt.get("__type__") != "InterfaceBlock":
                continue
            gen_name = stmt.get("name", "").lower()
            procs = [p.lower() for p in stmt.get("procedures", [])]
            if gen_name and procs:
                result[gen_name] = procs
        for child in unit.get("contains", []):
            TypeDeclPass._collect_interfaces(child, result)
