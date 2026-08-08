"""
HIR EQUIVALENCE code generation: EQUIVALENCE groups → CppIR aliases.

Replaces ``src/lowering/equiv.py`` — eliminates dependency on old dict-AST
``expr.py``.  Uses ``expr_hir`` for expression lowering where needed.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any
import re

from src.cpp_ir.nodes import (CppStatement, CppVarDecl, CppExprStmt,
                               CppCommonBlock, CppIf, CppCompound, CppFor,
                               CppGoto, CppSwitch, CppLabel)
from src.cpp_ir.cpp_types import (CppFundamentalType, CppStringType, CppArrayType,
                                  CppType, CppNamedType, CppReferenceType,
                                  CppTemplateType, CppPointerType, KIND_COMMON_REF)
from src.cpp_ir.expressions import (
    CppTemplateInstantiation, CppDeref, CppReinterpretCast,
    CppPtrAdd, CppVariableRef, CppDataRef, CppAddrOf, CppLiteral,
    CppFortranArrayRef,
)
from src.abi.mangle import safe_ident
from src.cpp_ir.cpp_types import is_void_cpp_type
from src.type_mapping import fstring_type_name, ARR_TEMPLATE

# EQUIVALENCE shared byte-buffer alignment: must satisfy every scalar type
# that can be reinterpret_cast into it (f2c_real 4B, f2c_double 8B,
# f2c_dcomplex 16B).  16 covers the widest fundamental type.
ALIGNAS_CHAR_BUF = 16


def _cpp_decl_name(fname, symtab):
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


_INT_RE = re.compile(r'^[+-]?\d+$')


def _try_int(s) -> Optional[int]:
    """Parse ``s`` as a plain integer literal, or return None if symbolic.

    Explicit type check replaces try/except probes so that a genuinely
    malformed value propagates as a real error instead of being silently
    treated as a symbol.
    """
    if isinstance(s, bool):
        return None
    if isinstance(s, int):
        return s
    if isinstance(s, str) and _INT_RE.match(s.strip()):
        return int(s)
    return None


def _elem_byte_size(t: Optional[CppType]) -> int:
    """Get element byte size from a CppType. Falls back to 4 if unknown."""
    if t is None:
        return 4
    if isinstance(t, CppArrayType):
        et = t.element_type
        return _elem_byte_size(et)
    if hasattr(t, 'size') and t.size and t.size > 0:
        return t.size
    if hasattr(t, 'length') and t.length and t.length > 0:
        return t.length
    return 4


def _cpp_type_name(t: CppType) -> str:
    """Get C++ type name from a CppType."""
    if t is None:
        return "f2c_integer"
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
    return "f2c_integer"


def _is_typed_equiv_type(cpp_name: str) -> bool:
    """Check if type can use a typed equivalence buffer (not char)."""
    return cpp_name and "::" not in cpp_name and cpp_name != "auto"


def _equiv_primary_elem_name(prim_sym2, fallback: str) -> str:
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


def _expr_val(node) -> str:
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


def _dim_to_str(d) -> str:
    """Convert a dimension spec to string. Handles HirDim and legacy formats."""
    from src.hir.nodes import HirDim
    if isinstance(d, HirDim):
        if d.upper is not None:
            return str(d.upper)
        if d.lower is not None:
            return str(d.lower)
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


def _make_ref_decl(type_name: str, var_name: str, addr_expr) -> CppVarDecl:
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


def _try_eval_dimensions(dimensions):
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


def _compute_extent_expr(dimensions):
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


def _linear_offset(indices, dims):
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


def _byte_in_var(member, mtype, symtab=None, int_width=4):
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


def _bridge_group_order(equiv_groups: List[list], bridge_primaries: set) -> List[int]:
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

    # member → index of the first group (in current order) that aliases it.
    # The anchor group is the bridge primary's group having a member whose
    # alias was already emitted elsewhere (so its base feeds the offset math).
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

    deps: Dict[int, set] = {i: set() for i in range(len(equiv_groups))}
    for gi, g in enumerate(equiv_groups):
        gp = g[0].get("name", "") if isinstance(g[0], dict) else ""
        gpl = gp.lower() if gp else ""
        if gpl in anchor_group and anchor_group[gpl] != gi:
            # Member aliases in this group reference the bridge primary's
            # re-declaration, which the anchor group emits.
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


def emit_equiv_aliases(body_stmts: List[CppStatement],
                       equiv_groups: List[list],
                       declared: Dict[str, CppType],
                       symtab=None,
                       int_width: int = 4,
                       common_member_dims: dict = None,
                       diagnostics=None):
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
        diagnostics: DiagnosticCollector for error reporting.
    """
    if common_member_dims is None:
        common_member_dims = {}

    # Reorder equivalence groups: prefer COMMON-backed members as primary.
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

    # Group-level sort: COMMON-primary groups come FIRST so their
    # memory becomes the anchor when a variable bridges groups.
    equiv_groups.sort(key=lambda g: (
        1 if not (symtab and (
            (g[0] if isinstance(g[0], dict) else {}).get("name", "")
            and getattr(symtab.lookup(
                (g[0] if isinstance(g[0], dict) else {}).get("name", "").lower()),
                'is_common', False)))
        else 0,
    ))

    # Compute aliased names from potentially reordered groups
    aliased_names = set()
    for group in equiv_groups:
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                aliased_names.add(mname.lower())

    # Bridge detection: find members that appear in multiple groups.
    # When a bridge variable connects a COMMON-backed group with a
    # local group, the local primary must share COMMON memory.
    # We mark the local primary as aliased so its CppVarDecl is
    # removed — the bridge alias will be emitted later.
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
            elif mlow in member_to_first_group:
                pgi = member_to_first_group[mlow]
                if pgi != gi:
                    # Skip false bridge: same primary in both groups
                    _prev_prim = (equiv_groups[pgi][0].get("name", "") if
                                  isinstance(equiv_groups[pgi][0], dict) else "").lower()
                    _curr_prim = (group[0].get("name", "") if
                                  isinstance(group[0], dict) else "").lower()
                    if _prev_prim and _prev_prim == _curr_prim:
                        continue
                    # Member appears in multiple groups — bridge.
                    # The group processed first has the COMMON anchor.
                    current_primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
                    current_primary_low = current_primary.lower()
                    if current_primary_low not in aliased_names:
                        bridge_primaries.add(current_primary_low)
                        aliased_names.add(current_primary_low)

    # Topological sort: groups where a member's primary is also an alias
    # in another group must be emitted after that group.
    equiv_groups.sort(key=lambda g: (
        1 if (g[0].get("name", "").lower() if isinstance(g[0], dict) else "") in aliased_names else 0,
    ))

    # Recalculate aliased names after sorting
    aliased_names = set()
    for group in equiv_groups:
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            if mname:
                aliased_names.add(mname.lower())
    # Re-add bridge primaries (overwritten by recalculation above)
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
        if getattr(psym, 'is_common', False):
            continue
        ptype = declared.get(plow)
        if isinstance(ptype, CppTemplateType) and ptype.kind == KIND_COMMON_REF:
            continue
        if isinstance(ptype, CppStringType):
            # Different-length CHARACTER groups are handled by the char
            # buffer path below; never double-bind them into _chain_buffers.
            continue
        prim_extent = 1
        if isinstance(ptype, CppArrayType) and ptype.extents:
            for e in ptype.extents:
                ev = _try_int(e)
                if ev is None:
                    prim_extent = 0
                    break
                prim_extent *= ev
        elif isinstance(ptype, CppArrayType):
            prim_extent = 0
        if prim_extent == 0:
            continue
        prim_elem_size = _elem_byte_size(ptype)
        prim_byte_extent = prim_extent * prim_elem_size
        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            midx = member.get("indices", [])
            if not mname or not midx:
                continue
            mlow = mname.lower()
            msym = symtab.lookup(mlow) if symtab else None
            if not (msym and msym.is_array and msym.dimensions):
                continue
            alias_total, is_symbolic = _try_eval_dimensions(msym.dimensions)
            _p0v = _try_int(_expr_val(pidx[0])) if pidx else 1
            _m0v = _try_int(_expr_val(midx[0])) if midx else 1
            if _p0v is None or _m0v is None:
                continue
            _p0_val, _m0_val = _p0v, _m0v
            alias_type = declared.get(mlow)
            alias_elem_size = _elem_byte_size(alias_type)
            alias_byte_total = (alias_total * alias_elem_size) if alias_total is not None else 0
            _byte_off = (_byte_in_var(primary, ptype, symtab, int_width)
                         - _byte_in_var(member, alias_type, symtab, int_width))
            _overflow_detected = (alias_total is None
                                  or (_byte_off + alias_byte_total > prim_byte_extent)
                                  or _byte_off < 0)
            if _overflow_detected and (alias_total is None or alias_byte_total > 0):
                # Skip buffer redirect & alias tracking for bridge primaries —
                # the bridge alias mechanism redirects them to the backing
                # primary's storage.
                if plow not in bridge_primaries:
                    _buffer_redirect_primaries.add(plow)
                    aliased_names.add(plow)
                break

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
    def _sym_owns_memory(_name_low: str) -> bool:
        _s = symtab.lookup(_name_low) if symtab else None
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
    # Union-find over ALL equiv members (not just redirect primaries) so
    # the no-anchor check covers the whole connected component.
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
    # Per-component anchor decision: no anchor → every member becomes a
    # buffer-redirect primary (the shared buffer is the carrier).
    _no_anchor_components: Dict[str, set] = {}
    for _v in sorted(_uf_all):
        _r = _uf_find_all(_v)
        _no_anchor_components.setdefault(_r, set()).add(_v)
    for _comp in _no_anchor_components.values():
        _any_owns = any(_sym_owns_memory(_m) for _m in _comp)
        if _any_owns:
            continue
        for _m in _comp:
            if _m not in _buffer_redirect_primaries:
                _buffer_redirect_primaries.add(_m)
                aliased_names.add(_m)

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
                    if _sym_owns_memory(_gp):
                        continue  # anchor — never redirect it into a buffer
                    _buffer_redirect_primaries.add(_gp)
                    aliased_names.add(_gp)
                    _propagated_redirects.add(_gp)
                    break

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
    # Remove CppVarDecl for aliased names (they become reference aliases)
    # IMPORTANT: aliased_names uses original Fortran names (e.g. "count") but
    # CppVarDecl names use the resolved cpp_name (e.g. "count_" for an
    # intrinsic collision, "switch_" for a C++ keyword).  Convert through
    # _cpp_decl_name so remove_cpp_var_decls matches correctly for both.
    from src.cpp_ir.transform import remove_cpp_var_decls, find_var_decl_insert_pos, dedup_stmt_by_text
    body_stmts[:] = remove_cpp_var_decls(body_stmts, {_cpp_decl_name(n, symtab) for n in aliased_names})

    # Find position after the initial block of CppVarDecls.
    insert_pos = find_var_decl_insert_pos(body_stmts)

    # Pre-create shared buffers for equivalence chains needing buffer redirect.
    # The buffer + root primary redirect are inserted into body_stmts BEFORE
    # any group alias processing so all groups can reference the same buffer.
    _chain_buffers: Dict[str, tuple] = {}  # primary_low → (buf_name, cpp_name, buf_extent_str, low_offset_str)
    _redirect_decls: List[CppStatement] = []
    # Per-variable byte offset inside the shared component buffer.
    # Populated for every variable in a buffer-redirect equivalence component.
    _equiv_var_offsets: Dict[str, int] = {}
    if _buffer_redirect_primaries:
        # Union-find: group redirect primaries into connected components that
        # share storage through group memberships.  A variable that is a member
        # of one group and a primary of another links the two chains.
        _uf_parent = {_p: _p for _p in _buffer_redirect_primaries}
        # Also register every group member so components that connect
        # through a NON-redirect member (a shared array that is never a
        # primary) merge into one buffer.  Example: EQUIVALENCE
        # (CRANK1,IHEAD(3)), (CRANK2,IHEAD(4)) — CRANK1 and CRANK2 must
        # share ONE component buffer with IHEAD, not separate buffers that
        # each alias a different IHEAD slice.
        for _g in equiv_groups:
            if len(_g) < 2:
                continue
            for _gm in _g[1:]:
                _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                if _mn:
                    _uf_parent.setdefault(_mn, _mn)
        def _uf_find(x):
            while _uf_parent[x] != x:
                _uf_parent[x] = _uf_parent[_uf_parent[x]]
                x = _uf_parent[x]
            return x
        def _uf_union(a, b):
            ra, rb = _uf_find(a), _uf_find(b)
            if ra != rb:
                _uf_parent[rb] = ra
        for _g in equiv_groups:
            if len(_g) < 2:
                continue
            _gp = _g[0].get("name", "").lower() if isinstance(_g[0], dict) else ""
            if not _gp or _gp not in _uf_parent:
                continue
            for _gm in _g[1:]:
                _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                if _mn and _mn != _gp:
                    _uf_union(_gp, _mn)

        # Precompute a byte layout (variable → buffer offset) per component.
        # The layout is anchored on the component's root primary at offset 0
        # and solved via BFS over the group constraints:
        #   pos[member] = pos[primary] + (byte_in_var(primary) - byte_in_var(member))
        # Iterate in sorted order so the emitted buffer declarations are
        # deterministic across hash seeds (Iron Rule 10).
        for _bp in sorted(_buffer_redirect_primaries):
            if _bp in _chain_buffers:
                continue
            # Component members (all primaries connected to _bp).
            _comp = sorted(p for p in _buffer_redirect_primaries
                           if _uf_find(p) == _uf_find(_bp))
            _root = _comp[0]
            # The root is the primary that is never a member of another group
            # in the component — its declaration is restored by the redirect.
            _comp_members: set = set()
            for _g in equiv_groups:
                if len(_g) < 2:
                    continue
                _gp = _g[0].get("name", "").lower() if isinstance(_g[0], dict) else ""
                if _gp in _comp:
                    for _gm in _g[1:]:
                        _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                        if _mn:
                            _comp_members.add(_mn)
            _sinks = [p for p in _comp if p not in _comp_members]
            if _sinks:
                # Prefer an array primary as root so a buffer redirect view
                # (which restores its declaration) is always emitted.
                _arr_sinks = [p for p in _sinks
                              if (symtab.lookup(p) if symtab else None)
                              and getattr(symtab.lookup(p), 'is_array', False)]
                _root = (_arr_sinks or _sinks)[0]
            else:
                _arr_comp = [p for p in _comp
                             if (symtab.lookup(p) if symtab else None)
                             and getattr(symtab.lookup(p), 'is_array', False)]
                _root = (_arr_comp or _comp)[0]

            # Variables in this component: primaries + members of their groups.
            # Close over every group whose primary OR any member is already
            # in the component: a bridge primary (member of one group,
            # primary of another) must pull its own group in too, or its
            # bound view's byte extent is missing from the buffer span —
            # e.g. (B(1),A(1)), (C(1),A(11)): C is a bridge primary bound at
            # byte 40, and a buffer sized from B's component alone (60) lets
            # C's [40, 80) view run past the end of _f2c_equiv_b.
            _comp_vars = set(_comp)
            _comp_groups = []
            _frontier = True
            while _frontier:
                _frontier = False
                for _g in equiv_groups:
                    if len(_g) < 2:
                        continue
                    _gp = _g[0].get("name", "").lower() if isinstance(_g[0], dict) else ""
                    _gms = [(_gm.get("name", "").lower() if isinstance(_gm, dict) else "")
                            for _gm in _g[1:]]
                    if _gp in _comp_vars or any(_m in _comp_vars for _m in _gms):
                        if _g not in _comp_groups:
                            _comp_groups.append(_g)
                            _frontier = True
                        for _m in _gms:
                            if _m:
                                _comp_vars.add(_m)
                        if _gp:
                            _comp_vars.add(_gp)

            # Solve positions via BFS from the root primary at 0.
            from collections import deque as _deque
            _pos = {_root: 0}
            _edges: Dict[str, list] = {}
            for _g in _comp_groups:
                _gp = _g[0].get("name", "").lower() if isinstance(_g[0], dict) else ""
                _ptype = declared.get(_gp)
                for _gm in _g[1:]:
                    _mn = _gm.get("name", "").lower() if isinstance(_gm, dict) else ""
                    _mtype = declared.get(_mn)
                    _delta = (_byte_in_var(_g[0], _ptype, symtab, int_width)
                              - _byte_in_var(_gm, _mtype, symtab, int_width))
                    _edges.setdefault(_gp, []).append((_mn, _delta))
                    _edges.setdefault(_mn, []).append((_gp, -_delta))
            _queue = _deque([_root])
            _seen: set = set()
            while _queue:
                _v = _queue.popleft()
                if _v in _seen:
                    continue
                _seen.add(_v)
                for _w, _delta in _edges.get(_v, []):
                    if _w not in _pos:
                        _pos[_w] = _pos[_v] + _delta
                        _queue.append(_w)
            # Compute the byte span over all variables in the component.
            _low = 0
            _high = 0
            for _v, _p in _pos.items():
                _sz = _elem_byte_size(declared.get(_v))
                if isinstance(declared.get(_v), CppArrayType) and declared.get(_v).extents:
                    _ext = 1
                    for _e in declared.get(_v).extents:
                        _ev = _try_int(_e)
                        if _ev is None:
                            _ext = 0
                            break
                        _ext *= _ev
                    _sz = _ext * _sz if _ext > 0 else _sz
                _low = min(_low, _p)
                _high = max(_high, _p + _sz)
            _layout_extent = max(_high - _low, 1)
            # Register the component buffer for every redirect primary and
            # record each variable's byte offset inside the buffer.
            _layout_low = _low
            for _p in _comp:
                _chain_buffers[_p] = (f"_f2c_equiv_{_root}", None, str(_layout_extent), str(_layout_low))

            # Compute total buffer byte extent: iterate all groups where
            # any chain-primary is the group's primary.
            # Track the lowest byte offset and highest byte extent to determine
            # the full span of all variables in the equivalence chain.
            _chain_low = 0
            _chain_high = 0
            _chain_cpp_name = "f2c_integer"
            _all_types_same = True
            _chain_elem_size = None
            for _cg in equiv_groups:
                if len(_cg) < 2:
                    continue
                _cgp = _cg[0].get("name", "").lower() if isinstance(_cg[0], dict) else ""
                if not _cgp or _cgp not in _uf_parent or _uf_find(_cgp) != _uf_find(_bp):
                    continue
                _cg_prim_ext = 1
                _cg_ptype = declared.get(_cgp)
                if isinstance(_cg_ptype, CppArrayType) and _cg_ptype.extents:
                    for _e in _cg_ptype.extents:
                        _ev = _try_int(_e)
                        if _ev is None:
                            _cg_prim_ext = 0
                            break
                        _cg_prim_ext *= _ev
                _cg_prim_elem_size = _elem_byte_size(_cg_ptype)
                _cg_prim_byte_extent = _cg_prim_ext * _cg_prim_elem_size
                if _cg_prim_ext > 0:
                    _chain_high = max(_chain_high, _cg_prim_byte_extent)
                if _chain_elem_size is None:
                    _chain_elem_size = _cg_prim_elem_size
                elif _chain_elem_size != _cg_prim_elem_size:
                    _all_types_same = False
                _cg_prim_idx = _cg[0].get("indices", []) if isinstance(_cg[0], dict) else []
                _cg_sym = symtab.lookup(_cgp) if symtab else None
                for _cmem in _cg[1:]:
                    _cmn = _cmem.get("name", "").lower() if isinstance(_cmem, dict) else ""
                    _cmi = _cmem.get("indices", []) if isinstance(_cmem, dict) else []
                    if not _cmi:
                        continue
                    _cmsym = symtab.lookup(_cmn) if symtab else None
                    if not (_cmsym and _cmsym.is_array and _cmsym.dimensions):
                        continue
                    _cat, _cat_is_sym = _try_eval_dimensions(_cmsym.dimensions)
                    _p0 = _try_int(_expr_val(_cg_prim_idx[0])) if _cg_prim_idx else 1
                    _m0 = _try_int(_expr_val(_cmi[0])) if _cmi else 1
                    if _p0 is None or _m0 is None:
                        continue
                    _cmn_type = declared.get(_cmn)
                    _cmn_elem_size = _elem_byte_size(_cmn_type)
                    _byte_off = (_byte_in_var(_cg[0], _cg_ptype, symtab, int_width)
                                 - _byte_in_var(_cmem, _cmn_type, symtab, int_width))
                    if _cat is not None:
                        _byte_total = _cat * _cmn_elem_size
                        _chain_low = min(_chain_low, _byte_off)
                        _chain_high = max(_chain_high, _byte_off + _byte_total)
                    else:
                        _cat_expr = _compute_extent_expr(_cmsym.dimensions)
                        _byte_total_str = f"({_cat_expr}) * {_cmn_elem_size}"
                        # For symbolic extents, use a large sentinel to ensure
                        # the buffer is adequate — the actual extent expression
                        # overrides _chain_extent later.
                        _chain_low = min(_chain_low, _byte_off)
                        _chain_high = max(_chain_high, _byte_off + _cmn_elem_size)
                    _chain_cpp_name = _cpp_type_name(
                        _cmn_type if _cmn_type else declared.get(_cgp, CppFundamentalType("f2c_integer", int_width)))
                    if _chain_elem_size is None:
                        _chain_elem_size = _cmn_elem_size
                    elif _chain_elem_size != _cmn_elem_size:
                        _all_types_same = False
            _chain_extent = _layout_extent  # BFS layout is authoritative (absolute coords)
            if _chain_extent < 1:
                _chain_extent = 1
            # Check if any member has symbolic dimensions — if so, the extent
            # must be computed from the dimension expression strings.
            _has_symbolic_member = False
            for _cg in equiv_groups:
                if len(_cg) < 2:
                    continue
                _cgp = _cg[0].get("name", "").lower() if isinstance(_cg[0], dict) else ""
                if _cgp not in _buffer_redirect_primaries:
                    continue
                for _cmem in _cg[1:]:
                    _cmn = _cmem.get("name", "").lower() if isinstance(_cmem, dict) else ""
                    _cmsym = symtab.lookup(_cmn) if symtab else None
                    if _cmsym and _cmsym.is_array and _cmsym.dimensions:
                        _, _sym = _try_eval_dimensions(_cmsym.dimensions)
                        if _sym:
                            _has_symbolic_member = True
                            break
                if _has_symbolic_member:
                    break
            # When symbolic dimensions are involved, compute the extent expression
            # from the dimension strings rather than using a numeric approximation.
            if _has_symbolic_member:
                _sym_extents = []
                for _cg in equiv_groups:
                    if len(_cg) < 2:
                        continue
                    _cgp = _cg[0].get("name", "").lower() if isinstance(_cg[0], dict) else ""
                    if _cgp not in _buffer_redirect_primaries:
                        continue
                    for _cmem in _cg[1:]:
                        _cmn = _cmem.get("name", "").lower() if isinstance(_cmem, dict) else ""
                        _cmsym = symtab.lookup(_cmn) if symtab else None
                        if _cmsym and _cmsym.is_array and _cmsym.dimensions:
                            _expr = _compute_extent_expr(_cmsym.dimensions)
                            _cmn_type = declared.get(_cmn)
                            _cmn_elem_size = _elem_byte_size(_cmn_type)
                            _sym_extents.append(f"({_expr}) * {_cmn_elem_size}")
                if _sym_extents:
                    _chain_extent_str = " > ".join(_sym_extents)
                    # Override _chain_extent for the _chain_buffers entry
                    # so the buffer declaration uses the symbolic expression
                    _chain_extent_str_override = _chain_extent_str
                else:
                    _chain_extent_str_override = str(_chain_extent)
            else:
                _chain_extent_str_override = str(_chain_extent)
            # Buffer is ALWAYS a raw char[] under the anchor policy —
            # byte-exact extent, no typed-buffer unit ambiguity.  The typed
            # buffer path (f2c::arr<f2c_integer>) is removed: every member
            # binds via reinterpret_cast, and the byte extent is exact.
            _buf_cpp_name = None
            _buf_name = f"_f2c_equiv_{_root}"
            # Overwrite the provisional BFS buffer registration with the
            # authoritative extent (which also handles symbolic dimensions).
            # The byte anchor is the BFS layout's low coordinate (_layout_low)
            # — the authoritative absolute position of the earliest member.
            # _chain_low from the group loop is a raw delta (relative to the
            # group's primary), NOT an absolute coordinate; mixing the two
            # shifted every offset when a member precedes its primary
            # (e.g. EQUIVALENCE (C(1),A(11)): C's delta is -40 bytes).
            _buf_low = _layout_low
            for _p in _comp:
                _chain_buffers[_p] = (_buf_name, _buf_cpp_name, _chain_extent_str_override, str(_buf_low))
            if not _has_symbolic_member:
                for _v, _p in _pos.items():
                    _equiv_var_offsets[_v] = _p - _buf_low
            # Build the raw buffer pointer expression.  The buffer's byte 0
            # is the component's earliest member (BFS low coordinate); every
            # member's view sits at `buf + _equiv_var_offsets[v]` where
            # `_equiv_var_offsets[v] = pos[v] - _buf_low` is the absolute
            # coordinate shifted by the low anchor.  The buffer name itself
            # is the pointer (raw alignas char array).
            _buf_data_expr = _buf_name
            # Create buffer declaration — always a raw alignas char[] so
            # every member binds via reinterpret_cast (byte-exact extent,
            # no typed-buffer unit bug where a byte count was used as an
            # element count).
            if not dedup_stmt_by_text(_redirect_decls, _buf_name):
                _buf_type = CppArrayType(
                    element_type=CppFundamentalType("char", 1),
                    extents=[_chain_extent_str_override],
                    is_c_array=True)
                _redirect_decls.append(CppVarDecl(
                    name=_buf_name, type=_buf_type, alignas=str(ALIGNAS_CHAR_BUF),
                    init="{}"))
            # Redirect root primary to the shared buffer
            _root_sym = symtab.lookup(_root) if symtab else None
            if _root_sym and _root_sym.is_array and _root_sym.dimensions:
                _rdims = [_dim_to_str(d) for d in _root_sym.dimensions]
                _rrank = len(_rdims)
                if _rdims:
                    # Root primary view uses the primary's OWN element type
                    # (declared type) — the buffer is raw char storage, the
                    # reinterpret_cast bridges the byte-level aliasing.
                    # The root's byte position inside the buffer is
                    # _equiv_var_offsets[_root] (may be non-zero: the root is
                    # the layout sink, not necessarily the earliest member).
                    _prim_elem_name = _cpp_type_name(declared.get(_root)) \
                        or "f2c_integer"
                    _root_off = _equiv_var_offsets.get(_root)
                    _root_base = _buf_data_expr
                    if _root_off:
                        _root_base = f"({_buf_data_expr}) + {_root_off}"
                    _redirect_decls.append(CppVarDecl(
                        name=_cpp_decl_name(_root, symtab),
                        type=CppFundamentalType("auto", 0),
                        init_expr=CppTemplateInstantiation(
                            template_name=ARR_TEMPLATE,
                            template_args=[_prim_elem_name, str(_rrank)],
                            ctor_args=[
                                CppReinterpretCast(
                                    target_type=f"{_prim_elem_name}*",
                                    inner=CppReinterpretCast(
                                        target_type="char*",
                                        inner=CppVariableRef(name=_root_base))),
                                CppTemplateInstantiation(
                                    template_name="std::array",
                                    template_args=["int", str(_rrank)],
                                    ctor_args=[CppLiteral(value=d) for d in _rdims])
                            ])))
            else:
                # Scalar root (e.g. EQUIVALENCE (A1, A(94))): bind it as a
                # reference into the shared buffer at its resolved offset.
                _root_off = _equiv_var_offsets.get(_root)
                _root_base = _buf_data_expr
                if _root_off:
                    _root_base = f"({_buf_data_expr}) + {_root_off}"
                _redirect_decls.append(_make_ref_decl(
                    _cpp_type_name(declared.get(_root)) or "f2c_integer",
                    _cpp_decl_name(_root, symtab),
                    CppVariableRef(name=_root_base)))
            # Every OTHER redirect primary in the component also needs a view
            # into the shared buffer — it is a primary of some group (its
            # declaration was removed by the redirect) but is not the root.
            # Non-root primaries are also members of other groups (bridge
            # links); the bridge alias path is skipped for them (they are in
            # _buffer_redirect_primaries), so emit the buffer view here.
            # Pure members (never a primary of any group) are handled by the
            # member alias loop below — skip them here to avoid duplicates.
            _prim_names = {g[0].get("name", "").lower() for g in equiv_groups
                           if len(g) >= 2 and isinstance(g[0], dict)}
            for _rp in sorted(_comp):
                if _rp == _root or _rp not in _prim_names:
                    continue
                _rp_sym = symtab.lookup(_rp) if symtab else None
                _rp_off = _equiv_var_offsets.get(_rp)
                if _rp_off is None:
                    continue
                if not (_rp_sym and _rp_sym.is_array and _rp_sym.dimensions):
                    # Scalar non-root primary (e.g. EQUIVALENCE
                    # (CRANK2,IHEAD(4)) alongside (CRANK1,IHEAD(3))): bind
                    # it as a reference into the shared component buffer.
                    _rp_base = _buf_data_expr
                    if _rp_off:
                        _rp_base = f"({_buf_data_expr}) + {_rp_off}"
                    _redirect_decls.append(_make_ref_decl(
                        _cpp_type_name(declared.get(_rp)) or "f2c_integer",
                        _cpp_decl_name(_rp, symtab),
                        CppVariableRef(name=_rp_base)))
                    continue
                _rpdims = [_dim_to_str(d) for d in _rp_sym.dimensions]
                _rprank = len(_rpdims)
                if not _rpdims:
                    continue
                _rpelem = _cpp_type_name(declared.get(_rp)) or "f2c_integer"
                _rp_base = _buf_data_expr
                if _rp_off:
                    _rp_base = f"({_buf_data_expr}) + {_rp_off}"
                _redirect_decls.append(CppVarDecl(
                    name=_cpp_decl_name(_rp, symtab),
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppTemplateInstantiation(
                        template_name=ARR_TEMPLATE,
                        template_args=[_rpelem, str(_rprank)],
                        ctor_args=[
                            CppReinterpretCast(
                                target_type=f"{_rpelem}*",
                                inner=CppReinterpretCast(
                                    target_type="char*",
                                    inner=CppVariableRef(name=_rp_base))),
                            CppTemplateInstantiation(
                                template_name="std::array",
                                template_args=["int", str(_rprank)],
                                ctor_args=[CppLiteral(value=d) for d in _rpdims])
                        ])))
    # Insert buffer + root redirect into body_stmts at insert_pos
    for _rd in _redirect_decls:
        body_stmts.insert(insert_pos, _rd)
        insert_pos += 1

    alias_stmts: List[CppStatement] = []
    emitted_aliases: set = set()
    alias_member_base: Dict[str, tuple] = {}  # mlow → (base_primary_low, base_pidx, base_midx)

    # ── Group-level storage for different-length CHARACTER EQUIVALENCE ──
    # EQUIVALENCE semantics: every variable of a group shares ONE storage
    # extent.  When a group has several CHARACTER members of different
    # lengths, a single per-group byte buffer is the correct lowering:
    # the primary is re-declared once into it and every member binds into
    # the same buffer.  (Per-pair buffers made the member storage symbols
    # disagree — _f2c_equiv_k100_k80 vs _f2c_equiv_k100_k8 — and re-declared
    # the primary repeatedly, see gap_equiv_char_multi.)
    # Anchor model: every member's in-variable byte offset is
    #   off_x = (substr_start-1) + (first_index-1) * elem_size
    # (all members share the same alignment point in Fortran).  The buffer
    # starts at the earliest member start, so member x sits at
    # max_off - off_x where max_off = max over members of off_x.
    # A member of a later (bridge) group binds at
    #   (max_off - off_primary) + (primary_substr_start-1) - off_x
    # i.e. the primary's buffer position plus its current substring start.
    char_buf_info: Dict[str, tuple] = {}   # var_low → (buf_name, buf_max_off, off_var)
    char_buf_decls: Dict[str, CppVarDecl] = {}  # buf_name → decl (size growth)
    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_low = primary.lower()
        if not primary or primary_low in char_buf_info:
            continue
        if primary_low in bridge_primaries:
            continue
        if group[0].get("indices", []):
            continue  # indexed primaries are handled by other code paths
        prim_sym = symtab.lookup(primary_low) if symtab else None
        if prim_sym and getattr(prim_sym, 'is_common', False):
            continue  # COMMON-backed groups bind into COMMON memory below
        prim_type = declared.get(primary_low)
        if not isinstance(prim_type, CppStringType):
            continue
        # Collect every member's (var, byte length, in-var byte offset) so
        # the anchor covers array/INTEGER members too (e.g. B4(2)).
        entries = []  # (var_low, byte_len, off)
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
            mt = declared.get(ml)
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
                for _ds in (getattr(mt, 'extents', None) or []):
                    _dv = _try_int(_ds)
                    if _dv is None:
                        total = 1
                        break
                    total *= _dv
                byte_len = total * elem_sz
            else:
                byte_len = elem_sz
            entries.append((ml, byte_len, (m_start - 1) + (m0 - 1) * elem_sz))
        if not any((primary_low, ml) in char_equiv_groups
                   for ml, _, _ in entries[1:]):
            continue
        max_off = max(off for _, _, off in entries)
        buf_size = max((max_off - off) + byte_len for _, byte_len, off in entries)
        if has_substr:
            buf_size += 1
        buf_name = f"_f2c_equiv_{primary_low}"
        for vl, _, off in entries:
            char_buf_info[vl] = (buf_name, max_off, off)
        _buf_decl = CppVarDecl(
            name=buf_name,
            type=CppArrayType(
                element_type=CppFundamentalType("char", 1),
                extents=[str(buf_size)],
                is_c_array=True),
            alignas=str(ALIGNAS_CHAR_BUF),
            init="{}")
        char_buf_decls[buf_name] = _buf_decl
        alias_stmts.insert(0, _buf_decl)
        buf_data = buf_name
        p_off = max_off - (p_start - 1)
        if p_off:
            alias_stmts.append(_make_ref_decl(
                _cpp_type_name(prim_type), _cpp_decl_name(primary_low, symtab),
                CppPtrAdd(base=CppVariableRef(name=buf_data), offset=str(p_off))))
        else:
            alias_stmts.append(_make_ref_decl(
                _cpp_type_name(prim_type), _cpp_decl_name(primary_low, symtab),
                CppVariableRef(name=buf_data)))

    for group in equiv_groups:
        if len(group) < 2:
            continue
        primary = group[0].get("name", "") if isinstance(group[0], dict) else ""
        primary_idx = group[0].get("indices", []) if isinstance(group[0], dict) else []
        primary_low = primary.lower()
        if not primary:
            continue
        primary_name = primary_low
        safe_primary_name = _cpp_decl_name(primary_name, symtab)

        # Ensure primary variable is declared (may be implicitly typed via EQUIVALENCE)
        if primary_low not in declared and primary_low not in aliased_names:
            first = primary_low[0] if primary_low else 'x'
            _prim_cpp_type = CppFundamentalType("f2c_integer", int_width)
            _msym = symtab.lookup(primary_low) if symtab else None
            if _msym and _msym.cpp_type:
                _prim_cpp_type = _msym.cpp_type
            if _msym and _msym.is_array and _msym.dimensions:
                extents = [str(d.upper) if d.upper and d.upper > 0 else "0" for d in _msym.dimensions]
                _prim_type = CppArrayType(element_type=_prim_cpp_type, extents=extents)
                _alias_decl = CppVarDecl(name=safe_primary_name, type=_prim_type)
            else:
                _prim_type = _prim_cpp_type
                _alias_decl = CppVarDecl(name=safe_primary_name, type=_prim_type, init="{0}")
            body_stmts.insert(insert_pos, _alias_decl)
            insert_pos += 1
            declared[primary_low] = _prim_type

        # Pre-emit bridge alias for bridge primaries before processing
        # members, so member aliases can safely reference the primary.
        # Buffer-redirect primaries are excluded: the shared buffer already
        # re-declared them as views, and a second bridge alias would be a
        # duplicate declaration (same name, different type).
        _pre_emitted_bridge = False
        if primary_low in bridge_primaries and primary_low not in _buffer_redirect_primaries:
            for _bm in group[1:]:
                _bmn = _bm.get("name", "") if isinstance(_bm, dict) else ""
                _bml = _bmn.lower()
                if _bml in alias_member_base:
                    _base_prim, _bpi, _bmi = alias_member_base[_bml]
                    if _base_prim.lower() != primary_low:
                        _pre_br_mlow = _bml
                        _bpi_tmp, _bmi_tmp = _bpi, _bmi
                        _curr_mi_tmp = _bm.get("indices", [])
                        _pmi_tmp = primary_idx
                        # Linearize all index dimensions for correct multi-D offset
                        _bpsym_lo = symtab.lookup(_base_prim) if symtab else None
                        _bpsym_dims_lo = [_try_int(_dim_to_str(d)) for d in (_bpsym_lo.dimensions if _bpsym_lo and _bpsym_lo.is_array and _bpsym_lo.dimensions else [])]
                        _psym_lo = symtab.lookup(primary_low) if symtab else None
                        _psym_dims_lo = [_try_int(_dim_to_str(d)) for d in (_psym_lo.dimensions if _psym_lo and _psym_lo.is_array and _psym_lo.dimensions else [])]
                        _msym_lo = symtab.lookup(_bml) if symtab else None
                        _msym_dims_lo = [_try_int(_dim_to_str(d)) for d in (_msym_lo.dimensions if _msym_lo and _msym_lo.is_array and _msym_lo.dimensions else [])]
                        _bp_lin = _linear_offset(_bpi_tmp, _bpsym_dims_lo)
                        _p_lin = _linear_offset(_pmi_tmp, _psym_dims_lo)
                        _bm_lin = _linear_offset(_bmi_tmp, _msym_dims_lo)
                        _m_lin = _linear_offset(_curr_mi_tmp, _msym_dims_lo)
                        if _bp_lin is not None and _p_lin is not None and _bm_lin is not None and _m_lin is not None:
                            _byte_off = _bp_lin - _p_lin + _m_lin - _bm_lin
                        else:
                            _bp0 = _try_int(_expr_val(_bpi_tmp[0])) if _bpi_tmp else 1
                            _bm0 = _try_int(_expr_val(_bmi_tmp[0])) if _bmi_tmp else 1
                            _m0 = _try_int(_expr_val(_curr_mi_tmp[0])) if _curr_mi_tmp else 1
                            _p0 = _try_int(_expr_val(_pmi_tmp[0])) if _pmi_tmp else 1
                            if _bp0 is None or _bm0 is None or _m0 is None or _p0 is None:
                                # Non-constant subscript: emit a runtime
                                # index expression instead of silently
                                # zeroing the offset (audit finding 14) —
                                # a 0 offset would alias the wrong element.
                                _bpv = _expr_val(_bpi_tmp[0]) if _bpi_tmp else "1"
                                _bmv = _expr_val(_bmi_tmp[0]) if _bmi_tmp else "1"
                                _mv = _expr_val(_curr_mi_tmp[0]) if _curr_mi_tmp else "1"
                                _pv = _expr_val(_pmi_tmp[0]) if _pmi_tmp else "1"
                                _byte_off = f"({_bpv} - {_bmv} + {_mv} - {_pv})"
                            else:
                                _byte_off = (_bp0 - _bm0 + _m0 - _p0)
                        _ptype = declared.get(primary_low)
                        _ptype_name = _cpp_type_name(_ptype) if _ptype else "f2c_integer"
                        _member_elem_name = _cpp_type_name(declared.get(_pre_br_mlow)) if declared.get(_pre_br_mlow) else _ptype_name
                        _psym = symtab.lookup(primary_low) if symtab else None
                        _p_is_arr = _psym and _psym.is_array and _psym.dimensions
                        _base_type = declared.get(_base_prim)
                        _base_is_common_ref = isinstance(_base_type, CppTemplateType) and _base_type.kind == KIND_COMMON_REF
                        if _p_is_arr:
                            _dims = [_dim_to_str(d) for d in _psym.dimensions]
                            _rank = len(_dims)
                            _base_sym = symtab.lookup(_base_prim) if symtab else None
                            _base_elem_name = _cpp_type_name(_base_sym.cpp_type) if _base_sym and _base_sym.cpp_type else ""
                            _base_is_typed = (_is_typed_equiv_type(_ptype_name) and _base_sym and _base_sym.is_array
                                              and _base_elem_name == _ptype_name)
                            if _base_is_typed:
                                _alias_ptr = CppPtrAdd(
                                    base=CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab))),
                                    offset=str(_byte_off))
                            else:
                                if _base_sym and _base_sym.is_array:
                                    _addr_expr = CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                                elif _base_is_common_ref:
                                    _addr_expr = CppVariableRef(name=f"{_cpp_decl_name(_base_prim, symtab)}._ptr")
                                else:
                                    _addr_expr = CppAddrOf(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                                _alias_ptr = CppReinterpretCast(
                                    target_type=f"{_ptype_name}*",
                                    inner=CppPtrAdd(
                                        base=CppReinterpretCast(target_type="char*", inner=_addr_expr),
                                        offset=_offset_str(str(_byte_off), _member_elem_name)))
                            alias_stmts.append(CppVarDecl(
                                name=_cpp_decl_name(primary_low, symtab), type=CppFundamentalType("auto", 0),
                                init_expr=CppTemplateInstantiation(
                                    template_name=ARR_TEMPLATE,
                                    template_args=[_ptype_name, str(_rank)],
                                    ctor_args=[
                                        _alias_ptr,
                                        CppTemplateInstantiation(
                                            template_name="std::array",
                                            template_args=["int", str(_rank)],
                                            ctor_args=[CppLiteral(value=d) for d in _dims])
                                    ])))
                        else:
                            _base_sym2 = symtab.lookup(_base_prim) if symtab else None
                            if _base_is_common_ref:
                                _addr_expr = CppVariableRef(name=f"{_cpp_decl_name(_base_prim, symtab)}._ptr")
                            elif _base_sym2 and _base_sym2.is_array:
                                _addr_expr = CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                            else:
                                _addr_expr = CppAddrOf(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                            alias_stmts.append(_make_ref_decl(
                                _ptype_name, _cpp_decl_name(primary_low, symtab),
                                CppPtrAdd(
                                    base=CppReinterpretCast(target_type="char*", inner=_addr_expr),
                                    offset=_offset_str(str(_byte_off), _member_elem_name))))
                        _pre_emitted_bridge = True
                        break

        for member in group[1:]:
            mname = member.get("name", "") if isinstance(member, dict) else ""
            member_idx = member.get("indices", []) if isinstance(member, dict) else []
            if not mname:
                continue
            mlow = mname.lower()
            safe_mlow = _cpp_decl_name(mlow, symtab)
            if mlow in emitted_aliases:
                # Bridge variable: this member was already aliased by a
                # previous group.  If the current primary is a bridge
                # primary (its declaration was removed), create a
                # transitive alias pointing to the base primary.
                if primary_low in bridge_primaries \
                        and primary_low not in _buffer_redirect_primaries \
                        and not _pre_emitted_bridge and mlow in alias_member_base:
                    _base_prim, _bpi, _bmi = alias_member_base[mlow]
                    if _base_prim.lower() != primary_low:
                        _bpi_tmp2, _bmi_tmp2 = _bpi, _bmi
                        _curr_mi_tmp2 = member_idx
                        _pmi_tmp2 = primary_idx
                        # Linearize all index dimensions for correct multi-D offset
                        _bpsym_lo2 = symtab.lookup(_base_prim) if symtab else None
                        _bpsym_dims_lo2 = [_try_int(_dim_to_str(d)) for d in (_bpsym_lo2.dimensions if _bpsym_lo2 and _bpsym_lo2.is_array and _bpsym_lo2.dimensions else [])]
                        _psym_lo2 = symtab.lookup(primary_low) if symtab else None
                        _psym_dims_lo2 = [_try_int(_dim_to_str(d)) for d in (_psym_lo2.dimensions if _psym_lo2 and _psym_lo2.is_array and _psym_lo2.dimensions else [])]
                        _msym_lo2 = symtab.lookup(mlow) if symtab else None
                        _msym_dims_lo2 = [_try_int(_dim_to_str(d)) for d in (_msym_lo2.dimensions if _msym_lo2 and _msym_lo2.is_array and _msym_lo2.dimensions else [])]
                        _bp_lin2 = _linear_offset(_bpi_tmp2, _bpsym_dims_lo2)
                        _p_lin2 = _linear_offset(_pmi_tmp2, _psym_dims_lo2)
                        _bm_lin2 = _linear_offset(_bmi_tmp2, _msym_dims_lo2)
                        _m_lin2 = _linear_offset(_curr_mi_tmp2, _msym_dims_lo2)
                        if _bp_lin2 is not None and _p_lin2 is not None and _bm_lin2 is not None and _m_lin2 is not None:
                            _byte_off = _bp_lin2 - _p_lin2 + _m_lin2 - _bm_lin2
                        else:
                            _bp0 = _try_int(_expr_val(_bpi_tmp2[0])) if _bpi_tmp2 else 1
                            _bm0 = _try_int(_expr_val(_bmi_tmp2[0])) if _bmi_tmp2 else 1
                            _m0 = _try_int(_expr_val(_curr_mi_tmp2[0])) if _curr_mi_tmp2 else 1
                            _p0 = _try_int(_expr_val(_pmi_tmp2[0])) if _pmi_tmp2 else 1
                            _byte_off = (_bp0 - _bm0 + _m0 - _p0)
                        _ptype = declared.get(primary_low)
                        _ptype_name = _cpp_type_name(_ptype) if _ptype else "f2c_integer"
                        _member_elem_name = _cpp_type_name(declared.get(mlow)) if declared.get(mlow) else _ptype_name
                        _psym = symtab.lookup(primary_low) if symtab else None
                        _p_is_arr = _psym and _psym.is_array and _psym.dimensions
                        _base_type = declared.get(_base_prim)
                        _base_is_common_ref = isinstance(_base_type, CppTemplateType) and _base_type.kind == KIND_COMMON_REF
                        if _p_is_arr:
                            _dims = [_dim_to_str(d) for d in _psym.dimensions]
                            _rank = len(_dims)
                            _base_sym = symtab.lookup(_base_prim) if symtab else None
                            _base_elem_name = _cpp_type_name(_base_sym.cpp_type) if _base_sym and _base_sym.cpp_type else ""
                            _base_is_typed = (_is_typed_equiv_type(_ptype_name) and _base_sym and _base_sym.is_array
                                              and _base_elem_name == _ptype_name)
                            if _base_is_typed:
                                _alias_ptr = CppPtrAdd(
                                    base=CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab))),
                                    offset=str(_byte_off))
                            else:
                                if _base_sym and _base_sym.is_array:
                                    _addr_expr = CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                                elif _base_is_common_ref:
                                    _addr_expr = CppVariableRef(name=f"{_cpp_decl_name(_base_prim, symtab)}._ptr")
                                else:
                                    _addr_expr = CppAddrOf(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                                _alias_ptr = CppReinterpretCast(
                                    target_type=f"{_ptype_name}*",
                                    inner=CppPtrAdd(
                                        base=CppReinterpretCast(target_type="char*", inner=_addr_expr),
                                        offset=_offset_str(str(_byte_off), _member_elem_name)))
                            alias_stmts.append(CppVarDecl(
                                name=_cpp_decl_name(primary_low, symtab), type=CppFundamentalType("auto", 0),
                                init_expr=CppTemplateInstantiation(
                                    template_name=ARR_TEMPLATE,
                                    template_args=[_ptype_name, str(_rank)],
                                    ctor_args=[
                                        _alias_ptr,
                                        CppTemplateInstantiation(
                                            template_name="std::array",
                                            template_args=["int", str(_rank)],
                                            ctor_args=[CppLiteral(value=d) for d in _dims])
                                    ])))
                        else:
                            _base_sym2 = symtab.lookup(_base_prim) if symtab else None
                            if _base_is_common_ref:
                                _addr_expr = CppVariableRef(name=f"{_cpp_decl_name(_base_prim, symtab)}._ptr")
                            elif _base_sym2 and _base_sym2.is_array:
                                _addr_expr = CppDataRef(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                            else:
                                _addr_expr = CppAddrOf(inner=CppVariableRef(name=_cpp_decl_name(_base_prim, symtab)))
                            alias_stmts.append(_make_ref_decl(
                                _ptype_name, _cpp_decl_name(primary_low, symtab),
                                CppPtrAdd(
                                    base=CppReinterpretCast(target_type="char*", inner=_addr_expr),
                                    offset=_offset_str(str(_byte_off), _member_elem_name))))


                continue
            emitted_aliases.add(mlow)
            alias_member_base[mlow] = (primary_low, primary_idx, member_idx)

            mtype = declared.get(mlow)

            mtype = declared.get(mlow)
            if mtype is None:
                # Check symbol table for Cray pointer variables (always f2c_i8)
                # or other known types before falling back to default integer.
                _alias_sym = symtab.lookup(mlow) if symtab else None
                if _alias_sym and _alias_sym.cpp_type and not is_void_cpp_type(_alias_sym.cpp_type):
                    mtype = _alias_sym.cpp_type
                else:
                    mtype = CppFundamentalType("f2c_integer", int_width)

            cpp_name = _cpp_type_name(mtype)

            alias_sym = symtab.lookup(mlow) if symtab else None
            alias_is_arr = alias_sym and alias_sym.is_array
            alias_dims = (alias_sym.dimensions if alias_sym else None)

            prim_sym2 = symtab.lookup(primary_low) if symtab else None
            prim_is_arr = prim_sym2 and (prim_sym2.is_array or primary_low in common_member_dims)
            prim_is_common = prim_sym2 and getattr(prim_sym2, 'is_common', False)

            if primary_idx and member_idx and alias_is_arr and alias_dims:
                alias_dim_strs = []
                for d in alias_dims:
                    alias_dim_strs.append(_dim_to_str(d))
                p0 = _expr_val(primary_idx[0])
                m0 = _expr_val(member_idx[0])
                prim_type = declared.get(primary_low)
                prim_is_common_ref = isinstance(prim_type, CppTemplateType) and prim_type.kind == KIND_COMMON_REF
                if prim_is_arr:
                    addr_prim = f"{safe_primary_name}.data()"
                elif prim_is_common_ref:
                    addr_prim = f"{safe_primary_name}._ptr"
                else:
                    addr_prim = f"&{safe_primary_name}"
                alias_total = 1
                for ds in alias_dim_strs:
                    dv = _try_int(ds)
                    if dv is None:
                        alias_total = 0
                        break
                    alias_total *= dv
                _p0i = _try_int(p0)
                _m0i = _try_int(m0)
                if _p0i is not None and _m0i is not None:
                    # EQUIVALENCE (P(p0), M(m0)) shares the same starting
                    # byte, so M's storage base sits at P's base plus the
                    # difference of each member's OWN in-variable byte
                    # offset.  A single sizeof() is wrong when the pair
                    # mixes element sizes (e.g. COMPLEX*16 vs REAL*4).
                    _alias_off = str(_byte_in_var(group[0], prim_type, symtab, int_width)
                                     - _byte_in_var(member, mtype, symtab, int_width))
                else:
                    # Non-constant subscript (defensive; EQUIVALENCE
                    # subscripts are constants per the standard): keep a
                    # runtime expression with each member's own element size.
                    _prim_elem_name = _equiv_primary_elem_name(prim_sym2, cpp_name)
                    _alias_off = (f"(({p0} - 1) * static_cast<int>(sizeof({_prim_elem_name}))"
                                  f" - ({m0} - 1) * static_cast<int>(sizeof({cpp_name})))")
                if prim_is_arr and not prim_is_common_ref and not prim_is_common and alias_total > 0:
                    prim_extent = 1
                    if prim_sym2 and hasattr(prim_sym2, 'cpp_type'):
                        pt = prim_sym2.cpp_type
                        if isinstance(pt, CppArrayType) and pt.extents:
                            for e in pt.extents:
                                ev = _try_int(e)
                                if ev is None:
                                    prim_extent = 0
                                    break
                                prim_extent *= ev
                        elif isinstance(pt, CppArrayType):
                            prim_extent = 0
                    prim_elem_size = _elem_byte_size(pt) if pt else 4
                    prim_byte_extent = prim_extent * prim_elem_size
                    alias_type = declared.get(mlow)
                    alias_elem_size = _elem_byte_size(alias_type)
                    alias_byte_total = alias_total * alias_elem_size
                    _byte_off = (_byte_in_var(group[0], prim_type, symtab, int_width)
                                 - _byte_in_var(member, alias_type, symtab, int_width))
                    if (_byte_off + alias_byte_total > prim_byte_extent or _byte_off < 0) and alias_byte_total > 0:
                        _p0i = _try_int(p0)
                        _m0i = _try_int(m0)
                        buf_off = (_p0i - _m0i) if (_p0i is not None and _m0i is not None) else 0
                        if _byte_off >= 0:
                            buf_needed_byte = max(prim_byte_extent, _byte_off + alias_byte_total)
                        else:
                            buf_needed_byte = max(prim_byte_extent - _byte_off, alias_byte_total)
                            _alias_off = "0"
                        # Check if a pre-created shared buffer exists for this chain
                        _shared_buf = _chain_buffers.get(primary_low) or _chain_buffers.get(mlow)
                        if _shared_buf:
                            _sb_name, _sb_cpp_name, _sb_extent, _sb_low = _shared_buf
                            buf_name = _sb_name
                            # Position the member relative to the primary's byte
                            # offset inside the shared component buffer.
                            _ppos = _equiv_var_offsets.get(primary_low)
                            _mpos = _equiv_var_offsets.get(mlow)
                            if _ppos is not None and _mpos is not None:
                                if _ppos:
                                    addr_prim = f"{buf_name} + {_ppos}"
                                else:
                                    addr_prim = buf_name
                                _alias_off = str(_mpos - _ppos)
                            else:
                                _sb_low_val = int(_sb_low) if _sb_low.lstrip('-').isdigit() else 0
                                if _sb_low_val < 0:
                                    addr_prim = f"{buf_name} + {-_sb_low_val}"
                                else:
                                    addr_prim = buf_name
                        else:
                            buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                            if not dedup_stmt_by_text(alias_stmts, buf_name):
                                _buf_elem_type = CppFundamentalType("char", 1)
                                _buf_extent = str(buf_needed_byte)
                                alias_stmts.insert(0, CppVarDecl(
                                    name=buf_name,
                                    type=CppArrayType(
                                        element_type=_buf_elem_type,
                                        extents=[_buf_extent],
                                        is_c_array=True),
                                    alignas=str(ALIGNAS_CHAR_BUF),
                                    init="{}"))
                                # Redirect primary to the same shared buffer
                                if primary_low in _buffer_redirect_primaries:
                                    _prim_ptype = declared.get(primary_low)
                                    _prim_tname = _cpp_type_name(_prim_ptype) if _prim_ptype else "f2c_integer"
                                    _prim_dims = []
                                    if prim_sym2 and prim_sym2.dimensions:
                                        _prim_dims = [_dim_to_str(d) for d in prim_sym2.dimensions]
                                    elif isinstance(_prim_ptype, CppArrayType) and _prim_ptype.extents:
                                        _prim_dims = [str(e) for e in _prim_ptype.extents]
                                    if _prim_dims:
                                        _prim_rank = len(_prim_dims)
                                        _p_off = str(int(-_byte_off)) if _byte_off < 0 else "0"
                                        _prim_addr = CppReinterpretCast(
                                            target_type=f"{_prim_tname}*",
                                            inner=CppPtrAdd(
                                                base=CppReinterpretCast(
                                                    target_type="char*",
                                                    inner=CppVariableRef(name=buf_name)),
                                                offset=_p_off))
                                        alias_stmts.append(CppVarDecl(
                                            name=safe_primary_name,
                                            type=CppFundamentalType("auto", 0),
                                            init_expr=CppTemplateInstantiation(
                                                template_name=ARR_TEMPLATE,
                                                template_args=[_prim_tname, str(_prim_rank)],
                                                ctor_args=[
                                                    _prim_addr,
                                                    CppTemplateInstantiation(
                                                        template_name="std::array",
                                                        template_args=["int", str(_prim_rank)],
                                                        ctor_args=[CppLiteral(value=d) for d in _prim_dims])
                                                ])))
                            if _byte_off < 0:
                                addr_prim = buf_name
                            else:
                                addr_prim = f"{buf_name} + {int(_byte_off)}"
                _alias_ptr = CppReinterpretCast(
                    target_type=f"{cpp_name}*",
                    inner=CppPtrAdd(
                        base=CppReinterpretCast(
                            target_type="char*",
                            inner=CppVariableRef(name=addr_prim)),
                        offset=_alias_off))
                alias_stmts.append(CppVarDecl(
                    name=safe_mlow,
                    type=CppFundamentalType("auto", 0),
                    init_expr=CppTemplateInstantiation(
                        template_name=ARR_TEMPLATE,
                        template_args=[cpp_name, str(len(alias_dim_strs))],
                        ctor_args=[
                            _alias_ptr,
                            CppTemplateInstantiation(
                                template_name="std::array",
                                template_args=["int", str(len(alias_dim_strs))],
                                ctor_args=[CppLiteral(value=a) for a in alias_dim_strs])
                        ])))
            elif primary_idx and member_idx and alias_is_arr:
                p0 = _expr_val(primary_idx[0])
                m0 = _expr_val(member_idx[0])
                alias_stmts.append(CppVarDecl(
                    name=safe_mlow,
                    type=CppPointerType(pointee_type=CppFundamentalType(cpp_name, 0)),
                    init_expr=CppReinterpretCast(
                        target_type=f"{cpp_name}*",
                        inner=CppAddrOf(inner=CppFortranArrayRef(
                            name=safe_primary_name,
                            indices=[CppLiteral(value=f"({p0} - {m0}) + 1")])))))
            elif primary_idx and member_idx:
                p0 = _expr_val(primary_idx[0])
                m0 = _expr_val(member_idx[0])
                alias_stmts.append(CppVarDecl(
                    name=safe_mlow,
                    type=CppPointerType(pointee_type=CppFundamentalType(cpp_name, 0)),
                    init_expr=CppReinterpretCast(
                        target_type=f"{cpp_name}*",
                        inner=CppAddrOf(inner=CppFortranArrayRef(
                            name=safe_primary_name,
                            indices=[CppLiteral(value=f"({p0} - {m0}) + 1")])))))
            elif primary_idx and not member_idx:
                p0 = _expr_val(primary_idx[0])
                prim_type = declared.get(primary_low)
                prim_is_common_ref = isinstance(prim_type, CppTemplateType) and prim_type.kind == KIND_COMMON_REF
                if prim_is_arr:
                    addr_expr = CppDataRef(inner=CppVariableRef(name=safe_primary_name))
                elif prim_is_common_ref:
                    addr_expr = CppVariableRef(name=f"{safe_primary_name}._ptr")
                else:
                    addr_expr = CppAddrOf(inner=CppVariableRef(name=safe_primary_name))
                # Use the primary's element type for stride calculation.
                # When the primary is an array with an index (e.g. s3(2)),
                # the offset is (index-1) * sizeof(element), NOT sizeof(member).
                stride_name = _equiv_primary_elem_name(prim_sym2, cpp_name)
                _p0i = _try_int(p0)
                if _p0i is not None:
                    _p0_off = _offset_str(str(_p0i - 1), stride_name)
                else:
                    _p0_off = f"({p0} - 1) * static_cast<int>(sizeof({stride_name}))"
                if alias_is_arr and alias_dims:
                    dim_strs = [_dim_to_str(d) for d in alias_dims]
                    rank = len(dim_strs)
                    alias_stmts.append(CppVarDecl(
                        name=safe_mlow, type=CppFundamentalType("auto", 0),
                        init_expr=CppTemplateInstantiation(
                            template_name=ARR_TEMPLATE,
                            template_args=[cpp_name, str(rank)],
                            ctor_args=[
                                CppReinterpretCast(
                                    target_type=f"{cpp_name}*",
                                    inner=CppPtrAdd(
                                        base=CppReinterpretCast(target_type="char*", inner=addr_expr),
                                        offset=_p0_off)),
                                CppTemplateInstantiation(
                                    template_name="std::array",
                                    template_args=["int", str(rank)],
                                    ctor_args=[CppLiteral(value=d) for d in dim_strs])
                            ])))
                else:
                    alias_stmts.append(_make_ref_decl(
                        cpp_name, safe_mlow,
                        CppPtrAdd(
                            base=CppReinterpretCast(target_type="char*", inner=addr_expr),
                            offset=_p0_off)))
            else:
                if alias_is_arr and alias_dims:
                    dim_strs = [_dim_to_str(d) for d in alias_dims]
                    dim_args = ", ".join(dim_strs)
                    rank = len(dim_strs)
                    if prim_is_arr:
                        alias_stmts.append(CppVarDecl(
                            name=safe_mlow, type=CppFundamentalType("auto", 0),
                            init_expr=CppTemplateInstantiation(
                                template_name=ARR_TEMPLATE,
                                template_args=[cpp_name, str(rank)],
                                ctor_args=[
                                    CppReinterpretCast(
                                        target_type=f"{cpp_name}*",
                                        inner=CppReinterpretCast(
                                            target_type="char*",
                                            inner=CppDataRef(inner=CppVariableRef(name=safe_primary_name)))),
                                    CppTemplateInstantiation(
                                        template_name="std::array",
                                        template_args=["int", str(rank)],
                                        ctor_args=[CppLiteral(value=d) for d in dim_strs])
                                ])))
                    else:
                        if primary_low in aliased_names:
                            # Primary's CppVarDecl was removed due to
                            # CHARACTER length mismatch (char_equiv_groups).
                            # The alias is an array view into the group's
                            # shared buffer (allocated by the pre-scan when
                            # the group has different-length CHARACTER
                            # members); otherwise a dedicated buffer is
                            # created and the primary re-declared into it.
                            _prim_type = declared.get(primary_low)
                            _p_len = (_prim_type.length
                                      if hasattr(_prim_type, 'length') else int_width)
                            _alias_total = 1
                            for _ds in dim_strs:
                                _dv = _try_int(_ds)
                                if _dv is None:
                                    _alias_total = 1
                                    break
                                _alias_total *= _dv
                            _elem_sz = int_width
                            if isinstance(mtype, CppArrayType):
                                _et = mtype.element_type
                                _elem_sz = (_et.length
                                            if hasattr(_et, 'length') else int_width)
                            _buf_off = 0
                            _use_group_buf = False
                            if primary_low in _chain_buffers:
                                # Component-level shared buffer (anchor-storage
                                # overflow): the primary was re-declared as a
                                # buffer view by the redirect pre-scan, so this
                                # member binds into the SAME buffer at its
                                # resolved byte offset — never allocate a second
                                # per-pair buffer (that would split one
                                # EQUIVALENCE component across two storages).
                                _sb_name, _sb_cpp_name, _sb_extent, _sb_low = \
                                    _chain_buffers[primary_low]
                                _buf_name = _sb_name
                                _mpos = _equiv_var_offsets.get(mlow)
                                if _mpos is not None:
                                    _buf_off = _mpos
                                _use_group_buf = True
                            elif primary_low in char_buf_info:
                                # The group buffer already carries the primary
                                # (allocated by the pre-scan, or inherited via a
                                # bridge: this primary was a member of an earlier
                                # group); bind the array view into it — the
                                # primary's buffer position plus its current
                                # substring start, minus this member's own
                                # in-variable offset — and grow the buffer if
                                # the member extends past its extent.
                                _buf_name, _buf_max_off, _buf_prim_off = char_buf_info[primary_low]
                                _m_ss_raw = member.get("substr_start")
                                _m_ss = _try_int(_m_ss_raw.get("value", 1)) if isinstance(_m_ss_raw, dict) else 1
                                if _m_ss is None:
                                    _m_ss = 1
                                _p_ss_raw = group[0].get("substr_start") if isinstance(group[0], dict) else None
                                _p_ss = _try_int(_p_ss_raw.get("value", 1)) if isinstance(_p_ss_raw, dict) else 1
                                if _p_ss is None:
                                    _p_ss = 1
                                _buf_off = ((_buf_max_off - _buf_prim_off)
                                            + (_p_ss - 1) - (_m_ss - 1))
                                if member_idx:
                                    _m0 = _try_int(_expr_val(member_idx[0]))
                                    if _m0 is not None and _m0 > 1:
                                        _buf_off -= (_m0 - 1) * _elem_sz
                                if _buf_off >= 0:
                                    _use_group_buf = True
                                    _need = _buf_off + _alias_total * _elem_sz
                                    _decl = char_buf_decls.get(_buf_name)
                                    if _decl is not None:
                                        _cur = _try_int(_decl.type.extents[0]) or 0
                                        if _need > _cur:
                                            _decl.type.extents = [str(_need)]
                            if not _use_group_buf:
                                _buf_size = max(_p_len,
                                                _alias_total * _elem_sz)
                                _buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                                if not dedup_stmt_by_text(alias_stmts, _buf_name):
                                    alias_stmts.insert(0, CppVarDecl(
                                        name=_buf_name,
                                        type=CppArrayType(
                                            element_type=CppFundamentalType(
                                                "char", 1),
                                            extents=[str(_buf_size)],
                                            is_c_array=True),
                                        alignas=str(ALIGNAS_CHAR_BUF),
                                        init="{}"))
                                # Re-declare primary as reference to buffer
                                # (skip when the pre-scan already bound it
                                # into the group buffer — fallback only)
                                if primary_low not in char_buf_info:
                                    _p_type_name = _cpp_type_name(_prim_type)
                                    alias_stmts.append(_make_ref_decl(
                                        _p_type_name, safe_primary_name,
                                        CppVariableRef(name=_buf_name)))
                            _buf_data = _buf_name
                            # Create arr alias (view) into buffer
                            _arr_addr = CppVariableRef(name=_buf_data)
                            if _buf_off:
                                _arr_addr = CppPtrAdd(
                                    base=CppReinterpretCast(
                                        target_type="char*",
                                        inner=CppVariableRef(name=_buf_data)),
                                    offset=str(_buf_off))
                            alias_stmts.append(CppVarDecl(
                                name=safe_mlow,
                                type=CppFundamentalType("auto", 0),
                                init_expr=CppTemplateInstantiation(
                                    template_name=ARR_TEMPLATE,
                                    template_args=[cpp_name, str(rank)],
                                    ctor_args=[
                                        CppReinterpretCast(
                                            target_type=f"{cpp_name}*",
                                            inner=_arr_addr),
                                        CppTemplateInstantiation(
                                            template_name="std::array",
                                            template_args=["int",
                                                           str(rank)],
                                            ctor_args=[CppLiteral(value=d)
                                                       for d in dim_strs])
                                    ])))
                        else:
                            # Scalar primary (no index) + array member: the
                            # member's storage starts at the shared position
                            # minus its own leading index offset.  EQUIVALENCE
                            # (X, A(3)) means A(1) sits (3-1)*sizeof(elem)
                            # bytes before X.
                            _arr_ptr = None
                            if member_idx:
                                _mi_dims = []
                                _mi_ok = True
                                for _di in alias_dims:
                                    _dv = _try_int(_dim_to_str(_di))
                                    if _dv is None:
                                        _mi_ok = False
                                        break
                                    _mi_dims.append(_dv)
                                if _mi_ok:
                                    _m_lin = _linear_offset(member_idx, _mi_dims)
                                    if _m_lin is not None and _m_lin > 0:
                                        _arr_ptr = CppReinterpretCast(
                                            target_type=f"{cpp_name}*",
                                            inner=CppPtrAdd(
                                                base=CppReinterpretCast(
                                                    target_type="char*",
                                                    inner=CppAddrOf(
                                                        inner=CppVariableRef(
                                                            name=safe_primary_name))),
                                                offset=_offset_str(
                                                    str(-_m_lin), cpp_name)))
                            if _arr_ptr is None:
                                _arr_ptr = CppReinterpretCast(
                                    target_type=f"{cpp_name}*",
                                    inner=CppReinterpretCast(
                                        target_type="char*",
                                        inner=CppAddrOf(
                                            inner=CppVariableRef(
                                                name=safe_primary_name))))
                            alias_stmts.append(CppVarDecl(
                                name=safe_mlow,
                                type=CppFundamentalType("auto", 0),
                                init_expr=CppTemplateInstantiation(
                                    template_name=ARR_TEMPLATE,
                                    template_args=[cpp_name, str(rank)],
                                    ctor_args=[
                                        _arr_ptr,
                                        CppTemplateInstantiation(
                                            template_name="std::array",
                                            template_args=["int",
                                                           str(rank)],
                                            ctor_args=[CppLiteral(value=d)
                                                       for d in dim_strs])
                                    ])))
                elif (primary_low, mlow) in char_equiv_groups:
                    prim_type = declared.get(primary_low)
                    if primary_low in char_buf_info:
                        # Group-level shared buffer allocated by the pre-scan
                        # (or inherited via a bridge): bind this member into it
                        # — all members of the group share one storage extent,
                        # per EQUIVALENCE semantics.  The member sits at the
                        # primary's buffer position plus its current substring
                        # start, minus this member's own in-variable offset.
                        buf_name, buf_max_off, buf_prim_off = char_buf_info[primary_low]
                        m_ss_raw = member.get("substr_start")
                        m_ss = _try_int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
                        if m_ss is None:
                            m_ss = 1
                        p_ss_raw = group[0].get("substr_start") if isinstance(group[0], dict) else None
                        p_ss = _try_int(p_ss_raw.get("value", 1)) if isinstance(p_ss_raw, dict) else 1
                        if p_ss is None:
                            p_ss = 1
                        m_off = (buf_max_off - buf_prim_off) + (p_ss - 1) - (m_ss - 1)
                        if member_idx:
                            _m0 = _try_int(_expr_val(member_idx[0]))
                            if _m0 is not None and _m0 > 1:
                                m_off -= (_m0 - 1) * _elem_byte_size(mtype)
                        if m_off >= 0:
                            buf_data = buf_name
                            _need = m_off + (mtype.length if hasattr(mtype, 'length') else int_width)
                            _decl = char_buf_decls.get(buf_name)
                            if _decl is not None:
                                _cur = _try_int(_decl.type.extents[0]) or 0
                                if _need > _cur:
                                    _decl.type.extents = [str(_need)]
                            if m_off:
                                alias_stmts.append(_make_ref_decl(
                                    cpp_name, safe_mlow,
                                    CppPtrAdd(base=CppVariableRef(name=buf_data), offset=str(m_off))))
                            else:
                                alias_stmts.append(_make_ref_decl(
                                    cpp_name, safe_mlow,
                                    CppVariableRef(name=buf_data)))
                            _member_handled = True
                        else:
                            _member_handled = False
                    else:
                        _member_handled = False
                    if not _member_handled:
                        alias_type = declared.get(mlow)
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
                        if all_starts:
                            max_ss = max(all_starts)
                            p_off = max_ss - (p_ss or 1)
                            m_ss_raw = member.get("substr_start")
                            m_ss = int(m_ss_raw.get("value", 1)) if isinstance(m_ss_raw, dict) else 1
                            m_off = max_ss - m_ss
                            p_len = prim_type.length if hasattr(prim_type, 'length') else 0
                            m_len = mtype.length if hasattr(mtype, 'length') else 0
                            buf_size = max(p_off + p_len, m_off + m_len) + 1
                            buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                            if not dedup_stmt_by_text(alias_stmts, buf_name):
                                alias_stmts.insert(0, CppVarDecl(
                                    name=buf_name,
                                    type=CppArrayType(
                                        element_type=CppFundamentalType("char", 1),
                                        extents=[str(buf_size)],
                                        is_c_array=True),
                                    alignas=str(ALIGNAS_CHAR_BUF),
                                    init="{}"))
                            p_type_name = _cpp_type_name(prim_type)
                            buf_data = buf_name
                            if primary_low not in char_buf_info:
                                # Fallback path: only re-declare the primary
                                # when the pre-scan did not already bind it
                                # into the group buffer.
                                if p_off:
                                    alias_stmts.append(_make_ref_decl(
                                        p_type_name, safe_primary_name,
                                        CppPtrAdd(base=CppVariableRef(name=buf_data), offset=str(p_off))))
                                else:
                                    alias_stmts.append(_make_ref_decl(
                                        p_type_name, safe_primary_name,
                                        CppVariableRef(name=buf_data)))
                            if m_off:
                                alias_stmts.append(_make_ref_decl(
                                    cpp_name, safe_mlow,
                                    CppPtrAdd(base=CppVariableRef(name=buf_data), offset=str(m_off))))
                            else:
                                alias_stmts.append(_make_ref_decl(
                                    cpp_name, safe_mlow,
                                    CppVariableRef(name=buf_data)))
                        else:
                            # CHARACTER variables of different lengths sharing storage.
                            # For COMMON-backed primaries, alias directly to COMMON
                            # memory instead of creating an unlinked buffer.
                            if prim_is_common:
                                if prim_is_arr:
                                    alias_stmts.append(_make_ref_decl(
                                        cpp_name, safe_mlow,
                                        CppDataRef(inner=CppVariableRef(name=safe_primary_name))))
                                elif isinstance(prim_type, CppTemplateType) and prim_type.kind == KIND_COMMON_REF:
                                    alias_stmts.append(_make_ref_decl(
                                        cpp_name, safe_mlow,
                                        CppReinterpretCast(
                                            target_type="char*",
                                            inner=CppVariableRef(name=f"{safe_primary_name}._ptr"))))
                                else:
                                    alias_stmts.append(_make_ref_decl(
                                        cpp_name, safe_mlow,
                                        CppAddrOf(inner=CppVariableRef(name=safe_primary_name))))
                            else:
                                max_len = max(prim_type.length if hasattr(prim_type, 'length') else 0,
                                              mtype.length if hasattr(mtype, 'length') else 0)
                                buf_name = f"_f2c_equiv_{primary_low}_{mlow}"
                                if not dedup_stmt_by_text(alias_stmts, buf_name):
                                    alias_stmts.insert(0, CppVarDecl(
                                        name=buf_name,
                                        type=CppArrayType(
                                            element_type=CppFundamentalType("char", 1),
                                            extents=[str(max_len)],
                                            is_c_array=True),
                                        alignas=str(ALIGNAS_CHAR_BUF),
                                        init="{}"))
                                buf_data = buf_name
                                if primary_low not in char_buf_info:
                                    alias_stmts.append(_make_ref_decl(
                                        _cpp_type_name(prim_type), safe_primary_name,
                                        CppVariableRef(name=buf_data)))
                                alias_stmts.append(_make_ref_decl(
                                    cpp_name, safe_mlow,
                                    CppVariableRef(name=buf_data)))
                else:
                    prim_type = declared.get(primary_low)
                    if prim_is_arr:
                        alias_stmts.append(_make_ref_decl(
                            cpp_name, safe_mlow,
                            CppDataRef(inner=CppVariableRef(name=safe_primary_name))))
                    elif isinstance(prim_type, CppTemplateType) and prim_type.kind == KIND_COMMON_REF:
                        alias_stmts.append(_make_ref_decl(
                            cpp_name, safe_mlow,
                            CppReinterpretCast(
                                target_type="char*",
                                inner=CppVariableRef(name=f"{safe_primary_name}._ptr"))))
                    else:
                        alias_stmts.append(_make_ref_decl(
                            cpp_name, safe_mlow,
                            CppAddrOf(inner=CppVariableRef(name=safe_primary_name))))

    # ── Post-loop: handle aliased_names primaries whose members were ──
    # already emitted by other groups (transitive EQUIVALENCE).
    # Collect names already re-declared in alias_stmts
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
        # Buffer-redirect primaries are re-declared as shared-buffer views
        # in _redirect_decls (inserted into body_stmts before alias_stmts),
        # so they must not get a second alias here — same exclusion the
        # bridge pre-emit applies.  Emitting a scalar reference for an array
        # primary would duplicate its declaration (and be wrong for array
        # indexing).  This mirrors the anchor policy: the buffer view is the
        # single authoritative re-declaration.
        if _primary_low in _buffer_redirect_primaries:
            continue
        if _cpp_decl_name(_primary_low, symtab) in _redeclared_names:
            continue
        # Primary's declaration was removed but not re-declared.
        # Find the first member with indices to compute byte offset.
        _member = _group[1] if len(_group) > 1 else None
        if not isinstance(_member, dict):
            continue
        _mn = _member.get("name", "")
        _mi = _member.get("indices", [])
        if not _mn or not _mi:
            continue
        _mlow = _mn.lower()
        # Find the base primary that backs this member's alias.
        # Scan other groups for one that emitted this member's alias.
        _base_name = None
        for _g2 in equiv_groups:
            if len(_g2) < 2:
                continue
            _p2 = _g2[0].get("name", "") if isinstance(_g2[0], dict) else ""
            _p2_low = _p2.lower()
            if _p2_low == _primary_low:
                continue  # Not the same group
            if _cpp_decl_name(_p2_low, symtab) not in _redeclared_names and _p2_low not in aliased_names:
                # This primary keeps its declaration — check if its
                # member is the same as our member
                for _m2 in _g2[1:]:
                    _m2n = _m2.get("name", "") if isinstance(_m2, dict) else ""
                    if _m2n.lower() == _mlow:
                        _base_name = _p2_low
                        break
            elif _cpp_decl_name(_p2_low, symtab) in _redeclared_names:
                # This primary was re-declared — check if it backs
                # the same member
                for _m2 in _g2[1:]:
                    _m2n = _m2.get("name", "") if isinstance(_m2, dict) else ""
                    if _m2n.lower() == _mlow:
                        _base_name = _p2_low
                        break
            if _base_name:
                break
        if not _base_name:
            continue
        # Member's CppType for sizeof calculation
        _mtype = declared.get(_mlow)
        _mtype_name = _cpp_type_name(_mtype) if _mtype else "f2c_integer"
        # Primary's CppType for the reference type
        _ptype = declared.get(_primary_low)
        _ptype_name = _cpp_type_name(_ptype) if _ptype else "f2c_integer"
        _m0 = _expr_val(_mi[0])
        _m0i = _try_int(_m0)
        if _m0i is not None:
            _m0_off = _offset_str(str(_m0i - 1), _mtype_name)
        else:
            _m0_off = f"({_m0} - 1) * static_cast<int>(sizeof({_mtype_name}))"
        alias_stmts.append(_make_ref_decl(
            _ptype_name, _cpp_decl_name(_primary_low, symtab),
            CppPtrAdd(
                base=CppReinterpretCast(
                    target_type="char*",
                    inner=CppAddrOf(inner=CppVariableRef(name=_cpp_decl_name(_base_name, symtab)))),
                offset=_m0_off)))

    # Insert after declarations
    for i, s in enumerate(alias_stmts):
        body_stmts.insert(insert_pos + i, s)
    # Return the buffer-redirect primary names so callers (ENTRY lowering)
    # know which declarations were replaced by shared-buffer views and must
    # NOT re-declare them.
    return _buffer_redirect_primaries
