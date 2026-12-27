"""Minimal gfortran ``.mod`` decoder that emits Fortran interface stubs.

When a Fortran unit ``USE``s an external module whose source is absent from
the conversion set and only a prebuilt gfortran ``.mod`` file is available in
``mod_dirs`` / ``include_dirs``, ALForce needs a declaration-level view of the
module so ``association_closure`` and downstream HIR passes can resolve types,
variables, procedures, and generic interfaces without emitting spurious
``unresolved module`` / ``E_UNBOUND`` errors.

This module reuses :func:`alforce.abi.gfortran_vtab.read_module_text` to read
both plain-text and gzip-compressed gfortran module files, parses the
s-expression symbol table, and synthesizes a minimal Fortran 2008 free-form
module interface stub suitable for ``parse_file_to_source_program``.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache
import math
from pathlib import Path
import re
from typing import Any

from alforce.abi.gfortran_vtab import read_module_text
from alforce.intrinsics import intrinsic_module_known_entities

_SExpr = list[Any] | str | int
_MPFR_HEX_REAL_RE = re.compile(r"^([+-]?)0\.([0-9a-fA-F]+)@([+-]?[0-9]+)$")


def _tokenize_sexpr(text: str) -> list[str]:
    """Tokenize a gfortran ``.mod`` body (after the version header line)."""
    tokens: list[str] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n":
            i += 1
            continue
        if ch in "()":
            tokens.append(ch)
            i += 1
            continue
        if ch == "'":
            j = i + 1
            chars: list[str] = []
            while j < n:
                if text[j] == "'":
                    if j + 1 < n and text[j + 1] == "'":
                        chars.append("'")
                        j += 2
                        continue
                    break
                chars.append(text[j])
                j += 1
            tokens.append("'" + "".join(chars))
            i = j + 1
            continue
        j = i
        while j < n and text[j] not in " \t\r\n()'":
            j += 1
        tokens.append(text[i:j])
        i = j
    return tokens


def _parse_sexpr_list(text: str) -> list[_SExpr]:
    """Parse all top-level s-expressions in *text*."""
    tokens = _tokenize_sexpr(text)
    stack: list[list[_SExpr]] = [[]]
    for tok in tokens:
        if tok == "(":
            new_list: list[_SExpr] = []
            stack[-1].append(new_list)
            stack.append(new_list)
        elif tok == ")":
            if len(stack) > 1:
                stack.pop()
        elif tok.startswith("'"):
            stack[-1].append(tok[1:])
        else:
            try:
                stack[-1].append(int(tok))
            except ValueError:
                stack[-1].append(tok)
    return stack[0]


def _as_list(val: Any) -> list[Any]:
    return val if isinstance(val, list) else []


def _as_int(val: Any, default: int = 0) -> int:
    return val if isinstance(val, int) else default


def _as_str(val: Any) -> str:
    return val if isinstance(val, str) else ""


def _is_internal_name(name: str) -> bool:
    return not name or name.startswith("__")


@dataclass(frozen=True)
class _ModSymbol:
    sym_id: int
    name: str
    module: str
    ns_id: int
    attr: list[Any]
    components: list[Any]
    typespec: list[Any]
    array_spec: list[Any]
    formal_ids: tuple[int, ...]
    value_expr: list[Any]

    @property
    def flavor(self) -> str:
        return _as_str(self.attr[0]) if self.attr else ""

    @property
    def attr_tokens(self) -> set[str]:
        return {tok for tok in self.attr if isinstance(tok, str)}


def _parse_symbol_table(raw_symbols: list[Any]) -> dict[int, _ModSymbol]:
    """Parse gfortran's flat symbol stream into ``{sym_id: _ModSymbol}``."""
    symbols: dict[int, _ModSymbol] = {}
    i = 0
    n = len(raw_symbols)
    while i + 5 < n:
        if not isinstance(raw_symbols[i], int):
            i += 1
            continue
        sym_id = raw_symbols[i]
        name = _as_str(raw_symbols[i + 1])
        module = _as_str(raw_symbols[i + 2])
        # raw_symbols[i + 3] is use_name / binding_label
        ns_id = _as_int(raw_symbols[i + 4])
        sym_body = _as_list(raw_symbols[i + 5])
        if len(sym_body) >= 3 and isinstance(sym_body[0], list):
            attr = sym_body[0]
            components = _as_list(sym_body[1])
            typespec = _as_list(sym_body[2])
            # gfortran sym_body layout (GCC module.cc mio_symbol):
            #   [0] attr flags list (first element is flavor)
            #   [1] derived-type components
            #   [2] typespec (for DERIVED, [2] is access string)
            #   [5] formal dummy argument symbol ids (for PROCEDURE)
            #   For PARAMETER: [6] is value expr, [7] is array spec
            #   For non-PARAMETER: [6] is array spec
            formal_raw = _as_list(sym_body[5]) if len(sym_body) > 5 else []
            formal_ids = tuple(x for x in formal_raw if isinstance(x, int))
            slot6 = _as_list(sym_body[6]) if len(sym_body) > 6 else []
            if _as_str(attr[0]) == "PARAMETER":
                value_expr = slot6
                array_spec = _as_list(sym_body[7]) if len(sym_body) > 7 else []
            else:
                array_spec = slot6
                value_expr = []
            symbols[sym_id] = _ModSymbol(
                sym_id=sym_id,
                name=name,
                module=module,
                ns_id=ns_id,
                attr=attr,
                components=components,
                typespec=typespec,
                array_spec=array_spec,
                formal_ids=formal_ids,
                value_expr=value_expr,
            )
        i += 6
    return symbols


# Mapping from gfortran ``gfc_intrinsic_op`` slot indices in ``top[0]`` of a
# ``.mod`` file to Fortran generic interface specifiers.
_GFORTRAN_INTRINSIC_OPS: dict[int, str] = {
    0: "operator(+)",
    1: "operator(-)",
    2: "operator(+)",
    3: "operator(-)",
    4: "operator(*)",
    5: "operator(/)",
    6: "operator(**)",
    7: "operator(//)",
    8: "operator(.and.)",
    9: "operator(.or.)",
    10: "operator(.eqv.)",
    11: "operator(.neqv.)",
    12: "operator(==)",
    13: "operator(/=)",
    14: "operator(>)",
    15: "operator(>=)",
    16: "operator(<)",
    17: "operator(<=)",
    18: "operator(.eq.)",
    19: "operator(.ne.)",
    20: "operator(.gt.)",
    21: "operator(.ge.)",
    22: "operator(.lt.)",
    23: "operator(.le.)",
    24: "operator(.not.)",
    25: "assignment(=)",
}


def _parse_operator_interfaces(raw_ops: list[Any]) -> list[tuple[str, tuple[int, ...]]]:
    """Parse intrinsic operator interface slots from ``top[0]`` of a ``.mod``."""
    out: list[tuple[str, tuple[int, ...]]] = []
    for idx, entry in enumerate(raw_ops):
        op_name = _GFORTRAN_INTRINSIC_OPS.get(idx)
        if op_name is None or not isinstance(entry, list):
            continue
        member_ids = tuple(x for x in entry if isinstance(x, int))
        if member_ids:
            out.append((op_name, member_ids))
    return out


# Mapping from gfortran ``.mod`` module names for Fortran standard / compiler
# intrinsic modules to their canonical Fortran USE module names.
_GFORTRAN_INTRINSIC_MODULE_MAP: dict[str, str] = {
    "__iso_c_binding": "iso_c_binding",
    "iso_c_binding": "iso_c_binding",
    "iso_fortran_env": "iso_fortran_env",
    "ieee_arithmetic": "ieee_arithmetic",
    "ieee_exceptions": "ieee_exceptions",
    "ieee_features": "ieee_features",
    "omp_lib": "omp_lib",
}


@lru_cache(maxsize=1)
def _intrinsic_module_known_entities() -> dict[str, frozenset[str]]:
    """Return lowercase known entity names per intrinsic module from intrinsics authority."""
    return intrinsic_module_known_entities()


def _parse_generics(raw_generics: list[Any]) -> list[tuple[str, str, tuple[int, ...]]]:
    """Parse generic interface entries ``(('name' 'mod' id1 id2 ...) ...)``."""
    out: list[tuple[str, str, tuple[int, ...]]] = []
    for entry in raw_generics:
        if not isinstance(entry, list) or len(entry) < 3:
            continue
        gname = _as_str(entry[0]).lower()
        gmod = _as_str(entry[1]).lower()
        if _is_internal_name(gname):
            continue
        member_ids = tuple(x for x in entry[2:] if isinstance(x, int))
        if member_ids:
            out.append((gname, gmod, member_ids))
    return out


def _format_typespec(
    ts: list[Any],
    symbols: dict[int, _ModSymbol],
    *,
    is_class: bool = False,
    is_deferred_char: bool = False,
    type_name_overrides: dict[int, str] | None = None,
) -> str | None:
    """Format a gfortran typespec s-expression as a Fortran type specifier."""
    if not ts:
        return None
    bt = _as_str(ts[0]).upper()
    kind = _as_int(ts[1], 0) if len(ts) > 1 else 0
    if bt == "INTEGER":
        return f"integer(kind={kind})" if kind > 0 else "integer"
    if bt == "REAL":
        return f"real(kind={kind})" if kind > 0 else "real"
    if bt == "COMPLEX":
        return f"complex(kind={kind})" if kind > 0 else "complex"
    if bt == "LOGICAL":
        return f"logical(kind={kind})" if kind > 0 else "logical"
    if bt == "CHARACTER":
        cl = _as_list(ts[6]) if len(ts) > 6 else []
        len_expr = _format_char_len(cl, deferred=is_deferred_char)
        if kind > 1:
            return f"character(len={len_expr}, kind={kind})"
        return f"character(len={len_expr})"
    if bt == "DERIVED":
        dt_id = _as_int(ts[1], 0) if len(ts) > 1 else 0
        dt_sym = symbols.get(dt_id)
        if dt_sym is None or _is_internal_name(dt_sym.name):
            return None
        kw = "class" if is_class else "type"
        dt_local = (
            type_name_overrides.get(dt_sym.sym_id, dt_sym.name.lower())
            if type_name_overrides
            else dt_sym.name.lower()
        )
        return f"{kw}({dt_local})"
    if bt == "CLASS":
        dt_id = _as_int(ts[1], 0) if len(ts) > 1 else 0
        dt_sym = symbols.get(dt_id)
        if dt_sym is None or _is_internal_name(dt_sym.name):
            return None
        # For CLASS(x), gfortran points to __class_... wrapper whose first
        # component (_data) carries the real derived type.
        if dt_sym.name.startswith("__class_"):
            for comp in dt_sym.components:
                if isinstance(comp, list) and len(comp) >= 3 and _as_str(comp[1]) == "_data":
                    inner = _format_typespec(
                        _as_list(comp[2]),
                        symbols,
                        is_class=True,
                        type_name_overrides=type_name_overrides,
                    )
                    if inner:
                        return inner
        dt_local = (
            type_name_overrides.get(dt_sym.sym_id, dt_sym.name.lower())
            if type_name_overrides
            else dt_sym.name.lower()
        )
        return f"class({dt_local})"
    return None


def _format_char_len(cl: list[Any], *, deferred: bool = False) -> str:
    """Best-effort character length from gfortran's charlen node."""
    if not cl:
        return ":" if deferred else "*"
    # Common shape: (expr is_assumed ...) or ((CONSTANT (...) 0 'N' ()) ...)
    first = cl[0]
    if isinstance(first, list) and first:
        head = _as_str(first[0]).upper()
        if head == "CONSTANT" and len(first) >= 4:
            val = _as_str(first[3])
            if val.isdigit():
                return val
    return ":" if deferred else "*"


def _format_array_spec(arr_spec: list[Any], *, is_dummy: bool = False) -> str:
    """Format a gfortran array spec into a ``dimension(...)`` clause."""
    if not arr_spec:
        return ""
    # gfortran encodes array spec as: (rank corank type lb1 ub1 lb2 ub2 ...)
    if len(arr_spec) < 3 or not isinstance(arr_spec[0], int):
        return ""
    rank = arr_spec[0]
    arr_type = _as_str(arr_spec[2]).upper()
    if rank <= 0 or rank > 15:
        return ""
    if arr_type in ("DEFERRED", "ASSUMED_SHAPE", "AS_DEFERRED", "AS_ASSUMED_SHAPE"):
        return f"dimension({','.join(':' for _ in range(rank))})"
    if arr_type in ("ASSUMED_SIZE", "AS_ASSUMED_SIZE"):
        dims = [":" for _ in range(rank - 1)] + ["*"]
        return f"dimension({','.join(dims)})"
    if arr_type in ("ASSUMED_RANK", "AS_ASSUMED_RANK"):
        return "dimension(..)"
    if arr_type in ("EXPLICIT", "AS_EXPLICIT"):
        explicit_dims: list[str] = []
        bounds = arr_spec[3:]
        for idx in range(rank):
            lb_node = bounds[2 * idx] if 2 * idx < len(bounds) else []
            ub_node = bounds[2 * idx + 1] if 2 * idx + 1 < len(bounds) else []
            lb = _eval_simple_int(lb_node)
            ub = _eval_simple_int(ub_node)
            if ub is None:
                if is_dummy and idx == rank - 1:
                    explicit_dims.append("*")
                else:
                    raise ValueError(
                        f"cannot represent non-constant explicit array bound "
                        f"at dim {idx + 1}/{rank} (is_dummy={is_dummy})"
                    )
            elif lb is None or lb == 1:
                explicit_dims.append(str(ub))
            else:
                explicit_dims.append(f"{lb}:{ub}")
        return f"dimension({','.join(explicit_dims)})"
    raise ValueError(f"unknown gfortran array spec type {arr_type!r} (rank={rank})")


def _eval_simple_int(node: Any) -> int | None:
    if isinstance(node, list) and len(node) >= 4 and _as_str(node[0]).upper() == "CONSTANT":
        s = _as_str(node[3])
        try:
            return int(s)
        except ValueError:
            return None
    return None


def _format_mpfr_hex_real(raw: str, kind: int) -> str | None:
    """Decode gfortran's MPFR hex float ``[+-]?0.<hex>@<exp16>`` to Fortran literal."""
    m = _MPFR_HEX_REAL_RE.match(raw.strip())
    if m is None:
        return None
    sign, hex_frac, exp16_str = m.groups()
    suffix = f"_{kind}" if kind > 0 else ""
    if all(ch == "0" for ch in hex_frac):
        return f"{'-' if sign == '-' else ''}0.0{suffix}"
    try:
        exp2 = int(exp16_str) * 4
        val = float.fromhex(f"{sign}0x0.{hex_frac}p{exp2}")
    except (ValueError, OverflowError):
        return None
    if not math.isfinite(val) or val == 0.0:
        return None
    lit = repr(val)
    if "." not in lit:
        if "e" in lit:
            lit = lit.replace("e", ".0e", 1)
        elif "E" in lit:
            lit = lit.replace("E", ".0E", 1)
        else:
            lit += ".0"
    return f"{lit}{suffix}"


def _format_char_literal(text: str, kind: int = 1) -> str:
    """Format a Fortran CHARACTER literal, escaping non-printable chars with ``achar()``."""
    prefix = f"{kind}_" if kind > 1 else ""
    if not text:
        return f"{prefix}''"
    parts: list[str] = []
    buf: list[str] = []

    def _flush_buf() -> None:
        if buf:
            escaped = "".join(buf).replace("'", "''")
            parts.append(f"{prefix}'{escaped}'")
            buf.clear()

    for ch in text:
        code = ord(ch)
        if 0x20 <= code <= 0x7E:
            buf.append(ch)
        elif code <= 0xFF:
            _flush_buf()
            parts.append(f"achar({code})" if kind <= 1 else f"achar({code}, {kind})")
        else:
            _flush_buf()
            parts.append(f"char({code}, {kind})" if kind > 1 else f"char({code})")
    _flush_buf()
    return " // ".join(parts)


def _collect_expr_derived_symbols(
    node: Any,
    symbols: dict[int, _ModSymbol],
    out: list[_ModSymbol],
) -> None:
    """Collect derived-type symbols referenced inside a PARAMETER value expression."""
    if not isinstance(node, list) or not node:
        return
    head = _as_str(node[0]).upper()
    if head == "STRUCTURE":
        dt_sym = _extract_referenced_derived_symbol(_as_list(node[1]) if len(node) > 1 else [], symbols)
        if dt_sym is not None:
            out.append(dt_sym)
        comps = _as_list(node[3]) if len(node) > 3 else []
        for entry in comps:
            if isinstance(entry, list) and entry:
                _collect_expr_derived_symbols(entry[0], symbols, out)
    elif head == "ARRAY":
        elems = _as_list(node[3]) if len(node) > 3 else []
        for entry in elems:
            if isinstance(entry, list) and entry:
                _collect_expr_derived_symbols(entry[0], symbols, out)


def _format_constant_init(
    node: Any,
    ts: list[Any],
    symbols: dict[int, _ModSymbol] | None = None,
    type_name_overrides: dict[int, str] | None = None,
) -> str | None:
    """Format a constant initializer expression for PARAMETER declarations."""
    if not isinstance(node, list) or not node:
        return None
    head = _as_str(node[0]).upper()
    if head == "NULL":
        return "null()"
    if head == "CONSTANT":
        if len(node) < 4:
            return None
        expr_ts = _as_list(node[1]) if len(node) > 1 and isinstance(node[1], list) and node[1] else ts
        bt = _as_str(expr_ts[0]).upper() if expr_ts else ""
        kind = _as_int(expr_ts[1], 0) if len(expr_ts) > 1 else 0
        if bt == "INTEGER":
            raw = str(node[3]) if isinstance(node[3], int) else _as_str(node[3])
            try:
                int(raw)
            except ValueError:
                return None
            return f"{raw}_{kind}" if kind > 0 else raw
        if bt == "LOGICAL":
            val = node[3]
            if val in (1, "1"):
                lit = ".true."
            elif val in (0, "0"):
                lit = ".false."
            else:
                return None
            return f"{lit}_{kind}" if kind > 0 else lit
        if bt == "REAL":
            return _format_mpfr_hex_real(_as_str(node[3]), kind)
        if bt == "COMPLEX":
            if len(node) < 5:
                return None
            re_lit = _format_mpfr_hex_real(_as_str(node[3]), kind)
            im_lit = _format_mpfr_hex_real(_as_str(node[4]), kind)
            if re_lit is None or im_lit is None:
                return None
            return f"({re_lit}, {im_lit})"
        if bt == "CHARACTER":
            # gfortran stores (CONSTANT ts rank char_len_int 'value' ()).
            if len(node) >= 5 and isinstance(node[3], int) and isinstance(node[4], str):
                text = node[4]
            elif isinstance(node[3], str):
                text = node[3]
            else:
                return None
            return _format_char_literal(text, kind=kind if kind > 0 else 1)
        return None
    if head == "STRUCTURE":
        if len(node) < 4 or symbols is None:
            return None
        struct_ts = _as_list(node[1]) if isinstance(node[1], list) and node[1] else ts
        dt_sym = _extract_referenced_derived_symbol(struct_ts, symbols)
        if dt_sym is None or _is_internal_name(dt_sym.name):
            return None
        dt_local = (
            type_name_overrides.get(dt_sym.sym_id, dt_sym.name.lower())
            if type_name_overrides
            else dt_sym.name.lower()
        )
        comp_entries = _as_list(node[3])
        formatted_comps: list[str] = []
        for entry in comp_entries:
            if not isinstance(entry, list) or not entry or not entry[0]:
                return None
            cval = _format_constant_init(
                entry[0],
                [],
                symbols=symbols,
                type_name_overrides=type_name_overrides,
            )
            if cval is None:
                return None
            formatted_comps.append(cval)
        return f"{dt_local}({', '.join(formatted_comps)})"
    if head == "ARRAY":
        if len(node) < 5:
            return None
        elem_ts = _as_list(node[1]) if isinstance(node[1], list) and node[1] else ts
        rank = _as_int(node[2], 1)
        elem_entries = _as_list(node[3])
        shape_raw = _as_list(node[4])
        if not elem_entries:
            return None
        formatted_elems: list[str] = []
        for entry in elem_entries:
            if not isinstance(entry, list) or not entry or not entry[0]:
                return None
            eval_str = _format_constant_init(
                entry[0],
                elem_ts,
                symbols=symbols,
                type_name_overrides=type_name_overrides,
            )
            if eval_str is None:
                return None
            formatted_elems.append(eval_str)
        arr_lit = f"[{', '.join(formatted_elems)}]"
        if rank <= 1:
            return arr_lit
        shape_dims: list[str] = []
        for s in shape_raw:
            s_str = str(s) if isinstance(s, int) else _as_str(s)
            try:
                int(s_str)
            except ValueError:
                return None
            shape_dims.append(s_str)
        if len(shape_dims) != rank:
            return None
        return f"reshape({arr_lit}, [{', '.join(shape_dims)}])"
    return None


def _is_class_typespec(ts: list[Any], symbols: dict[int, _ModSymbol]) -> bool:
    if not ts:
        return False
    bt = _as_str(ts[0]).upper()
    if bt == "CLASS":
        return True
    if bt == "DERIVED":
        dt_id = _as_int(ts[1], 0) if len(ts) > 1 else 0
        dt_sym = symbols.get(dt_id)
        if dt_sym is not None and dt_sym.name.startswith("__class_"):
            return True
    return False


def _format_component(
    comp: list[Any],
    symbols: dict[int, _ModSymbol],
    *,
    type_name_overrides: dict[int, str] | None = None,
) -> str | None:
    """Format one derived-type component declaration line."""
    if len(comp) < 7:
        return None
    cname = _as_str(comp[1]).lower()
    if _is_internal_name(cname):
        return None
    ts = _as_list(comp[2])
    arr_spec = _as_list(comp[3])
    # gfortran encodes component attr at comp[6] (after comp[5] which is
    # usually () for non-extended components). Accept either list slot.
    comp_attr_raw = _as_list(comp[6]) if len(comp) > 6 else _as_list(comp[5])
    comp_attrs = {t for t in comp_attr_raw if isinstance(t, str)}
    if "ARTIFICIAL" in comp_attrs:
        return None
    if "PROC_POINTER" in comp_attrs:
        # Format as an opaque procedure pointer component with no interface.
        # Consumers that reference it as a field still resolve the component name.
        return f"procedure(), pointer, nopass :: {cname} => null()"
    is_cls = _is_class_typespec(ts, symbols)
    is_deferred = "ALLOCATABLE" in comp_attrs or "POINTER" in comp_attrs
    type_str = _format_typespec(
        ts,
        symbols,
        is_class=is_cls,
        is_deferred_char=is_deferred,
        type_name_overrides=type_name_overrides,
    )
    if not type_str:
        return None
    attrs: list[str] = []
    if "ALLOCATABLE" in comp_attrs:
        attrs.append("allocatable")
    elif "POINTER" in comp_attrs:
        attrs.append("pointer")
    dim = _format_array_spec(arr_spec, is_dummy=False)
    if dim:
        attrs.append(dim)
    if attrs:
        return f"{type_str}, {', '.join(attrs)} :: {cname}"
    return f"{type_str} :: {cname}"


def _format_dummy_decl(
    sym: _ModSymbol,
    symbols: dict[int, _ModSymbol],
    *,
    type_name_overrides: dict[int, str] | None = None,
) -> str | None:
    """Format a dummy argument declaration line."""
    dname = sym.name.lower()
    if _is_internal_name(dname):
        return None
    attrs_set = sym.attr_tokens
    if sym.flavor == "PROCEDURE":
        return f"procedure() :: {dname}"
    is_cls = _is_class_typespec(sym.typespec, symbols)
    is_deferred = "ALLOCATABLE" in attrs_set or "POINTER" in attrs_set
    type_str = _format_typespec(
        sym.typespec,
        symbols,
        is_class=is_cls,
        is_deferred_char=is_deferred,
        type_name_overrides=type_name_overrides,
    )
    if not type_str:
        return None
    attrs: list[str] = []
    if "IN" in attrs_set:
        attrs.append("intent(in)")
    elif "OUT" in attrs_set:
        attrs.append("intent(out)")
    elif "INOUT" in attrs_set:
        attrs.append("intent(inout)")
    if "OPTIONAL" in attrs_set:
        attrs.append("optional")
    if "ALLOCATABLE" in attrs_set:
        attrs.append("allocatable")
    elif "POINTER" in attrs_set:
        attrs.append("pointer")
    if "TARGET" in attrs_set:
        attrs.append("target")
    if "VALUE" in attrs_set:
        attrs.append("value")
    dim = _format_array_spec(sym.array_spec, is_dummy=True)
    if dim:
        attrs.append(dim)
    if attrs:
        return f"{type_str}, {', '.join(attrs)} :: {dname}"
    return f"{type_str} :: {dname}"


def _format_procedure_stub(
    sym: _ModSymbol,
    symbols: dict[int, _ModSymbol],
    *,
    is_interface: bool = False,
    type_name_overrides: dict[int, str] | None = None,
) -> list[str]:
    """Emit a declaration-only subroutine/function stub."""
    pname = sym.name.lower()
    attrs_set = sym.attr_tokens
    is_func = "FUNCTION" in attrs_set
    is_sub = "SUBROUTINE" in attrs_set
    if not is_func and not is_sub:
        return []

    prefixes: list[str] = []
    if "PURE" in attrs_set:
        prefixes.append("pure")
    if "ELEMENTAL" in attrs_set:
        prefixes.append("elemental")
    prefix = (" ".join(prefixes) + " ") if prefixes else ""

    arg_names: list[str] = []
    arg_decls: list[str] = []
    for fid in sym.formal_ids:
        fsym = symbols.get(fid)
        if fsym is None:
            raise ValueError(
                f"missing formal argument symbol id {fid} in procedure '{pname}'"
            )
        aname = fsym.name.lower()
        if _is_internal_name(aname):
            continue
        decl = _format_dummy_decl(
            fsym, symbols, type_name_overrides=type_name_overrides,
        )
        if decl is None:
            raise ValueError(
                f"cannot represent dummy argument '{aname}' type in procedure '{pname}'"
            )
        arg_names.append(aname)
        arg_decls.append(f"    {decl}")

    args_str = ", ".join(arg_names)
    lines: list[str] = []
    if is_func:
        is_cls = _is_class_typespec(sym.typespec, symbols)
        is_deferred = "ALLOCATABLE" in attrs_set or "POINTER" in attrs_set
        ret_type = _format_typespec(
            sym.typespec,
            symbols,
            is_class=is_cls,
            is_deferred_char=is_deferred,
            type_name_overrides=type_name_overrides,
        )
        if ret_type is None:
            return []
        lines.append(f"  {prefix}function {pname}({args_str}) result(res_)")
        lines.append("    implicit none")
        for d in arg_decls:
            lines.append(d)
        ret_attrs: list[str] = []
        if "ALLOCATABLE" in attrs_set:
            ret_attrs.append("allocatable")
        elif "POINTER" in attrs_set:
            ret_attrs.append("pointer")
        dim = _format_array_spec(sym.array_spec, is_dummy=False)
        if dim:
            ret_attrs.append(dim)
        if ret_attrs:
            lines.append(f"    {ret_type}, {', '.join(ret_attrs)} :: res_")
        else:
            lines.append(f"    {ret_type} :: res_")
        lines.append(f"  end function {pname}")
    else:
        lines.append(f"  {prefix}subroutine {pname}({args_str})")
        lines.append("    implicit none")
        for d in arg_decls:
            lines.append(d)
        lines.append(f"  end subroutine {pname}")
    if is_interface:
        return [f"  {ln.lstrip()}" for ln in lines]
    return lines


def _extract_referenced_derived_symbol(
    ts: list[Any], symbols: dict[int, _ModSymbol],
) -> _ModSymbol | None:
    """Return the underlying derived-type symbol referenced by *ts*, if any."""
    if not ts:
        return None
    bt = _as_str(ts[0]).upper()
    if bt not in ("DERIVED", "CLASS"):
        return None
    dt_id = _as_int(ts[1], 0) if len(ts) > 1 else 0
    dt_sym = symbols.get(dt_id)
    if dt_sym is None:
        return None
    if dt_sym.name.startswith("__class_"):
        for subc in dt_sym.components:
            if isinstance(subc, list) and len(subc) >= 3 and _as_str(subc[1]) == "_data":
                inner_ts = _as_list(subc[2])
                inner_id = _as_int(inner_ts[1], 0) if len(inner_ts) > 1 else 0
                return symbols.get(inner_id)
        return None
    return dt_sym


def _format_chunked_list_lines(
    prefix: str, items: list[str], *, max_line_len: int = 100,
) -> list[str]:
    """Emit one or more Fortran statements with comma-separated *items*."""
    if not items:
        return []
    out: list[str] = []
    cur: list[str] = []
    cur_len = len(prefix)
    for item in items:
        add_len = len(item) + (2 if cur else 0)
        if cur and cur_len + add_len > max_line_len:
            out.append(f"{prefix}{', '.join(cur)}")
            cur = [item]
            cur_len = len(prefix) + len(item)
        else:
            cur.append(item)
            cur_len += add_len
    if cur:
        out.append(f"{prefix}{', '.join(cur)}")
    return out


@dataclass(frozen=True)
class _ParsedModFile:
    op_interfaces: tuple[tuple[str, tuple[int, ...]], ...]
    generics: tuple[tuple[str, str, tuple[int, ...]], ...]
    symbols: dict[int, _ModSymbol]
    symtree: tuple[Any, ...]


@dataclass(frozen=True)
class _ModStubInfo:
    stub_text: str
    exported_names: frozenset[str]
    generic_members: dict[str, frozenset[tuple[str, str]]]


@lru_cache(maxsize=256)
def _read_parsed_mod_cached(
    abs_path: str, mtime_ns: int, size: int,
) -> _ParsedModFile | None:
    del mtime_ns, size
    try:
        raw = read_module_text(abs_path)
    except OSError:
        return None
    if not raw.startswith("GFORTRAN module version"):
        return None
    nl = raw.find("\n")
    if nl < 0:
        return None
    top = _parse_sexpr_list(raw[nl + 1:])
    if len(top) < 8:
        return None
    symbols = _parse_symbol_table(_as_list(top[6]))
    if not symbols:
        return None
    return _ParsedModFile(
        op_interfaces=tuple(_parse_operator_interfaces(_as_list(top[0]))),
        generics=tuple(_parse_generics(_as_list(top[2]))),
        symbols=symbols,
        symtree=tuple(_as_list(top[7])),
    )


def _load_parsed_mod(mod_path: Path) -> _ParsedModFile | None:
    try:
        st = mod_path.stat()
    except OSError:
        return None
    return _read_parsed_mod_cached(str(mod_path.resolve()), st.st_mtime_ns, st.st_size)


def _decode_mod_stub(
    mod_path: Path,
    module_name: str | None,
    *,
    resolver: Callable[[str], bool],
    mod_path_resolver: Callable[[str], Path | None],
    stub_cache: dict[str, _ModStubInfo | None],
    visiting: frozenset[str],
) -> _ModStubInfo | None:
    parsed = _load_parsed_mod(mod_path)
    if parsed is None:
        return None

    mod_name = (module_name or mod_path.stem).strip().lower()
    if not mod_name:
        return None

    op_interfaces = parsed.op_interfaces
    generics = parsed.generics
    symbols = parsed.symbols
    symtree = parsed.symtree
    known_intr = _intrinsic_module_known_entities()

    def _resolve_import_source(sym_module: str) -> tuple[str, bool] | None:
        raw_mod = sym_module.strip().lower()
        if not raw_mod or raw_mod == mod_name:
            return None
        canon_intr = _GFORTRAN_INTRINSIC_MODULE_MAP.get(raw_mod)
        if canon_intr is not None:
            return (canon_intr, True)
        if not _is_internal_name(raw_mod) and resolver(raw_mod):
            return (raw_mod, False)
        return None

    def _get_dep_info(dep_mod: str) -> _ModStubInfo | None:
        if dep_mod in visiting:
            return None
        if dep_mod in stub_cache:
            return stub_cache[dep_mod]
        dep_path = mod_path_resolver(dep_mod)
        if dep_path is None:
            stub_cache[dep_mod] = None
            return None
        info = _decode_mod_stub(
            dep_path,
            dep_mod,
            resolver=resolver,
            mod_path_resolver=mod_path_resolver,
            stub_cache=stub_cache,
            visiting=visiting | {mod_name},
        )
        stub_cache[dep_mod] = info
        return info

    # Symtree maps public local symbol names to symbol ids (triplets: name, amb, id).
    public_entries: list[tuple[str, int]] = []
    if len(symtree) >= 3:
        for idx in range(0, len(symtree) - 2, 3):
            sname = _as_str(symtree[idx])
            sid = symtree[idx + 2]
            if isinstance(sid, int) and not _is_internal_name(sname):
                public_entries.append((sname.lower(), sid))

    use_imports: dict[tuple[str, bool], list[tuple[str, str]]] = {}
    use_import_seen: dict[tuple[str, bool], set[tuple[str, str]]] = {}
    imported_sym_ids: set[int] = set()
    sym_local_name: dict[int, str] = {}
    imported_local_names: set[str] = set()
    public_names_ordered: list[str] = []
    public_name_set: set[str] = set()

    def _add_public_name(name: str) -> None:
        if name not in public_name_set:
            public_name_set.add(name)
            public_names_ordered.append(name)

    def _add_use_import(
        src_mod: str,
        is_intr: bool,
        local_name: str,
        orig_name: str,
        *,
        is_public: bool,
        sym_id: int | None = None,
    ) -> None:
        key = (src_mod, is_intr)
        pair = (local_name, orig_name)
        seen = use_import_seen.setdefault(key, set())
        if pair not in seen:
            seen.add(pair)
            use_imports.setdefault(key, []).append(pair)
        imported_local_names.add(local_name)
        if sym_id is not None:
            imported_sym_ids.add(sym_id)
            if sym_id not in sym_local_name or local_name == orig_name:
                sym_local_name[sym_id] = local_name
        if is_public:
            _add_public_name(local_name)

    derived_syms: list[_ModSymbol] = []
    var_syms: list[_ModSymbol] = []
    proc_syms: list[_ModSymbol] = []
    seen_derived: set[int] = set()
    seen_var: set[int] = set()
    seen_proc: set[int] = set()

    def _ensure_derived_available(sym: _ModSymbol, *, is_public: bool) -> None:
        if sym.flavor != "DERIVED" or _is_internal_name(sym.name):
            return
        if "VTYPE" in sym.attr_tokens or "ARTIFICIAL" in sym.attr_tokens:
            return
        if sym.sym_id in imported_sym_ids:
            if is_public:
                _add_public_name(sym_local_name.get(sym.sym_id, sym.name.lower()))
            return
        src = _resolve_import_source(sym.module)
        if src is not None:
            src_mod, is_intr = src
            orig_name = sym.name.lower()
            if is_intr:
                if orig_name in known_intr.get(src_mod, frozenset()):
                    _add_use_import(
                        src_mod,
                        True,
                        orig_name,
                        orig_name,
                        is_public=is_public,
                        sym_id=sym.sym_id,
                    )
                    return
            else:
                dep_info = _get_dep_info(src_mod)
                if dep_info is None or orig_name in dep_info.exported_names:
                    _add_use_import(
                        src_mod,
                        False,
                        orig_name,
                        orig_name,
                        is_public=is_public,
                        sym_id=sym.sym_id,
                    )
                    return
        if sym.sym_id in seen_derived:
            if is_public:
                _add_public_name(sym.name.lower())
            return
        seen_derived.add(sym.sym_id)
        for comp in sym.components:
            if not isinstance(comp, list) or len(comp) < 3:
                continue
            csym = _extract_referenced_derived_symbol(_as_list(comp[2]), symbols)
            if csym is not None:
                _ensure_derived_available(csym, is_public=False)
        derived_syms.append(sym)
        if is_public:
            _add_public_name(sym.name.lower())

    for local_name, sid in public_entries:
        sym = symbols.get(sid)
        if sym is None or _is_internal_name(sym.name):
            continue
        attrs = sym.attr_tokens
        if "ARTIFICIAL" in attrs or "VTAB" in attrs or "VTYPE" in attrs:
            continue
        if sym.flavor == "MODULE":
            continue
        if sym.flavor == "PROCEDURE" and "GENERIC" in attrs:
            # Generic interfaces (including derived-type constructors) are
            # handled via top[2] and DERIVED entries below.
            continue

        orig_name = sym.name.lower()
        src = _resolve_import_source(sym.module)
        if src is not None:
            src_mod, is_intr = src
            if not is_intr:
                dep_info = _get_dep_info(src_mod)
                if dep_info is None or orig_name in dep_info.exported_names:
                    _add_use_import(
                        src_mod,
                        False,
                        local_name,
                        orig_name,
                        is_public=True,
                        sym_id=sym.sym_id,
                    )
                continue
            if orig_name in known_intr.get(src_mod, frozenset()):
                _add_use_import(
                    src_mod,
                    True,
                    local_name,
                    orig_name,
                    is_public=True,
                    sym_id=sym.sym_id,
                )
                continue
            # Entity from an intrinsic module not registered in ALForce's
            # intrinsic specs (e.g. gfortran-only F2023 extensions). Keep
            # simple PARAMETER constants locally, but do not fabricate local
            # stubs for unknown intrinsic procedures.
            if sym.flavor == "PROCEDURE":
                continue

        if sym.flavor == "DERIVED":
            _ensure_derived_available(sym, is_public=True)
        elif sym.flavor in ("VARIABLE", "PARAMETER"):
            if sym.sym_id not in seen_var:
                seen_var.add(sym.sym_id)
                var_syms.append(sym)
                dt_ref = _extract_referenced_derived_symbol(sym.typespec, symbols)
                if dt_ref is not None:
                    _ensure_derived_available(dt_ref, is_public=False)
                if sym.flavor == "PARAMETER" and sym.value_expr:
                    expr_dts: list[_ModSymbol] = []
                    _collect_expr_derived_symbols(sym.value_expr, symbols, expr_dts)
                    for edt in expr_dts:
                        _ensure_derived_available(edt, is_public=False)
        elif sym.flavor == "PROCEDURE":
            if sym.sym_id not in seen_proc:
                seen_proc.add(sym.sym_id)
                proc_syms.append(sym)

    # Track which local/imported derived-type names exist so default structure
    # constructor generics in top[2] are not re-emitted as generic interfaces.
    derived_local_names: set[str] = {s.name.lower() for s in derived_syms}
    for sid in imported_sym_ids:
        isym = symbols.get(sid)
        if isym is not None and isym.flavor == "DERIVED":
            derived_local_names.add(sym_local_name.get(sid, isym.name.lower()))

    def _add_local_proc(psym: _ModSymbol) -> None:
        if psym.sym_id not in seen_proc:
            seen_proc.add(psym.sym_id)
            proc_syms.append(psym)

    generic_emits: list[tuple[str, list[str]]] = []
    generic_members_map: dict[str, frozenset[tuple[str, str]]] = {}

    # Named generic interfaces from top[2]
    for gname, gmod, member_ids in generics:
        # Skip default structure constructor generics whose members are all DERIVED.
        member_syms = [
            symbols[mid]
            for mid in member_ids
            if mid in symbols and not _is_internal_name(symbols[mid].name)
        ]
        if member_syms and all(ms.flavor == "DERIVED" for ms in member_syms):
            continue
        if gname in derived_local_names:
            continue

        proc_members = [ms for ms in member_syms if ms.flavor == "PROCEDURE"]
        member_keys = frozenset(
            (ms.name.lower(), ms.module.strip().lower()) for ms in proc_members
        )
        if member_keys:
            generic_members_map[gname] = generic_members_map.get(gname, frozenset()) | member_keys

        # Check whether this generic comes wholly from an intrinsic module
        # (even when re-exported transitively through an intermediate user module,
        # where gfortran sets gmod to the intermediate module while preserving
        # the intrinsic module on every member symbol).
        gmod_intr = _GFORTRAN_INTRINSIC_MODULE_MAP.get(gmod)
        member_intr_set = {
            _GFORTRAN_INTRINSIC_MODULE_MAP.get(ms.module.strip().lower())
            for ms in proc_members
        }
        if gmod_intr is not None or (proc_members and None not in member_intr_set):
            cand_intr_mods: list[str] = []
            if gmod_intr is not None:
                cand_intr_mods.append(gmod_intr)
            for im in sorted(m for m in member_intr_set if m is not None):
                if im not in cand_intr_mods:
                    cand_intr_mods.append(im)
            for im in cand_intr_mods:
                if gname in known_intr.get(im, frozenset()):
                    _add_use_import(im, True, gname, gname, is_public=True)
                    break
            continue

        gsrc = _resolve_import_source(gmod)
        if gsrc is not None:
            gsrc_mod, _g_is_intr = gsrc
            gdep = _get_dep_info(gsrc_mod)
            gdep_has_gname = gdep is None or gname in gdep.exported_names
            if gdep_has_gname:
                _add_use_import(gsrc_mod, False, gname, gname, is_public=True)
            gdep_members = (
                gdep.generic_members.get(gname, frozenset())
                if gdep is not None and gdep_has_gname
                else frozenset()
            )
            # Only emit extensions not already carried by gsrc_mod's generic.
            extra_mnames: list[str] = []
            for msym in proc_members:
                msym_key = (msym.name.lower(), msym.module.strip().lower())
                if msym_key in gdep_members:
                    continue
                msrc = _resolve_import_source(msym.module)
                if msrc is not None and msrc[0] == gsrc_mod and gdep_has_gname:
                    continue
                if msym.sym_id in imported_sym_ids:
                    extra_mnames.append(sym_local_name[msym.sym_id])
                elif msrc is not None and not msrc[1]:
                    mmod = msrc[0]
                    mdep = _get_dep_info(mmod)
                    if mdep is not None:
                        if msym.name.lower() in mdep.exported_names:
                            _add_use_import(
                                mmod,
                                False,
                                msym.name.lower(),
                                msym.name.lower(),
                                is_public=False,
                                sym_id=msym.sym_id,
                            )
                            extra_mnames.append(msym.name.lower())
                        elif gname in mdep.exported_names:
                            _add_use_import(mmod, False, gname, gname, is_public=True)
                elif msrc is None:
                    if "GENERIC" not in msym.attr_tokens:
                        _add_local_proc(msym)
                    extra_mnames.append(msym.name.lower())
            if extra_mnames:
                generic_emits.append((gname, extra_mnames))
            continue

        # Generic interface defined locally in this module (or from an unresolved module).
        mnames: list[str] = []
        for msym in proc_members:
            if msym.sym_id in imported_sym_ids:
                mnames.append(sym_local_name[msym.sym_id])
                continue
            msrc = _resolve_import_source(msym.module)
            if msrc is not None:
                msrc_mod, m_is_intr = msrc
                if not m_is_intr:
                    mdep = _get_dep_info(msrc_mod)
                    if mdep is None or msym.name.lower() in mdep.exported_names:
                        _add_use_import(
                            msrc_mod,
                            False,
                            msym.name.lower(),
                            msym.name.lower(),
                            is_public=False,
                            sym_id=msym.sym_id,
                        )
                        mnames.append(msym.name.lower())
                    elif gname in mdep.exported_names:
                        _add_use_import(msrc_mod, False, gname, gname, is_public=True)
                continue
            if "GENERIC" not in msym.attr_tokens:
                _add_local_proc(msym)
            mnames.append(msym.name.lower())
        if mnames:
            generic_emits.append((gname, mnames))
            _add_public_name(gname)

    # Intrinsic operator / assignment interfaces from top[0]
    for op_name, member_ids in op_interfaces:
        local_op_mnames: list[str] = []
        imported_op_mods: list[str] = []
        for mid in member_ids:
            op_sym = symbols.get(mid)
            if op_sym is None or _is_internal_name(op_sym.name) or op_sym.flavor != "PROCEDURE":
                continue
            op_src = _resolve_import_source(op_sym.module)
            if op_src is not None:
                op_src_mod, op_is_intr = op_src
                if not op_is_intr and op_src_mod not in imported_op_mods:
                    imported_op_mods.append(op_src_mod)
                continue
            if "GENERIC" not in op_sym.attr_tokens:
                _add_local_proc(op_sym)
            local_op_mnames.append(op_sym.name.lower())
        for src_mod in imported_op_mods:
            op_dep = _get_dep_info(src_mod)
            if op_dep is None or op_name in op_dep.exported_names:
                _add_use_import(src_mod, False, op_name, op_name, is_public=True)
        if local_op_mnames:
            generic_emits.append((op_name, local_op_mnames))
            _add_public_name(op_name)

    # Ensure every derived type referenced in local procedure signatures is available
    # (via USE if external & resolvable, or via local declaration otherwise).
    for ps in proc_syms:
        ret_dt = _extract_referenced_derived_symbol(ps.typespec, symbols)
        if ret_dt is not None:
            _ensure_derived_available(ret_dt, is_public=False)
        for fid in ps.formal_ids:
            fsym = symbols.get(fid)
            if fsym is not None:
                arg_dt = _extract_referenced_derived_symbol(fsym.typespec, symbols)
                if arg_dt is not None:
                    _ensure_derived_available(arg_dt, is_public=False)

    # Format local variables and parameters up front so we only export ones emitted.
    public_var_ids = {sid for _, sid in public_entries}
    var_lines: list[str] = []
    emitted_var_names: set[str] = set()
    for vs in var_syms:
        vname = vs.name.lower()
        is_cls = _is_class_typespec(vs.typespec, symbols)
        is_deferred = "ALLOCATABLE" in vs.attr_tokens or "POINTER" in vs.attr_tokens
        type_str = _format_typespec(
            vs.typespec,
            symbols,
            is_class=is_cls,
            is_deferred_char=is_deferred,
            type_name_overrides=sym_local_name,
        )
        if not type_str:
            continue
        var_attrs: list[str] = []
        is_param = vs.flavor == "PARAMETER"
        if is_param:
            var_attrs.append("parameter")
        if "ALLOCATABLE" in vs.attr_tokens:
            var_attrs.append("allocatable")
        elif "POINTER" in vs.attr_tokens:
            var_attrs.append("pointer")
        if "TARGET" in vs.attr_tokens:
            var_attrs.append("target")
        try:
            dim = _format_array_spec(vs.array_spec, is_dummy=False)
        except ValueError:
            continue
        if dim:
            var_attrs.append(dim)
        init_str = (
            _format_constant_init(
                vs.value_expr,
                vs.typespec,
                symbols=symbols,
                type_name_overrides=sym_local_name,
            )
            if is_param
            else None
        )
        if is_param and init_str is None:
            # Skip non-trivial parameter expressions we did not decode.
            continue
        attr_part = (", " + ", ".join(var_attrs)) if var_attrs else ""
        if init_str is not None:
            var_lines.append(f"  {type_str}{attr_part} :: {vname} = {init_str}")
        else:
            var_lines.append(f"  {type_str}{attr_part} :: {vname}")
        emitted_var_names.add(vname)
        if vs.sym_id in public_var_ids:
            _add_public_name(vname)

    # Format local module procedures up front so skipped procedures do not leave
    # dangling PUBLIC / generic interface references.
    proc_blocks: list[list[str]] = []
    emitted_proc_names: set[str] = set()
    skipped_notes: list[str] = []
    for ps in proc_syms:
        try:
            block = _format_procedure_stub(
                ps, symbols, type_name_overrides=sym_local_name,
            )
        except ValueError as exc:
            skipped_notes.append(
                f"  ! alforce: skipped procedure '{ps.name.lower()}' in module '{mod_name}': {exc}"
            )
            continue
        if block:
            proc_blocks.append(block)
            pname = ps.name.lower()
            emitted_proc_names.add(pname)
            if ps.sym_id in public_var_ids:
                _add_public_name(pname)

    # Filter generic_emits to procedures actually present (local or imported).
    available_proc_names = emitted_proc_names | imported_local_names
    filtered_generics: list[tuple[str, list[str]]] = []
    emitted_generic_names: set[str] = set()
    for gname, mnames in generic_emits:
        kept = list(dict.fromkeys(mn for mn in mnames if mn in available_proc_names))
        if kept:
            filtered_generics.append((gname, kept))
            emitted_generic_names.add(gname)

    emitted_derived_names = {dt.name.lower() for dt in derived_syms}
    all_present_names = (
        imported_local_names
        | emitted_proc_names
        | emitted_generic_names
        | emitted_derived_names
        | emitted_var_names
    )
    has_private_decls = any(nm not in public_name_set for nm in all_present_names)

    # Assemble module stub lines.
    lines: list[str] = [f"module {mod_name}"]

    # USE statements (intrinsic modules first, then user modules, deterministic order)
    for src_mod, is_intr in sorted(use_imports.keys(), key=lambda k: (not k[1], k[0])):
        pairs = use_imports[(src_mod, is_intr)]
        only_items = [
            f"{loc} => {orig}" if loc != orig else orig
            for loc, orig in pairs
        ]
        use_prefix = (
            f"  use, intrinsic :: {src_mod}, only: "
            if is_intr
            else f"  use {src_mod}, only: "
        )
        lines.extend(_format_chunked_list_lines(use_prefix, only_items))

    lines.append("  implicit none")

    if has_private_decls:
        lines.append("  private")
        valid_publics = [nm for nm in public_names_ordered if nm in all_present_names]
        lines.extend(_format_chunked_list_lines("  public :: ", valid_publics))
        exported_names = frozenset(valid_publics)
    else:
        exported_names = frozenset(all_present_names)

    # Derived types (in dependency-friendly order: types referenced earlier first)
    for dt in derived_syms:
        dt_name = dt.name.lower()
        dt_attrs: list[str] = []
        if not has_private_decls and dt_name in public_name_set:
            dt_attrs.append("public")
        if "ABSTRACT" in dt.attr_tokens:
            dt_attrs.append("abstract")
        attr_suffix = (", " + ", ".join(dt_attrs)) if dt_attrs else ""
        lines.append(f"  type{attr_suffix} :: {dt_name}")
        for comp in dt.components:
            if not isinstance(comp, list):
                continue
            decl = _format_component(
                comp, symbols, type_name_overrides=sym_local_name,
            )
            if decl:
                lines.append(f"    {decl}")
        lines.append(f"  end type {dt_name}")

    lines.extend(var_lines)

    # Generic interfaces
    for gname, mnames in filtered_generics:
        lines.append(f"  interface {gname}")
        for mn in mnames:
            lines.append(f"    module procedure {mn}")
        lines.append(f"  end interface {gname}")

    if skipped_notes:
        lines.extend(skipped_notes)

    if proc_blocks:
        lines.append("contains")
        for block in proc_blocks:
            lines.extend(block)

    lines.append(f"end module {mod_name}")
    lines.append("")
    return _ModStubInfo(
        stub_text="\n".join(lines),
        exported_names=exported_names,
        generic_members=generic_members_map,
    )


def gfortran_mod_to_fortran_stub(
    mod_path: Path,
    module_name: str | None = None,
    *,
    can_resolve_module: Callable[[str], bool] | None = None,
    resolve_mod_path: Callable[[str], Path | None] | None = None,
) -> str | None:
    """Decode a gfortran ``.mod`` file into a minimal Fortran module stub.

    Re-exported entities whose defining module (``sym.module``) is an intrinsic
    module known to ALForce or a resolvable external module are emitted via
    ``USE ..., ONLY: ...`` statements rather than duplicated as fresh local
    declarations, preserving Fortran F2018 14.2.2 ultimate-entity identity.

    Returns ``None`` if *mod_path* is not a readable gfortran ``.mod`` file.
    """
    mod_dir = mod_path.parent

    def _default_mod_path_resolver(dep_mod: str) -> Path | None:
        cand = mod_dir / f"{dep_mod}.mod"
        return cand if cand.is_file() else None

    path_resolver = resolve_mod_path or _default_mod_path_resolver
    resolver = (
        can_resolve_module
        if can_resolve_module is not None
        else (lambda dep_mod: path_resolver(dep_mod) is not None)
    )
    info = _decode_mod_stub(
        mod_path,
        module_name,
        resolver=resolver,
        mod_path_resolver=path_resolver,
        stub_cache={},
        visiting=frozenset(),
    )
    return info.stub_text if info is not None else None
