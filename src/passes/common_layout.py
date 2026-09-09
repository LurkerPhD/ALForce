"""
CommonLayoutPass — Compute COMMON block byte offsets and member types.

Populates ``ctx.common_layouts`` with::

    {common_name_lower: {"cpp_name": str, "size": int, "members": [...]}}

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Dict, Tuple, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector
from src.type_mapping import TypeMappingFlags, double_precision_size
from src.hir.implicit import default_implicit_base
from src.hir.nodes import HirDeclaration, HirSymbol


class CommonLayoutPass(Pass):
    """Compute COMMON block byte offsets from body declarations."""

    name = "common-layout"
    description = "Compute COMMON block byte offsets and member types"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"global_symbols", "hir_units"}
    produces: Set[str] = {"common_layouts"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        layouts: Dict[str, dict] = {}
        dc = DiagnosticCollector()
        flags = TypeMappingFlags(int_width=ctx.int_width, real_width=ctx.real_width,
                                 compiler=ctx.fortran_compiler)
        symbols = ctx.global_symbols

        for hu in ctx.hir_units:
            self._scan_hir_unit(hu, layouts, flags, symbols, dc)
        if symbols is not None:
            symbols.set_current_unit(None)

        ctx.common_layouts = layouts
        return PassResult.success(input_data, diagnostics=dc)

    def _scan_hir_unit(self, hu, layouts: Dict[str, dict],
                        flags: TypeMappingFlags, symbols: dict = None,
                        dc: DiagnosticCollector = None) -> None:
        """Scan a HIR unit body for COMMON declarations."""
        # Resolve members against this unit's own scope so per-unit
        # DIMENSION/type declarations (kept in the scoped table) are
        # authoritative — no sidecar per-unit collection.
        if symbols is not None:
            symbols.set_current_unit(hu.name.lower())

        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration) \
                    or stmt.var_type != "COMMON":
                continue
            common_name = stmt.common_name
            from src.cpp_ir.emitter import emit_abi_func_name
            cpp_name = "__BLNK__" if not common_name else emit_abi_func_name(common_name)
            key = common_name.lower() if common_name else "_blank_"

            members = []
            offset = 0
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                gs_sym = symbols.get(vname) if symbols else None
                vtype, mdims, _, total_size = self._common_member_entry(
                    sym, gs_sym, flags)
                members.append({
                    "name": vname,
                    "fortran_type": vtype,
                    "offset": offset,
                    "size": total_size,
                    "dimensions": mdims,
                })
                offset += total_size

            self._merge_common_layout(
                layouts, key, cpp_name, offset, members, hu, dc)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, layouts, flags, symbols, dc)

    def _common_member_entry(self, sym, gs_sym, flags) -> tuple:
        """Compute a COMMON member's (type, dims, elem_size, total_size)."""
        vname = sym.name.lower()
        vtype, mdims = self._resolve_common_member(vname, sym, gs_sym, flags)
        # The element size's SINGLE authority is the member's resolved C++
        # type (produced by type_mapping — f2c_dcomplex is 16 bytes, an i8 is
        # 8, etc.), NOT a hand-maintained Fortran-string→byte table.  A
        # COMMON member is always a scalar-or-array of a fundamental type, so
        # the fundamental's .size is authoritative; the character-length
        # fallback keeps CHARACTER*N members correct.  (Audit round 12 F7 /
        # round 13 R13-D5: _fort_type_size was a DUPLICATE that drifted — it
        # missed DOUBLE COMPLEX, sizing a two-member block 8 bytes when the
        # runtime binder strides 16.)
        elem_size = None
        if gs_sym is not None:
            _ct = getattr(gs_sym, 'cpp_type', None)
            from src.cpp_ir.cpp_types import CppArrayType as _CArrT
            if isinstance(_ct, _CArrT):
                _ct = _ct.element_type
            if _ct is not None and hasattr(_ct, 'size') \
                    and getattr(_ct, 'size', None):
                elem_size = _ct.size
        if elem_size is None:
            elem_size = self._fort_type_size(vtype, flags)
        total_size = elem_size
        for d in mdims:
            if isinstance(d, list) and len(d) >= 2:
                lo, hi = d[0], d[-1]
                if isinstance(lo, (int, float)) \
                        and isinstance(hi, (int, float)):
                    total_size *= (int(hi) - int(lo) + 1)
            elif isinstance(d, list) and len(d) == 1 \
                    and isinstance(d[0], (int, float)):
                total_size *= int(d[0])
            elif isinstance(d, (int, float)):
                total_size *= int(d)
        return vtype, mdims, elem_size, total_size

    def _merge_common_layout(self, layouts, key, cpp_name, offset, members,
                             hu, dc) -> None:
        """Merge one COMMON statement's members into the per-block layout."""
        if key not in layouts:
            layouts[key] = {"cpp_name": cpp_name, "size": 0, "members": [],
                            "declaring_files": []}
        layouts[key]["size"] = max(layouts[key]["size"], offset)
        # Record every source file that declares this block: the per-file
        # ownership lowering needs (a unit with no COMMON must not emit
        # project-wide COMMON storage declarations).
        refs = layouts[key]["declaring_files"]
        fid = getattr(hu, 'file_id', '') or ''
        if fid and fid not in refs:
            refs.append(fid)
        existing_names = {m["name"] for m in layouts[key]["members"]}
        for m in members:
            if m["name"] not in existing_names:
                layouts[key]["members"].append(m)
            elif dc is not None:
                # Same member declared in another unit: storage association
                # requires type and size to agree.  First declaration wins;
                # diagnose a mismatch instead of silently picking one.
                prev = next((x for x in layouts[key]["members"]
                             if x["name"] == m["name"]), None)
                if prev is not None and (
                        prev.get("fortran_type") != m.get("fortran_type")
                        or prev.get("size") != m.get("size")):
                    dc.warning(
                        "W005",
                        f"COMMON /{key}/ member '{m['name']}' declared "
                        f"in unit '{hu.name}' with type "
                        f"{m.get('fortran_type')} size {m.get('size')}, "
                        f"but an earlier declaration used "
                        f"{prev.get('fortran_type')} size {prev.get('size')} "
                        f"— keeping the first declaration")

    def _resolve_common_member(self, vname: str, sym: HirSymbol,
                                gs_sym, flags: TypeMappingFlags) -> Tuple[str, list]:
        """Resolve Fortran type string and dimension list for a COMMON member.

        Returns (vtype, mdims) following the same priority chain as
        the original raw-AST version but reading from HIR symbols.
        """
        vtype = self._common_member_vtype(gs_sym, vname)
        vtype = self._common_member_kind_encoded(gs_sym, vtype, flags)
        mdims = self._common_member_dims(gs_sym, sym)
        return vtype, mdims

    @staticmethod
    def _common_member_vtype(gs_sym, vname) -> str:
        """Resolve a COMMON member's Fortran type string from the symbol."""
        from src.cpp_ir.cpp_types import CppStringType, CppArrayType
        if gs_sym and gs_sym.fortran_type:
            vtype = gs_sym.fortran_type
            if vtype == "CHARACTER":
                ct = gs_sym.cpp_type
                if isinstance(ct, CppStringType) and ct.length > 1:
                    vtype = f"CHARACTER*{ct.length}"
                elif isinstance(ct, CppArrayType) \
                        and isinstance(ct.element_type, CppStringType) \
                        and ct.element_type.length > 1:
                    vtype = f"CHARACTER*{ct.element_type.length}"
            return vtype
        if gs_sym and gs_sym.cpp_type:
            ct = gs_sym.cpp_type
            if isinstance(ct, CppArrayType):
                ct = ct.element_type
            if isinstance(ct, CppStringType):
                return f"CHARACTER*{ct.length}" if ct.length > 1 \
                    else "CHARACTER"
            if hasattr(ct, 'name') and ct and ct.name:
                cn = ct.name
                if cn in ('f2c_integer', 'f2c_i8', 'int', 'long'):
                    return 'INTEGER'
                if cn in ('f2c_real', 'float'):
                    return 'REAL'
                if cn in ('f2c_double', 'double'):
                    return 'DOUBLE PRECISION'
                if cn in ('f2c_logical', 'bool'):
                    return 'LOGICAL'
                if cn.startswith('f2c_complex') \
                        or cn in ('f2c_dcomplex', 'f2c_c32'):
                    return 'COMPLEX'
                if cn.startswith('char'):
                    return 'CHARACTER'
                return 'INTEGER'
            return default_implicit_base(vname) if vname else 'REAL'
        return default_implicit_base(vname) if vname else 'REAL'

    @staticmethod
    def _common_member_kind_encoded(gs_sym, vtype, flags) -> str:
        """Encode kind info from cpp_type into the Fortran type string."""
        if not (gs_sym and hasattr(gs_sym, 'cpp_type') and gs_sym.cpp_type):
            return vtype
        ct = gs_sym.cpp_type
        if hasattr(ct, 'element_type'):
            ct = ct.element_type
        if hasattr(ct, 'size') and hasattr(ct, 'name'):
            if vtype == "INTEGER" and ct.size != flags.int_width:
                return f"INTEGER*{ct.size}"
            if vtype == "REAL" and ct.size != flags.real_width:
                return f"REAL*{ct.size}"
        return vtype

    @staticmethod
    def _common_member_dims(gs_sym, sym) -> list:
        """Resolve a COMMON member's dimensions (unit declaration wins)."""
        gs_dims = (gs_sym.dimensions if gs_sym and gs_sym.is_array
                   and gs_sym.dimensions else [])
        sym_dims = sym.dimensions if sym.is_array else []
        mdims = []
        for d in (gs_dims or sym_dims):
            if d.lower is not None and d.upper is not None:
                mdims.append([d.lower, d.upper])
            elif d.upper is not None:
                mdims.append([d.upper])
            elif d.lower is not None:
                mdims.append([d.lower])
            elif getattr(d, 'dim_expr', ''):
                mdims.append([d.dim_expr])
            else:
                mdims.append([])
        return mdims

    @staticmethod
    def _fort_type_size(ftype: str, flags: TypeMappingFlags) -> int:
        import re
        if ftype in ("INTEGER",):
            return flags.int_width
        if ftype in ("REAL",):
            return flags.real_width
        if ftype in ("DOUBLE PRECISION", "DOUBLE"):
            return double_precision_size(flags)
        if ftype in ("COMPLEX",):
            return flags.real_width * 2
        if ftype in ("DOUBLE COMPLEX",):
            # 16 bytes (two f2c_dcomplex components of 8) — the same size
            # type_mapping._SIZE_MAP['DOUBLE COMPLEX'] carries.  Audit round
            # 12 F7: this arm was missing, so a two-DOUBLE-COMPLEX block was
            # sized 8 bytes and the runtime common binder (16-byte stride)
            # overflowed the block by 24 bytes.
            return 16
        if ftype in ("LOGICAL",):
            return flags.int_width
        if ftype == "CHARACTER":
            return 1
        if ftype.startswith("CHARACTER*"):
            m = re.search(r'\*(\d+)', ftype)
            if m:
                return int(m.group(1))
            return 1
        m = re.match(r'(INTEGER|REAL|COMPLEX|LOGICAL)\*(\d+)', ftype)
        if m:
            return int(m.group(2))
        return flags.int_width
