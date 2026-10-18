"""
BlockDataPass — extract BlockData DATA initialization information.

Populates ``ctx.blockdata_inits``: [{common_name, vars, inits}, ...]
Reads from ``ctx.hir_units`` (HIR) instead of the raw AST dict.

A single BLOCK DATA unit may declare several COMMON blocks; each COMMON
block is an independent storage unit, so each gets its own entry and the
DATA initializers are grouped by the COMMON block their target belongs to.

DATA targets may be EQUIVALENCE aliases of COMMON members (the standard
allows BLOCK DATA to initialize a variable that shares storage with a
COMMON member through EQUIVALENCE).  Such aliases are resolved back to the
COMMON member + subscript form here, so BlockDataGenPass emits the values
at the aliased storage location through the existing single emission path.
"""

from __future__ import annotations
import re
from typing import Callable, Dict, List, Optional, Any, Set

from src.passes.infrastructure import Pass, PassContext, PassResult
from src.hir.implicit import default_implicit_base
from src.hir.nodes import (
    HirUnit, HirUnitKind, HirDeclaration, HirDataStmt, HirSymbol,
)


class BlockDataPass(Pass):
    """Extract BlockData DATA initialization information."""

    name = "blockdata"
    description = "Extract BlockData DATA initialization info"
    input_type = dict
    output_type = dict
    requires: Set[str] = {"hir_units", "global_symbols", "equiv_groups"}
    produces: Set[str] = {"blockdata_inits"}

    def run(self, ctx: PassContext, input_data: dict) -> PassResult:
        blockdata_inits = []

        for hu in ctx.hir_units:
            if hu.kind != HirUnitKind.BLOCK_DATA:
                continue

            # The BLOCK DATA unit's OWN type declarations are authoritative for
            # the COMMON members it initializes (Fortran requires a BLOCK DATA
            # unit to declare the type of every DATA object).  Resolving via
            # ctx.global_symbols is fragile: each unit (including unnamed BLOCK
            # DATA) now has its own symbol scope (round-14 F3 — nameless units
            # get a synthetic _f2c_unnamed_unit_N scope), so resolving through
            # the unit map is the robust path.
            unit_types = self._unit_type_map(hu)

            # One group per COMMON block declared in this unit.  COMMON and
            # DATA statements may interleave in any order, so the groups are
            # built in a first pass and the DATA targets are routed to their
            # group by member name in a second pass.
            groups: List[dict] = []          # [{"common_name", "vars"}]
            var_to_group: Dict[str, int] = {}
            group_data_maps: List[Dict[str, Any]] = []
            group_type_maps: List[Dict[str, str]] = []

            for stmt in hu.body:
                if isinstance(stmt, HirDeclaration) and stmt.var_type == "COMMON":
                    gidx = len(groups)
                    common_vars = []
                    for sym in stmt.variables:
                        vname, vtype, vdims = self._member_info(sym, unit_types, ctx)
                        common_vars.append((vname, vtype, vdims))
                        var_to_group[vname] = gidx
                    groups.append({"common_name": stmt.common_name, "vars": common_vars})
                    group_data_maps.append({})
                    group_type_maps.append({})

            # DATA targets that alias a COMMON member through EQUIVALENCE are
            # legal in BLOCK DATA (F77 8.4: "The initial value ... of any
            # element of a common block may be supplied by a DATA statement
            # specifying a variable that has been associated with the element
            # by means of an EQUIVALENCE statement").  The alias is rewritten
            # to the owning member's ``name(subscript)`` form so the single
            # emission path below places the values at the aliased storage.
            # The EQUIVALENCE groups come from EquivAnalyzerPass's
            # authoritative ``ctx.equiv_groups`` (keyed per unit).
            equiv_groups = ctx.equiv_groups.get((hu.file_id, hu.name), [])
            dims_of = self._make_dims_resolver(hu, ctx)
            alias_map = self._equiv_alias_map(
                equiv_groups, set(var_to_group.keys()), dims_of)

            for stmt in hu.body:
                if isinstance(stmt, HirDataStmt):
                    self._collect_hir_data(
                        stmt, group_data_maps, var_to_group, alias_map,
                        group_type_maps, self._make_target_type_resolver(
                            unit_types, ctx))

            for gidx, group in enumerate(groups):
                data_inits = group_data_maps[gidx]
                if data_inits and group["common_name"]:
                    blockdata_inits.append({
                        "common_name": group["common_name"],
                        "unit_name": hu.name or "",
                        "file_id": hu.file_id,
                        "vars": group["vars"],
                        "inits": data_inits,
                        "target_types": group_type_maps[gidx],
                        "source_file": hu.source_file or "",
                    })

        ctx.blockdata_inits = blockdata_inits
        return PassResult.success(input_data)

    @staticmethod
    def _target_base(tname: str) -> str:
        """DATA target base name: 'kb(3)' → 'kb', 'ia' → 'ia'."""
        m = re.match(r'^(\w[\w]*)\s*\(', tname)
        return m.group(1).lower() if m else tname.lower()

    @classmethod
    def _equiv_alias_map(cls, groups: list,
                         member_names: Set[str],
                         dims_of: Callable[[str], Optional[list]]) -> Dict[str, tuple]:
        """Map EQUIVALENCE alias name → (COMMON member, flat base, alias dims).

        BLOCK DATA may initialize a variable that shares storage with a
        COMMON member through EQUIVALENCE (F77 8.4).  For each EQUIVALENCE
        group containing a COMMON member, the non-COMMON members are
        rewritten into the COMMON member's ``name(subscript)`` form so the
        single DATA emission path places the values at the aliased storage.

        Addressing follows the storage-association (anchor) model used by
        ``equiv_hir.py`` / ``common_lowering.py``: EQUIVALENCE aligns byte
        positions, not subscript counts — an alias array of any rank is
        legal as long as its declared extent fits inside the group.  The
        anchor is expressed in 1-based column-major flat elements: member
        ``m`` element ``(i1..in)`` sits at flat position
        ``flat_m(i1..in)``, and the EQUIVALENCE anchor equates the two
        members' anchored elements, so ``m`` element ``(i1..in)`` ≡ ``cm``
        flat element ``flat_cm(cm_idx) - flat_m(m_idx) + flat_m(i1..in)``.
        Member dimensions come from the unit's own declarations / global
        symbol table (the semantic authority).  Scalar members (no array
        indices) and members whose dimensions cannot be resolved are not
        routable and keep the previous (unrouted) behavior.
        """
        alias_map: Dict[str, tuple] = {}
        for group in groups:
            if len(group) < 2:
                continue
            for m in group:
                m_name = m["name"]
                if m_name in alias_map or m_name in member_names:
                    continue
                m_idx = cls._parse_indices(m)
                if m_idx is None:
                    # No subscript IS a scalar object — it has exactly one
                    # element, at flat position 1 (an EQUIVALENCE member is
                    # a designator, F2018 8.10.1, so ``equivalence (cb,
                    # ca(3))`` anchors cb's single element to ca(3)).  Only
                    # a NON-EMPTY, non-numeric subscript list is unroutable.
                    if m.get("indices"):
                        continue
                    m_dims: list = []
                    m_flat = 1
                else:
                    _md = dims_of(m_name)
                    if not _md:
                        continue
                    m_dims = _md
                    m_flat = cls._flat_indices(m_idx, m_dims)
                for cm in group:
                    cm_name = cm["name"]
                    if cm_name == m_name or cm_name not in member_names:
                        continue
                    cm_idx = cls._parse_indices(cm)
                    if not cm_idx:
                        continue
                    cm_dims = dims_of(cm_name)
                    if not cm_dims:
                        continue
                    # m element 1 ≡ cm flat element (cm_flat - m_flat + 1).
                    cm_flat = cls._flat_indices(cm_idx, cm_dims)
                    base = cm_flat - m_flat + 1
                    if base >= 1:
                        alias_map[m_name] = (cm_name, base, m_dims)
                        break
        return alias_map

    @staticmethod
    def _parse_indices(member: dict) -> Optional[list]:
        """Array indices of an EQUIVALENCE group member as ints.

        Returns ``None`` for a scalar member or any non-numeric index
        (not routable through the flat-element anchor model).
        """
        indices = member.get("indices", [])
        parsed = []
        for idx in indices:
            if isinstance(idx, int):
                parsed.append(idx)
            elif isinstance(idx, str) and idx.strip().lstrip('-').isdigit():
                parsed.append(int(idx.strip()))
            else:
                return None
        return parsed or None

    @staticmethod
    def _flat_indices(indices: list, dims: list) -> int:
        """1-based column-major flat element index of ``(i1..in)``.

        First (leftmost) subscript varies fastest, matching Fortran
        storage order; missing/excess dimensions degrade to a single
        element so the anchor stays conservative.
        """
        flat = 1
        stride = 1
        for k in range(len(indices)):
            if k < len(dims):
                lo, hi = dims[k]
            else:
                lo, hi = 1, 1
            extent = int(hi) - int(lo) + 1
            if extent < 1:
                extent = 1
            flat += (int(indices[k]) - int(lo)) * stride
            stride *= extent
        return flat

    @staticmethod
    def _make_dims_resolver(hu: HirUnit,
                            ctx: PassContext) -> Callable[[str], Optional[list]]:
        """Build ``name → [(lo, hi), ...]`` from the unit's own declarations,
        falling back to the global symbol table (the semantic authority for
        array dimensions)."""
        from src.hir.nodes import HirDeclaration
        dims_map = {}

        def _dims_of_sym(sym: HirSymbol) -> Optional[list]:
            if not getattr(sym, 'dimensions', None):
                return None
            return [(d.lower if d.lower is not None else 1,
                     d.upper if d.upper is not None else (d.lower or 1))
                    for d in sym.dimensions]

        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration) or stmt.is_meta:
                continue
            for sym in stmt.variables:
                vname = sym.name.lower()
                if vname and vname not in dims_map:
                    dims = _dims_of_sym(sym)
                    if dims:
                        dims_map[vname] = dims

        def dims_of(name: str) -> Optional[list]:
            if name in dims_map:
                return dims_map[name]
            gs = ctx.global_symbols.get(name)
            return _dims_of_sym(gs) if gs is not None else None

        return dims_of

    @classmethod
    def _route_target(cls, tname: str, var_to_group: Dict[str, int],
                      alias_map: Dict[str, tuple]) -> tuple:
        """Route a DATA target to its COMMON group, rewriting aliases.

        Returns ``(gidx, target_name)``; ``gidx`` is None when the target
        belongs to no COMMON group (kept silent, as before).
        """
        base = cls._target_base(tname)
        gidx = var_to_group.get(base)
        if gidx is not None:
            return gidx, tname
        entry = alias_map.get(base)
        if entry is None:
            return None, tname
        cm_name, cm_base, m_dims = entry
        gidx = var_to_group.get(cm_name)
        if gidx is None:
            return None, tname
        return gidx, cls._alias_target(tname, cm_name, cm_base, m_dims)

    @staticmethod
    def _alias_target(tname: str, cm_name: str, cm_base: int, m_dims: list) -> str:
        """Rewrite a DATA target to its COMMON member subscript form.

        ``e1`` → ``e(5)`` and ``e1(3)`` → ``e(7)`` when ``e1(1)`` ≡ ``e(5)``.
        Multi-dim targets are linearized through the alias's own column-
        major flat index, e.g. ``a(2,1)`` → ``e(2)`` when ``a(1,1)`` ≡
        ``e(1)`` and ``a`` is 7×2.  Non-numeric targets are returned
        unchanged.
        """
        m = re.match(r'^(\w[\w]*)\s*(?:\((.*)\))?\s*$', tname)
        if not m:
            return tname
        idx_expr = m.group(2)
        if not idx_expr:
            return f"{cm_name}({cm_base})"
        idxs = [part.strip() for part in idx_expr.split(',')]
        if all(p.lstrip('-').isdigit() for p in idxs):
            flat_t = BlockDataPass._flat_indices(
                [int(p) for p in idxs], m_dims)
            return f"{cm_name}({flat_t + cm_base - 1})"
        return tname

    def _member_info(self, sym: HirSymbol, unit_types: Dict[str, str],
                     ctx: PassContext) -> tuple:
        """Resolve (name, fortran_type, dims) for one COMMON member.

        Prefers the unit's own declaration, then falls back to the
        (scope-fragile) global symbol lookup.
        """
        vname = sym.name.lower()
        # No declared type: fall to the F77 default implicit rule for the
        # name's first letter (I-N → INTEGER, else REAL) — the same authority
        # common_layout uses.  A hardcoded "INTEGER" mislabels every
        # untyped member whose name starts outside I-N (audit round-18 F-5).
        vtype = sym.fortran_type or default_implicit_base(vname)
        global_sym = None
        if vname in unit_types:
            vtype = unit_types[vname]
        else:
            global_sym = ctx.global_symbols.get(vname)
            if global_sym and global_sym.fortran_type:
                # Meta declarations carry fortran_type=""
                # (ast_to_hir) — only genuine types reach here.
                vtype = global_sym.fortran_type
        # Augment CHARACTER type with length from cpp_type
        if vtype == "CHARACTER" and hasattr(sym, 'cpp_type') and sym.cpp_type:
            ct = sym.cpp_type
            if hasattr(ct, 'element_type'):
                ct = ct.element_type
            if hasattr(ct, 'length') and ct.length > 1:
                vtype = f"CHARACTER*{ct.length}"
            elif global_sym is not None and hasattr(global_sym, 'cpp_type') and global_sym.cpp_type:
                gct = global_sym.cpp_type
                if hasattr(gct, 'element_type'):
                    gct = gct.element_type
                if hasattr(gct, 'length') and gct.length > 1:
                    vtype = f"CHARACTER*{gct.length}"
        vdims = []
        for d in sym.dimensions:
            lo = d.lower if d.lower is not None else 1
            ub = d.upper if d.upper is not None else 0
            if d.dim_expr:
                ub = 0
            vdims.append([lo, ub])
        return vname, vtype, vdims

    @classmethod
    def _unit_type_map(cls, hu: HirUnit) -> Dict[str, str]:
        """Map member name → effective Fortran type string from the unit's
        own type declarations (non-COMMON statements in the body)."""
        from src.cpp_ir.cpp_types import CppStringType, CppArrayType
        type_map: Dict[str, str] = {}
        for stmt in hu.body:
            if not isinstance(stmt, HirDeclaration):
                continue
            # Meta statements (PARAMETER/COMMON/DIMENSION/SAVE/EXTERNAL/
            # NAMELIST/IMPLICIT) carry a keyword, not a Fortran type —
            # classified once at AST→HIR time (HirDeclaration.is_meta).
            if stmt.is_meta:
                continue
            vt = stmt.var_type.upper()
            for sym in stmt.variables:
                vname = sym.name.lower()
                if not vname:
                    continue
                if vt == "CHARACTER":
                    length = 0
                    ct = sym.cpp_type
                    if isinstance(ct, CppStringType):
                        length = ct.length
                    elif isinstance(ct, CppArrayType) and isinstance(ct.element_type, CppStringType):
                        length = ct.element_type.length
                    if length <= 0 and stmt.length and stmt.length > 0:
                        length = stmt.length
                    type_map[vname] = f"CHARACTER*{length}" if length > 1 else "CHARACTER"
                elif vt in ("INTEGER", "REAL", "COMPLEX", "LOGICAL") and stmt.kind:
                    type_map[vname] = f"{vt}*{stmt.kind}"
                else:
                    type_map[vname] = vt
        return type_map

    @classmethod
    def _make_target_type_resolver(cls, unit_types: Dict[str, str],
                                   ctx: PassContext) -> Callable[[str], Optional[str]]:
        """Build ``target → Fortran type`` resolver for DATA objects.

        The Fortran type of the DATA object itself is the semantic
        authority for the stored bit pattern (F77 8.4): BLOCK DATA may
        initialize a variable aliased to a COMMON member through
        EQUIVALENCE, and the value is stored as the DATA object's type —
        EQUIVALENCE is storage overlap without type conversion.  The
        unit's own type declarations win (a BLOCK DATA unit must declare
        the type of every DATA object), with the global symbol table as
        fallback.
        """
        def type_of_target(tname: str) -> Optional[str]:
            base = cls._target_base(tname)
            if base in unit_types:
                return unit_types[base]
            gs = ctx.global_symbols.get(base)
            if gs is not None and gs.fortran_type:
                return gs.fortran_type
            return None
        return type_of_target

    @classmethod
    def _collect_hir_data(cls, stmt: HirDataStmt, group_data_maps: List[Dict[str, Any]],
                          var_to_group: Dict[str, int],
                          alias_map: Dict[str, tuple],
                          group_type_maps: List[Dict[str, str]],
                          type_of_target: Callable[[str], Optional[str]]) -> None:
        """Extract DATA initializer pairs from a HIR DataStmt, routing each
        target to the COMMON group that owns it (by member base name,
        following EQUIVALENCE aliases to their owning COMMON member).

        Values are kept as HIR expression nodes (with ``lit_type``) so
        downstream passes can distinguish HOLLERITH from numeric literals.
        Array-valued initializers (a single target consuming multiple values,
        e.g. ``DATA A / 1, 2, 3 /``) are stored as value lists and expanded
        element-by-element by BlockDataGenPass.

        The DATA object's own Fortran type is recorded alongside the routed
        target (``target_types``): when a target is an EQUIVALENCE alias of
        a COMMON member, the emitted write must use the DATA object's type,
        not the member's, so the stored bit pattern matches Fortran.
        """
        def record(gidx: Optional[int], rtname: str, tname: str) -> None:
            if gidx is None:
                return
            ftype = type_of_target(tname)
            if ftype:
                group_type_maps[gidx][rtname] = ftype

        pairs = stmt.pairs
        if not pairs:
            return
        # Single target with multiple values: array init (DATA A /1,2,3/)
        if len(pairs) == 1 and pairs[0].array_values:
            p = pairs[0]
            tname = p.target.lower()
            gidx, rtname = cls._route_target(tname, var_to_group, alias_map)
            if gidx is not None:
                group_data_maps[gidx][rtname] = list(p.array_values)
                record(gidx, rtname, tname)
            return
        # Multiple pairs with the same target: combine as array init
        if len(pairs) > 1 and all(p.target == pairs[0].target for p in pairs):
            tname = pairs[0].target.lower()
            all_vals = []
            for p in pairs:
                if p.array_values:
                    all_vals.extend(list(p.array_values))
                elif p.value is not None:
                    all_vals.append(p.value)
            if all_vals:
                gidx, rtname = cls._route_target(tname, var_to_group, alias_map)
                if gidx is not None:
                    group_data_maps[gidx][rtname] = all_vals
                    record(gidx, rtname, tname)
        else:
            for p in pairs:
                tname = p.target.lower()
                gidx, rtname = cls._route_target(tname, var_to_group, alias_map)
                if gidx is None:
                    continue
                if p.array_values:
                    group_data_maps[gidx][rtname] = list(p.array_values)
                    record(gidx, rtname, tname)
                elif p.value is not None:
                    group_data_maps[gidx][rtname] = p.value
                    record(gidx, rtname, tname)
