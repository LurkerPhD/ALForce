"""
IO statement lowering: Fortran I/O statements → CppIR.

Stateless functions that take a LoweringContext + expression lowering
callbacks.  Extracted from ``FortranToCppTransformer._transform_io``
and related methods.
"""

from __future__ import annotations
from typing import Dict, List, Optional, Any, Callable

from src.cpp_ir.nodes import CppStatement, CppExprStmt, CppCompound
from src.cpp_ir.cpp_types import CppStringType
from src.cpp_ir.expressions import CppRawExpr, CppStringLiteral
from src.lowering.context import LoweringContext
from src.abi.mangle import safe_ident as _safe_ident


# Lazy import to avoid circular dependency at module level
def _default_expr_str(node, symtab=None, contained=None):
    from src.lowering.expr import expr_str
    return expr_str(node, symtab, contained)


def _default_expr_transform(node, symtab=None, contained=None):
    from src.lowering.expr import transform_expr
    return transform_expr(node, symtab, contained)


# ═══════════════════════════════════════════════════════════════════
# Public entry point
# ═══════════════════════════════════════════════════════════════════

def transform_io(stmt: dict, ctx: LoweringContext,
                 expr_str: Callable = None,
                 expr_transform: Callable = None) -> Optional[List[CppStatement]]:
    """Transform a Fortran I/O statement to CppIR statements.

    Args:
        stmt: Fortran I/O statement dict (from parser).
        ctx: Shared lowering context.
        expr_str: Function to convert an expression node to C++ string.
                  Defaults to ``lowering.expr.expr_str``.
        expr_transform: Function to convert an expression node to CppExpression.
                        Defaults to ``lowering.expr.transform_expr``.

    Returns:
        List of CppStatement, or None if unhandled.
    """
    if expr_str is None:
        expr_str = _default_expr_str
    if expr_transform is None:
        expr_transform = _default_expr_transform
    io_type = stmt.get("io_type", "WRITE").lower()
    unit = stmt.get("unit", 6)
    fmt = stmt.get("fmt", "*")
    io_list = stmt.get("io_list", [])

    if io_type in ("write", "print"):
        return _transform_write(stmt, io_type, unit, fmt, io_list,
                                ctx, expr_str, expr_transform)
    elif io_type == "read":
        return _transform_read(stmt, unit, fmt, io_list,
                               ctx, expr_str, expr_transform)
    elif io_type == "open":
        return _transform_open(stmt, unit, ctx)
    elif io_type == "close":
        actual_unit = _resolve_unit(unit)
        iostat_var_val = stmt.get("iostat_var", "")
        if iostat_var_val:
            iostat_name = _safe_ident(iostat_var_val.lower())
            var_name = f"_f2c_cl_{ctx.cat_counter}"
            ctx.cat_counter += 1
            return [CppExprStmt(
                expr_obj=CppRawExpr(text=f"auto {var_name} = f2c::close({actual_unit})")),
                CppExprStmt(
                    expr_obj=CppRawExpr(text=f"{var_name}.iostat({iostat_name})"))]
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::close({actual_unit})"))]
    elif io_type == "rewind":
        actual_unit = _resolve_unit(unit)
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::rewind({actual_unit})"))]
    elif io_type == "backspace":
        actual_unit = _resolve_unit(unit)
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::backspace({actual_unit})"))]
    elif io_type == "endfile":
        actual_unit = _resolve_unit(unit)
        return [CppExprStmt(expr_obj=CppRawExpr(text=f"f2c::endfile({actual_unit})"))]
    elif io_type == "inquire":
        return _transform_inquire(stmt, unit, ctx, expr_str)

    raise ValueError(f"Unhandled I/O type: {io_type}")


# ═══════════════════════════════════════════════════════════════════
# WRITE / PRINT
# ═══════════════════════════════════════════════════════════════════

def _transform_write(stmt: dict, io_type: str, unit, fmt, io_list: list,
                     ctx: LoweringContext,
                     expr_str: Callable, expr_transform: Callable
                     ) -> Optional[List[CppStatement]]:
    """Transform WRITE/PRINT statement."""
    internal_file = stmt.get("internal_file", None)

    if internal_file:
        # Disambiguate internal vs file write
        is_char_unit = _is_char_target(internal_file, ctx)
        if not is_char_unit:
            internal_file = None

    if internal_file:
        return _transform_internal_write(stmt, io_type, internal_file, fmt,
                                         io_list, ctx, expr_str)

    # External file WRITE
    actual_unit = _resolve_unit(unit)
    fmt_str = _format_to_str(stmt, ctx.format_labels)
    advance = stmt.get("advance", "")
    rec = stmt.get("rec")
    iostat_var = stmt.get("iostat_var", "")
    err_label = stmt.get("err_label", 0)

    if iostat_var or err_label:
        # Split path: bind iostat/err separately from builder construction
        if rec is not None:
            rec_str = str(rec) if isinstance(rec, (int, str)) else _safe_ident(str(rec)).lower()
            write_base = f"f2c::write({actual_unit}).rec({rec_str})"
        elif fmt_str:
            write_base = f"f2c::write({actual_unit}, {fmt_str})"
        else:
            write_base = f"f2c::write({actual_unit})"
        var_name = f"_f2c_wr_{ctx.cat_counter}"
        ctx.cat_counter += 1
        inner_wr_stmts = [CppExprStmt(expr_obj=CppRawExpr(text=f"auto {var_name} = {write_base}"))]
        if iostat_var:
            inner_wr_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.iostat({iostat_var})")))
        for item in io_list:
            s = _transform_io_item(item, expr_str)
            if s:
                inner_wr_stmts.append(CppExprStmt(
                    expr_obj=CppRawExpr(text=f"{var_name}, {s}")))
        if err_label:
            inner_wr_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"if (!{var_name}.ok()) goto label_{err_label}")))
        return [CppCompound(stmts=inner_wr_stmts)]

    if rec is not None:
        # Direct-access WRITE: chain .rec() on the write builder
        rec_str = str(rec) if isinstance(rec, (int, str)) else _safe_ident(str(rec)).lower()
        if fmt_str:
            if advance and advance.upper() == "NO":
                parts = [f"f2c::write({actual_unit}, {fmt_str}).rec({rec_str}).advance(\"NO\")"]
            else:
                parts = [f"f2c::write({actual_unit}, {fmt_str}).rec({rec_str})"]
        else:
            # No format string → unformatted direct access
            parts = [f"f2c::write({actual_unit}).rec({rec_str}).unformatted()"]
    elif fmt_str:
        if advance and advance.upper() == "NO":
            parts = [f"f2c::write({actual_unit}, {fmt_str}, advance=false)"]
        else:
            parts = [f"f2c::write({actual_unit}, {fmt_str})"]
    else:
        parts = [f"f2c::write({actual_unit})"]

    for item in io_list:
        s = _transform_io_item(item, expr_str)
        if s:
            parts.append(s)

    expr = ", ".join(parts)
    return [CppExprStmt(expr_obj=CppRawExpr(text=expr))]


def _is_char_target(target, ctx: LoweringContext) -> bool:
    """Check if an internal file target is a CHARACTER variable."""
    if isinstance(target, dict):
        iname = target.get("name", "").lower()
        sym = ctx.symtab.lookup(iname) if ctx.symtab else None
        return sym is not None and isinstance(sym.cpp_type, CppStringType)
    elif isinstance(target, str):
        iname = target.lower()
        sym = ctx.symtab.lookup(iname) if ctx.symtab else None
        return sym is not None and isinstance(sym.cpp_type, CppStringType)
    return False


def _transform_internal_write(stmt: dict, io_type: str, internal_file,
                              fmt, io_list: list,
                              ctx: LoweringContext,
                              expr_str: Callable) -> Optional[List[CppStatement]]:
    """Transform internal file WRITE (write to CHARACTER variable)."""
    tgt_str = expr_str(internal_file)
    if not tgt_str:
        return []

    if io_type == "print":
        return []

    fmt_str = _format_to_str(stmt, ctx.format_labels)

    # Handle substring target
    if isinstance(internal_file, dict) and internal_file.get("__type__") in ("ArrayRef", "SubstringRef"):
        name = internal_file.get("name", "").lower()
        indices = internal_file.get("indices", [])
        sub = indices[0] if indices else [1, 1]
        start_e = expr_str(sub[0] if isinstance(sub, list) else sub)
        end_e = expr_str(sub[1] if isinstance(sub, list) else sub)
        if name and start_e and end_e:
            item_strs = [_transform_io_item(item, expr_str) for item in io_list]
            item_strs = [s for s in item_strs if s]
            if item_strs:
                expr = f"f2c::sprintf_sub({name}, {start_e}, {end_e}, {fmt_str}, {', '.join(item_strs)})"
            else:
                expr = f"f2c::sprintf_sub({name}, {start_e}, {end_e}, {fmt_str})"
            return [CppExprStmt(expr_obj=CppRawExpr(text=expr))]
        return []

    # Non-substring internal WRITE
    if fmt_str:
        write_base = f"f2c::sprintf({tgt_str}, {fmt_str})"
    else:
        write_base = f"f2c::sprintf({tgt_str})"

    item_strs = []
    for item in io_list:
        if isinstance(item, dict) and item.get("__type__") == "Literal" and item.get("lit_type") == "CHARACTER":
            raw = str(item.get("value", ""))
            raw_inner = raw.strip("'") if raw.startswith("'") else raw.strip('"')
            if len(raw_inner) == 1:
                c = raw_inner
                if c == "'": c = "\\'"
                elif c == "\\": c = "\\\\"
                item_strs.append(f"'{c}'")
                continue
        s = _transform_io_item(item, expr_str)
        if s:
            item_strs.append(s)

    if item_strs:
        write_expr = ", ".join([write_base] + item_strs)
    else:
        write_expr = write_base
    return [CppExprStmt(expr_obj=CppRawExpr(text=write_expr))]


# ═══════════════════════════════════════════════════════════════════
# READ
# ═══════════════════════════════════════════════════════════════════

def _transform_read(stmt: dict, unit, fmt, io_list: list,
                    ctx: LoweringContext,
                    expr_str: Callable, expr_transform: Callable
                    ) -> Optional[List[CppStatement]]:
    """Transform READ statement."""
    actual_unit = _resolve_unit(unit)
    fmt_str = _format_to_str(stmt, ctx.format_labels)
    end_label = stmt.get("end_label", 0)
    err_label = stmt.get("err_label", 0)
    iostat_var = stmt.get("iostat_var", "")
    internal_file = stmt.get("internal_file", None)
    rec = stmt.get("rec")
    pos = stmt.get("pos", 0)
    iostat_name = _safe_ident(iostat_var.lower()) if iostat_var else ""

    if internal_file:
        # Only treat as internal read if the target is a CHARACTER variable
        if not _is_char_target(internal_file, ctx):
            internal_file = None

    if internal_file:
        tgt_str = expr_str(internal_file)
        if tgt_str:
            if fmt_str:
                read_base = f"f2c::read_str({tgt_str}, {fmt_str})"
            else:
                read_base = f"f2c::read_str({tgt_str})"
        else:
            read_base = f"f2c::read({actual_unit})"
    else:
        if iostat_var:
            iostat_name = _safe_ident(iostat_var.lower())
            if pos:
                pos_str = str(pos) if isinstance(pos, (int, str)) else _safe_ident(str(pos)).lower()
                read_base = f"f2c::read({actual_unit}).pos({pos_str}).iostat({iostat_name})"
            elif rec is not None:
                rec_str = str(rec) if isinstance(rec, (int, str)) else _safe_ident(str(rec)).lower()
                read_base = f"f2c::read({actual_unit}).rec({rec_str}).iostat({iostat_name})"
            elif fmt_str:
                read_base = f"f2c::read({actual_unit}, {fmt_str}).iostat({iostat_name})"
            else:
                read_base = f"f2c::read({actual_unit}).iostat({iostat_name})"
        elif pos:
            pos_str = str(pos) if isinstance(pos, (int, str)) else _safe_ident(str(pos)).lower()
            read_base = f"f2c::read({actual_unit}).pos({pos_str})"
        elif rec is not None:
            rec_str = str(rec) if isinstance(rec, (int, str)) else _safe_ident(str(rec)).lower()
            if fmt_str:
                read_base = f"f2c::read({actual_unit}, {fmt_str}).rec({rec_str})"
            else:
                read_base = f"f2c::read({actual_unit}).rec({rec_str}).unformatted()"
        elif fmt_str:
            read_base = f"f2c::read({actual_unit}, {fmt_str})"
        else:
            read_base = f"f2c::read({actual_unit})"

    item_strs = [_transform_io_item(item, expr_str) for item in io_list]
    item_strs = [s for s in item_strs if s]

    if end_label or err_label or iostat_var:
        # Split path: build base WITHOUT specifiers (they are chained separately
        # below to avoid copy-constructing the non-copyable read_builder).
        # Respect internal file handling: use read_str for CHARACTER internal files.
        if internal_file and tgt_str:
            if fmt_str:
                split_base = f"f2c::read_str({tgt_str}, {fmt_str})"
            else:
                split_base = f"f2c::read_str({tgt_str})"
        else:
            split_base = f"f2c::read({actual_unit})"
        var_name = f"_f2c_rd_{ctx.cat_counter}"
        ctx.cat_counter += 1
        # Wrap in compound block to prevent `goto` from crossing `auto` declarations
        inner_stmts: List[CppStatement] = []
        inner_stmts.append(CppExprStmt(
            expr_obj=CppRawExpr(text=f"auto {var_name} = {split_base}")))
        # Chain specifiers separately to avoid copy-constructing the non-copyable read_builder
        if pos:
            pos_str = str(pos) if isinstance(pos, (int, str)) else _safe_ident(str(pos)).lower()
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.pos({pos_str})")))
        if rec is not None:
            rec_str = str(rec) if isinstance(rec, (int, str)) else _safe_ident(str(rec)).lower()
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.rec({rec_str})")))
        if err_label:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.err({err_label})")))
        if end_label:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.end({end_label})")))
        if iostat_var:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}.iostat({iostat_var})")))
        for item_str in item_strs:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}, {item_str}")))
        if not internal_file:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"{var_name}._consume_record()")))
        if err_label:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"if (!{var_name}.ok()) goto label_{err_label}")))
        if end_label:
            inner_stmts.append(CppExprStmt(
                expr_obj=CppRawExpr(text=f"if ({var_name}.was_eof() || ({var_name}.fp && feof({var_name}.fp))) goto label_{end_label}")))
        return [CppCompound(stmts=inner_stmts)]
    else:
        read_parts = [read_base] + item_strs
        read_expr = ", ".join(read_parts)
        return [CppExprStmt(expr_obj=CppRawExpr(text=read_expr))]


# ═══════════════════════════════════════════════════════════════════
# OPEN / CLOSE / INQUIRE / etc.
# ═══════════════════════════════════════════════════════════════════

def _transform_open(stmt: dict, unit, ctx: LoweringContext) -> List[CppStatement]:
    """Transform OPEN statement."""
    actual_unit = _resolve_unit(unit)
    chain = [f"f2c::open({actual_unit})"]
    # Default: direct access without explicit form → unformatted
    access_val = stmt.get("access", "")
    form_val = stmt.get("form", "")
    if not form_val and access_val.upper() == "DIRECT":
        form_val = "UNFORMATTED"
    for key, val in (("file", stmt.get("file")),
                     ("status", stmt.get("status")),
                     ("access", access_val),
                     ("form", form_val),
                     ("recl", stmt.get("recl")),
                     ("position", stmt.get("position")),
                     ("action", stmt.get("action")),
                     ("delim", stmt.get("delim")),
                     ("pad", stmt.get("pad")),
                     ("blank", stmt.get("blank")),
                     ("err", stmt.get("err"))):
        if val is not None and val != "":
            # Fortran string literals in OPEN specifiers are uppercase or mixed.
            _open_keywords = {"REPLACE", "OLD", "NEW", "SCRATCH", "UNKNOWN",
                              "DIRECT", "SEQUENTIAL", "APPEND", "UNFORMATTED",
                              "YES", "NO", "READ", "WRITE", "READWRITE",
                              "FORMATTED", "UNFORMATTED", "ZERO", "UNDEFINED", "NULL",
                              "ASIS", "REWIND", "STREAM"}
            raw = val
            # Strip Fortran quotes from string values
            if isinstance(raw, str) and len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
                raw = raw[1:-1]
            if raw.upper() in _open_keywords:
                chain.append(f'.{key}("{raw}")')
            elif key in ("file", "name"):
                if isinstance(val, str) and len(val) >= 2 and (val[0] == "'" or val[0] == '"'):
                    chain.append(f'.{key}("{raw}")')
                else:
                    # Variable reference or bare string — pass as expression (no quotes)
                    chain.append(f".{key}({val.lower()})")
            else:
                chain.append(f".{key}({raw.lower()})")
    # Handle iostat separately (it's a variable, not a string specifier)
    iostat_var = stmt.get("iostat_var", "")
    if iostat_var:
        iostat_name = _safe_ident(iostat_var.lower())
        chain.append(f".iostat({iostat_name})")
    return [CppExprStmt(expr_obj=CppRawExpr(text="".join(chain)))]


def _transform_inquire(stmt: dict, unit, ctx: LoweringContext,
                       expr_str: Callable) -> List[CppStatement]:
    """Transform INQUIRE statement."""
    actual_unit = _resolve_unit(unit)
    file_val = stmt.get("file", "")
    if file_val:
        if isinstance(file_val, dict):
            fname = file_val.get("name", "").lower()
            chain = f"f2c::inquire_file({fname})"
        elif isinstance(file_val, str):
            chain = f'f2c::inquire_file("{file_val}")'
        else:
            chain = f'f2c::inquire_file("{file_val}")'
    elif unit is not None:
        actual_unit = _resolve_unit(unit)
        chain = f"f2c::inquire({actual_unit})"
    else:
        return []

    # Boolean/INTEGER specifiers
    for spec_attr, spec_key in [
        ("exist_var", "exist"), ("opened_var", "opened"),
        ("named_var", "named"), ("number_var", "number"),
        ("recl_var", "recl"), ("nextrec_var", "nextrec"),
    ]:
        vn = stmt.get(spec_attr)
        if vn and isinstance(vn, dict):
            chain += f'.{spec_key}({vn.get("name", "").lower()})'

    # String/CHARACTER specifiers
    for spec_attr, spec_key in [
        ("name_var", "name"), ("sequential_var", "sequential"),
        ("direct_var", "direct"), ("access_var", "access"),
        ("blank_var", "blank"), ("formatted_var", "formatted"),
        ("form_var", "form"),
    ]:
        vn = stmt.get(spec_attr)
        if vn and isinstance(vn, dict):
            vn_name = vn.get("name", "").lower()
            chain += f'.{spec_key}({vn_name}.data(), {vn_name}.capacity())'

    return [CppExprStmt(expr_obj=CppRawExpr(text=chain))]


# ═══════════════════════════════════════════════════════════════════
# IO utilities
# ═══════════════════════════════════════════════════════════════════

def _resolve_unit(unit) -> str:
    """Resolve the I/O unit number. ``*`` → 6 (stdout)."""
    if unit == "*":
        return "6"
    elif unit is None:
        return "6"
    elif isinstance(unit, int):
        return str(unit)
    elif isinstance(unit, str) and unit.isdigit():
        return unit
    elif isinstance(unit, str):
        return unit.lower()
    elif isinstance(unit, dict):
        return _safe_ident(unit.get("name", str(unit)).lower())
    return str(unit)


def _format_to_str(stmt: dict, format_labels: Dict[int, str]) -> Optional[str]:
    """Convert a FORMAT specifier to a C++ string expression."""
    fmt_label = stmt.get("fmt_label", 0)
    fmt = stmt.get("fmt")

    if fmt_label:
        label_text = format_labels.get(fmt_label, "")
        if label_text:
            return f'"{_cpp_escape_format(label_text)}"'
        return None

    if fmt is None or fmt == "*":
        return None

    if isinstance(fmt, int):
        return str(fmt)

    if isinstance(fmt, str):
        # Fortran format literal like '(a)' → C++ string "(a)"
        s = fmt
        if (s.startswith("'") and s.endswith("'")) or (s.startswith('"') and s.endswith('"')):
            s = s[1:-1]
        # If it looks like a format string (starts with '('), wrap in double quotes
        if s and s.startswith('('):
            return f'"{_cpp_escape_format(s)}"'
        # Otherwise, it's a variable reference (e.g. fmt='OPT' means use variable OPT as format)
        if s:
            vn = s.lower()
            return f"reinterpret_cast<const char*>({vn}.data())"
        return s

    if isinstance(fmt, dict) and fmt.get("__type__") == "ArrayRef":
        name = _safe_ident(fmt.get("name", "").lower())
        return f"{name}.data()"

    return str(fmt)


def _cpp_escape_format(text: str) -> str:
    """Escape a FORMAT string for embedding in a C++ string literal."""
    text = text.replace("\\", "\\\\")
    text = text.replace('"', '\\"')
    return text


def _transform_io_item(item, expr_str: Callable) -> Optional[str]:
    """Transform a single I/O list item to a C++ expression string."""
    if item is None:
        return None
    if isinstance(item, str):
        return item
    if isinstance(item, dict):
        tt = item.get("__type__", "")
        if tt == "ImpliedDo":
            return _transform_implied_do(item, expr_str)
        return expr_str(item)
    return str(item)


def _transform_implied_do(node: dict, expr_str: Callable) -> Optional[str]:
    """Transform an Implied DO loop in I/O context to C++ string."""
    var = node.get("var", "i")
    start = expr_str(node.get("start"))
    end = expr_str(node.get("end"))
    step_node = node.get("step")
    step = expr_str(step_node) if step_node is not None else None
    body = node.get("body", {})

    if start is None or end is None:
        return None

    # Include step if present and not default (1)
    step_part = f", {step}" if step else ""

    # Nested ImpliedDo: capture all by value so outer vars live through
    # recursive for_each flattening.
    if isinstance(body, dict) and body.get("__type__") == "ImpliedDo":
        inner = _transform_implied_do(body, expr_str)
        if inner:
            return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {inner}; }})"

    # Multi-body ImpliedDo: (a(i), b(i), i=1,N) → wrap in make_tuple
    if isinstance(body, list):
        parts = []
        for bi in body:
            if isinstance(bi, dict) and bi.get("__type__") == "ImpliedDo":
                inner = _transform_implied_do(bi, expr_str)
                if inner:
                    parts.append(inner)
            else:
                s = expr_str(bi)
                if s:
                    parts.append(s)
        if parts:
            body_expr = f"std::make_tuple({', '.join(parts)})"
            return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {body_expr}; }})"
        return None

    body_expr = expr_str(body)
    if body_expr is None:
        return None

    # If the body just returns the loop variable itself (e.g. (i,i=5,6)),
    # use f2c::ido_ref which modifies the outer variable in place.
    if body_expr == var:
        step_val = step or "1"
        return f"f2c::ido_ref({start}, {end}, {step_val}, {var})"

    return f"f2c::ido({start}, {end}{step_part}, [=](f2c_integer {var}) {{ return {body_expr}; }})"
