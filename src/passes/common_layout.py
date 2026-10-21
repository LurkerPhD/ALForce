"""
CommonLayoutPass — Compute COMMON block byte offsets and member types.

Populates ``ctx.common_layouts`` with::

    {common_name_lower: {"cpp_name": str, "size": int, "members": [...]}}

Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.
"""

from __future__ import annotations
from typing import Any, Dict, List, Optional, Tuple, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.diagnostics import DiagnosticCollector, SourceLocation, E_CODEGEN_TYPE
from src.pipeline_utils import PipelineError
from src.type_mapping import (
    TypeMappingFlags, fortran_scalar_size, cpp_name_to_fortran_base,
)
from src.hir.implicit import default_implicit_base
from src.hir.nodes import HirDeclaration, HirSymbol, HirUnit
from src.hir import branch_scope
from src.symbol_table import ScopedSymbolTable


def _align_up(value: int, align: int) -> int:
    """*value* rounded up to the next multiple of *align*."""
    if align <= 1:
        return value
    return (value + align - 1) // align * align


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
        # The DERIVED-TYPE declarations this file's units define: a COMMON
        # member of a derived type takes its byte size from that type's own
        # declaration (see ``_derived_byte_size``).  Collected ONCE, from the
        # HIR, because this pass runs before TypeDeclPass publishes
        # ``ctx.struct_defs``.
        structures = self._collect_structures(ctx.hir_units)

        for hu in ctx.hir_units:
            self._scan_hir_unit(hu, layouts, flags, symbols, dc, structures)
        if symbols is not None:
            symbols.set_current_unit(None)

        ctx.common_layouts = layouts
        return PassResult.success(input_data, diagnostics=dc)

    def _scan_hir_unit(self, hu: HirUnit, layouts: Dict[str, dict],
                        flags: TypeMappingFlags, symbols: Optional[ScopedSymbolTable] = None,
                        dc: Optional[DiagnosticCollector] = None,
                        structures: Optional[Dict[str, Any]] = None) -> None:
        """Scan a HIR unit body for COMMON declarations."""
        # Resolve members against this unit's own scope so per-unit
        # DIMENSION/type declarations (kept in the scoped table) are
        # authoritative — no sidecar per-unit collection.
        if symbols is not None:
            symbols.set_current_unit(hu.name.lower(),
                file_id=hu.file_id or "")

        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration) \
                    or stmt.var_type != "COMMON":
                continue
            # A COMMON statement in a conditional branch this file's build does
            # not compile does not lay out the block: the block's members and
            # their byte offsets must come from the declaration the build
            # compiles, or the generated C++ binds the members at offsets the
            # native Fortran never uses (measured: ``#ifdef WANT_TWO / common
            # /blk/ pad, a / #else / common /blk/ a / #endif`` emitted an
            # 8-byte block with ``a`` at offset 4, while the build has ``a``
            # at 0 in a 4-byte block).  AGENTS.md's memory-layout invariant
            # makes this a correctness rule, not a preference.  See
            # src/hir/branch_scope.py.
            if not branch_scope.is_compiled(stmt):
                continue
            common_name = stmt.common_name
            from src.cpp_ir.emitter import emit_abi_func_name
            cpp_name = "__BLNK__" if not common_name else emit_abi_func_name(common_name)
            key = common_name.lower() if common_name else "_blank_"

            members = []
            offset = 0
            max_align = 1
            unresolvable = None
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                gs_sym = symbols.get(vname) if symbols else None
                try:
                    vtype, mdims, _, total_size, align = \
                        self._common_member_entry(
                            sym, gs_sym, flags, structures)
                except PipelineError as e:
                    # The member's byte size is not derivable: the Fortran
                    # type-string→size authority has no entry for it (a
                    # DERIVED-TYPE member — ``type t; sequence; integer :: a,b;
                    # end type`` in COMMON is the measured case).  The size IS
                    # decided somewhere — the C++ struct's layout, padding and
                    # alignment included — but that authority arrives five
                    # passes LATER (TypeDeclPass → ctx.struct_defs), and this
                    # analysis runs before it, so there is nothing here to read
                    # it from (``CppNamedType.size`` is 0 by design: a named
                    # type's size is the C++ compiler's answer).  Summing the
                    # members' sizes instead would be a PROXY for sizeof — it
                    # disagrees for any mixed-alignment struct, and a wrong
                    # COMMON size is a memory-layout bug (AGENTS.md invariant
                    # 3), not a diagnostic.  So: report it and publish NO
                    # layout for this block, so no consumer can bind members at
                    # offsets this analysis could not establish.  This used to
                    # escape as an exception out of the pass and out of the
                    # pipeline, so the file reported "Pipeline crashed" rather
                    # than a conversion error (gap_dg_cshift_nan_1).
                    unresolvable = (
                        f"cannot lay out COMMON /{common_name}/: no byte size "
                        f"for member '{vname}' of Fortran type "
                        f"'{sym.fortran_type or (gs_sym.fortran_type if gs_sym else '')}' "
                        f"(a derived type's size is its C++ struct layout, "
                        f"which this analysis cannot see) — {e}")
                    break
                # Each member starts on its type's natural alignment boundary
                # — the rule gfortran (and the other Fortran compilers that
                # do not follow g77 here) apply inside a COMMON block.  It is
                # what makes ``COMMON I, X, J, Y`` with INTEGER I/J and
                # REAL(8) X/Y bind X at byte 8 and J at 16 rather than
                # packing them back to back; packing them misplaces every
                # later member relative to the reference compiler
                # (gap_dg_common_align_2).  The block's own extent is then
                # rounded up to the strictest member alignment, which is also
                # how gfortran sizes the common symbol.
                offset = _align_up(offset, align)
                max_align = max(max_align, align)
                members.append({
                    "name": vname,
                    "fortran_type": vtype,
                    "offset": offset,
                    "size": total_size,
                    "dimensions": mdims,
                })
                offset += total_size

            if unresolvable is not None:
                if dc is not None:
                    # E040 → step6_transpile fails THIS file's conversion
                    # (a codegen-level type failure means its .cpp cannot be
                    # valid), while other files in the batch keep their own
                    # independence.
                    dc.error(E_CODEGEN_TYPE, unresolvable,
                             SourceLocation(file=getattr(hu, 'source_file', '')
                                            or ''))
                continue

            self._merge_common_layout(
                layouts, key, cpp_name, _align_up(offset, max_align),
                members, hu, dc)

        for child in getattr(hu, 'contains', []):
            self._scan_hir_unit(child, layouts, flags, symbols, dc, structures)

    def _common_member_entry(self, sym: HirSymbol, gs_sym: Optional[HirSymbol],
                             flags: TypeMappingFlags,
                             structures: Optional[Dict[str, Any]] = None
                             ) -> Tuple[str, List[Any], int, int, int]:
        """A COMMON member's (type, dims, elem_size, total_size, alignment)."""
        vname = sym.name.lower()
        vtype, mdims = self._resolve_common_member(vname, sym, gs_sym, flags)
        if vtype.upper().startswith("TYPE("):
            # A DERIVED-TYPE member: its size is the byte layout of the type
            # the unit itself declares (Fortran requires a type in COMMON to
            # be a SEQUENCE type, whose layout is the storage sequence of its
            # components with the alignment each component's own type
            # requires — the same layout the C++ struct we emit has).  The
            # size is computed from that declaration rather than summed here
            # or guessed, and a type this analysis cannot lay out keeps the
            # loud refusal below.
            _dsize = self._derived_byte_size(
                vtype[5:-1].strip(), structures or {}, flags)
            if _dsize is None:
                raise PipelineError(
                    f"no byte size for Fortran base '{vtype.upper()}' "
                    f"(the derived type's own components include a type or a "
                    f"bound this analysis cannot lay out)")
            total = _dsize
            for d in mdims:
                if isinstance(d, list) and len(d) >= 2 \
                        and isinstance(d[0], (int, float)) \
                        and isinstance(d[-1], (int, float)):
                    total *= (int(d[-1]) - int(d[0]) + 1)
                elif isinstance(d, list) and len(d) == 1 \
                        and isinstance(d[0], (int, float)):
                    # ``DIMENSION(4)`` — a one-element bound list is the
                    # extent itself (the form ``_component_layout`` reads for
                    # a member's own dimension).
                    total *= int(d[0])
                elif isinstance(d, (int, float)):
                    total *= int(d)
                else:
                    raise PipelineError(
                        f"no byte size for Fortran base '{vtype.upper()}' "
                        f"(a member array bound is not a literal)")
            return vtype, mdims, _dsize, total, \
                self._common_elem_alignment(vtype, _dsize, structures, flags)
        # The element size's SINGLE authority is the member's resolved C++
        # type (produced by type_mapping — f2c_c16 is 16 bytes, an i8 is
        # 8, etc.), NOT a hand-maintained Fortran-string→byte table.  A
        # COMMON member is always a scalar-or-array of a fundamental type, so
        # the fundamental's .size is authoritative; the character-length
        # fallback keeps CHARACTER*N members correct.  (Audit round 12 F7 /
        # round 13 R13-D5: the old _fort_type_size fallback was a DUPLICATE
        # that drifted — it missed DOUBLE COMPLEX, sizing a two-member block
        # 8 bytes when the runtime binder strides 16.  Deleted; the fallback
        # now delegates to type_mapping.fortran_scalar_size, the single
        # Fortran-string→byte-size authority.)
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
            # type_mapping.fortran_scalar_size is the single authority for
            # Fortran type string → byte size (deleted the local duplicate
            # table that used to live here as _fort_type_size).
            elem_size = fortran_scalar_size(vtype, flags)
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
        return vtype, mdims, elem_size, total_size, \
            self._common_elem_alignment(vtype, elem_size, structures, flags)

    def _common_elem_alignment(self, vtype: str, elem_size: int,
                               structures: Optional[Dict[str, Any]],
                               flags: TypeMappingFlags) -> int:
        """Natural alignment of a COMMON member's element type.

        THE rule a Fortran compiler applies when placing a COMMON member:
        INTEGER/LOGICAL/REAL of width N align on N, a COMPLEX(k) aligns on
        its REAL component's width (``COMPLEX*16`` is two REAL(8)s, so 8 —
        NOT its 16-byte size), CHARACTER aligns on 1, and a derived type on
        its strictest component's alignment.  Measured against gfortran for
        every branch (``REAL(16)``→16, ``COMPLEX(16)``→32 bytes aligned 8,
        ``LOGICAL(1)``→1, ``LOGICAL(8)``→8).
        """
        vt = (vtype or "").upper().strip()
        if vt.startswith("TYPE(") and vt.endswith(")"):
            align = self._derived_alignment(
                vt[5:-1].strip(), structures or {}, flags, set())
            return align if align and align > 0 else 1
        if vt.startswith("CHARACTER"):
            return 1
        if vt.startswith("COMPLEX") or vt.startswith("DOUBLE COMPLEX"):
            # COMPLEX(K) holds two REAL(K): its alignment is the REAL width,
            # i.e. half the complex object's byte size.
            return max(1, elem_size // 2)
        return max(1, elem_size)

    @staticmethod
    def _collect_structures(units: List[HirUnit]) -> Dict[str, Any]:
        """``{type_name_lower: HirStructureDef}`` for every type this run sees.

        The COMMON layout needs a derived type's byte size, and it runs before
        the pass that publishes the C++ struct definitions — so it reads the
        type DECLARATION itself, the HIR structure definition, which every
        unit of the run carries (a CONTAINS child has none of its own, hence
        the recursion).  A later definition of one name wins, which is the
        order every other name-keyed consumer of the type table uses.
        """
        from src.hir.nodes import HirStructureDef
        out: Dict[str, Any] = {}

        def _walk(hu: HirUnit) -> None:
            for stmt in hu.body:
                if isinstance(stmt, HirStructureDef) and stmt.name:
                    out[stmt.name.lower()] = stmt
            for child in getattr(hu, 'contains', []) or []:
                _walk(child)

        for hu in units:
            _walk(hu)
        return out

    def _derived_byte_size(self, type_name: str,
                           structures: Dict[str, Any],
                           flags: TypeMappingFlags,
                           seen: Optional[Set[str]] = None
                           ) -> Optional[int]:
        """Byte size of a derived type's storage sequence, or None.

        Fortran requires a type used in COMMON to be a SEQUENCE type, whose
        layout is its components' storage sequence — each component placed at
        the next offset aligned for its own type, and the whole rounded up to
        the strictest component alignment (the same rules a C++ struct
        follows, which is why the emitted struct and this calculator agree).
        Sizes and alignments come from ``type_mapping`` for every intrinsic
        component, and recurse for a nested derived-type component; a bound
        that is not a literal, or a cycle, answers None so the caller keeps
        its loud refusal rather than publishing a guessed layout.
        """
        key = (type_name or "").lower()
        _seen = set() if seen is None else seen
        if not key or key in _seen:
            return None
        _seen = _seen | {key}
        struct = structures.get(key)
        if struct is None:
            return None
        offset = 0
        max_align = 1
        for m in struct.members:
            laid = self._component_layout(m, structures, flags, _seen)
            if laid is None:
                return None
            size, align = laid
            offset = _align_up(offset, align)
            offset += size
            max_align = max(max_align, align)
        return _align_up(offset, max_align)

    def _component_layout(self, member: Any, structures: Dict[str, Any],
                          flags: TypeMappingFlags, seen: Set[str]
                          ) -> Optional[Tuple[int, int]]:
        """``(size, alignment)`` of one component, array shape included."""
        vtype = (getattr(member, 'var_type', '') or '').upper()
        if vtype.startswith("TYPE(") and vtype.endswith(")"):
            size = self._derived_byte_size(vtype[5:-1].strip(), structures,
                                           flags, seen)
            if size is None:
                return None
            # The type's alignment is its strictest component's; recompute it
            # by laying the type out again — kept in one place below.
            align = self._derived_alignment(vtype[5:-1].strip(), structures,
                                            flags, seen)
            if align is None:
                return None
        else:
            from src.ast_nodes import FortranType
            from src.cpp_ir.cpp_types import CppStringType
            from src.type_mapping import fortran_to_cpp_type
            ft = FortranType.from_decl(
                vtype, int(getattr(member, 'kind', 0) or 0),
                int(getattr(member, 'char_len', 0) or 0))
            cpp = fortran_to_cpp_type(ft, flags)
            if isinstance(cpp, CppStringType):
                length = cpp.length if cpp.length > 0 else 1
                size, align = length, 1
            else:
                size = int(getattr(cpp, 'size', 0) or 0)
                align = size
            if size <= 0:
                return None
        count = 1
        for d in (getattr(member, 'dimension', None) or []):
            if isinstance(d, list) and len(d) >= 2:
                lo, hi = d[0], d[-1]
                if isinstance(lo, dict):
                    lo = lo.get('value', lo)
                if isinstance(hi, dict):
                    hi = hi.get('value', hi)
                if not isinstance(lo, (int, float)) \
                        or not isinstance(hi, (int, float)):
                    return None
                count *= int(hi) - int(lo) + 1
            elif isinstance(d, list) and len(d) == 1 \
                    and isinstance(d[0], (int, float)):
                count *= int(d[0])
            elif isinstance(d, (int, float)):
                count *= int(d)
            else:
                return None
        return size * count, align

    def _derived_alignment(self, type_name: str, structures: Dict[str, Any],
                           flags: TypeMappingFlags,
                           seen: Set[str]) -> Optional[int]:
        """Strictest component alignment of a derived type, or None."""
        struct = structures.get((type_name or "").lower())
        if struct is None:
            return None
        align = 1
        for m in struct.members:
            laid = self._component_layout(m, structures, flags, seen)
            if laid is None:
                return None
            align = max(align, laid[1])
        return align

    def _merge_common_layout(self, layouts: Dict[str, dict], key: str,
                             cpp_name: str, offset: int, members: List[dict],
                             hu: HirUnit, dc: Optional[DiagnosticCollector]) -> None:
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
                                gs_sym: Optional[HirSymbol],
                                flags: TypeMappingFlags) -> Tuple[str, List[Any]]:
        """Resolve Fortran type string and dimension list for a COMMON member.

        Returns (vtype, mdims) following the same priority chain as
        the original raw-AST version but reading from HIR symbols.
        """
        vtype = self._common_member_vtype(gs_sym, vname)
        vtype = self._common_member_kind_encoded(gs_sym, vtype, flags)
        mdims = self._common_member_dims(gs_sym, sym)
        return vtype, mdims

    @staticmethod
    def _common_member_vtype(gs_sym: Optional[HirSymbol], vname: str) -> str:
        """Resolve a COMMON member's Fortran type string from the symbol.

        With no explicit ``fortran_type`` on the symbol, the member's
        lowered C++ type is reversed through
        ``type_mapping.cpp_name_to_fortran_base`` — the single authority
        (audit round 17 F-5; the local table this replaced drifted, e.g.
        ending with a last-resort ``return 'INTEGER'`` that mislabelled
        every unlisted REAL kind and named COMPLEX*16 "COMPLEX").  An
        unknown C++ type falls through to the variable's implicit rule.
        """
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
            # A NAME-carrying type is what the reverse authority takes —
            # ``CppFundamentalType`` (f2c_r4, f2c_l1, char ...),
            # ``CppNamedType`` (derived types) and ``CppTemplateType`` all
            # declare a ``name`` field; ``CppArrayType``/``CppStringType``
            # (already handled above) do not.  The attribute is tested rather
            # than the classes enumerated: a name outside the authority's
            # vocabulary must return "" here and fall through to the
            # variable's implicit rule, which is exactly what the two calls
            # below do.  ``ct`` is narrowed to ``CppType`` by the checker, so
            # that is what the getattr is attributed to.
            name = getattr(ct, 'name', '')
            if name:
                base = cpp_name_to_fortran_base(name)
                if base:
                    return base
            return default_implicit_base(vname) if vname else 'REAL'
        return default_implicit_base(vname) if vname else 'REAL'

    @staticmethod
    def _common_member_kind_encoded(gs_sym: Optional[HirSymbol], vtype: str,
                                    flags: TypeMappingFlags) -> str:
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
    def _common_member_dims(gs_sym: Optional[HirSymbol], sym: HirSymbol) -> List[Any]:
        """Resolve a COMMON member's dimensions (unit declaration wins).

        Each entry is the bound list of one dimension: ``[lower, upper]``,
        ``[upper]``, ``[lower]`` or ``[dim_expr]``, with an empty list for a
        fully unknown bound.  A dimension can therefore contribute zero, one
        or two entries — never a uniformly-shaped pair.
        """
        gs_dims = (gs_sym.dimensions if gs_sym and gs_sym.is_array
                   and gs_sym.dimensions else [])
        sym_dims = sym.dimensions if sym.is_array else []
        mdims: List[List[Any]] = []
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
