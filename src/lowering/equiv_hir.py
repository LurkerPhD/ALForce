"""
HIR EQUIVALENCE code generation: EQUIVALENCE groups → CppIR aliases.

Replaces ``src/lowering/equiv.py`` — eliminates dependency on old dict-AST
``expr.py``.  Uses ``expr_hir`` for expression lowering where needed.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Optional, Set, Tuple, Any
from src.cpp_ir.expressions import CppExpression
from src.hir.nodes import HirSymbol
from src.symbol_table import ScopedSymbolTable

from src.pipeline_utils import try_int as _try_int
from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppIf, CppExprStmt,
                              CppGlobalVar)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppStringType, CppArrayType,
                                  CppType, CppReferenceType, CppNamedType,
                                  CppTemplateType, CppPointerType, KIND_COMMON_REF)
from src.cpp_ir.expressions import (
    CppTemplateInstantiation, CppDeref, CppReinterpretCast,
    CppPtrAdd, CppVariableRef, CppDataRef, CppAddrOf, CppLiteral,
    CppFortranArrayRef, CppUnaryOp, CppBinaryOp, CppMemberAccess,
)
from src.abi.mangle import safe_ident
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.cpp_ir.transform import dedup_stmt_by_text
from src.type_mapping import fstring_type_name, ARR_TEMPLATE
from src.abi.names import F2C_INTEGER_CTOR, F2C_INTEGER_NAME

# EQUIVALENCE shared byte-buffer alignment: must satisfy every scalar type
# that can be reinterpret_cast into it (f2c_real 4B, f2c_r8 8B,
# f2c_c16 16B).  16 covers the widest fundamental type.
ALIGNAS_CHAR_BUF = 16


def is_equiv_buffer_name(name: str) -> bool:
    """True for a synthetic EQUIVALENCE storage buffer (``_f2c_equiv_*``).

    The buffer spelling is owned here (this module generates it — see
    ``_f2c_equiv_<root>`` at the buffer emission sites).  Consumers must
    call this helper instead of prefix-matching the name (铁律 6d) so the
    naming convention has a single authority.
    """
    return name.startswith("_f2c_equiv_")


def _prepare_equiv_groups(equiv_groups: List[list],
                          symtab: Optional[ScopedSymbolTable]
                          ) -> Tuple[List[list], Set[str], Set[str]]:
    """Reorder/sort EQUIVALENCE groups and compute alias metadata.

    Returns ``(groups, aliased_names, bridge_primaries)``.

    * Reorders each group so a COMMON-backed member becomes the primary.
    * Sorts COMMON-primary groups first (their memory anchors bridges).
    * Detects "bridge" variables (members of multiple groups) and marks
      the later group's primary as aliased.
    * Topologically sorts so a group whose primary is an alias elsewhere
      is emitted after the group that declares it.
    """
    _reorder_common_primary(equiv_groups, symtab)
    _sort_groups_by_primary(equiv_groups, symtab)
    aliased_names = _compute_aliased_names(equiv_groups)
    bridge_primaries = _detect_bridge_primaries(equiv_groups, aliased_names)
    _sort_groups_by_alias_dep(equiv_groups, aliased_names)
    # Recalculate aliased names after sorting, then re-add bridge primaries.
    aliased_names = _compute_aliased_names(equiv_groups)
    for _p in bridge_primaries:
        aliased_names.add(_p)

    # Bridge dependency sort: groups whose member aliases reference a bridge
    # primary (whose CppVarDecl was removed) must be emitted after the
    # "anchor" group that re-declares that primary — otherwise the generated
    # C++ references a variable before its declaration.  Inert for groups
    # without bridge dependencies (see _bridge_group_order).
    _order = _bridge_group_order(equiv_groups, bridge_primaries)
    if _order:
        equiv_groups = [equiv_groups[i] for i in _order]
    return equiv_groups, aliased_names, bridge_primaries


def _reorder_common_primary(equiv_groups: List[list],
                            symtab: Optional[ScopedSymbolTable]) -> None:
    """Reorder each group so a COMMON-backed member becomes the primary."""
    for gi, group in enumerate(equiv_groups):
        if len(group) < 2:
            continue
        common_primary_idx = -1
        for mi, member in enumerate(group):
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                msym = symtab.lookup(mname.lower()) if symtab else None
                if msym and msym.is_common:
                    common_primary_idx = mi
                    break
        if common_primary_idx > 0:
            equiv_groups[gi] = [group[common_primary_idx]] + [
                m for i, m in enumerate(group) if i != common_primary_idx
            ]


def _sort_groups_by_primary(equiv_groups: List[list],
                            symtab: Optional[ScopedSymbolTable]) -> None:
    """COMMON-primary groups come FIRST (their memory anchors bridges)."""
    equiv_groups.sort(key=lambda g: (
        1 if not (symtab and (
            (g[0] if isinstance(g[0], dict) else {}).get("name", "")
            and getattr(symtab.lookup(
                (g[0] if isinstance(g[0], dict) else {})
                .get("name", "").lower()),
                'is_common', False)))
        else 0,
    ))


def _compute_aliased_names(equiv_groups: List[list]) -> Set[str]:
    """Compute the set of aliased (non-primary) member names."""
    aliased_names = set()
    for group in equiv_groups:
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                aliased_names.add(mname.lower())
    return aliased_names


def _detect_bridge_primaries(equiv_groups: List[list],
                             aliased_names: Set[str]) -> Set[str]:
    """Detect bridge variables (members of multiple groups).

    When a bridge variable connects a COMMON-backed group with a local
    group, the local primary must share COMMON memory: mark it aliased so
    its CppVarDecl is removed (the bridge alias is emitted later).
    """
    bridge_primaries: set = set()
    member_to_first_group: Dict[str, int] = {}
    for gi, group in enumerate(equiv_groups):
        if len(group) < 2:
            continue
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if not mname:
                continue
            mlow = mname.lower()
            if mlow not in member_to_first_group:
                member_to_first_group[mlow] = gi
                continue
            pgi = member_to_first_group[mlow]
            if pgi == gi:
                continue
            # Skip false bridge: same primary in both groups.
            _prev_prim = (equiv_groups[pgi][0].get("name", "")
                          if isinstance(equiv_groups[pgi][0], dict)
                          else "").lower()
            _curr_prim = (group[0].get("name", "")
                          if isinstance(group[0], dict) else "").lower()
            if _prev_prim and _prev_prim == _curr_prim:
                continue
            # Member appears in multiple groups — bridge.  The group
            # processed first has the COMMON anchor.
            current_primary = group[0].get("name", "") \
                if isinstance(group[0], dict) else ""
            current_primary_low = current_primary.lower()
            if current_primary_low not in aliased_names:
                bridge_primaries.add(current_primary_low)
                aliased_names.add(current_primary_low)
    return bridge_primaries


def _sort_groups_by_alias_dep(equiv_groups: List[list],
                              aliased_names: Set[str]) -> None:
    """Groups whose primary is another group's alias emit after that group."""
    equiv_groups.sort(key=lambda g: (
        1 if (g[0].get("name", "").lower()
              if isinstance(g[0], dict) else "") in aliased_names else 0,
    ))


def _cpp_decl_name(fname: str, symtab: Optional[ScopedSymbolTable]) -> str:
    """Fortran name → C++ declaration name, read from the symbol table.

    DeclResolutionPass writes the resolved ``cpp_name`` (safe_ident plus the
    trailing ``_`` for Fortran intrinsic name collisions, e.g. COUNT →
    ``count_``) onto every HirSymbol — that is the single authority for the
    C++ spelling of a declared name.  Variable references (expr_hir) and
    COMMON bindings (common_hir) already read it; EQUIVALENCE aliases must do
    the same so the alias addresses the same identifier the declaration
    emits.  Falls back to ``safe_ident`` only for names that are not
    declared symbols (synthetic buffers such as ``_f2c_equiv_*``).
    """
    if fname and symtab:
        sym = symtab.lookup(fname.lower())
        if sym and sym.cpp_name:
            return sym.cpp_name
    # Match decl_hir/entry_hir/common_hir fallbacks: safe_ident over the
    # lowercased name, so synthetic names stay lowercase like declarations.
    return safe_ident(fname.lower())



def _elem_byte_size(t: Optional[CppType]) -> int:
    """Get element byte size from a CppType. Falls back to 4 if unknown.

    A CHARACTER type whose length is not statically known resolves to the
    RUNTIME's element width (``fstring_dyn`` always contributes one byte to
    the stride; the character payload itself is heap-allocated), never to the
    INTEGER-sized fallback.  ``CppStringType`` marks the unknown cases with a
    non-positive length: ``-1`` is the assumed-length marker
    (``CHARACTER(LEN=*)`` dummies, deferred-length results) and ``0`` is a
    length resolved at run time.  Both used to miss the ``> 0`` guard and drop
    through to ``4``, giving an alias stride four times the element width the
    other view used (round-20 audit, group C finding 5 — ASan-confirmed
    global-buffer-overflow).
    """
    if t is None:
        return 4
    if isinstance(t, CppArrayType):
        et = t.element_type
        return _elem_byte_size(et)
    if hasattr(t, 'size') and t.size and t.size > 0:
        return t.size
    if isinstance(t, CppStringType):
        return t.length if t.length > 0 else 1
    return 4


def _char_length(t: Optional[CppType], default: int = 0) -> int:
    """CHARACTER length of *t* (a ``CppStringType``), else *default*.

    The CHARACTER-group helpers below take their types straight from the
    declaration map — possibly absent — and used to probe
    ``hasattr(t, 'length')``.  Naming the accessor says which types carry a
    length rather than testing for the attribute (an array type does not).
    """
    return t.length if isinstance(t, CppStringType) else default


def _cpp_type_name(t: Optional[CppType]) -> str:
    """Get C++ type name from a CppType.

    Accepts ``None`` — an undeclared/unknown type falls back to the file's
    INTEGER name, which the body has always handled.
    """
    if t is None:
        return F2C_INTEGER_NAME
    if hasattr(t, 'name') and t.name:
        return t.name
    if isinstance(t, CppStringType):
        return fstring_type_name(t.length)
    if isinstance(t, CppArrayType) and isinstance(t.element_type, CppStringType):
        return fstring_type_name(t.element_type.length)
    if isinstance(t, CppArrayType) and hasattr(t.element_type, 'name'):
        return t.element_type.name
    if isinstance(t, CppArrayType):
        return "auto"
    return F2C_INTEGER_NAME


def _is_typed_equiv_type(cpp_name: str) -> bool:
    """Check if type can use a typed equivalence buffer (not char)."""
    return bool(cpp_name and "::" not in cpp_name and cpp_name != "auto")


def _equiv_primary_elem_name(prim_sym2: Optional[HirSymbol], fallback: str) -> str:
    """C++ element type name of the EQUIVALENCE primary variable.

    A subscripted primary is always an array, so its element type drives
    stride/byte math.  Falls back to *fallback* when the primary symbol
    has no usable array element type (defensive only — subscripts are
    constants per the standard).
    """
    if prim_sym2 and prim_sym2.cpp_type:
        pt = prim_sym2.cpp_type
        if isinstance(pt, CppArrayType) and hasattr(pt.element_type, 'length'):
            return fstring_type_name(pt.element_type.length)
        if isinstance(pt, CppArrayType) and hasattr(pt.element_type, 'name') and pt.element_type.name:
            return pt.element_type.name
    return fallback


def _expr_val(node: Any) -> str:
    """Extract a simple value from an equiv group index expression.

    Replaces the old ``lowering.expr.expr_str`` dependency.
    Equiv indices are simple (int literals or variable names), not complex expressions.
    """
    if node is None:
        return "1"
    if isinstance(node, (int, float)):
        return str(int(node))
    if isinstance(node, str):
        return node
    if isinstance(node, dict):
        if node.get("__type__") == "Literal":
            return str(node.get("value", "1"))
        if node.get("__type__") == "Identifier":
            return node.get("name", "1")
        return str(node.get("value", node.get("name", "1")))
    if hasattr(node, 'value'):
        return str(node.value)
    return str(node)


def _flat_equiv_pos(idx: Any,
                    extents: Optional[List[Any]] = None,
                    lower_bounds: Optional[List[Any]] = None
                    ) -> Optional[int]:
    """Flat column-major position of an EQUIVALENCE group member's subscript.

    ``idx`` is the group member's index list (``DT19X(1,1,5)`` → ``[1,1,5]``).
    With the primary's ``extents`` the position is ``1 + sum((i_k - lb_k) *
    prod(extents[:k]))``; without them only a 1-D subscript can be converted
    and a higher-rank one returns None so the caller keeps the runtime path
    rather than silently collapsing the offset to 0.

    Returns None when any index is not an integer constant (a variable
    subscript needs runtime addressing) or when the rank exceeds the extents
    we were given.
    """
    if idx is None:
        return 1
    if not isinstance(idx, (list, tuple)):
        idx = [idx]
    if not idx:
        return 1
    if len(idx) == 1:
        return _try_int(_expr_val(idx[0]))
    if extents is None or len(extents) < len(idx):
        return None
    pos = 1
    stride = 1
    lbs = lower_bounds or []
    for k, ix in enumerate(idx):
        iv = _try_int(_expr_val(ix))
        if iv is None:
            return None
        lb = 1
        if k < len(lbs):
            lbv = _try_int(_expr_val(lbs[k]))
            if lbv is not None:
                lb = lbv
        pos += (iv - lb) * stride
        ev = _try_int(extents[k])
        if ev is None:
            return None
        stride *= ev
    return pos


def _dim_to_str(d: Any, resolve_name: Optional[Callable[[str], str]] = None) -> str:
    """Convert a dimension spec to string. Handles HirDim and legacy formats.

    Parsed expression bounds (``HirDim.upper_expr``/``lower_expr``, e.g.
    ``A(6*2*N3DMAX)``) render through the shared ``src/hir/dim_expr.py``
    ``dim_bound_to_str`` — the same FORTRAN_INTRINSIC_TO_C mapping
    DeclResolutionPass/ParamTypeResolutionPass use, so intrinsic calls and
    symbolic names resolve exactly like DO-loop bounds.  ``resolve_name``
    maps a Fortran name to its C++ cpp_name (default: the lowercased name).
    """
    from src.hir.nodes import HirDim
    if isinstance(d, HirDim):
        if d.upper is not None:
            return str(d.upper)
        if d.upper_expr is not None:
            from src.hir.dim_expr import dim_bound_to_str
            _resolve = resolve_name or (lambda n: n)
            return dim_bound_to_str(d.upper_expr, _resolve) or "0"
        if d.lower is not None:
            return str(d.lower)
        if d.lower_expr is not None:
            from src.hir.dim_expr import dim_bound_to_str
            _resolve = resolve_name or (lambda n: n)
            return dim_bound_to_str(d.lower_expr, _resolve) or "0"
        if d.dim_expr:
            return d.dim_expr
        return "0"
    if isinstance(d, (int, float)):
        return str(int(d))
    if isinstance(d, list) and len(d) >= 2:
        lo, hi = d[0], d[-1]
        if isinstance(lo, (int, float)) and isinstance(hi, (int, float)):
            return str(int(hi) - int(lo) + 1)
        return str(hi)
    return str(d)


def _make_ref_decl(type_name: str, var_name: str,
                   addr_expr: CppExpression) -> CppVarDecl:
    """Create a C++ reference declaration: ``type& name = *reinterpret_cast<type*>(addr);``"""
    return CppVarDecl(
        name=var_name,
        type=CppReferenceType(pointee_type=CppFundamentalType(type_name, 0)),
        init_expr=CppDeref(inner=CppReinterpretCast(
            target_type=f"{type_name}*",
            inner=addr_expr)))


def _offset_str(offset_val: str, elem_sizeof: str) -> str:
    """Generate a byte offset expression, simplified to '0' for zero offset."""
    if _try_int(offset_val) == 0:
        return "0"
    return f"({offset_val}) * static_cast<int>(sizeof({elem_sizeof}))"


def _try_eval_dimensions(dimensions: List[Any]) -> Tuple[Optional[int], bool]:
    """Try to compute total element count from dimension HirDim list.
    Returns (total, is_symbolic) where total is int if all-numeric,
    or None if any dimension is a symbolic expression.
    """
    total = 1
    is_symbolic = False
    for d in dimensions:
        ds = _dim_to_str(d)
        dv = _try_int(ds)
        if dv is None:
            is_symbolic = True
        else:
            total *= dv
    if is_symbolic:
        return None, True
    return total, False


def _compute_extent_expr(dimensions: List[Any]) -> str:
    """Build a C++ expression string for product of all dimension extents.
    Returns expression like '6*(6*2*n3dmax)' for mixed numeric/symbolic dims."""
    parts = []
    for d in dimensions:
        ds = _dim_to_str(d)
        if _try_int(ds) is None:
            parts.append(f"({ds})")
        else:
            parts.append(ds)
    if len(parts) == 1:
        return parts[0]
    return " * ".join(parts)


def _linear_offset(indices: List[Any], dims: List[Any]) -> Optional[int]:
    """Compute linear (column-major) offset for Fortran 1-based indices.
    
    Both indices and dims are lists of int-compatible values.
    Returns int offset or None if computation fails.
    """
    if not indices or not dims:
        return 0
    offset = 0
    stride = 1
    for i in range(len(dims)):
        d = dims[i] if isinstance(dims[i], int) else _try_int(dims[i])
        if d is None:
            return None
        if i < len(indices):
            idx = _try_int(_expr_val(indices[i]))
            if idx is None:
                return None
            offset += (idx - 1) * stride
        stride *= d
    return offset


def _byte_in_var(member: Any, mtype: Optional[CppType],
                 symtab: Optional[ScopedSymbolTable] = None,
                 int_width: int = 4) -> int:
    """Byte offset of an EQUIVALENCE member's aligned byte within its own
    variable storage, accounting for array element indices and CHARACTER
    substring start.  Returns an int (0 if not statically computable).

    Example: ``s2(2)(3:3)`` → ``(2-1)*3 + (3-1) = 5`` for a 3-byte element.
    """
    if not isinstance(member, dict):
        return 0
    off = 0
    elem_sz = _elem_byte_size(mtype) or int_width
    idx = member.get("indices") or []
    if idx:
        lin = None
        name = member.get("name", "")
        if symtab and name:
            sym = symtab.lookup(name.lower())
            if sym and sym.is_array and sym.dimensions:
                dims = []
                ok = True
                for d in sym.dimensions:
                    ds = _dim_to_str(d)
                    dv = _try_int(ds)
                    if dv is None:
                        ok = False
                        break
                    dims.append(dv)
                if ok:
                    lin = _linear_offset(idx, dims)
        if lin is None:
            iv = _try_int(_expr_val(idx[0]))
            lin = (iv - 1) if iv is not None else 0
        off += lin * elem_sz
    ss = member.get("substr_start")
    if isinstance(ss, dict):
        sv = _try_int(ss.get("value", "1"))
        if sv is not None:
            off += sv - 1
    return off


def _bridge_group_order(equiv_groups: List[list],
                        bridge_primaries: Set[str]) -> List[int]:
    """Return a group-index permutation satisfying bridge-primary declaration deps.

    A bridge primary's CppVarDecl was removed (it becomes a reference alias);
    only the "anchor" group — the one whose member was already aliased by an
    earlier group and therefore knows the primary's storage base — re-declares
    it.  Groups whose member aliases reference that primary must be emitted
    AFTER the anchor group, or the generated C++ fails with "X was not
    declared".  Solved as a DAG over group indices with Kahn's algorithm;
    groups without dependencies keep their original order.

    Returns the full permutation; identity when there are no bridge deps.
    """
    if not bridge_primaries:
        return list(range(len(equiv_groups)))

    first_member_group, anchor_group = _bridge_anchor_groups(
        equiv_groups, bridge_primaries)
    deps = _bridge_dependencies(
        equiv_groups, anchor_group, first_member_group)

    remaining = set(range(len(equiv_groups)))
    order: List[int] = []
    while remaining:
        ready = sorted(i for i in remaining if not (deps[i] & remaining))
        if not ready:
            # Cyclic bridge chain: keep remaining groups in original order.
            order.extend(sorted(remaining))
            break
        order.extend(ready)
        remaining -= set(ready)
    return order


def _bridge_anchor_groups(equiv_groups: List[list], bridge_primaries: Set[str]
                          ) -> Tuple[Dict[str, int], Dict[str, int]]:
    """Compute member→first-group and bridge-primary→anchor-group maps.

    The anchor group is the bridge primary's group having a member whose
    alias was already emitted elsewhere (so its base feeds the offset math).
    """
    first_member_group: Dict[str, int] = {}
    for gi, g in enumerate(equiv_groups):
        for m in g[1:]:
            mn = m.get("name", "") if isinstance(m, dict) else ""
            if mn:
                first_member_group.setdefault(mn.lower(), gi)
    anchor_group: Dict[str, int] = {}  # bridge primary → anchor group index
    for gi, g in enumerate(equiv_groups):
        gp = g[0].get("name", "") if isinstance(g[0], dict) else ""
        gpl = gp.lower() if gp else ""
        if not gp or gpl not in bridge_primaries:
            continue
        for m in g[1:]:
            mn = m.get("name", "") if isinstance(m, dict) else ""
            if mn and first_member_group.get(mn.lower(), gi) != gi:
                anchor_group[gpl] = gi
                break
    return first_member_group, anchor_group


def _bridge_dependencies(equiv_groups: List[list], anchor_group: Dict[str, int],
                         first_member_group: Dict[str, int]) -> Dict[int, set]:
    """Group-index dependencies for bridge-primary declaration order."""
    deps: Dict[int, set] = {i: set() for i in range(len(equiv_groups))}
    for gi, g in enumerate(equiv_groups):
        gp = g[0].get("name", "") if isinstance(g[0], dict) else ""
        gpl = gp.lower() if gp else ""
        if gpl in anchor_group and anchor_group[gpl] != gi:
            # Member aliases reference the bridge primary's re-declaration,
            # which the anchor group emits.
            deps[gi].add(anchor_group[gpl])
        if anchor_group.get(gpl) == gi:
            # The anchor group derives the primary's base from members
            # already aliased by their first groups.
            for m in g[1:]:
                mn = m.get("name", "") if isinstance(m, dict) else ""
                if mn:
                    fg = first_member_group.get(mn.lower())
                    if fg is not None and fg != gi:
                        deps[gi].add(fg)
    return deps


def _sym_owns_memory(symtab: Optional[ScopedSymbolTable], name_low: str) -> bool:
    """Anchor policy: a variable owns memory as a COMMON member,
    dummy argument, SAVE/file-static variable, or scalar local.
    A local ARRAY does not own memory under this policy.
    """
    _s = symtab.lookup(name_low) if symtab else None
    if _s is None:
        return False
    if getattr(_s, 'is_common', False):
        return True
    if getattr(_s, 'is_dummy', False):
        return True
    if getattr(_s, 'is_save', False):
        return True
    if not getattr(_s, 'is_array', False):
        return True  # scalar local owns its own storage
    return False

def _primary_byte_extent(ptype: Optional[CppType]) -> int:
    """Byte extent of the primary type, or 0 when symbolic/unknown."""
    prim_extent = 1
    if isinstance(ptype, CppArrayType) and ptype.extents:
        for e in ptype.extents:
            ev = _try_int(e)
            if ev is None:
                return 0
            prim_extent *= ev
    elif isinstance(ptype, CppArrayType):
        return 0
    if prim_extent == 0:
        return 0
    return prim_extent * _elem_byte_size(ptype)

def _group_alias_overflows(group: List[Any], primary: Any, pidx: List[Any],
                           ptype: Optional[CppType], prim_byte_extent: int,
                           declared: Dict[str, CppType],
                           symtab: Optional[ScopedSymbolTable], int_width: int,
                           scalar_check: bool = True) -> bool:
    """Return True when a member array in *group* overflows primary storage.

    Also detects a scalar member whose type is wider than a scalar primary:
    EQUIVALENCE(REAL X, DOUBLE PRECISION DX) makes DX an 8-byte write over
    X's 4-byte storage, overrunning the adjacent variable unless the group
    is backed by a shared buffer (detgbs.f EQUIVALENCE(XMIN,DXMIN)).

    ``scalar_check=False`` restricts the scan to ARRAY members: a
    CHARACTER scalar primary whose different-length CHARACTER *scalar*
    members overflow is handled by the dedicated char-buffer path (see
    ``_detect_char_equiv_groups``), so only a CHARACTER *array* alias that
    outgrows the scalar's bytes (e.g. EQUIVALENCE (TEMP, T(1)) with
    CHARACTER*1 T(24)) routes the group into the component-buffer path.
    """
    prim_elem_size = _elem_byte_size(ptype)
    for member in group[1:]:
        mname = member.get("name", "") if isinstance(member, dict) else ""
        midx = member.get("indices", [])
        if not mname:
            continue
        mlow = mname.lower()
        msym = symtab.lookup(mlow) if symtab else None
        if not msym:
            continue
        # Scalar member wider than scalar primary → overruns primary storage.
        # Scalar members have no indices; do NOT require midx here (the
        # array-overflow path below still does).
        if not (msym.is_array and msym.dimensions):
            if not scalar_check:
                # CHARACTER-scalar mismatch groups belong to the char-buffer
                # path; only array aliases count as overflow here.
                continue
            # Only for scalar primaries: an array primary's extent covers all
            # members via the byte-offset logic below (and a scalar member of
            # an array primary cannot overflow its own element cell there).
            if not isinstance(ptype, CppArrayType):
                mtype = declared.get(mlow)
                member_sz = _elem_byte_size(mtype)
                if member_sz > prim_elem_size:
                    return True
            continue
        # Unindexed array members share the group's starting byte with the
        # primary, so their full byte extent must still fit inside the
        # primary's storage — e.g. EQUIVALENCE (CFMT, FMT) with
        # CHARACTER*1 CFMT(300) and INTEGER FMT(300): FMT spans 1200 bytes
        # over CFMT's 300-byte storage regardless of SAVE.  `_byte_in_var`
        # resolves a missing index to offset 0, and the index checks below
        # default missing indices to 1, so no midx gate is needed here.
        alias_total, is_symbolic = _try_eval_dimensions(msym.dimensions)
        _p0v = _try_int(_expr_val(pidx[0])) if pidx else 1
        _m0v = _try_int(_expr_val(midx[0])) if midx else 1
        if _p0v is None or _m0v is None:
            continue
        alias_type = declared.get(mlow)
        alias_elem_size = _elem_byte_size(alias_type)
        alias_byte_total = (alias_total * alias_elem_size) if alias_total is not None else 0
        _byte_off = (_byte_in_var(primary, ptype, symtab, int_width)
                     - _byte_in_var(member, alias_type, symtab, int_width))
        _overflow_detected = (alias_total is None
                              or (_byte_off + alias_byte_total > prim_byte_extent)
                              or _byte_off < 0)
        if _overflow_detected and (alias_total is None or alias_byte_total > 0):
            return True
    return False

def _common_anchored_names(equiv_groups: List[list],
                           symtab: Optional[ScopedSymbolTable]) -> Set[str]:
    """Transitive closure of EQUIVALENCE names anchored in COMMON storage.

    A variable anchored in COMMON storage shares the COMMON block's memory
    (gfortran marks every member of an EQUIVALENCE group in_common when any
    member is — its storage IS the COMMON storage).  The closure propagates
    through chains: (IELID,ECPT(1)) then (ECPT(71),DP(1)) anchors ECPT and
    DP in COMMON even though only IELID is a declared COMMON member.

    COMMON-anchored names must NEVER be buffer-redirected: the compiler
    extends the COMMON block to hold every alias, so the "alias larger than
    declared size" overflow test cannot fire for them.
    """
    _anchored: set = set()
    _changed = True
    while _changed:
        _changed = False
        for _group in equiv_groups:
            if len(_group) < 2:
                continue
            _names = {_gm.get("name", "").lower()
                      for _gm in _group if isinstance(_gm, dict)}
            _names.discard("")
            if not _names:
                continue
            _group_anchored = any(
                _nm in _anchored
                or (symtab is not None
                    and getattr(symtab.lookup(_nm), 'is_common', False))
                for _nm in _names)
            if not _group_anchored:
                continue
            for _nm in _names:
                if _nm not in _anchored:
                    _anchored.add(_nm)
                    _changed = True
    return _anchored


def _scan_buffer_overflow_redirects(equiv_groups: List[list],
                                    declared: Dict[str, CppType],
                                    symtab: Optional[ScopedSymbolTable],
                                    int_width: int,
                                    bridge_primaries: Set[str],
                                    aliased_names: Set[str],
                                    common_anchored: Set[str]) -> Set[str]:
    """Pre-scan: alias arrays larger than their primary get a shared buffer."""
    # Pre-scan: detect equiv groups where an alias array is larger than
    # the primary, requiring a shared buffer.  The primary must also
    # point into the buffer so DATA initialization writes to shared memory.
    # The primary may be an array (indexed or not) OR a scalar: a scalar
    # local owns only its own bytes, so a larger array alias (e.g.
    # EQUIVALENCE (A1, A(94))) must NOT bind its view to &a1 — the group
    # needs a shared buffer (anchor-storage overflow).  CHARACTER
    # primaries are excluded: different-length CHARACTER groups have their
    # own dedicated buffer path (char_equiv_groups / char_buf_info).
    _buffer_redirect_primaries: set = set()
    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0] if isinstance(group[0], dict) else {}
        pname = primary.get("name", "")
        pidx = primary.get("indices", [])
        plow = pname.lower()
        if not pname:
            continue
        psym = symtab.lookup(plow) if symtab else None
        if psym is None:
            continue
        if getattr(psym, 'is_common', False) or plow in common_anchored:
            # COMMON storage is compiler-extended to hold every alias;
            # anchored arrays never overflow into a local buffer.
            continue
        ptype = declared.get(plow)
        if isinstance(ptype, CppTemplateType) and ptype.kind == KIND_COMMON_REF:
            continue
        prim_byte_extent = _primary_byte_extent(ptype)
        if isinstance(ptype, CppStringType):
            # Different-length CHARACTER SCALAR groups are handled by the char
            # buffer path below (char_equiv_groups) — never double-bind them
            # into _chain_buffers.  But a CHARACTER ARRAY alias (fstring
            # elements, e.g. EQUIVALENCE (TEMP, T(1)) with CHARACTER*1
            # T(24)) overflows the scalar's bytes in a way the char path
            # cannot size: it only registers alias members that are
            # themselves CppStringType, so the alias would bind a view past
            # the 12-byte scalar storage.  Route such groups through the
            # component-buffer (overflow) path instead.
            if not _group_alias_overflows(
                    group, primary, pidx, ptype, prim_byte_extent,
                    declared, symtab, int_width, scalar_check=False):
                continue
            if plow not in bridge_primaries:
                _buffer_redirect_primaries.add(plow)
                aliased_names.add(plow)
            continue
        if prim_byte_extent == 0:
            continue
        if _group_alias_overflows(group, primary, pidx, ptype, prim_byte_extent,
                                  declared, symtab, int_width):
            # Skip buffer redirect & alias tracking for bridge primaries —
            # the bridge alias mechanism redirects them to the backing
            # primary's storage.
            if plow not in bridge_primaries:
                _buffer_redirect_primaries.add(plow)
                aliased_names.add(plow)
    return _buffer_redirect_primaries

def _build_equiv_no_anchor_components(equiv_groups: List[list]) -> Dict[str, Set[str]]:
    """Union-find all equiv members; return root -> {member, ...} components."""
    _uf_all: Dict[str, str] = {}
    for _group in equiv_groups:
        for _gm in _group:
            _gn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
            if _gn:
                _uf_all.setdefault(_gn, _gn)
    def _uf_find_all(x: str) -> str:
        while _uf_all[x] != x:
            _uf_all[x] = _uf_all[_uf_all[x]]
            x = _uf_all[x]
        return x
    def _uf_union_all(a: str, b: str) -> None:
        _ra, _rb = _uf_find_all(a), _uf_find_all(b)
        if _ra != _rb:
            _uf_all[_rb] = _ra
    for _group in equiv_groups:
        if len(_group) < 2:
            continue
        _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
        if _gp not in _uf_all:
            continue
        for _gm in _group[1:]:
            _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
            if _mn in _uf_all:
                _uf_union_all(_gp, _mn)
    _no_anchor_components: Dict[str, set] = {}
    for _v in sorted(_uf_all):
        _r = _uf_find_all(_v)
        _no_anchor_components.setdefault(_r, set()).add(_v)
    return _no_anchor_components

def _detect_no_anchor_components(equiv_groups: List[list],
                                 symtab: Optional[ScopedSymbolTable],
                                 _buffer_redirect_primaries: Set[str],
                                 aliased_names: Set[str],
                                 common_anchored: Set[str]) -> None:
    """Detect no-anchor equiv components (all-local-array groups) needing a buffer."""
    # ── No-anchor component detection ──
    # Anchor policy (single source of truth): a variable "owns" its memory
    # when it is a COMMON member (global storage), a dummy argument (caller
    # storage), a SAVE/file-static variable (hoisted storage), or a scalar
    # local (its own declaration is the storage).  A local ARRAY declared
    # in the unit does NOT own memory under this policy.
    # An EQUIVALENCE component whose members are ALL non-owning (pure local
    # arrays) has no anchor — it must allocate a shared byte buffer and bind
    # every member as a non-owning view into it.  This is the root-cause
    # generalization of the "alias bigger than primary" overflow rule: a
    # group of local arrays has no inherent storage owner, so a buffer is
    # the only correct carrier.
    _no_anchor_components = _build_equiv_no_anchor_components(equiv_groups)
    for _comp in _no_anchor_components.values():
        _any_owns = any(_sym_owns_memory(symtab, _m) or _m in common_anchored
                        for _m in _comp)
        if _any_owns:
            continue
        for _m in _comp:
            if _m not in _buffer_redirect_primaries:
                _buffer_redirect_primaries.add(_m)
                aliased_names.add(_m)

def _propagate_buffer_redirects(equiv_groups: List[list],
                                symtab: Optional[ScopedSymbolTable],
                                _buffer_redirect_primaries: Set[str],
                                aliased_names: Set[str],
                                common_anchored: Set[str]) -> None:
    """Propagate buffer redirect through bridge primaries."""
    # Propagate buffer redirect through bridge variables:
    # When a bridge variable (member of Group A, primary of Group B) needs
    # a buffer redirect, propagate to Group A's primary so the entire
    # transitive equivalence chain shares a single unified buffer.
    # Owning variables (COMMON / dummy / SAVE / scalar local) are anchors,
    # not buffer carriers — never redirect them into a buffer.
    _propagated_redirects: set = set()
    for _br_primary in list(_buffer_redirect_primaries):
        if _br_primary in _propagated_redirects:
            continue
        _propagated_redirects.add(_br_primary)
        for _group in equiv_groups:
            if len(_group) < 2:
                continue
            _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
            if not _gp or _gp == _br_primary:
                continue
            for _member in _group[1:]:
                _mn = _member.get("name", "").lower() if isinstance(_member, dict) else ""
                if _mn == _br_primary and _gp not in _buffer_redirect_primaries:
                    if _sym_owns_memory(symtab, _gp) or _gp in common_anchored:
                        continue  # anchor — never redirect it into a buffer
                    _buffer_redirect_primaries.add(_gp)
                    aliased_names.add(_gp)
                    _propagated_redirects.add(_gp)
                    break

def _filter_common_connected_redirects(equiv_groups: List[list],
                                       symtab: Optional[ScopedSymbolTable],
                                       bridge_primaries: Set[str],
                                       _buffer_redirect_primaries: Set[str]
                                       ) -> None:
    """Drop buffer redirect for bridge primaries that connect to COMMON."""
    # ── Filter buffer redirect: skip primaries that connect to COMMON ──
    # A bridge primary whose member bridges to a COMMON-backed primary
    # should NOT get a local buffer — the bridge alias emission redirects
    # it directly to COMMON storage, which is always adequately sized.
    if _buffer_redirect_primaries and bridge_primaries:
        _bridge_var_to_primaries: Dict[str, List[str]] = {}
        for _gi, _group in enumerate(equiv_groups):
            if len(_group) < 2:
                continue
            _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
            if not _gp:
                continue
            for _member in _group[1:]:
                _mn = _member.get("name", "").lower() if isinstance(_member, dict) else ""
                if not _mn:
                    continue
                if _mn not in _bridge_var_to_primaries:
                    _bridge_var_to_primaries[_mn] = []
                if _gp not in _bridge_var_to_primaries[_mn]:
                    _bridge_var_to_primaries[_mn].append(_gp)
        for _bp in list(_buffer_redirect_primaries):
            if _bp not in bridge_primaries:
                continue
            for _group in equiv_groups:
                _gp = _group[0].get("name", "").lower() if isinstance(_group[0], dict) else ""
                if _gp != _bp:
                    continue
                for _member in _group[1:]:
                    _mn = _member.get("name", "").lower() if isinstance(_member, dict) else ""
                    if not _mn or _mn not in _bridge_var_to_primaries:
                        continue
                    for _other_prim in _bridge_var_to_primaries[_mn]:
                        if _other_prim == _bp:
                            continue
                        _other_sym = symtab.lookup(_other_prim) if symtab else None
                        if _other_sym and getattr(_other_sym, 'is_common', False):
                            _buffer_redirect_primaries.discard(_bp)
                            break
                    if _bp not in _buffer_redirect_primaries:
                        break
                break

def _detect_char_equiv_groups(equiv_groups: List[list],
                              declared: Dict[str, CppType],
                              aliased_names: Set[str],
                              _buffer_redirect_primaries: Set[str]) -> Set[tuple]:
    """Detect different-length CHARACTER equiv groups needing a char buffer."""
    # Detect EQUIVALENCE groups where CHARACTER variables of different
    # sizes share storage.
    char_equiv_groups: set = set()
    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_low = primary.lower()
        primary_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if not mname:
                continue
            mlow = mname.lower()
            prim_type = declared.get(primary_low)
            alias_type = declared.get(mlow)
            if (isinstance(prim_type, CppStringType) and isinstance(alias_type, CppStringType)
                    and prim_type.length != alias_type.length):
                if primary_low in _buffer_redirect_primaries:
                    # The component (overflow) path already carries this
                    # group's storage (e.g. a CHARACTER array member
                    # outgrew the scalar); a separate char buffer would
                    # split the component and re-declare the primary.
                    continue
                char_equiv_groups.add((primary_low, mlow))
                # Only remove the primary's declaration when it has no indices.
                # The char_equiv re-declaration path handles cases without indices
                # by creating a buffer + re-declaring both primary and alias.
                # When the primary has indices (e.g. C(1)), the alias is handled
                # by other code paths that still reference the primary by name.
                # NOTE: When the alias is actually an array element (e.g. C(1)
                # where C is CHARACTER(2)*3), the alias_type may be CppStringType
                # because sym.is_array is False despite having dimensions. In that
                # case the char_equiv detection matches, and the alias_is_arr path
                # (line 389+) handles it by creating a shared buffer.
                if not primary_idx:
                    aliased_names.add(primary_low)
    return char_equiv_groups

def is_equiv_group_member(equiv_groups: List[list], target_base: str) -> bool:
    """Whether *target_base* is a member of any EQUIVALENCE group.

    This is the single semantic authority for "this variable's DATA init is
    collected for the EQUIVALENCE storage path" (``ctx._equiv_data_inits``).
    The layout decision — whether the DATA value can statically initialize
    the shared ``_f2c_equiv_*`` buffer — belongs to ``emit_equiv_aliases``
    (lowering), which computes the buffer/offset layout.  Callers here only
    answer the symbol-level question "is this name EQUIVALENCE'd".
    """
    if not equiv_groups or not target_base:
        return False
    for group in equiv_groups:
        for m in group:
            if isinstance(m, dict) \
                    and m.get("name", "").lower() == target_base:
                return True
    return False


def _propagate_char_bridge_redirects(equiv_groups: List[list],
                                     bridge_primaries: Set[str],
                                     _buffer_redirect_primaries: Set[str],
                                     aliased_names: Set[str],
                                     declared: Dict[str, CppType]) -> None:
    """Bind bridge primaries of CHARACTER-overflow components into the buffer.

    A bridge primary (member of one group, primary of another, e.g. NEXT in
    EQUIVALENCE (TEMP,T(1)), (NEXT,T(13))) shares one storage extent with
    the component's backing primary (TEMP).  When that backing was
    redirected to a shared component buffer, the bridge primary must bind
    into the buffer itself — otherwise it would anchor to the backing
    VIEW's address (correct only by indirection) or split the component
    across two storages.  The redirect is propagated only when the backing
    primary is already a buffer redirect, so a group whose backing still
    owns its own storage keeps the existing bridge-alias behavior.
    """
    _propagated = True
    while _propagated:
        _propagated = False
        for _g in equiv_groups:
            if len(_g) < 2:
                continue
            _gp = _g[0].get("name", "").lower() \
                if isinstance(_g[0], dict) else ""
            if not _gp or _gp not in bridge_primaries \
                    or _gp in _buffer_redirect_primaries:
                continue
            for _m in _g[1:]:
                _mn = _m.get("name", "").lower() \
                    if isinstance(_m, dict) else ""
                if not _mn:
                    continue
                for _g2 in equiv_groups:
                    if len(_g2) < 2:
                        continue
                    _p2 = _g2[0].get("name", "").lower() \
                        if isinstance(_g2[0], dict) else ""
                    if not _p2 or _p2 == _gp \
                            or _p2 not in _buffer_redirect_primaries:
                        continue
                    if not isinstance(declared.get(_p2), CppStringType):
                        # Non-CHARACTER bridge redirects are governed by the
                        # existing bridge-alias path, not this propagation.
                        continue
                    for _m2 in _g2[1:]:
                        if (_m2.get("name", "").lower()
                                if isinstance(_m2, dict) else "") == _mn:
                            _buffer_redirect_primaries.add(_gp)
                            aliased_names.add(_gp)
                            _propagated = True
                            break
                    if _propagated:
                        break
                if _propagated:
                    break


def _compute_equiv_buffer_redirects(equiv_groups: List[list],
                              declared: Dict[str, CppType],
                              symtab: Optional[ScopedSymbolTable],
                              int_width: int, bridge_primaries: Set[str],
                              aliased_names: Set[str], common_anchored: Set[str]
                              ) -> Tuple[Set[str], Set[tuple]]:
    """Compute buffer-redirect primaries and CHARACTER-equiv groups.

    Runs the pre-scan (alias-larger-than-primary overflow), the no-anchor
    component detection (pure-local-array groups get a shared buffer), the
    bridge propagation, the COMMON-connection filter, and the
    different-length CHARACTER detection.  Mutates *aliased_names* in place
    (adds every name whose CppVarDecl must be removed).

    Names anchored in COMMON storage (transitive closure over the
    EQUIVALENCE groups) are excluded from every buffer-redirect decision:
    their storage is the compiler-extended COMMON block, so no local buffer
    is ever needed for them.
    """
    _buffer_redirect_primaries = _scan_buffer_overflow_redirects(
        equiv_groups, declared, symtab, int_width, bridge_primaries,
        aliased_names, common_anchored)
    _propagate_char_bridge_redirects(equiv_groups, bridge_primaries,
                                     _buffer_redirect_primaries,
                                     aliased_names, declared)
    _detect_no_anchor_components(equiv_groups, symtab,
                                 _buffer_redirect_primaries, aliased_names,
                                 common_anchored)
    _propagate_buffer_redirects(equiv_groups, symtab,
                                _buffer_redirect_primaries, aliased_names,
                                common_anchored)
    _filter_common_connected_redirects(equiv_groups, symtab, bridge_primaries,
                                       _buffer_redirect_primaries)
    char_equiv_groups = _detect_char_equiv_groups(equiv_groups, declared,
                                                  aliased_names,
                                                  _buffer_redirect_primaries)
    return _buffer_redirect_primaries, char_equiv_groups

def _emit_transitive_aliases(equiv_groups: List[list], aliased_names: Set[str],
                             symtab: Optional[ScopedSymbolTable],
                             declared: Dict[str, CppType], int_width: int,
                             alias_stmts: List[CppStatement],
                             _buffer_redirect_primaries: Set[str]) -> None:
    # Post-loop: handle aliased primaries whose members were already emitted
    # by other groups (transitive EQUIVALENCE).
    _redeclared_names = set()
    for _s in alias_stmts:
        if isinstance(_s, CppVarDecl):
            _redeclared_names.add(_s.name.lower())

    for _group in equiv_groups:
        if len(_group) < 2:
            continue
        _primary = _group[0].get("name", "") if isinstance(_group[0], dict) else ""
        _primary_low = _primary.lower()
        if _primary_low not in aliased_names:
            continue
        if _primary_low in _buffer_redirect_primaries:
            continue
        if _cpp_decl_name(_primary_low, symtab) in _redeclared_names:
            continue
        _member = _group[1] if len(_group) > 1 else None
        if not (isinstance(_member, dict) and _member.get("name")
                and _member.get("indices")):
            continue
        _base_name = _find_transitive_base(
            _group, equiv_groups, aliased_names, _redeclared_names, symtab)
        if not _base_name:
            continue
        alias_stmts.append(_transitive_alias_stmt(
            _primary_low, _base_name, _member, declared, symtab, int_width))


def _find_transitive_base(group: List[Any], equiv_groups: List[list],
                          aliased_names: Set[str],
                          redeclared_names: Set[str],
                          symtab: Optional[ScopedSymbolTable]) -> str:
    """Find the base primary that backs this group's member alias.

    The primary's declaration was removed but not re-declared: scan other
    groups for one that emitted this member's alias (either the primary keeps
    its declaration or it was re-declared).
    """
    _primary_low = group[0].get("name", "").lower() \
        if isinstance(group[0], dict) else ""
    _mlow = group[1].get("name", "").lower() if len(group) > 1 else ""
    if not _mlow:
        return ""
    for _g2 in equiv_groups:
        if len(_g2) < 2:
            continue
        _p2 = _g2[0].get("name", "") if isinstance(_g2[0], dict) else ""
        _p2_low = _p2.lower()
        if _p2_low == _primary_low:
            continue  # not the same group
        _redecl = _cpp_decl_name(_p2_low, symtab) in redeclared_names
        if _redecl or (not _redecl and _p2_low not in aliased_names):
            for _m2 in _g2[1:]:
                _m2n = _m2.get("name", "") if isinstance(_m2, dict) else ""
                if _m2n.lower() == _mlow:
                    return _p2_low
    return ""


def _transitive_alias_stmt(primary_low: str, base_name: str, member: Any,
                           declared: Dict[str, CppType],
                           symtab: Optional[ScopedSymbolTable],
                           int_width: int) -> CppVarDecl:
    """Build the transitive-alias reference declaration for a primary."""
    _mlow = member.get("name", "").lower()
    _mi = member.get("indices", [])
    _mtype = declared.get(_mlow)
    _mtype_name = _cpp_type_name(_mtype) if _mtype else F2C_INTEGER_NAME
    _ptype = declared.get(primary_low)
    _ptype_name = _cpp_type_name(_ptype) if _ptype else F2C_INTEGER_NAME
    _m0 = _expr_val(_mi[0])
    _m0i = _try_int(_m0)
    if _m0i is not None:
        _m0_off = _offset_str(str(_m0i - 1), _mtype_name)
    else:
        _m0_off = f"({_m0} - 1) * static_cast<int>(sizeof({_mtype_name}))"
    return _make_ref_decl(
        _ptype_name, _cpp_decl_name(primary_low, symtab),
        CppPtrAdd(
            base=CppReinterpretCast(
                target_type="char*",
        inner=CppAddrOf(inner=CppVariableRef(
            name=_cpp_decl_name(base_name, symtab)))),
            offset=_m0_off))


@dataclass
class _EquivEmit:
    """Mutable state shared by the EQUIVALENCE alias emission phases.

    The monolithic ``emit_equiv_aliases`` threaded ~20 inter-dependent locals
    through its phases; this dataclass makes that state explicit so each
    phase helper keeps a single responsibility without a long positional
    parameter list (C++ Core Guidelines F.2/F.3 — short functions follow
    from narrowing variable scopes).
    """

    # ── Immutable inputs ──
    body_stmts: List[CppStatement]
    equiv_groups: List[list]
    declared: Dict[str, CppType]
    symtab: Any
    int_width: int
    common_member_dims: dict
    #: Name prefix that makes the shared-storage buffers unique WITHIN ONE
    #: FILE.  Two procedures of one file may each declare an EQUIVALENCE
    #: group over the same name (``equivalence (b, a(3))`` in two different
    #: subroutines); the buffers of both are hoisted to file scope, so a name
    #: derived from the root ALONE named one object twice — a redefinition
    #: of the storage, where Fortran has two (measured: gap_dg_equiv_7).
    #: The unit name is the owner, exactly as it is for every other
    #: file-scope local (``_disambiguate_file_scope_names``).
    buffer_scope: str = ""

    # ── Computed by the setup phase ──
    aliased_names: set = field(default_factory=set)
    bridge_primaries: set = field(default_factory=set)
    common_anchored: set = field(default_factory=set)
    buffer_redirect_primaries: set = field(default_factory=set)
    char_equiv_groups: set = field(default_factory=set)
    insert_pos: int = 0

    # ── Component (chain) buffer phase ──
    chain_buffers: Dict[str, tuple] = field(default_factory=dict)
    redirect_decls: List[CppStatement] = field(default_factory=list)
    equiv_var_offsets: Dict[str, int] = field(default_factory=dict)

    # ── CHARACTER group buffer phase ──
    char_buf_info: Dict[str, tuple] = field(default_factory=dict)
    char_buf_decls: Dict[str, CppVarDecl] = field(default_factory=dict)
    # DATA-init values for group members (lowercased Fortran name → rendered
    # C++ value) — applied to the char buffer as a compile-time initializer.
    equiv_data_inits: dict = field(default_factory=dict)
    #: ``{struct_name_lower: [(component, rendered_default), ...]}`` — the
    #: COMPONENT DEFAULTS of every derived type the unit can equivalence, in
    #: declaration order.  A derived-type member is bound as a reference into
    #: the primary's storage, so its object is never constructed and F2018
    #: 7.5.9's component default-initialization would never run; these are
    #: replayed through the alias once (see ``_emit_member_type_defaults``).
    #: The table is built from ``ctx.struct_defs`` — the same authority the
    #: struct emitter declares the defaults from.
    struct_defaults: dict = field(default_factory=dict)
    # Lowercased C++ declaration names whose DATA init was applied as a
    # compile-time static initializer of the shared storage carrier (array
    # primary) — the runtime write-through assignment for these aliases must
    # be suppressed (matches apply_data_inits' decl-name lookup).
    static_data_inited: set = field(default_factory=set)

    # ── Group alias emission phase ──
    alias_stmts: List[CppStatement] = field(default_factory=list)
    emitted_aliases: set = field(default_factory=set)
    alias_member_base: Dict[str, tuple] = field(default_factory=dict)


def _uf_find(parent: Dict[str, str], x: str) -> str:
    """Union-find find with path compression."""
    while parent[x] != x:
        parent[x] = parent[parent[x]]
        x = parent[x]
    return x


def _uf_union(parent: Dict[str, str], a: str, b: str) -> None:
    """Union-find union of two equivalence-component roots."""
    ra, rb = _uf_find(parent, a), _uf_find(parent, b)
    if ra != rb:
        parent[rb] = ra


def _setup_equiv_emit(em: _EquivEmit) -> None:
    """Prepare EQUIVALENCE groups and the body position for alias insertion.

    Reorders groups (COMMON-primary-first), computes aliased names / bridge
    primaries / buffer-redirect primaries, removes the CppVarDecls of aliased
    names (they become reference aliases), and locates the insert position
    after the initial declaration block.
    """
    # Prepare groups: reorder to COMMON-primary-first, compute aliased
    # names and bridge primaries, topologically sort for safe emission order.
    em.equiv_groups, em.aliased_names, em.bridge_primaries = \
        _prepare_equiv_groups(em.equiv_groups, em.symtab)

    # Compute COMMON-anchored closure once (single source for every
    # buffer-redirect decision in this unit), then buffer-redirect primaries
    # (overflow / no-anchor / bridge / CHARACTER) — aliased_names is mutated
    # in place inside the helper.
    em.common_anchored = _common_anchored_names(em.equiv_groups, em.symtab)
    em.buffer_redirect_primaries, em.char_equiv_groups = \
        _compute_equiv_buffer_redirects(
            em.equiv_groups, em.declared, em.symtab, em.int_width,
            em.bridge_primaries, em.aliased_names, em.common_anchored)
    # Remove CppVarDecl for aliased names (they become reference aliases).
    # IMPORTANT: aliased_names uses original Fortran names (e.g. "count") but
    # CppVarDecl names use the resolved cpp_name (e.g. "count_" for an
    # intrinsic collision, "switch_" for a C++ keyword).  Convert through
    # _cpp_decl_name so remove_cpp_var_decls matches correctly for both.
    from src.cpp_ir.transform import (remove_cpp_var_decls,
                                      find_var_decl_insert_pos)
    em.body_stmts[:] = remove_cpp_var_decls(
        em.body_stmts, {_cpp_decl_name(n, em.symtab)
                        for n in em.aliased_names})

    # Find position after the initial block of CppVarDecls.
    em.insert_pos = find_var_decl_insert_pos(em.body_stmts)


def _component_uf_parent(em: _EquivEmit) -> Dict[str, str]:
    """Union-find parent over redirect primaries + group members."""
    parent = {p: p for p in em.buffer_redirect_primaries}
    # Also register every group member so components that connect through a
    # NON-redirect member (a shared array that is never a primary) merge into
    # one buffer.  Example: EQUIVALENCE (CRANK1,IHEAD(3)), (CRANK2,IHEAD(4))
    # — CRANK1 and CRANK2 must share ONE component buffer with IHEAD, not
    # separate buffers that each alias a different IHEAD slice.
    for g in em.equiv_groups:
        if len(g) < 2:
            continue
        for gm in g[1:]:
            mn = gm.get("name", "").lower() if isinstance(gm, dict) else ""
            if mn:
                parent.setdefault(mn, mn)
    for g in em.equiv_groups:
        if len(g) < 2:
            continue
        gp = g[0].get("name", "").lower() if isinstance(g[0], dict) else ""
        if not gp or gp not in parent:
            continue
        for gm in g[1:]:
            mn = gm.get("name", "").lower() if isinstance(gm, dict) else ""
            if mn and mn != gp:
                _uf_union(parent, gp, mn)
    return parent


def _component_root(em: _EquivEmit, parent: Dict[str, str], bp: str
                    ) -> Tuple[str, List[str]]:
    """Component members and root primary for one redirect primary ``bp``."""
    comp = sorted(p for p in em.buffer_redirect_primaries
                  if _uf_find(parent, p) == _uf_find(parent, bp))
    root = comp[0]
    # The root is the primary that is never a member of another group in the
    # component — its declaration is restored by the redirect.
    comp_members: set = set()
    for g in em.equiv_groups:
        if len(g) < 2:
            continue
        gp = g[0].get("name", "").lower() if isinstance(g[0], dict) else ""
        if gp in comp:
            for gm in g[1:]:
                mn = gm.get("name", "").lower() if isinstance(gm, dict) else ""
                if mn:
                    comp_members.add(mn)
    sinks = [p for p in comp if p not in comp_members]
    if sinks:
        # Prefer an array primary as root so a buffer redirect view (which
        # restores its declaration) is always emitted.
        arr_sinks = [p for p in sinks
                     if (em.symtab.lookup(p) if em.symtab else None)
                     and getattr(em.symtab.lookup(p), 'is_array', False)]
        root = (arr_sinks or sinks)[0]
    else:
        arr_comp = [p for p in comp
                    if (em.symtab.lookup(p) if em.symtab else None)
                    and getattr(em.symtab.lookup(p), 'is_array', False)]
        root = (arr_comp or comp)[0]
    return root, comp


def _component_closure(em: _EquivEmit, comp: List[str]) -> List[list]:
    """Close over every group tied to the component (bridge pull-in).

    A bridge primary (member of one group, primary of another) must pull its
    own group in too, or its bound view's byte extent is missing from the
    buffer span — e.g. (B(1),A(1)), (C(1),A(11)): C is a bridge primary bound
    at byte 40, and a buffer sized from B's component alone (60) lets C's
    [40, 80) view run past the end of _f2c_equiv_b.
    """
    comp_vars = set(comp)
    comp_groups = []
    frontier = True
    while frontier:
        frontier = False
        for g in em.equiv_groups:
            if len(g) < 2:
                continue
            gp = g[0].get("name", "").lower() if isinstance(g[0], dict) else ""
            gms = [(gm.get("name", "").lower() if isinstance(gm, dict) else "")
                   for gm in g[1:]]
            if gp in comp_vars or any(m in comp_vars for m in gms):
                if g not in comp_groups:
                    comp_groups.append(g)
                    frontier = True
                for m in gms:
                    if m:
                        comp_vars.add(m)
                if gp:
                    comp_vars.add(gp)
    return comp_groups


def _component_positions(em: _EquivEmit, comp_groups: List[list],
                         root: str) -> Dict[str, int]:
    """BFS-solve byte positions anchored at the root primary at offset 0.

    pos[member] = pos[primary] + (byte_in_var(primary) - byte_in_var(member)).
    """
    from collections import deque as _deque
    pos = {root: 0}
    edges: Dict[str, list] = {}
    for g in comp_groups:
        gp = g[0].get("name", "").lower() if isinstance(g[0], dict) else ""
        ptype = em.declared.get(gp)
        for gm in g[1:]:
            mn = gm.get("name", "").lower() if isinstance(gm, dict) else ""
            mtype = em.declared.get(mn)
            delta = (_byte_in_var(g[0], ptype, em.symtab, em.int_width)
                     - _byte_in_var(gm, mtype, em.symtab, em.int_width))
            edges.setdefault(gp, []).append((mn, delta))
            edges.setdefault(mn, []).append((gp, -delta))
    queue = _deque([root])
    seen: set = set()
    while queue:
        v = queue.popleft()
        if v in seen:
            continue
        seen.add(v)
        for w, delta in edges.get(v, []):
            if w not in pos:
                pos[w] = pos[v] + delta
                queue.append(w)
    return pos


def _component_span(em: _EquivEmit, pos: Dict[str, int]) -> Tuple[int, int]:
    """Byte span (low, high) over all variables in the component."""
    low = 0
    high = 0
    for v, p in pos.items():
        vtype = em.declared.get(v)
        sz = _elem_byte_size(vtype)
        if isinstance(vtype, CppArrayType) and vtype.extents:
            ext = 1
            for e in vtype.extents:
                ev = _try_int(e)
                if ev is None:
                    ext = 0
                    break
                ext *= ev
            sz = ext * sz if ext > 0 else sz
        low = min(low, p)
        high = max(high, p + sz)
    return low, high


def _component_symbolic_extent(em: _EquivEmit) -> Tuple[bool, Optional[str]]:
    """(has_symbolic, joined_extent_str_or_None) for buffer-redirect members.

    When any member has symbolic dimensions, the extent must be computed from
    the dimension expression strings rather than a numeric approximation.
    """
    has_symbolic = False
    for cg in em.equiv_groups:
        if len(cg) < 2:
            continue
        cgp = cg[0].get("name", "").lower() if isinstance(cg[0], dict) else ""
        if cgp not in em.buffer_redirect_primaries:
            continue
        for cmem in cg[1:]:
            cmn = cmem.get("name", "").lower() if isinstance(cmem, dict) else ""
            cmsym = em.symtab.lookup(cmn) if em.symtab else None
            if cmsym and cmsym.is_array and cmsym.dimensions:
                _, sym = _try_eval_dimensions(cmsym.dimensions)
                if sym:
                    has_symbolic = True
                    break
        if has_symbolic:
            break
    if not has_symbolic:
        return False, None
    sym_extents = []
    for cg in em.equiv_groups:
        if len(cg) < 2:
            continue
        cgp = cg[0].get("name", "").lower() if isinstance(cg[0], dict) else ""
        if cgp not in em.buffer_redirect_primaries:
            continue
        for cmem in cg[1:]:
            cmn = cmem.get("name", "").lower() if isinstance(cmem, dict) else ""
            cmsym = em.symtab.lookup(cmn) if em.symtab else None
            if cmsym and cmsym.is_array and cmsym.dimensions:
                expr = _compute_extent_expr(cmsym.dimensions)
                cmn_type = em.declared.get(cmn)
                cmn_elem_size = _elem_byte_size(cmn_type)
                sym_extents.append(f"({expr}) * {cmn_elem_size}")
    if sym_extents:
        return True, " > ".join(sym_extents)
    return True, None


def _register_component_buffers(em: _EquivEmit, comp: Any, root: str,
                                buf_name: str, extent_str: str, buf_low: int,
                                pos: Dict[str, int], has_symbolic: bool
                                ) -> None:
    """Record the component buffer and per-variable byte offsets."""
    for p in comp:
        em.chain_buffers[p] = (buf_name, None, extent_str, str(buf_low))
    if not has_symbolic:
        for v, p in pos.items():
            em.equiv_var_offsets[v] = p - buf_low


def _member_byte_len(em: _EquivEmit, var_low: str) -> int:
    """Byte length of a variable's storage (scalar or array) in the buffer."""
    mt = em.declared.get(var_low)
    if mt is None:
        return 0
    if isinstance(mt, CppStringType):
        return mt.length
    sz = _elem_byte_size(mt)
    if isinstance(mt, CppArrayType):
        total = 1
        for ds in (getattr(mt, 'extents', None) or []):
            dv = _try_int(ds)
            if dv is None:
                return 0
            total *= dv
        return total * sz
    return sz


def _apply_component_buffer_data_init(em: _EquivEmit, buf_name: str,
                                      buf_decl: CppVarDecl) -> None:
    """Apply a DATA value to a component buffer as a static char[] init.

    When exactly one member of the buffer starts at byte offset 0 and holds
    a string-literal DATA value that fits (chars + NUL <= buffer size), the
    buffer declaration gets ``= "..."`` — space-padding to the member's byte
    length (Fortran CHARACTER assignment semantics) with the remaining bytes
    zero.  Any other shape keeps the runtime body assignment.
    """
    if not em.equiv_data_inits:
        return
    zero_members = [p for p, bname in em.chain_buffers.items()
                    if bname[0] == buf_name
                    and em.equiv_var_offsets.get(p) == 0]
    data_members = [p for p in zero_members
                    if em.equiv_data_inits.get(p) is not None]
    if len(data_members) != 1:
        return
    var_low = data_members[0]
    val = em.equiv_data_inits.get(var_low)
    if not (isinstance(val, str) and val.startswith('"')
            and val.endswith('"')):
        return  # non-literal (e.g. hollerith) — keep body assignment
    chars = val[1:-1]
    if "\\" in chars:
        return  # escaped chars make length/position arithmetic unsafe
    byte_len = _member_byte_len(em, var_low)
    buf_size = _try_int(getattr(buf_decl.type, 'extents', ["0"])[0])
    if buf_size is None or byte_len <= 0 or byte_len > buf_size:
        return
    if len(chars) > byte_len or len(chars) + 1 > buf_size:
        return
    from src.cpp_ir.expressions import CppLiteral as _CppLit
    buf_decl.init_expr = _CppLit(value='"' + chars.ljust(byte_len, ' ') + '"',
                                 lit_type="CHARACTER")


def _emit_component_buffer(em: _EquivEmit, buf_name: str,
                           extent_str: str) -> None:
    """Append a raw alignas char[] buffer declaration for the component."""
    if dedup_stmt_by_text(em.redirect_decls, buf_name):
        return
    buf_type = CppArrayType(
        element_type=CppFundamentalType("char", 1),
        extents=[extent_str],
        is_c_array=True)
    buf_decl = CppVarDecl(
        name=buf_name, type=buf_type, alignas=str(ALIGNAS_CHAR_BUF),
        init="{}")
    _apply_component_buffer_data_init(em, buf_name, buf_decl)
    em.redirect_decls.append(buf_decl)


def _emit_root_view(em: _EquivEmit, root: str, buf_name: str) -> None:
    """Redirect the root primary to the shared component buffer."""
    root_sym = em.symtab.lookup(root) if em.symtab else None
    if root_sym and root_sym.is_array and root_sym.dimensions:
        rdims = [_dim_to_str(d) for d in root_sym.dimensions]
        rrank = len(rdims)
        if rdims:
            # Root primary view uses the primary's OWN element type (declared
            # type) — the buffer is raw char storage, the reinterpret_cast
            # bridges the byte-level aliasing.  The root's byte position
            # inside the buffer is equiv_var_offsets[root] (may be non-zero:
            # the root is the layout sink, not necessarily the earliest
            # member).
            prim_elem_name = _cpp_type_name(em.declared.get(root)) \
                or F2C_INTEGER_NAME
            root_off = em.equiv_var_offsets.get(root)
            root_base = buf_name
            if root_off:
                root_base = f"({buf_name}) + {root_off}"
            em.redirect_decls.append(CppVarDecl(
                name=_cpp_decl_name(root, em.symtab),
                type=CppFundamentalType("auto", 0),
                init_expr=CppTemplateInstantiation(
                    template_name=ARR_TEMPLATE,
                    template_args=[prim_elem_name, str(rrank)],
                    ctor_args=[
                        CppReinterpretCast(
                            target_type=f"{prim_elem_name}*",
                            inner=CppReinterpretCast(
                                target_type="char*",
                                inner=CppVariableRef(name=root_base))),
                        CppTemplateInstantiation(
                            template_name="std::array",
                            template_args=["int", str(rrank)],
                            is_aggregate=True,
                            ctor_args=[CppLiteral(value=d) for d in rdims])
                    ])))
        return
    # Scalar root (e.g. EQUIVALENCE (A1, A(94))): bind it as a reference
    # into the shared buffer at its resolved offset.
    root_off = em.equiv_var_offsets.get(root)
    root_base = buf_name
    if root_off:
        root_base = f"({buf_name}) + {root_off}"
    em.redirect_decls.append(_make_ref_decl(
        _cpp_type_name(em.declared.get(root)) or F2C_INTEGER_NAME,
        _cpp_decl_name(root, em.symtab),
        CppVariableRef(name=root_base)))


def _emit_other_scalar_view(em: _EquivEmit, rp: str, buf_name: str,
                            rp_off: int) -> None:
    """Bind a scalar non-root primary into the shared component buffer."""
    rp_base = buf_name
    if rp_off:
        rp_base = f"({buf_name}) + {rp_off}"
    em.redirect_decls.append(_make_ref_decl(
        _cpp_type_name(em.declared.get(rp)) or F2C_INTEGER_NAME,
        _cpp_decl_name(rp, em.symtab),
        CppVariableRef(name=rp_base)))


def _emit_other_array_view(em: _EquivEmit, rp: str, buf_name: str,
                           rp_off: int, rp_sym: HirSymbol) -> None:
    """Bind an array non-root primary as a view into the shared buffer."""
    rpdims = [_dim_to_str(d) for d in rp_sym.dimensions]
    rprank = len(rpdims)
    if not rpdims:
        return
    rpelem = _cpp_type_name(em.declared.get(rp)) or F2C_INTEGER_NAME
    rp_base = buf_name
    if rp_off:
        rp_base = f"({buf_name}) + {rp_off}"
    em.redirect_decls.append(CppVarDecl(
        name=_cpp_decl_name(rp, em.symtab),
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[rpelem, str(rprank)],
            ctor_args=[
                CppReinterpretCast(
                    target_type=f"{rpelem}*",
                    inner=CppReinterpretCast(
                        target_type="char*",
                        inner=CppVariableRef(name=rp_base))),
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(rprank)],
                    is_aggregate=True,
                    ctor_args=[CppLiteral(value=d) for d in rpdims])
            ])))


def _emit_other_primary_views(em: _EquivEmit, comp: List[str], root: str,
                              buf_name: str) -> None:
    """Bind every non-root redirect primary as a view into the shared buffer.

    Non-root primaries are also members of other groups (bridge links); the
    bridge alias path is skipped for them (they are in
    buffer_redirect_primaries), so the buffer view is emitted here.  Pure
    members (never a primary of any group) are handled by the member alias
    loop below — skip them here to avoid duplicates.
    """
    prim_names = {g[0].get("name", "").lower() for g in em.equiv_groups
                  if len(g) >= 2 and isinstance(g[0], dict)}
    for rp in sorted(comp):
        if rp == root or rp not in prim_names:
            continue
        rp_sym = em.symtab.lookup(rp) if em.symtab else None
        rp_off = em.equiv_var_offsets.get(rp)
        if rp_off is None:
            continue
        if not (rp_sym and rp_sym.is_array and rp_sym.dimensions):
            _emit_other_scalar_view(em, rp, buf_name, rp_off)
            continue
        _emit_other_array_view(em, rp, buf_name, rp_off, rp_sym)


def _elem_size_expr(t: Optional[CppType]) -> Optional[str]:
    """C++ expression for an element's byte size, when this layer must not
    compute it.

    A DERIVED type's byte size is its C++ layout — member order, padding and
    alignment — and only the C++ compiler knows it.  The numeric
    ``_elem_byte_size`` fallback (4) stands in for "unknown", which is right
    for a scalar probe and WRONG for storage sizing: an EQUIVALENCE buffer
    sized from it is smaller than the member it must hold, and every write
    through the larger alias runs off the end (measured:
    gap_dg_char_length_15's ``type t; integer i; character(9) c`` — 16 bytes
    per element — sized its 4-element buffer at 16 bytes).

    ``sizeof`` is the authority the C++ side already uses for byte-identical
    layout (AGENTS.md invariant 3), so the buffer states it instead of
    guessing.  ``None`` for every type this layer sizes numerically.
    """
    if t is None:
        return None
    if isinstance(t, CppArrayType):
        inner = _elem_size_expr(t.element_type)
        if inner is None:
            return None
        dims = []
        for e in t.extents or []:
            ev = _try_int(e)
            if ev is None:
                return None            # symbolic extent: caller's own path
            dims.append(str(ev))
        if not dims:
            return None
        return "(" + " * ".join([inner] + dims) + ")"
    if isinstance(t, CppNamedType):
        name = _cpp_type_name(t)
        return f"sizeof({name})" if name else None
    return None


def _equiv_buf_name(em: _EquivEmit, key: str) -> str:
    """The file-scope name of the shared-storage buffer for *key*.

    Scoped by the OWNING unit when one is known, so two procedures of a file
    that each redirect an EQUIVALENCE chain over the same name get two
    buffers instead of one redefinition (see ``_EquivEmit.buffer_scope``).
    """
    scope = (em.buffer_scope or "").strip().lower()
    return f"_f2c_equiv_{scope}_{key}" if scope else f"_f2c_equiv_{key}"


def _build_component_buffers(em: _EquivEmit) -> None:
    """Pre-create shared buffers for equivalence chains needing redirect.

    The buffer + root primary redirect are inserted into body_stmts BEFORE
    any group alias processing so all groups can reference the same buffer.
    """
    if not em.buffer_redirect_primaries:
        return
    parent = _component_uf_parent(em)
    for bp in sorted(em.buffer_redirect_primaries):
        if bp in em.chain_buffers:
            continue
        root, comp = _component_root(em, parent, bp)
        comp_groups = _component_closure(em, comp)
        pos = _component_positions(em, comp_groups, root)
        low, high = _component_span(em, pos)
        layout_extent = max(high - low, 1)
        layout_low = low
        has_symbolic, sym_str = _component_symbolic_extent(em)
        if has_symbolic and sym_str:
            extent_str = sym_str
        else:
            # A DERIVED-type member's byte size is its C++ layout, which only
            # the compiler knows (see ``_elem_size_expr``): the buffer states
            # ``sizeof`` for it instead of a numeric guess, so a shared
            # storage area can never be declared smaller than a member.
            _sizes = [_elem_size_expr(em.declared.get(v)) for v in pos]
            if any(sz is not None for sz in _sizes):
                # The largest member needs the space, and "largest" is a
                # RUNTIME comparison of the sizes — ``std::max`` over them,
                # never a ``>`` join (which is a comparison, i.e. an array of
                # size 1 — measured here as a one-byte buffer for a 64-byte
                # alias).
                # Every entry is a BYTE COUNT, so the literal fallback is
                # spelled as ``std::size_t`` too: ``std::max({sizeof(T), 8})``
                # deduces ``initializer_list<unsigned long>`` from one element
                # and ``initializer_list<int>`` from the other, and matches
                # NEITHER overload — the buffer then has no declarable
                # extent.  The case is width-dependent and therefore only
                # showed up under --int8, where ``sizeof`` of a one-member
                # type equals the literal (measured: gap_dg_equiv_constraint_4
                # in the i8 configs).
                extent_str = "std::max({" + ", ".join(
                    sz if sz is not None
                    else "std::size_t(%d)" % _elem_byte_size(em.declared.get(v))
                    for v, sz in zip(pos, _sizes)) + "})"
            else:
                extent_str = str(layout_extent)
        buf_name = _equiv_buf_name(em, root)
        _register_component_buffers(
            em, comp, root, buf_name, extent_str, layout_low, pos,
            has_symbolic)
        _emit_component_buffer(em, buf_name, extent_str)
        _emit_root_view(em, root, buf_name)
        _emit_other_primary_views(em, comp, root, buf_name)
    # Insert buffer + root redirect into body_stmts at insert_pos.
    for rd in em.redirect_decls:
        em.body_stmts.insert(em.insert_pos, rd)
        em.insert_pos += 1


def _char_group_entries(em: _EquivEmit, group: List[Any], primary_low: str,
                        prim_type: CppStringType
                        ) -> Tuple[List[Tuple[str, int, int]], bool, int]:
    """Collect (var_low, byte_len, in-var byte offset) for every member.

    The anchor model uses each member's in-variable byte offset:
      off_x = (substr_start-1) + (first_index-1) * elem_size
    """
    entries = []
    pss = group[0].get("substr_start") if isinstance(group[0], dict) else None
    p_start = _try_int(pss.get("value", 1)) if isinstance(pss, dict) else 1
    if p_start is None:
        p_start = 1
    has_substr = isinstance(pss, dict)
    entries.append((primary_low, prim_type.length, p_start - 1))
    for m in group[1:]:
        if not isinstance(m, dict):
            continue
        mn = m.get("name", "")
        ml = mn.lower()
        mt = em.declared.get(ml)
        if mt is None:
            continue
        mss = m.get("substr_start")
        m_start = _try_int(mss.get("value", 1)) if isinstance(mss, dict) else 1
        if m_start is None:
            m_start = 1
        if isinstance(mss, dict):
            has_substr = True
        midx = m.get("indices", [])
        m0 = _try_int(_expr_val(midx[0])) if midx else 1
        if m0 is None:
            m0 = 1
        elem_sz = _elem_byte_size(mt)
        if isinstance(mt, CppStringType):
            byte_len = mt.length
        elif isinstance(mt, CppArrayType):
            total = 1
            for ds in (getattr(mt, 'extents', None) or []):
                dv = _try_int(ds)
                if dv is None:
                    total = 1
                    break
                total *= dv
            byte_len = total * elem_sz
        else:
            byte_len = elem_sz
        entries.append((ml, byte_len, (m_start - 1) + (m0 - 1) * elem_sz))
    return entries, has_substr, p_start


def _apply_char_buffer_data_init(em: _EquivEmit, entries: List[Tuple[str, int, int]],
                                 max_off: int,
                                 buf_size: int, has_substr: bool,
                                 buf_decl: CppVarDecl) -> None:
    """Apply DATA-init values to the shared char buffer as a static init.

    The buffer is a plain ``char[]`` (is_c_array).  When exactly one member
    has a static string-literal DATA value and that member starts at buffer
    offset 0, the value can be emitted as a string-literal initializer
    (space-padded to the member's byte length — Fortran CHARACTER assignment
    semantics; the remaining buffer bytes stay zero-initialized).  Any other
    shape (multiple DATA members, non-zero member offset, escaped or
    function-call values) falls back to the runtime body assignment — the
    buffer keeps its zero init and the DATA statement keeps its assignment.
    """
    if has_substr or not em.equiv_data_inits:
        return
    data_members = []
    for var_low, byte_len, off in entries:
        val = em.equiv_data_inits.get(var_low)
        if val is None:
            continue
        if not (isinstance(val, str) and val.startswith('"')
                and val.endswith('"')):
            return  # non-literal (e.g. hollerith) — keep body assignment
        data_members.append((var_low, byte_len, off, val))
    if len(data_members) != 1:
        return
    var_low, byte_len, off, val = data_members[0]
    if max_off - off != 0:
        return  # member not at buffer start — keep body assignment
    if byte_len > buf_size:
        return
    chars = val[1:-1]
    if "\\" in chars:
        return  # escaped chars make length/position arithmetic unsafe
    if len(chars) > byte_len:
        return
    if byte_len + 1 > buf_size:
        return  # no room for the implicit NUL — keep body assignment
    from src.cpp_ir.expressions import CppLiteral as _CppLit
    buf_decl.init_expr = _CppLit(value='"' + chars.ljust(byte_len, ' ') + '"',
                                 lit_type="CHARACTER")


def _emit_char_group_buffer(em: _EquivEmit, group: List[Any], primary_low: str,
                            prim_type: CppStringType,
                            entries: List[Tuple[str, int, int]],
                            has_substr: bool, p_start: int) -> None:
    """Build the shared char buffer + primary ref for one CHARACTER group."""
    if not any((primary_low, ml) in em.char_equiv_groups
               for ml, _, _ in entries[1:]):
        return
    max_off = max(off for _, _, off in entries)
    buf_size = max((max_off - off) + byte_len for _, byte_len, off in entries)
    if has_substr:
        buf_size += 1
    buf_name = _equiv_buf_name(em, primary_low)
    for vl, _, off in entries:
        em.char_buf_info[vl] = (buf_name, max_off, off)
    buf_decl = CppVarDecl(
        name=buf_name,
        type=CppArrayType(
            element_type=CppFundamentalType("char", 1),
            extents=[str(buf_size)],
            is_c_array=True),
        alignas=str(ALIGNAS_CHAR_BUF),
        init="{}")
    _apply_char_buffer_data_init(em, entries, max_off, buf_size, has_substr,
                                 buf_decl)
    em.char_buf_decls[buf_name] = buf_decl
    em.alias_stmts.insert(0, buf_decl)
    buf_data = buf_name
    p_off = max_off - (p_start - 1)
    if p_off:
        em.alias_stmts.append(_make_ref_decl(
            _cpp_type_name(prim_type),
            _cpp_decl_name(primary_low, em.symtab),
            CppPtrAdd(base=CppVariableRef(name=buf_data),
                      offset=str(p_off))))
    else:
        em.alias_stmts.append(_make_ref_decl(
            _cpp_type_name(prim_type),
            _cpp_decl_name(primary_low, em.symtab),
            CppVariableRef(name=buf_data)))


def _build_char_buffers(em: _EquivEmit) -> None:
    """Pre-build group-level byte buffers for different-length CHARACTER
    EQUIVALENCE groups.

    EQUIVALENCE semantics: every variable of a group shares ONE storage
    extent.  When a group has several CHARACTER members of different lengths,
    a single per-group byte buffer is the correct lowering: the primary is
    re-declared once into it and every member binds into the same buffer.
    (Per-pair buffers made the member storage symbols disagree —
    _f2c_equiv_k100_k80 vs _f2c_equiv_k100_k8 — and re-declared the primary
    repeatedly, see gap_equiv_char_multi.)  All members share the same
    alignment point; the buffer starts at the earliest member start, so
    member x sits at max_off - off_x where max_off = max over members of
    off_x.  A member of a later (bridge) group binds at
    (max_off - off_primary) + (primary_substr_start-1) - off_x.
    """
    for group in em.equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_low = primary.lower()
        if not primary or primary_low in em.char_buf_info:
            continue
        if primary_low in em.bridge_primaries:
            continue
        if group[0].get("indices", []):
            continue  # indexed primaries are handled by other code paths
        prim_sym = em.symtab.lookup(primary_low) if em.symtab else None
        if prim_sym and getattr(prim_sym, 'is_common', False):
            continue  # COMMON-backed groups bind into COMMON memory below
        prim_type = em.declared.get(primary_low)
        if not isinstance(prim_type, CppStringType):
            continue
        entries, has_substr, p_start = _char_group_entries(
            em, group, primary_low, prim_type)
        _emit_char_group_buffer(em, group, primary_low, prim_type, entries,
                                has_substr, p_start)


def _ensure_equiv_primary(em: _EquivEmit, primary_low: str,
                          safe_primary_name: str) -> None:
    """Ensure the primary variable is declared (may be implicitly typed)."""
    if primary_low in em.declared or primary_low in em.aliased_names:
        return
    _prim_cpp_type = CppFundamentalType(F2C_INTEGER_CTOR, em.int_width)
    _msym = em.symtab.lookup(primary_low) if em.symtab else None
    if _msym and _msym.cpp_type:
        _prim_cpp_type = _msym.cpp_type
    _prim_type: CppType
    if _msym and _msym.is_array and _msym.dimensions:
        extents = [str(d.upper) if d.upper and d.upper > 0 else "0"
                   for d in _msym.dimensions]
        _prim_type = CppArrayType(element_type=_prim_cpp_type, extents=extents)
        _alias_decl = CppVarDecl(name=safe_primary_name, type=_prim_type)
    else:
        _prim_type = _prim_cpp_type
        _alias_decl = CppVarDecl(name=safe_primary_name, type=_prim_type,
                                 init="{0}")
    em.body_stmts.insert(em.insert_pos, _alias_decl)
    em.insert_pos += 1
    em.declared[primary_low] = _prim_type


def _bridge_byte_offset(em: _EquivEmit, bpi: List[Any], bmi: List[Any],
                        mi: List[Any], pmi: List[Any], base_prim: str,
                        member_low: str, primary_low: str,
                        runtime_fallback: bool = False) -> Any:
    """Byte offset between a base primary and a member via linearization.

    When the subscripts are non-constant and ``runtime_fallback`` is set, a
    runtime index expression is emitted instead of silently zeroing the
    offset (audit finding 14) — a 0 offset would alias the wrong element.
    """
    bpsym = em.symtab.lookup(base_prim) if em.symtab else None
    bpsym_dims = [_try_int(_dim_to_str(d)) for d in (
        bpsym.dimensions if bpsym and bpsym.is_array
        and bpsym.dimensions else [])]
    psym = em.symtab.lookup(primary_low) if em.symtab else None
    psym_dims = [_try_int(_dim_to_str(d)) for d in (
        psym.dimensions if psym and psym.is_array
        and psym.dimensions else [])]
    msym = em.symtab.lookup(member_low) if em.symtab else None
    msym_dims = [_try_int(_dim_to_str(d)) for d in (
        msym.dimensions if msym and msym.is_array
        and msym.dimensions else [])]
    bp_lin = _linear_offset(bpi, bpsym_dims)
    p_lin = _linear_offset(pmi, psym_dims)
    bm_lin = _linear_offset(bmi, msym_dims)
    m_lin = _linear_offset(mi, msym_dims)
    if (bp_lin is not None and p_lin is not None
            and bm_lin is not None and m_lin is not None):
        return bp_lin - p_lin + m_lin - bm_lin
    bp0 = _try_int(_expr_val(bpi[0])) if bpi else 1
    bm0 = _try_int(_expr_val(bmi[0])) if bmi else 1
    m0 = _try_int(_expr_val(mi[0])) if mi else 1
    p0 = _try_int(_expr_val(pmi[0])) if pmi else 1
    if runtime_fallback and (bp0 is None or bm0 is None
                             or m0 is None or p0 is None):
        bpv = _expr_val(bpi[0]) if bpi else "1"
        bmv = _expr_val(bmi[0]) if bmi else "1"
        mv = _expr_val(mi[0]) if mi else "1"
        pv = _expr_val(pmi[0]) if pmi else "1"
        return f"({bpv} - {bmv} + {mv} - {pv})"
    if bp0 is None or bm0 is None or m0 is None or p0 is None:
        # A non-constant subscript with no runtime fallback.  The integer
        # linearization above does not apply (``_linear_offset`` returned
        # None for the same reason), and any integer substituted here would
        # silently alias the WRONG element — the failure mode audit finding
        # 14 fixed on the runtime path.  The bridge caller passes
        # ``runtime_fallback=True`` precisely so this cannot be reached;
        # reaching it means the caller broke that contract, so say so
        # instead of raising an opaque TypeError from the arithmetic.
        raise ValueError(
            f"non-constant EQUIVALENCE subscript for {member_low!r} "
            f"(base {base_prim!r}, primary {primary_low!r}) without a "
            "runtime fallback")
    return (bp0 - bm0 + m0 - p0)


def _bridge_base_addr(em: _EquivEmit, base_prim: str,
                      base_is_common_ref: bool) -> CppExpression:
    """Address-of-base expression for a bridge alias."""
    base_sym = em.symtab.lookup(base_prim) if em.symtab else None
    if base_is_common_ref:
        return CppVariableRef(
            name=f"{_cpp_decl_name(base_prim, em.symtab)}._ptr")
    if base_sym and base_sym.is_array:
        return CppDataRef(inner=CppVariableRef(
            name=_cpp_decl_name(base_prim, em.symtab)))
    return CppAddrOf(inner=CppVariableRef(
        name=_cpp_decl_name(base_prim, em.symtab)))


def _emit_bridge_array_alias(em: _EquivEmit, primary_low: str,
                             ptype_name: str, member_elem_name: str,
                             base_prim: str, byte_off: Any, psym: HirSymbol,
                             base_is_common_ref: bool) -> None:
    """Emit an array-view alias for a bridge primary."""
    dims = [_dim_to_str(d) for d in psym.dimensions]
    rank = len(dims)
    base_sym = em.symtab.lookup(base_prim) if em.symtab else None
    base_elem_name = (_cpp_type_name(base_sym.cpp_type)
                      if base_sym and base_sym.cpp_type else "")
    base_is_typed = (_is_typed_equiv_type(ptype_name)
                     and base_sym and base_sym.is_array
                     and base_elem_name == ptype_name)
    alias_ptr: CppExpression
    if base_is_typed:
        alias_ptr = CppPtrAdd(
            base=CppDataRef(inner=CppVariableRef(
                name=_cpp_decl_name(base_prim, em.symtab))),
            offset=str(byte_off))
    else:
        addr_expr = _bridge_base_addr(em, base_prim, base_is_common_ref)
        alias_ptr = CppReinterpretCast(
            target_type=f"{ptype_name}*",
            inner=CppPtrAdd(
                base=CppReinterpretCast(target_type="char*",
                                        inner=addr_expr),
                offset=_offset_str(str(byte_off), member_elem_name)))
    em.alias_stmts.append(CppVarDecl(
        name=_cpp_decl_name(primary_low, em.symtab),
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[ptype_name, str(rank)],
            ctor_args=[
                alias_ptr,
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(rank)],
                    is_aggregate=True,
                    ctor_args=[CppLiteral(value=d) for d in dims])
            ])))


def _emit_bridge_scalar_alias(em: _EquivEmit, primary_low: str,
                              ptype_name: str, member_elem_name: str,
                              base_prim: str, byte_off: Any,
                              base_is_common_ref: bool) -> None:
    """Emit a scalar reference alias for a bridge primary."""
    addr_expr = _bridge_base_addr(em, base_prim, base_is_common_ref)
    em.alias_stmts.append(_make_ref_decl(
        ptype_name, _cpp_decl_name(primary_low, em.symtab),
        CppPtrAdd(
            base=CppReinterpretCast(target_type="char*", inner=addr_expr),
            offset=_offset_str(str(byte_off), member_elem_name))))


def _emit_bridge_primary(em: _EquivEmit, group: List[Any], primary_low: str,
                         primary_idx: List[Any],
                         safe_primary_name: str) -> bool:
    """Pre-emit a bridge alias for a bridge primary before member processing.

    Member aliases can then safely reference the primary.  Buffer-redirect
    primaries are excluded: the shared buffer already re-declared them as
    views, and a second bridge alias would be a duplicate declaration (same
    name, different type).
    """
    if primary_low not in em.bridge_primaries \
            or primary_low in em.buffer_redirect_primaries:
        return False
    for bm in group[1:]:
        bmn = bm.get("name", "") if isinstance(bm, dict) else ""
        bml = bmn.lower()
        if bml not in em.alias_member_base:
            continue
        base_prim, bpi, bmi = em.alias_member_base[bml]
        if base_prim.lower() == primary_low:
            continue
        mi = bm.get("indices", [])
        byte_off = _bridge_byte_offset(
            em, bpi, bmi, mi, primary_idx, base_prim, bml, primary_low,
            runtime_fallback=True)
        ptype = em.declared.get(primary_low)
        ptype_name = _cpp_type_name(ptype) if ptype else F2C_INTEGER_NAME
        member_elem_name = (_cpp_type_name(em.declared.get(bml))
                            if em.declared.get(bml) else ptype_name)
        psym = em.symtab.lookup(primary_low) if em.symtab else None
        p_is_arr = bool(psym and psym.is_array and psym.dimensions)
        base_type = em.declared.get(base_prim)
        base_is_common_ref = (isinstance(base_type, CppTemplateType)
                              and base_type.kind == KIND_COMMON_REF)
        if p_is_arr:
            assert psym is not None
            _emit_bridge_array_alias(em, primary_low, ptype_name,
                                     member_elem_name, base_prim, byte_off,
                                     psym, base_is_common_ref)
        else:
            _emit_bridge_scalar_alias(em, primary_low, ptype_name,
                                      member_elem_name, base_prim, byte_off,
                                      base_is_common_ref)
        return True
    return False


def _emit_already_aliased_member(em: _EquivEmit, group: List[Any],
                                 member: dict, mlow: str, primary_low: str,
                                 primary_idx: List[Any],
                                 pre_emitted_bridge: bool) -> bool:
    """Emit a transitive alias for an already-emitted bridge member.

    This member was already aliased by a previous group.  If the current
    primary is a bridge primary (its declaration was removed), create a
    transitive alias pointing to the base primary.
    """
    if not (primary_low in em.bridge_primaries
            and primary_low not in em.buffer_redirect_primaries
            and not pre_emitted_bridge and mlow in em.alias_member_base):
        return False
    base_prim, bpi, bmi = em.alias_member_base[mlow]
    if base_prim.lower() == primary_low:
        return False
    mi = member.get("indices", [])
    byte_off = _bridge_byte_offset(em, bpi, bmi, mi, primary_idx, base_prim,
                                   mlow, primary_low)
    ptype = em.declared.get(primary_low)
    ptype_name = _cpp_type_name(ptype) if ptype else F2C_INTEGER_NAME
    member_elem_name = (_cpp_type_name(em.declared.get(mlow))
                        if em.declared.get(mlow) else ptype_name)
    psym = em.symtab.lookup(primary_low) if em.symtab else None
    p_is_arr = bool(psym and psym.is_array and psym.dimensions)
    base_type = em.declared.get(base_prim)
    base_is_common_ref = (isinstance(base_type, CppTemplateType)
                          and base_type.kind == KIND_COMMON_REF)
    if p_is_arr:
        assert psym is not None
        _emit_bridge_array_alias(em, primary_low, ptype_name,
                                 member_elem_name, base_prim, byte_off, psym,
                                 base_is_common_ref)
    else:
        _emit_bridge_scalar_alias(em, primary_low, ptype_name,
                                  member_elem_name, base_prim, byte_off,
                                  base_is_common_ref)
    return True


def _member_mtype(em: _EquivEmit, mlow: str) -> CppType:
    """Resolve the member's C++ type (Cray-pointer aware)."""
    mtype = em.declared.get(mlow)
    if mtype is not None:
        return mtype
    alias_sym = em.symtab.lookup(mlow) if em.symtab else None
    if alias_sym and alias_sym.cpp_type \
            and not is_void_cpp_type(alias_sym.cpp_type):
        return alias_sym.cpp_type
    return CppFundamentalType(F2C_INTEGER_CTOR, em.int_width)


def _emit_indexed_pointer_alias(em: _EquivEmit, safe_mlow: str,
                                cpp_name: str, safe_primary_name: str,
                                primary_idx: List[Any],
                                member_idx: List[Any]) -> None:
    """Pointer alias for an indexed member into an indexed primary."""
    p0 = _expr_val(primary_idx[0])
    m0 = _expr_val(member_idx[0])
    em.alias_stmts.append(CppVarDecl(
        name=safe_mlow,
        type=CppPointerType(pointee_type=CppFundamentalType(cpp_name, 0)),
        init_expr=CppReinterpretCast(
            target_type=f"{cpp_name}*",
            inner=CppAddrOf(inner=CppFortranArrayRef(
                name=safe_primary_name,
                indices=[CppLiteral(value=f"({p0} - {m0}) + 1")])))))


def _indexed_primary_addr(em: _EquivEmit, safe_primary_name: str,
                          primary_low: str, prim_is_arr: bool) -> CppExpression:
    """Address-of-primary expression for an indexed-primary alias."""
    prim_type = em.declared.get(primary_low)
    prim_is_common_ref = (isinstance(prim_type, CppTemplateType)
                          and prim_type.kind == KIND_COMMON_REF)
    if prim_is_arr:
        return CppDataRef(inner=CppVariableRef(name=safe_primary_name))
    if prim_is_common_ref:
        return CppVariableRef(name=f"{safe_primary_name}._ptr")
    return CppAddrOf(inner=CppVariableRef(name=safe_primary_name))


def _primary_index_offset(em: _EquivEmit, p0: Any,
                          prim_sym2: Optional[HirSymbol], cpp_name: str) -> str:
    """Byte offset of an indexed primary element: (index-1) * element size.

    Uses the primary's element type for stride calculation — when the primary
    is an array with an index (e.g. s3(2)), the offset is
    (index-1) * sizeof(element), NOT sizeof(member).
    """
    stride_name = _equiv_primary_elem_name(prim_sym2, cpp_name)
    p0i = _try_int(p0)
    if p0i is not None:
        return _offset_str(str(p0i - 1), stride_name)
    return f"({p0} - 1) * static_cast<int>(sizeof({stride_name}))"


def _emit_member_indexed_primary(em: _EquivEmit, safe_mlow: str,
                                 cpp_name: str, safe_primary_name: str,
                                 primary_low: str, primary_idx: List[Any],
                                 prim_sym2: Optional[HirSymbol],
                                 prim_is_arr: Any, alias_is_arr: Any,
                                 alias_dims: Any) -> None:
    """Alias for a scalar member into an indexed primary."""
    p0 = _expr_val(primary_idx[0])
    addr_expr = _indexed_primary_addr(em, safe_primary_name, primary_low,
                                      prim_is_arr)
    p0_off = _primary_index_offset(em, p0, prim_sym2, cpp_name)
    if alias_is_arr and alias_dims:
        dim_strs = [_dim_to_str(d) for d in alias_dims]
        rank = len(dim_strs)
        em.alias_stmts.append(CppVarDecl(
            name=safe_mlow, type=CppFundamentalType("auto", 0),
            init_expr=CppTemplateInstantiation(
                template_name=ARR_TEMPLATE,
                template_args=[cpp_name, str(rank)],
                ctor_args=[
                    CppReinterpretCast(
                        target_type=f"{cpp_name}*",
                        inner=CppPtrAdd(
                            base=CppReinterpretCast(target_type="char*",
                                                    inner=addr_expr),
                            offset=p0_off)),
                    CppTemplateInstantiation(
                        template_name="std::array",
                        template_args=["int", str(rank)],
                        is_aggregate=True,
                        ctor_args=[CppLiteral(value=d) for d in dim_strs])
                ])))
    else:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppPtrAdd(
                base=CppReinterpretCast(target_type="char*", inner=addr_expr),
                offset=p0_off)))


def _alias_dim_strs_and_total(alias_dims: List[Any]) -> Tuple[List[str], int]:
    """Dimension strings + element-count product of the member array."""
    dim_strs = [_dim_to_str(d) for d in alias_dims]
    total = 1
    for ds in dim_strs:
        dv = _try_int(ds)
        if dv is None:
            total = 0
            break
        total *= dv
    return dim_strs, total


def _array_view_offsets(em: _EquivEmit, group: List[Any], member: Any,
                        prim_type: Optional[CppType], mtype: Optional[CppType],
                        primary_idx: List[Any], member_idx: List[Any],
                        cpp_name: str,
                        prim_sym2: Optional[HirSymbol]) -> str:
    """Byte offset between the indexed pair.

    EQUIVALENCE (P(p0), M(m0)) shares the same starting byte, so M's storage
    base sits at P's base plus the difference of each member's OWN in-variable
    byte offset.  A single sizeof() is wrong when the pair mixes element sizes
    (e.g. COMPLEX*16 vs REAL*4).
    """
    p0 = _expr_val(primary_idx[0])
    m0 = _expr_val(member_idx[0])
    p0i = _try_int(p0)
    m0i = _try_int(m0)
    if p0i is not None and m0i is not None:
        alias_off = str(_byte_in_var(group[0], prim_type, em.symtab,
                                     em.int_width)
                        - _byte_in_var(member, mtype, em.symtab,
                                       em.int_width))
    else:
        # Non-constant subscript (defensive; EQUIVALENCE subscripts are
        # constants per the standard): keep a runtime expression with each
        # member's own element size.
        prim_elem_name = _equiv_primary_elem_name(prim_sym2, cpp_name)
        alias_off = (f"(({p0} - 1) * static_cast<int>(sizeof({prim_elem_name}))"
                     f" - ({m0} - 1) * static_cast<int>(sizeof({cpp_name})))")
    return alias_off


def _prim_byte_extent(em: _EquivEmit, prim_sym2: Optional[HirSymbol]) -> int:
    """Byte extent of an array primary (0 when symbolic/unknown)."""
    extent = 1
    pt = None
    if prim_sym2 and hasattr(prim_sym2, 'cpp_type'):
        pt = prim_sym2.cpp_type
        if isinstance(pt, CppArrayType) and pt.extents:
            for e in pt.extents:
                ev = _try_int(e)
                if ev is None:
                    extent = 0
                    break
                extent *= ev
        elif isinstance(pt, CppArrayType):
            extent = 0
    elem_size = _elem_byte_size(pt) if pt else 4
    return extent * elem_size


def _emit_redirect_primary_view(em: _EquivEmit, primary_low: str,
                                buf_name: str, byte_off: Any,
                                prim_sym2: Optional[HirSymbol]) -> None:
    """Redirect a buffer-redirect primary to a newly created buffer."""
    prim_ptype = em.declared.get(primary_low)
    prim_tname = _cpp_type_name(prim_ptype) if prim_ptype else F2C_INTEGER_NAME
    prim_dims = []
    if prim_sym2 and prim_sym2.dimensions:
        prim_dims = [_dim_to_str(d) for d in prim_sym2.dimensions]
    elif isinstance(prim_ptype, CppArrayType) and prim_ptype.extents:
        prim_dims = [str(e) for e in prim_ptype.extents]
    if not prim_dims:
        return
    prim_rank = len(prim_dims)
    p_off = str(int(-byte_off)) if byte_off < 0 else "0"
    prim_addr = CppReinterpretCast(
        target_type=f"{prim_tname}*",
        inner=CppPtrAdd(
            base=CppReinterpretCast(
                target_type="char*",
                inner=CppVariableRef(name=buf_name)),
            offset=p_off))
    em.alias_stmts.append(CppVarDecl(
        name=_cpp_decl_name(primary_low, em.symtab),
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[prim_tname, str(prim_rank)],
            ctor_args=[
                prim_addr,
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(prim_rank)],
                    is_aggregate=True,
                    ctor_args=[CppLiteral(value=d) for d in prim_dims])
            ])))


def _array_view_buf_needed(em: _EquivEmit, group: List[Any], member: Any,
                           prim_type: Optional[CppType],
                           alias_type: Optional[CppType], alias_total: int,
                           prim_sym2: Optional[HirSymbol]
                           ) -> Optional[Tuple[Any, int]]:
    """(byte_off, buf_needed_byte) when the pair overflows the primary.

    Returns None when no shared buffer is needed (the alias fits inside the
    primary's storage).
    """
    prim_byte_extent = _prim_byte_extent(em, prim_sym2)
    alias_elem_size = _elem_byte_size(alias_type)
    alias_byte_total = alias_total * alias_elem_size
    byte_off = (_byte_in_var(group[0], prim_type, em.symtab, em.int_width)
                - _byte_in_var(member, alias_type, em.symtab, em.int_width))
    if not ((byte_off + alias_byte_total > prim_byte_extent or byte_off < 0)
            and alias_byte_total > 0):
        return None
    if byte_off >= 0:
        buf_needed_byte = max(prim_byte_extent, byte_off + alias_byte_total)
    else:
        buf_needed_byte = max(prim_byte_extent - byte_off, alias_byte_total)
    return byte_off, buf_needed_byte


def _array_view_chain_addr(em: _EquivEmit, primary_low: str, mlow: str,
                           shared_buf: tuple, alias_off: Any
                           ) -> Tuple[str, Any]:
    """(addr_prim, alias_off) into a pre-created component buffer."""
    sb_name, _sb_cpp_name, _sb_extent, _sb_low = shared_buf
    buf_name = sb_name
    # Position the member relative to the primary's byte offset inside the
    # shared component buffer.
    ppos = em.equiv_var_offsets.get(primary_low)
    mpos = em.equiv_var_offsets.get(mlow)
    if ppos is not None and mpos is not None:
        if ppos:
            return f"{buf_name} + {ppos}", str(mpos - ppos)
        return buf_name, str(mpos - ppos)
    sb_low_val = int(_sb_low) if _sb_low.lstrip('-').isdigit() else 0
    if sb_low_val < 0:
        return f"{buf_name} + {-sb_low_val}", alias_off
    return buf_name, alias_off


def _array_view_pair_buffer(em: _EquivEmit, primary_low: str, mlow: str,
                            byte_off: Any, buf_needed_byte: int,
                            prim_sym2: Optional[HirSymbol], alias_off: Any
                            ) -> Tuple[str, Any]:
    """(addr_prim, alias_off) into a dedicated per-pair buffer."""
    buf_name = _equiv_buf_name(em, f"{primary_low}_{mlow}")
    if not dedup_stmt_by_text(em.alias_stmts, buf_name):
        em.alias_stmts.insert(0, CppVarDecl(
            name=buf_name,
            type=CppArrayType(
                element_type=CppFundamentalType("char", 1),
                extents=[str(buf_needed_byte)],
                is_c_array=True),
            alignas=str(ALIGNAS_CHAR_BUF),
            init="{}"))
        if primary_low in em.buffer_redirect_primaries:
            _emit_redirect_primary_view(em, primary_low, buf_name, byte_off,
                                        prim_sym2)
    if byte_off < 0:
        return buf_name, "0"
    return f"{buf_name} + {int(byte_off)}", alias_off


def _array_view_buf_addr(em: _EquivEmit, group: List[Any], member: Any,
                         primary_low: str, mlow: str,
                         prim_type: Optional[CppType],
                         alias_type: Optional[CppType], alias_total: int,
                         prim_sym2: Optional[HirSymbol], prim_is_arr: bool,
                         prim_is_common_ref: bool, prim_is_common: bool,
                         addr_prim: str, alias_off: Any) -> Tuple[str, Any]:
    """Resolve (addr_prim, alias_off) with shared-buffer redirect handling.

    When the member's alias runs past the primary's byte extent (or before
    it), the pair is redirected to a shared byte buffer — either a
    pre-created component buffer (chain_buffers) or a dedicated per-pair
    buffer created here.
    """
    if not (prim_is_arr and not prim_is_common_ref and not prim_is_common
            and primary_low not in em.common_anchored
            and alias_total > 0):
        return addr_prim, alias_off
    res = _array_view_buf_needed(em, group, member, prim_type, alias_type,
                                 alias_total, prim_sym2)
    if res is None:
        return addr_prim, alias_off
    byte_off, buf_needed_byte = res
    if byte_off < 0:
        alias_off = "0"
    shared_buf = em.chain_buffers.get(primary_low) \
        or em.chain_buffers.get(mlow)
    if shared_buf:
        return _array_view_chain_addr(em, primary_low, mlow, shared_buf,
                                      alias_off)
    return _array_view_pair_buffer(em, primary_low, mlow, byte_off,
                                   buf_needed_byte, prim_sym2, alias_off)


def _emit_array_view_alias(em: _EquivEmit, safe_mlow: str, cpp_name: str,
                           addr_prim: str, alias_off: Any,
                           alias_dim_strs: List[str]) -> None:
    """Emit the array-view alias declaration for the member."""
    alias_ptr = CppReinterpretCast(
        target_type=f"{cpp_name}*",
        inner=CppPtrAdd(
            base=CppReinterpretCast(
                target_type="char*",
                inner=CppVariableRef(name=addr_prim)),
            offset=alias_off))
    em.alias_stmts.append(CppVarDecl(
        name=safe_mlow,
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[cpp_name, str(len(alias_dim_strs))],
            ctor_args=[
                alias_ptr,
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(len(alias_dim_strs))],
                    is_aggregate=True,
                    ctor_args=[CppLiteral(value=a) for a in alias_dim_strs])
            ])))


def _emit_member_array_view(em: _EquivEmit, group: List[Any], member: Any,
                            primary_low: str, mlow: str, safe_mlow: str,
                            safe_primary_name: str, primary_idx: List[Any],
                            member_idx: List[Any], mtype: Optional[CppType],
                            cpp_name: str, alias_dims: List[Any],
                            prim_sym2: Optional[HirSymbol], prim_is_arr: Any,
                            prim_is_common: Any) -> None:
    """Full array-view alias for an indexed member into an indexed primary."""
    alias_dim_strs, alias_total = _alias_dim_strs_and_total(alias_dims)
    prim_type = em.declared.get(primary_low)
    prim_is_common_ref = (isinstance(prim_type, CppTemplateType)
                          and prim_type.kind == KIND_COMMON_REF)
    alias_off = _array_view_offsets(
        em, group, member, prim_type, mtype, primary_idx, member_idx,
        cpp_name, prim_sym2)
    if prim_is_arr:
        addr_prim = f"{safe_primary_name}.data()"
    elif prim_is_common_ref:
        addr_prim = f"{safe_primary_name}._ptr"
    else:
        addr_prim = f"&{safe_primary_name}"
    addr_prim, alias_off = _array_view_buf_addr(
        em, group, member, primary_low, mlow, prim_type, mtype, alias_total,
        prim_sym2, prim_is_arr, prim_is_common_ref, prim_is_common,
        addr_prim, alias_off)
    _emit_array_view_alias(em, safe_mlow, cpp_name, addr_prim, alias_off,
                           alias_dim_strs)


def _emit_unindexed_prim_arr_view(em: _EquivEmit, safe_mlow: str,
                                  cpp_name: str, safe_primary_name: str,
                                  dim_strs: List[str]) -> None:
    """Array-view alias for an unindexed array primary."""
    rank = len(dim_strs)
    em.alias_stmts.append(CppVarDecl(
        name=safe_mlow, type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[cpp_name, str(rank)],
            ctor_args=[
                CppReinterpretCast(
                    target_type=f"{cpp_name}*",
                    inner=CppReinterpretCast(
                        target_type="char*",
                        inner=CppDataRef(inner=CppVariableRef(
                            name=safe_primary_name)))),
                CppTemplateInstantiation(
                    template_name="std::array",
                    template_args=["int", str(rank)],
                    is_aggregate=True,
                    ctor_args=[CppLiteral(value=d) for d in dim_strs])
            ])))


def _scalar_primary_arr_ptr(em: _EquivEmit, cpp_name: str,
                            safe_primary_name: str,
                            member_idx: List[Any], alias_dims: List[Any]
                            ) -> CppExpression:
    """Pointer to the member's storage base for a scalar primary.

    The member's storage starts at the shared position minus its own leading
    index offset.  EQUIVALENCE (X, A(3)) means A(1) sits (3-1)*sizeof(elem)
    bytes before X.
    """
    arr_ptr = None
    if member_idx:
        mi_dims = []
        mi_ok = True
        for di in alias_dims:
            dv = _try_int(_dim_to_str(di))
            if dv is None:
                mi_ok = False
                break
            mi_dims.append(dv)
        if mi_ok:
            m_lin = _linear_offset(member_idx, mi_dims)
            if m_lin is not None and m_lin > 0:
                arr_ptr = CppReinterpretCast(
                    target_type=f"{cpp_name}*",
                    inner=CppPtrAdd(
                        base=CppReinterpretCast(
                            target_type="char*",
                            inner=CppAddrOf(inner=CppVariableRef(
                                name=safe_primary_name))),
                        offset=_offset_str(str(-m_lin), cpp_name)))
    if arr_ptr is None:
        arr_ptr = CppReinterpretCast(
            target_type=f"{cpp_name}*",
            inner=CppReinterpretCast(
                target_type="char*",
                inner=CppAddrOf(inner=CppVariableRef(
                    name=safe_primary_name))))
    return arr_ptr


def _emit_scalar_primary_arr_member(em: _EquivEmit, safe_mlow: str,
                                    cpp_name: str, safe_primary_name: str,
                                    member_idx: List[Any],
                                    alias_dims: List[Any],
                                    dim_strs: List[str], rank: int) -> None:
    """Array-view alias for a member of a scalar (unindexed) primary."""
    arr_ptr = _scalar_primary_arr_ptr(em, cpp_name, safe_primary_name,
                                      member_idx, alias_dims)
    em.alias_stmts.append(CppVarDecl(
        name=safe_mlow,
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[cpp_name, str(rank)],
            ctor_args=[
                arr_ptr,
                CppTemplateInstantiation(
                    template_name="std::array",
                    is_aggregate=True,
                    template_args=["int", str(rank)],
                    ctor_args=[CppLiteral(value=d) for d in dim_strs])
            ])))


def _char_aliased_chain_off(em: _EquivEmit, primary_low: str,
                            mlow: str) -> Tuple[str, Any]:
    """(buf_name, buf_off) for a component-level shared buffer member."""
    sb_name, _sb_cpp_name, _sb_extent, _sb_low = em.chain_buffers[primary_low]
    mpos = em.equiv_var_offsets.get(mlow)
    buf_off = mpos if mpos is not None else 0
    return sb_name, buf_off


def _char_aliased_group_off(em: _EquivEmit, group: List[Any], member: Any,
                            primary_low: str, mlow: str,
                            mtype: Optional[CppType], elem_sz: int,
                            alias_total: int) -> Tuple[str, Any, bool]:
    """(buf_name, buf_off, use_group_buf) for a group-buffer member."""
    buf_name, buf_max_off, buf_prim_off = em.char_buf_info[primary_low]
    m_ss_raw = member.get("substr_start")
    m_ss = _try_int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
    if m_ss is None:
        m_ss = 1
    p_ss_raw = group[0].get("substr_start") if isinstance(group[0], dict) else None
    p_ss = _try_int(p_ss_raw.get("value", 1)) if isinstance(p_ss_raw, dict) else 1
    if p_ss is None:
        p_ss = 1
    buf_off = ((buf_max_off - buf_prim_off) + (p_ss - 1) - (m_ss - 1))
    midx = member.get("indices", [])
    if midx:
        m0 = _try_int(_expr_val(midx[0]))
        if m0 is not None and m0 > 1:
            buf_off -= (m0 - 1) * elem_sz
    if buf_off < 0:
        return buf_name, buf_off, False
    use_group_buf = True
    need = buf_off + alias_total * elem_sz
    decl = em.char_buf_decls.get(buf_name)
    if decl is not None and isinstance(decl.type, CppArrayType):
        cur = _try_int(decl.type.extents[0]) or 0
        if need > cur:
            decl.type.extents = [str(need)]
    return buf_name, buf_off, use_group_buf


def _char_aliased_new_buffer(em: _EquivEmit, primary_low: str, mlow: str,
                             p_len: Any, alias_total: int,
                             elem_sz: int) -> str:
    """Create a dedicated per-pair buffer and re-declare the primary."""
    buf_size = max(p_len, alias_total * elem_sz)
    buf_name = _equiv_buf_name(em, f"{primary_low}_{mlow}")
    if not dedup_stmt_by_text(em.alias_stmts, buf_name):
        em.alias_stmts.insert(0, CppVarDecl(
            name=buf_name,
            type=CppArrayType(
                element_type=CppFundamentalType("char", 1),
                extents=[str(buf_size)],
                is_c_array=True),
            alignas=str(ALIGNAS_CHAR_BUF),
            init="{}"))
    if primary_low not in em.char_buf_info:
        em.alias_stmts.append(_make_ref_decl(
            _cpp_type_name(em.declared.get(primary_low)),
            _cpp_decl_name(primary_low, em.symtab),
            CppVariableRef(name=buf_name)))
    return buf_name


def _char_aliased_buffer(em: _EquivEmit, group: List[Any], member: Any,
                         primary_low: str, mlow: str,
                         mtype: Any, dim_strs: List[str],
                         p_len: Any) -> Tuple[str, Any, bool]:
    """(buf_name, buf_off, use_group_buf) for a char-mismatch array member.

    The alias is an array view into the group's shared buffer (allocated by
    the pre-scan when the group has different-length CHARACTER members);
    otherwise a dedicated buffer is created and the primary re-declared into
    it.  Component-level buffers are never duplicated — that would split one
    EQUIVALENCE component across two storages.
    """
    alias_total = 1
    for ds in dim_strs:
        dv = _try_int(ds)
        if dv is None:
            alias_total = 1
            break
        alias_total *= dv
    elem_sz = em.int_width
    if isinstance(mtype, CppArrayType):
        et = mtype.element_type
        elem_sz = et.length if hasattr(et, 'length') else em.int_width
    if primary_low in em.chain_buffers:
        buf_name, buf_off = _char_aliased_chain_off(em, primary_low, mlow)
        return buf_name, buf_off, True
    if primary_low in em.char_buf_info:
        return _char_aliased_group_off(
            em, group, member, primary_low, mlow, mtype, elem_sz,
            alias_total)
    buf_name = _char_aliased_new_buffer(em, primary_low, mlow, p_len,
                                        alias_total, elem_sz)
    return buf_name, 0, False


def _emit_char_aliased_view(em: _EquivEmit, safe_mlow: str, cpp_name: str,
                            buf_name: str, buf_off: Any, rank: int,
                            dim_strs: List[str]) -> None:
    """Array-view alias into a char buffer at a resolved byte offset."""
    buf_data = buf_name
    arr_addr: CppExpression = CppVariableRef(name=buf_data)
    if buf_off:
        arr_addr = CppPtrAdd(
            base=CppReinterpretCast(
                target_type="char*",
                inner=CppVariableRef(name=buf_data)),
            offset=str(buf_off))
    em.alias_stmts.append(CppVarDecl(
        name=safe_mlow,
        type=CppFundamentalType("auto", 0),
        init_expr=CppTemplateInstantiation(
            template_name=ARR_TEMPLATE,
            template_args=[cpp_name, str(rank)],
            ctor_args=[
                CppReinterpretCast(target_type=f"{cpp_name}*",
                                   inner=arr_addr),
                CppTemplateInstantiation(
                    template_name="std::array",
                    is_aggregate=True,
                    template_args=["int", str(rank)],
                    ctor_args=[CppLiteral(value=d) for d in dim_strs])
            ])))


def _emit_unindexed_char_aliased(em: _EquivEmit, group: List[Any],
                                 member: Any, primary_low: str, mlow: str,
                                 safe_mlow: str, mtype: Any,
                                 cpp_name: str, dim_strs: List[str],
                                 rank: int) -> None:
    """Array-view alias for a member of an unindexed aliased primary."""
    prim_type = em.declared.get(primary_low)
    p_len = (prim_type.length if isinstance(prim_type, CppStringType)
             else em.int_width)
    buf_name, buf_off, _use_group_buf = _char_aliased_buffer(
        em, group, member, primary_low, mlow, mtype, dim_strs, p_len)
    _emit_char_aliased_view(em, safe_mlow, cpp_name, buf_name, buf_off, rank,
                            dim_strs)


def _char_group_member_bind(em: _EquivEmit, group: List[Any], member: Any,
                            primary_low: str, mlow: str, safe_mlow: str,
                            cpp_name: str,
                            mtype: Optional[CppType]) -> bool:
    """Bind a CHAR-group member into the pre-scan group buffer.

    All members of the group share one storage extent, per EQUIVALENCE
    semantics.  The member sits at the primary's buffer position plus its
    current substring start, minus this member's own in-variable offset.
    Returns True when bound (or when the buffer grew to cover it).
    """
    if primary_low not in em.char_buf_info:
        return False
    buf_name, buf_max_off, buf_prim_off = em.char_buf_info[primary_low]
    m_ss_raw = member.get("substr_start")
    m_ss = _try_int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
    if m_ss is None:
        m_ss = 1
    p_ss_raw = group[0].get("substr_start") if isinstance(group[0], dict) else None
    p_ss = _try_int(p_ss_raw.get("value", 1)) if isinstance(p_ss_raw, dict) else 1
    if p_ss is None:
        p_ss = 1
    m_off = (buf_max_off - buf_prim_off) + (p_ss - 1) - (m_ss - 1)
    midx = member.get("indices", [])
    if midx:
        m0 = _try_int(_expr_val(midx[0]))
        if m0 is not None and m0 > 1:
            m_off -= (m0 - 1) * _elem_byte_size(mtype)
    if m_off < 0:
        return False
    buf_data = buf_name
    need = m_off + _char_length(mtype, em.int_width)
    decl = em.char_buf_decls.get(buf_name)
    if decl is not None and isinstance(decl.type, CppArrayType):
        cur = _try_int(decl.type.extents[0]) or 0
        if need > cur:
            decl.type.extents = [str(need)]
    if m_off:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppPtrAdd(base=CppVariableRef(name=buf_data),
                      offset=str(m_off))))
    else:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppVariableRef(name=buf_data)))
    return True


def _group_all_starts(em: _EquivEmit, group: List[Any]
                      ) -> Tuple[List[int], Optional[int]]:
    """Every member's substring-start value plus the primary's start."""
    all_starts = []
    p_ss = None
    if isinstance(group[0], dict):
        ss = group[0].get("substr_start")
        if ss and isinstance(ss, dict):
            p_ss = int(ss.get("value", 1))
            all_starts.append(p_ss)
    for gmember in group[1:]:
        if isinstance(gmember, dict):
            ss = gmember.get("substr_start")
            if ss and isinstance(ss, dict):
                all_starts.append(int(ss.get("value", 1)))
    return all_starts, p_ss


def _emit_char_group_all_starts_refs(em: _EquivEmit, group: List[Any],
                                     member: Any, primary_low: str,
                                     mlow: str, safe_mlow: str, cpp_name: str,
                                     mtype: Optional[CppType],
                                     prim_type: Optional[CppType],
                                     all_starts: List[int],
                                     p_ss: Optional[int]) -> None:
    """Shared-buffer fallback driven by every member's substring start."""
    max_ss = max(all_starts)
    p_off = max_ss - (p_ss or 1)
    m_ss_raw = member.get("substr_start")
    m_ss = int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
    m_off = max_ss - m_ss
    p_len = _char_length(prim_type)
    m_len = _char_length(mtype)
    buf_size = max(p_off + p_len, m_off + m_len) + 1
    buf_name = _equiv_buf_name(em, f"{primary_low}_{mlow}")
    if not dedup_stmt_by_text(em.alias_stmts, buf_name):
        em.alias_stmts.insert(0, CppVarDecl(
            name=buf_name,
            type=CppArrayType(
                element_type=CppFundamentalType("char", 1),
                extents=[str(buf_size)],
                is_c_array=True),
            alignas=str(ALIGNAS_CHAR_BUF),
            init="{}"))
    p_type_name = _cpp_type_name(prim_type)
    buf_data = buf_name
    if primary_low not in em.char_buf_info:
        if p_off:
            em.alias_stmts.append(_make_ref_decl(
                p_type_name, _cpp_decl_name(primary_low, em.symtab),
                CppPtrAdd(base=CppVariableRef(name=buf_data),
                          offset=str(p_off))))
        else:
            em.alias_stmts.append(_make_ref_decl(
                p_type_name, _cpp_decl_name(primary_low, em.symtab),
                CppVariableRef(name=buf_data)))
    if m_off:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppPtrAdd(base=CppVariableRef(name=buf_data),
                      offset=str(m_off))))
    else:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppVariableRef(name=buf_data)))


def _char_group_all_starts_buffer(em: _EquivEmit, group: List[Any],
                                  member: Any, primary_low: str, mlow: str,
                                  safe_mlow: str, cpp_name: str,
                                  mtype: Optional[CppType],
                                  prim_type: Optional[CppType]) -> bool:
    """Shared-buffer fallback for a CHAR-group member, when applicable."""
    all_starts, p_ss = _group_all_starts(em, group)
    if not all_starts:
        return False
    _emit_char_group_all_starts_refs(
        em, group, member, primary_low, mlow, safe_mlow, cpp_name, mtype,
        prim_type, all_starts, p_ss)
    return True


def _char_group_common_or_buffer(em: _EquivEmit, primary_low: str, mlow: str,
                                 safe_mlow: str, cpp_name: str,
                                 mtype: Optional[CppType],
                                 prim_type: Optional[CppType],
                                 prim_is_arr: bool,
                                 prim_is_common: bool) -> None:
    """CHARACTER variables of different lengths sharing storage.

    For COMMON-backed primaries, alias directly to COMMON memory instead of
    creating an unlinked buffer.
    """
    if prim_is_common:
        if prim_is_arr:
            em.alias_stmts.append(_make_ref_decl(
                cpp_name, safe_mlow,
                CppDataRef(inner=CppVariableRef(
                    name=_cpp_decl_name(primary_low, em.symtab)))))
        elif isinstance(prim_type, CppTemplateType) \
                and prim_type.kind == KIND_COMMON_REF:
            em.alias_stmts.append(_make_ref_decl(
                cpp_name, safe_mlow,
                CppReinterpretCast(
                    target_type="char*",
                    inner=CppVariableRef(
                        name=f"{_cpp_decl_name(primary_low, em.symtab)}._ptr"))))
        else:
            em.alias_stmts.append(_make_ref_decl(
                cpp_name, safe_mlow,
                CppAddrOf(inner=CppVariableRef(
                    name=_cpp_decl_name(primary_low, em.symtab)))))
    else:
        max_len = max(_char_length(prim_type), _char_length(mtype))
        buf_name = _equiv_buf_name(em, f"{primary_low}_{mlow}")
        if not dedup_stmt_by_text(em.alias_stmts, buf_name):
            em.alias_stmts.insert(0, CppVarDecl(
                name=buf_name,
                type=CppArrayType(
                    element_type=CppFundamentalType("char", 1),
                    extents=[str(max_len)],
                    is_c_array=True),
                alignas=str(ALIGNAS_CHAR_BUF),
                init="{}"))
        buf_data = buf_name
        if primary_low not in em.char_buf_info:
            em.alias_stmts.append(_make_ref_decl(
                _cpp_type_name(prim_type),
                _cpp_decl_name(primary_low, em.symtab),
                CppVariableRef(name=buf_data)))
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppVariableRef(name=buf_data)))


def _emit_unindexed_fallback(em: _EquivEmit, safe_mlow: str, cpp_name: str,
                             safe_primary_name: str, primary_low: str,
                             prim_is_arr: bool,
                             prim_type: Optional[CppType]) -> None:
    """Reference alias for an unindexed scalar member of a scalar primary."""
    if prim_is_arr:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppDataRef(inner=CppVariableRef(name=safe_primary_name))))
    elif isinstance(prim_type, CppTemplateType) \
            and prim_type.kind == KIND_COMMON_REF:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppReinterpretCast(
                target_type="char*",
                inner=CppVariableRef(
                    name=f"{safe_primary_name}._ptr"))))
    else:
        em.alias_stmts.append(_make_ref_decl(
            cpp_name, safe_mlow,
            CppAddrOf(inner=CppVariableRef(name=safe_primary_name))))
    _emit_member_type_defaults(em, safe_mlow, cpp_name, primary_low)


def _emit_member_type_defaults(em: _EquivEmit, safe_mlow: str,
                               struct_name: str, primary_low: str) -> None:
    """Apply a DERIVED member's component defaults to the shared storage.

    A derived-type object in an EQUIVALENCE group is bound as a reference
    into the primary's storage, so its own construction never runs — and a
    component's declared default (``character(3) :: chr = "wxy"``) is
    therefore never written, leaving the primary's bytes where gfortran
    puts the default.  The defaults are component properties of the MEMBER's
    TYPE (``ctx.struct_defs``, the same authority the struct emitter reads),
    so they are replayed through the alias once, guarded so a value the
    program stores between calls is not reset on re-entry (F2018: default
    initialization happens when the object is constructed, not per call).
    """
    entries = em.struct_defaults.get(struct_name.lower()) if em.struct_defaults else None
    if not entries:
        return
    from src.abi.mangle import safe_ident as _si
    guard = f"_f2c_equiv_init_{em.buffer_scope.lower()}_{primary_low}" \
        if em.buffer_scope else f"_f2c_equiv_init_{primary_low}"
    body: List[CppStatement] = []
    for member_name, init_text in entries:
        body.append(CppExprStmt(expr_obj=CppBinaryOp(
            left=CppMemberAccess(target=CppVariableRef(name=safe_mlow),
                                 member=_si(member_name)),
            op=" = ",
            right=CppLiteral(value=init_text))))
    body.append(CppExprStmt(expr_obj=CppBinaryOp(
        left=CppVariableRef(name=guard), op=" = ",
        right=CppLiteral(value="true"))))
    em.alias_stmts.append(CppVarDecl(
        name=guard, type=CppFundamentalType("bool", 1), init="false",
        is_static=True))
    em.alias_stmts.append(CppIf(
        cond_obj=CppUnaryOp(op="!", operand=CppVariableRef(name=guard)),
        then_body=body))


def _emit_member_unindexed(em: _EquivEmit, group: List[Any], member: Any,
                           primary_low: str, mlow: str, safe_mlow: str,
                           safe_primary_name: str, member_idx: List[Any],
                           mtype: Optional[CppType], cpp_name: str,
                           alias_is_arr: Any, alias_dims: Any,
                           prim_is_arr: Any, prim_is_common: Any) -> None:
    """Alias for a member of an unindexed primary (array or scalar)."""
    if alias_is_arr and alias_dims:
        dim_strs = [_dim_to_str(d) for d in alias_dims]
        rank = len(dim_strs)
        if prim_is_arr:
            if primary_low in em.chain_buffers:
                # Buffer-redirected primary (a wider unindexed member
                # overflows its storage — e.g. EQUIVALENCE (CFMT, FMT) with
                # CHARACTER*1 CFMT(300) vs INTEGER FMT(300)): bind this
                # member directly into the shared _f2c_equiv_* buffer at its
                # resolved byte position, mirroring EQUIVALENCE's
                # shared-storage semantics instead of pointing into the
                # narrower primary's storage.
                buf_name, _cn, _ex, _lo = em.chain_buffers[primary_low]
                buf_off = em.equiv_var_offsets.get(mlow, 0)
                _emit_char_aliased_view(em, safe_mlow, cpp_name, buf_name,
                                        buf_off, rank, dim_strs)
                return
            _emit_unindexed_prim_arr_view(em, safe_mlow, cpp_name,
                                          safe_primary_name, dim_strs)
        elif primary_low in em.aliased_names:
            _emit_unindexed_char_aliased(
                em, group, member, primary_low, mlow, safe_mlow, mtype,
                cpp_name, dim_strs, rank)
        else:
            _emit_scalar_primary_arr_member(
                em, safe_mlow, cpp_name, safe_primary_name, member_idx,
                alias_dims, dim_strs, rank)
        return
    if (primary_low, mlow) in em.char_equiv_groups:
        prim_type = em.declared.get(primary_low)
        if not _char_group_member_bind(
                em, group, member, primary_low, mlow, safe_mlow, cpp_name,
                mtype):
            if not _char_group_all_starts_buffer(
                    em, group, member, primary_low, mlow, safe_mlow, cpp_name,
                    mtype, prim_type):
                _char_group_common_or_buffer(
                    em, primary_low, mlow, safe_mlow, cpp_name, mtype,
                    prim_type, prim_is_arr, prim_is_common)
        return
    prim_type = em.declared.get(primary_low)
    _emit_unindexed_fallback(em, safe_mlow, cpp_name, safe_primary_name,
                             primary_low, prim_is_arr, prim_type)


def _emit_group_aliases(em: _EquivEmit) -> None:
    """Emit aliases for every equivalence group's members."""
    for group in em.equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_idx = group[0].get("indices", []) \
            if isinstance(group[0], dict) else []
        primary_low = primary.lower()
        if not primary:
            continue
        safe_primary_name = _cpp_decl_name(primary_low, em.symtab)
        _ensure_equiv_primary(em, primary_low, safe_primary_name)
        pre_emitted_bridge = _emit_bridge_primary(
            em, group, primary_low, primary_idx, safe_primary_name)
        for member in group[1:]:
            _emit_equiv_member(em, group, member, primary_low, primary_idx,
                               safe_primary_name, pre_emitted_bridge)


def _equiv_data_elem_value(v: Any, cross_type: bool, prim_elem_name: str,
                           melem_name: str) -> Optional[str]:
    """Render one member DATA value as a primary-element initializer.

    Returns None when the value cannot be a compile-time initializer
    (function-call values like ``f2c::hollerith``).  When the member's
    element type differs from the primary's (e.g. a REAL member aliasing an
    INTEGER primary), the value is bit-preserved via ``f2c::transfer`` — a
    plain value conversion would truncate/reinterpret the real bit pattern.
    The literal is cast to the member's element type first: a bare integer
    literal is C++ ``int`` (4 bytes) regardless of ``-i8``, and
    ``f2c::transfer`` copies ``min(sizeof(T), sizeof(U))`` bytes, so the cast
    is required to make the source exactly member-element-width.
    """
    if not isinstance(v, str) or '(' in v.lstrip():
        return None  # function-call init (hollerith) — keep runtime
    if cross_type:
        from src.intrinsics import runtime_name as _runtime_name
        # TRANSFER intrinsic → f2c::transfer (bit-preserving reinterpret),
        # resolved through the intrinsic table (single source of truth).
        return (f"{_runtime_name('transfer')}("
                f"static_cast<{melem_name}>({v}), {prim_elem_name}{{0}})")
    return v


def _apply_array_primary_data_inits(em: _EquivEmit) -> None:
    """Apply DATA inits of EQUIV members to a plain array primary.

    When a scalar or array EQUIV member with a DATA init aliases into a
    plain ``f2c::arr`` primary (no shared char/component buffer), the values
    must initialize the primary's storage ONCE (Fortran DATA is a compile-time
    initialization), not via a per-call runtime write through the alias.
    Setting the primary's declaration ``init_expr`` lets the SAVE-hoisting
    pass carry the values into the file-scope static storage, so they persist
    across calls.  Mirrors the char/component buffer static-init paths
    (``_apply_char_buffer_data_init`` / ``_apply_component_buffer_data_init``).
    """
    if not em.equiv_data_inits:
        return
    # primary_low -> {0-based flat position: rendered value}
    inits: Dict[str, Dict[int, str]] = {}
    consumed: set = set()
    for group in em.equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_idx = group[0].get("indices", []) \
            if isinstance(group[0], dict) else []
        primary_low = primary.lower()
        if not primary_low or not primary_idx:
            continue  # unindexed primary → scalar storage, not an array here
        prim_sym2 = em.symtab.lookup(primary_low) if em.symtab else None
        if prim_sym2 is None or not prim_sym2.is_array:
            continue
        if primary_low in em.common_anchored \
                or getattr(prim_sym2, 'is_common', False):
            continue  # COMMON storage is initialized by the COMMON path
        ptype = prim_sym2.cpp_type
        if not isinstance(ptype, CppArrayType) or not ptype.extents:
            continue
        # The primary's declaration must still be a plain local array decl
        # (it becomes the hoisted storage carrier).  Buffer-redirected and
        # view primaries are handled by the buffer static-init paths.
        prim_cpp_name = _cpp_decl_name(primary_low, em.symtab)
        prim_decl = next((s for s in em.body_stmts
                          if isinstance(s, CppVarDecl)
                          and s.name.lower() == prim_cpp_name.lower()), None)
        if prim_decl is None or not isinstance(prim_decl.type, CppArrayType):
            continue
        # Compile-time extent required for a static initializer.
        total = 1
        for e in ptype.extents:
            ev = _try_int(e)
            if ev is None:
                total = 0
                break
            total *= ev
        if total <= 0:
            continue
        prim_elem_size = _elem_byte_size(ptype)
        prim_elem_name = _cpp_type_name(ptype) or F2C_INTEGER_NAME
        # A multi-dimensional subscript's FLAT position — not just its first
        # index.  ``DT19X(1,1,5)`` with dims (7,4,16) sits at flat 113, while
        # ``DT19XB(1,1,1)`` sits at 1, so the alias offset is 112.  Reading
        # only ``indices[0]`` gave 1 for both, collapsing every offset to 0:
        # each alias then wrote its values from position 0 and clobbered the
        # previous one.  That is dblat1.f's DT19XA/B/C/D (four aliases into
        # DT19X at flat 1/113/225/337) — all four came out 0 except the last,
        # so 158 of DT19X's non-zero values shrank to 32 and DROTM's expected
        # values were wrong (278 of its 320 checks).
        p0i = _flat_equiv_pos(primary_idx, ptype.extents, ptype.lower_bounds)
        if p0i is None:
            continue
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            member_idx = member.get("indices", []) \
                if isinstance(member, dict) else []
            mlow = mname.lower()
            if not mlow or mlow not in em.equiv_data_inits:
                continue
            val = em.equiv_data_inits.get(mlow)
            mtype = _member_mtype(em, mlow)
            if _elem_byte_size(mtype) != prim_elem_size:
                continue  # mixed element sizes — can't map to one element
            # Cross-type overlap (e.g. REAL member over an INTEGER primary)
            # must preserve the member's bit pattern, not its numeric value.
            melem_name = _cpp_type_name(mtype) or F2C_INTEGER_NAME
            cross_type = melem_name != prim_elem_name
            if isinstance(val, list):
                # Array member: the DATA value list fills the member array
                # from its first element.  member[m0] shares its start byte
                # with primary[p0], so member element (1+i) maps to primary
                # flat position (p0 - m0 + i).
                m0 = 1
                if member_idx:
                    m0i = _flat_equiv_pos(member_idx) or 1
                    m0 = m0i
                elems: Dict[int, str] = {}
                ok = True
                for i, v in enumerate(val):
                    flat = (p0i - m0) + i
                    wv = _equiv_data_elem_value(
                        v, cross_type, prim_elem_name, melem_name)
                    if wv is None or flat < 0 or flat >= total:
                        ok = False  # any unmap-able element → keep runtime
                        break
                    elems[flat] = wv
                if not ok:
                    continue
                inits.setdefault(primary_low, {}).update(elems)
                consumed.add(_cpp_decl_name(mlow, em.symtab).lower())
            else:
                if member_idx:
                    continue  # subscripted scalar → complex layout, keep runtime
                flat = p0i - 1
                if flat < 0 or flat >= total:
                    continue
                wv = _equiv_data_elem_value(
                    val, cross_type, prim_elem_name, melem_name)
                if wv is None:
                    continue
                inits.setdefault(primary_low, {})[flat] = wv
                consumed.add(_cpp_decl_name(mlow, em.symtab).lower())

    for primary_low, pos_vals in inits.items():
        prim_cpp_name = _cpp_decl_name(primary_low, em.symtab)
        prim_decl = next((s for s in em.body_stmts
                          if isinstance(s, CppVarDecl)
                          and s.name.lower() == prim_cpp_name.lower()), None)
        if prim_decl is None or not isinstance(prim_decl.type, CppArrayType):
            continue
        from src.cpp_ir.transform import build_array_static_init_list
        init_str = build_array_static_init_list(prim_decl.type, pos_vals)
        if init_str is None:
            continue
        prim_decl.init_expr = CppLiteral(value=init_str)
    em.static_data_inited.update(consumed)


def _emit_equiv_member(em: _EquivEmit, group: List[Any], member: Any,
                       primary_low: str, primary_idx: List[Any],
                       safe_primary_name: str,
                       pre_emitted_bridge: bool) -> None:
    """Emit the alias for a single equivalence member."""
    mname = member.get("name", "") if isinstance(member, dict) else ""
    member_idx = member.get("indices", []) if isinstance(member, dict) else []
    if not mname:
        return
    mlow = mname.lower()
    safe_mlow = _cpp_decl_name(mlow, em.symtab)
    if mlow in em.emitted_aliases:
        _emit_already_aliased_member(
            em, group, member, mlow, primary_low, primary_idx,
            pre_emitted_bridge)
        return
    em.emitted_aliases.add(mlow)
    em.alias_member_base[mlow] = (primary_low, primary_idx, member_idx)
    mtype = _member_mtype(em, mlow)
    cpp_name = _cpp_type_name(mtype)
    alias_sym = em.symtab.lookup(mlow) if em.symtab else None
    alias_is_arr = alias_sym and alias_sym.is_array
    alias_dims = (alias_sym.dimensions if alias_sym else None)
    prim_sym2 = em.symtab.lookup(primary_low) if em.symtab else None
    prim_is_arr = prim_sym2 and (prim_sym2.is_array
                                 or primary_low in em.common_member_dims)
    prim_is_common = prim_sym2 and getattr(prim_sym2, 'is_common', False)
    if primary_idx and member_idx and alias_is_arr and alias_dims:
        _emit_member_array_view(
            em, group, member, primary_low, mlow, safe_mlow,
            safe_primary_name, primary_idx, member_idx, mtype, cpp_name,
            alias_dims, prim_sym2, prim_is_arr, prim_is_common)
    elif primary_idx and member_idx:
        _emit_indexed_pointer_alias(
            em, safe_mlow, cpp_name, safe_primary_name, primary_idx,
            member_idx)
    elif primary_idx and not member_idx:
        _emit_member_indexed_primary(
            em, safe_mlow, cpp_name, safe_primary_name, primary_low,
            primary_idx, prim_sym2, prim_is_arr, alias_is_arr, alias_dims)
    else:
        _emit_member_unindexed(
            em, group, member, primary_low, mlow, safe_mlow,
            safe_primary_name, member_idx, mtype, cpp_name, alias_is_arr,
            alias_dims, prim_is_arr, prim_is_common)


def emit_equiv_aliases(body_stmts: List[CppStatement],
                       equiv_groups: List[list],
                       declared: Dict[str, CppType],
                       symtab: Optional[ScopedSymbolTable] = None,
                       int_width: int = 4,
                       common_member_dims: Optional[dict] = None,
                       equiv_data_inits: Optional[dict] = None,
                       buffer_scope: str = "",
                       struct_defaults: Optional[dict] = None
                       ) -> Tuple[Set[str], Set[str]]:
    """Emit EQUIVALENCE reference aliases as CppExprStmts.

    For each equivalence group, the first variable is the "primary"
    and subsequent variables get reference aliases.  When the same
    alias name appears in multiple groups (transitive equivalence),
    only the first alias is emitted.

    Args:
        body_stmts: Mutable list — alias stmts are inserted in-place.
        equiv_groups: List of EQUIVALENCE groups, each a list of member dicts.
        declared: Map of variable name → CppType.
        symtab: Scoped symbol table for lookups (innermost-first).
        int_width: Integer width in bytes.
        common_member_dims: Dict of COMMON member dimension info.
        equiv_data_inits: DATA-init values for group members (lowercased
            Fortran name → rendered C++ value).  Applied to the shared char
            buffer as a compile-time initializer so the value exists even
            when only an ENTRY point of the unit is called.
    """
    if common_member_dims is None:
        common_member_dims = {}
    em = _EquivEmit(
        body_stmts=body_stmts, equiv_groups=equiv_groups, declared=declared,
        symtab=symtab, int_width=int_width,
        common_member_dims=common_member_dims,
        equiv_data_inits=equiv_data_inits or {},
        buffer_scope=buffer_scope,
        struct_defaults=struct_defaults or {})
    _setup_equiv_emit(em)
    _build_component_buffers(em)
    _build_char_buffers(em)
    _emit_group_aliases(em)
    _apply_array_primary_data_inits(em)
    _emit_transitive_aliases(em.equiv_groups, em.aliased_names, em.symtab,
                             em.declared, em.int_width, em.alias_stmts,
                             em.buffer_redirect_primaries)
    # Insert after declarations
    for i, s in enumerate(em.alias_stmts):
        em.body_stmts.insert(em.insert_pos + i, s)
    # Return the buffer-redirect primary names so callers (ENTRY lowering)
    # know which declarations were replaced by shared-buffer views and must
    # NOT re-declare them; and the member names whose DATA init was applied
    # as a static initializer (the caller suppresses the runtime write).
    return em.buffer_redirect_primaries, em.static_data_inited


# ═══════════════════════════════════════════════════════════════════
# MODULE-scope storage association (COMMON / EQUIVALENCE in a MODULE)
# ═══════════════════════════════════════════════════════════════════
#
# A COMMON or EQUIVALENCE declared in a MODULE declares the module's NAMES
# over storage the module does not own as independent objects: the bytes
# belong to the COMMON block, or to the equivalence component's shared
# sequence.  Emitting each name as its own ``F2C_ABI_MODULE(mod, name)``
# object (the module-global path) therefore breaks the aliasing — the names
# become independent storage and every read/write through one is invisible
# to the others (gap_dg_module_equivalence_2, gap_dg_module_blank_common,
# gap_dg_module_commons_3).
#
# The representation below keeps the cross-TU ABI intact: the NAME stays the
# exported symbol, but it is exported as a C++ REFERENCE bound to the shared
# storage, and every translation unit declares it as a reference too (the
# type is part of the export).  The storage itself is
#   * the COMMON block object the block header already defines
#     (``F2C_ATTR_COMMON char blk_[N]``, the same ELF common symbol a
#     native Fortran object contributes), or
#   * one component object: an existing member that already spans the whole
#     component, or a synthetic ``_f2c_equiv_*`` buffer owned by this TU.
# A reference cannot cross a TU as storage, which is exactly why the storage
# is a real object and only the VIEWS are references.

def _module_elem_byte_size(t: Optional[CppType]) -> int:
    """Statically known element width, or 0 when the type does not state one.

    ``_elem_byte_size`` falls back to the build's INTEGER width for a type it
    cannot size (it is written for aliases whose stride must always be some
    number).  A MODULE component's layout must not take that fallback: a
    wrong stride here silently misplaces every later member, so a type
    without a stated width (a named/derived type, a runtime template) has no
    static layout at all and the component is left alone.
    """
    if isinstance(t, CppStringType):
        return t.length if t.length > 0 else 0
    if isinstance(t, CppFundamentalType):
        return t.size if t.size > 0 else 0
    if isinstance(t, CppArrayType):
        return _module_elem_byte_size(t.element_type)
    return 0


def _module_member_byte_len(em: _EquivEmit, name_low: str) -> int:
    """Byte length of one module variable's whole storage (0 = not static)."""
    mt = em.declared.get(name_low)
    if mt is None:
        return 0
    sz = _module_elem_byte_size(mt)
    if sz <= 0:
        return 0
    if isinstance(mt, CppArrayType):
        total = 1
        for ds in (getattr(mt, 'extents', None) or []):
            dv = _try_int(ds)
            if dv is None or dv <= 0:
                return 0  # symbolic / empty extent: no static layout
            total *= dv
        return total * sz
    return sz


def _module_equiv_components(equiv_groups: List[list],
                             declared: Dict[str, CppType]
                             ) -> List[Tuple[List[list], List[str], str]]:
    """(groups, members, root) per EQUIVALENCE component of one module.

    A component is the transitive closure of the groups tied together by a
    shared member (``(a(1),b(2))`` and ``(b(4),c(1))`` are ONE storage
    sequence).  Components whose layout is not statically knowable (a
    symbolic extent, or a member the module does not declare) are skipped:
    the caller then keeps the previous emission for those names rather than
    inventing a byte layout.
    """
    if not equiv_groups:
        return []
    declared = {k.lower(): v for k, v in declared.items()}
    components = _build_equiv_no_anchor_components(equiv_groups)
    out: List[Tuple[List[list], List[str], str]] = []
    for root in sorted(components):
        comp = sorted(components[root])
        if any(m not in declared for m in comp):
            continue
        comp_set = set(comp)
        groups = [g for g in equiv_groups
                  if any(isinstance(m, dict)
                         and (m.get("name") or "").lower() in comp_set
                         for m in g)]
        out.append((groups, comp, root))
    return out


def _module_component_positions(groups: List[list], comp: List[str],
                                declared: Dict[str, CppType], root: str,
                                symtab: Optional[ScopedSymbolTable],
                                int_width: int) -> Optional[Dict[str, int]]:
    """Byte offsets relative to *root* for every member of the component."""
    em = _EquivEmit(body_stmts=[], equiv_groups=groups,
                    declared={k.lower(): v for k, v in declared.items()},
                    symtab=symtab, int_width=int_width,
                    common_member_dims={})
    pos = _component_positions(em, groups, root)
    if any(m not in pos for m in comp):
        return None  # component not connected through the groups as written
    return pos


def _module_storage_view(module_name: str, name: str, cpp_type: CppType,
                         private: bool, addr: CppExpression) -> CppGlobalVar:
    """One module name exported as a reference bound at *addr*."""
    from src.abi.types import module_var_type_to_string as _type_str
    return CppGlobalVar(
        name=name,
        type=CppReferenceType(pointee_type=cpp_type),
        is_static=private,
        module_name="" if private else module_name,
        ref_init=CppDeref(inner=CppReinterpretCast(
            target_type=f"{_type_str(cpp_type)}*", inner=addr)))


def _module_block_addr(block_symbol: str, offset: int) -> CppExpression:
    """``block + offset`` over the block's ``char[]`` storage object."""
    base: CppExpression = CppVariableRef(name=block_symbol)
    if offset:
        return CppPtrAdd(base=base, offset=str(offset))
    return base


def _module_buffer_addr(buf_name: str, offset: int) -> CppExpression:
    """``buf + offset`` where *buf* may be a TYPED array, so offset is BYTES.

    The component buffer is a raw C array whose element type is the type of
    the member that carries the initializer (so the initializer can be
    written in C++).  Pointer arithmetic on such a base advances by ELEMENT,
    so every byte offset has to go through ``char*`` exactly as the
    procedure-local component views do.
    """
    base: CppExpression = CppVariableRef(name=buf_name)
    if offset:
        return CppPtrAdd(
            base=CppReinterpretCast(target_type="char*", inner=base),
            offset=str(offset))
    return base


def _emit_module_component(
    module_name: str,
    groups: List[list],
    comp: List[str],
    root: str,
    declared: Dict[str, CppType],
    inits: Dict[str, Optional[str]],
    private: Set[str],
    common_info: Dict[str, Tuple[str, int]],
    symtab: Optional[ScopedSymbolTable],
    int_width: int,
) -> Optional[Tuple[List[CppGlobalVar], Set[str]]]:
    """Storage object + reference views for one module EQUIVALENCE component."""
    declared = {k.lower(): v for k, v in declared.items()}
    pos = _module_component_positions(
        groups, comp, declared, root, symtab, int_width)
    if pos is None:
        return None
    em = _EquivEmit(body_stmts=[], equiv_groups=groups, declared=declared,
                    symtab=symtab, int_width=int_width,
                    common_member_dims={})
    sizes = {m: _module_member_byte_len(em, m) for m in comp}
    if any(sz <= 0 for sz in sizes.values()):
        return None  # a symbolic extent has no static byte layout
    low = min(pos[m] for m in comp)
    high = max(pos[m] + sizes[m] for m in comp)

    globals_out: List[CppGlobalVar] = []
    handled: Set[str] = set()
    anchor_common = [m for m in comp if m in common_info]

    if anchor_common:
        # Storage association over a COMMON block: the block object is the
        # storage; every member is a view at its block-relative byte.
        if len(anchor_common) > 1 and len(
                {common_info[m][0] for m in anchor_common}) > 1:
            return None  # two blocks in one component — not representable
        block_symbol, block_off = common_info[anchor_common[0]]
        origin = block_off - pos[anchor_common[0]]
        for m in comp:
            off = origin + pos[m]
            if off < 0:
                return None
            globals_out.append(_module_storage_view(
                module_name, m, declared[m], m in private,
                _module_block_addr(block_symbol, off)))
            handled.add(m)
        return globals_out, handled

    # The component's storage is ONE object; every member name is a reference
    # into it (never an object of its own).  That uniformity is what the
    # cross-TU ABI rests on: exporting a member as an object while another
    # member is a reference would make the two translation units disagree
    # about the SAME name's representation, and a consumer cannot tell which
    # role a name got (it sees only "this name is storage-associated").
    #
    # The buffer takes its element type and initializer from an INITIALIZED
    # member (so the bytes Fortran initializes are the bytes the program
    # starts with, placed at that member's byte offset by zero-padding ahead
    # of it).  Every other shape is a zeroed char buffer.
    buf_name = f"_f2c_equiv_{module_name.lower()}_{root}"
    buf_type: CppType = CppArrayType(
        element_type=CppFundamentalType("char", 1),
        extents=[str(high - low)], is_c_array=True)
    buf_init = "{0}"
    for init_m in sorted(m for m in comp if inits.get(m) is not None):
        mt = declared[init_m]
        elem = mt.element_type if isinstance(mt, CppArrayType) else mt
        esz = _module_elem_byte_size(elem)
        if isinstance(elem, CppStringType) or esz <= 0:
            continue
        off = pos[init_m] - low
        if off < 0 or off % esz != 0 or (high - low) % esz != 0:
            continue
        buf_type = CppArrayType(
            element_type=elem,
            extents=[str((high - low) // esz)], is_c_array=True)
        _pad = ", ".join(["{}"] * (off // esz))
        _val = inits[init_m] or "{}"
        if not _val.lstrip().startswith(("{", '"')):
            _val = "{" + _val + "}"  # a scalar initializer, in array form
        buf_init = ("{" + _pad + ", " + _val + "}") if _pad else _val
        break
    globals_out.append(CppGlobalVar(
        name=buf_name, type=buf_type, is_static=True, alignas="16",
        module_name="", init=buf_init))
    for m in comp:
        globals_out.append(_module_storage_view(
            module_name, m, declared[m], m in private,
            _module_buffer_addr(buf_name, pos[m] - low)))
        handled.add(m)
    return globals_out, handled


def emit_module_storage_aliases(
    module_name: str,
    declared: Dict[str, CppType],
    inits: Dict[str, Optional[str]],
    private: Set[str],
    equiv_groups: List[list],
    common_info: Dict[str, Tuple[str, int]],
    symtab: Optional[ScopedSymbolTable] = None,
    int_width: int = 4,
) -> Tuple[List[CppGlobalVar], Set[str]]:
    """File-scope storage for a MODULE's COMMON/EQUIVALENCE names.

    Returns ``(globals, handled)``: the storage objects / reference views to
    append to the module's file-scope storage, and the module variable names
    they replace (the caller must not also emit those as plain globals).

    ``declared`` maps module variable name → its declared ``CppType`` (the
    type every translation unit uses for the symbol, which is why the views
    keep it and the shared byte storage is what gets cast).  ``inits`` maps
    name → the module-global initializer text it would have been emitted
    with.  ``common_info`` maps a COMMON member name → (block C++ symbol,
    byte offset in the block) — read from the symbol table's COMMON facts and
    the COMMON layout, never re-derived here.
    """
    out: List[CppGlobalVar] = []
    handled: Set[str] = set()

    for groups, comp, root in _module_equiv_components(
            equiv_groups, declared):
        emitted = _emit_module_component(
            module_name, groups, comp, root, declared, inits, private,
            common_info, symtab, int_width)
        if emitted is None:
            continue
        members_globs, members_handled = emitted
        out.extend(members_globs)
        handled.update(members_handled)

    # COMMON members with no EQUIVALENCE group of their own: the name is a
    # view at its member offset in the block object.
    for name_low in sorted(common_info):
        if name_low in handled:
            continue
        cpp_type = declared.get(name_low)
        if cpp_type is None:
            continue
        block_symbol, block_off = common_info[name_low]
        out.append(_module_storage_view(
            module_name, name_low, cpp_type, name_low in private,
            _module_block_addr(block_symbol, block_off)))
        handled.add(name_low)
    return out, handled
