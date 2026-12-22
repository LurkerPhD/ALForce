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

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from alforce.abi.gfortran_vtab import read_module_text

_SExpr = list[Any] | str | int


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
            # gfortran sym_body layout (GCC module.cc):
            #   [0] attr flags list (first element is flavor)
            #   [1] derived-type components
            #   [2] typespec (for DERIVED, [2] is access string)
            #   [5] formal dummy argument symbol ids (for PROCEDURE)
            #   [6] array spec (for VARIABLE/dummy) or value expr (for PARAMETER)
            formal_raw = _as_list(sym_body[5]) if len(sym_body) > 5 else []
            formal_ids = tuple(x for x in formal_raw if isinstance(x, int))
            slot6 = _as_list(sym_body[6]) if len(sym_body) > 6 else []
            if _as_str(attr[0]) == "PARAMETER":
                array_spec = []
                value_expr = slot6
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


def _parse_generics(raw_generics: list[Any]) -> list[tuple[str, tuple[int, ...]]]:
    """Parse generic interface entries ``(('name' 'mod' id1 id2 ...) ...)``."""
    out: list[tuple[str, tuple[int, ...]]] = []
    for entry in raw_generics:
        if not isinstance(entry, list) or len(entry) < 3:
            continue
        gname = _as_str(entry[0]).lower()
        if _is_internal_name(gname):
            continue
        member_ids = tuple(x for x in entry[2:] if isinstance(x, int))
        if member_ids:
            out.append((gname, member_ids))
    return out


def _format_typespec(
    ts: list[Any],
    symbols: dict[int, _ModSymbol],
    *,
    is_class: bool = False,
    is_deferred_char: bool = False,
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
        return f"{kw}({dt_sym.name.lower()})"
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
                    inner = _format_typespec(_as_list(comp[2]), symbols, is_class=True)
                    if inner:
                        return inner
        return f"class({dt_sym.name.lower()})"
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


def _format_constant_init(node: Any, ts: list[Any]) -> str | None:
    """Format a simple literal constant initializer for PARAMETER scalars."""
    if not isinstance(node, list) or len(node) < 4:
        return None
    if _as_str(node[0]).upper() != "CONSTANT":
        return None
    bt = _as_str(ts[0]).upper() if ts else ""
    kind = _as_int(ts[1], 0) if len(ts) > 1 else 0
    raw = _as_str(node[3])
    if bt == "INTEGER":
        try:
            int(raw)
        except ValueError:
            return None
        return f"{raw}_{kind}" if kind > 0 else raw
    if bt == "LOGICAL":
        if raw in ("0", "1"):
            return ".true." if raw == "1" else ".false."
        return None
    if bt == "CHARACTER":
        escaped = raw.replace("'", "''")
        return f"'{escaped}'"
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


def _format_component(comp: list[Any], symbols: dict[int, _ModSymbol]) -> str | None:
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
    type_str = _format_typespec(ts, symbols, is_class=is_cls, is_deferred_char=is_deferred)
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


def _format_dummy_decl(sym: _ModSymbol, symbols: dict[int, _ModSymbol]) -> str | None:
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
        sym.typespec, symbols, is_class=is_cls, is_deferred_char=is_deferred,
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
        arg_names.append(aname)
        decl = _format_dummy_decl(fsym, symbols)
        if decl:
            arg_decls.append(f"    {decl}")

    args_str = ", ".join(arg_names)
    lines: list[str] = []
    if is_func:
        is_cls = _is_class_typespec(sym.typespec, symbols)
        is_deferred = "ALLOCATABLE" in attrs_set or "POINTER" in attrs_set
        ret_type = _format_typespec(
            sym.typespec, symbols, is_class=is_cls, is_deferred_char=is_deferred,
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


def gfortran_mod_to_fortran_stub(mod_path: Path, module_name: str | None = None) -> str | None:
    """Decode a gfortran ``.mod`` file into a minimal Fortran module stub.

    Returns ``None`` if *mod_path* is not a readable gfortran ``.mod`` file.
    """
    try:
        raw = read_module_text(str(mod_path))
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

    op_interfaces = _parse_operator_interfaces(_as_list(top[0]))
    generics = _parse_generics(_as_list(top[2]))
    symbols = _parse_symbol_table(_as_list(top[6]))
    if not symbols:
        return None

    mod_name = (module_name or mod_path.stem).strip().lower()
    if not mod_name:
        return None

    # Symtree maps public symbol names to symbol ids (triplets: name, amb, id).
    symtree = _as_list(top[7])
    public_ids: set[int] = set()
    if len(symtree) >= 3:
        for idx in range(0, len(symtree) - 2, 3):
            sname = _as_str(symtree[idx])
            sid = symtree[idx + 2]
            if isinstance(sid, int) and not _is_internal_name(sname):
                public_ids.add(sid)

    # Collect referenced derived types (including re-exported ones listed in
    # symtree) so component types stay declared even if referenced indirectly.
    derived_syms: list[_ModSymbol] = []
    var_syms: list[_ModSymbol] = []
    proc_syms: list[_ModSymbol] = []
    seen_derived: set[int] = set()

    def _collect_derived(sym: _ModSymbol) -> None:
        if sym.sym_id in seen_derived:
            return
        if sym.flavor != "DERIVED" or _is_internal_name(sym.name):
            return
        if "VTYPE" in sym.attr_tokens or "ARTIFICIAL" in sym.attr_tokens:
            return
        seen_derived.add(sym.sym_id)
        for comp in sym.components:
            if not isinstance(comp, list) or len(comp) < 3:
                continue
            cts = _as_list(comp[2])
            if cts and _as_str(cts[0]).upper() in ("DERIVED", "CLASS"):
                cid = _as_int(cts[1], 0)
                csym = symbols.get(cid)
                if csym is not None:
                    if csym.name.startswith("__class_"):
                        for subc in csym.components:
                            if isinstance(subc, list) and len(subc) >= 3 and _as_str(subc[1]) == "_data":
                                inner_ts = _as_list(subc[2])
                                inner_id = _as_int(inner_ts[1], 0)
                                inner_sym = symbols.get(inner_id)
                                if inner_sym is not None:
                                    _collect_derived(inner_sym)
                    else:
                        _collect_derived(csym)
        derived_syms.append(sym)

    for sid in sorted(public_ids):
        sym = symbols.get(sid)
        if sym is None or _is_internal_name(sym.name):
            continue
        attrs = sym.attr_tokens
        if "ARTIFICIAL" in attrs or "VTAB" in attrs or "VTYPE" in attrs:
            continue
        if sym.flavor == "DERIVED":
            _collect_derived(sym)
        elif sym.flavor in ("VARIABLE", "PARAMETER"):
            var_syms.append(sym)
        elif sym.flavor == "PROCEDURE":
            if "GENERIC" not in attrs and "MODULE" not in attrs:
                proc_syms.append(sym)

    # Also include generic and operator member procedures referenced by top-level tables.
    emitted_proc_ids = {s.sym_id for s in proc_syms}
    generic_emits: list[tuple[str, list[str]]] = []
    for gname, member_ids in (*generics, *op_interfaces):
        mnames: list[str] = []
        for mid in member_ids:
            msym = symbols.get(mid)
            if msym is None or _is_internal_name(msym.name):
                continue
            if msym.flavor == "PROCEDURE":
                if "GENERIC" not in msym.attr_tokens and msym.sym_id not in emitted_proc_ids:
                    proc_syms.append(msym)
                    emitted_proc_ids.add(msym.sym_id)
                mnames.append(msym.name.lower())
        if mnames and gname not in {s.name.lower() for s in derived_syms}:
            generic_emits.append((gname, mnames))

    lines: list[str] = [
        f"module {mod_name}",
        "  implicit none",
    ]

    # Derived types (in dependency-friendly order: types referenced earlier first)
    for dt in derived_syms:
        dt_name = dt.name.lower()
        dt_attrs: list[str] = ["public"]
        if "ABSTRACT" in dt.attr_tokens:
            dt_attrs.append("abstract")
        lines.append(f"  type, {', '.join(dt_attrs)} :: {dt_name}")
        for comp in dt.components:
            if not isinstance(comp, list):
                continue
            decl = _format_component(comp, symbols)
            if decl:
                lines.append(f"    {decl}")
        lines.append(f"  end type {dt_name}")

    # Module variables and parameters
    for vs in var_syms:
        vname = vs.name.lower()
        is_cls = _is_class_typespec(vs.typespec, symbols)
        is_deferred = "ALLOCATABLE" in vs.attr_tokens or "POINTER" in vs.attr_tokens
        type_str = _format_typespec(
            vs.typespec, symbols, is_class=is_cls, is_deferred_char=is_deferred,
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
        dim = _format_array_spec(vs.array_spec, is_dummy=False)
        if dim:
            var_attrs.append(dim)
        init_str = _format_constant_init(vs.value_expr, vs.typespec) if is_param and not dim else None
        if is_param and init_str is None:
            # Skip non-trivial parameter expressions we did not decode.
            continue
        attr_part = (", " + ", ".join(var_attrs)) if var_attrs else ""
        if init_str is not None:
            lines.append(f"  {type_str}{attr_part} :: {vname} = {init_str}")
        else:
            lines.append(f"  {type_str}{attr_part} :: {vname}")

    # Generic interfaces
    for gname, mnames in generic_emits:
        lines.append(f"  interface {gname}")
        for mn in mnames:
            lines.append(f"    module procedure {mn}")
        lines.append(f"  end interface {gname}")

    # Module procedures
    proc_blocks: list[list[str]] = []
    skipped_notes: list[str] = []
    for ps in proc_syms:
        try:
            block = _format_procedure_stub(ps, symbols)
        except ValueError as exc:
            skipped_notes.append(
                f"  ! alforce: skipped procedure '{ps.name.lower()}' in module '{mod_name}': {exc}"
            )
            continue
        if block:
            proc_blocks.append(block)

    if skipped_notes:
        lines.extend(skipped_notes)

    if proc_blocks:
        lines.append("contains")
        for block in proc_blocks:
            lines.extend(block)

    lines.append(f"end module {mod_name}")
    lines.append("")
    return "\n".join(lines)
