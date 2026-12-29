"""I/O statement emission helpers for CppEmitter."""

from __future__ import annotations
from typing import Any, Callable, List, Optional, Tuple, Union

from alforce.cpp_ir.cpp_types import (
    CppType, CppArrayType,
    CppStringType,
)
from alforce.intrinsics import runtime_name as _RN
from alforce.cpp_ir.nodes import (
    CppWriteStmt, CppReadStmt, CppDefinedIoWriteStmt, CppIolengthStmt,
    CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt,
)
from alforce.cpp_ir.expressions import (CppLiteral, CppExpression,
                                    CppConditional,
                                    CppArrayRef, CppFortranArrayRef)
from alforce.abi.names import (
    default_int_type_name,
    dtio_child_begin_fn_name,
    dtio_child_end_fn_name,
)


from alforce.cpp_ir._emit_base import emit_type

def _render_iostat_arg(value: Union[str, CppExpression, None]) -> str:
    """Render an IOSTAT target, which is either a plain variable name or a CppExpression."""
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    return value.render()


# `emit_type` (type_to_string) is imported lazily inside each use site:
# abi.types imports cpp_ir types, so a module-level import here would
# create a cycle when `src.abi.types` is imported directly (the emitter
# is loaded eagerly by src/cpp_ir/__init__.py).


def _emit_write(stmt: CppWriteStmt, lines: List[str], indent: int) -> None:
    """Emit a WRITE/PRINT I/O statement.

    Generates the appropriate f2c::write(...) chain based on the statement's
    specifiers: list-directed, formatted, unformatted, internal, NAMELIST,
    direct-access, non-advancing, with iostat/err handling.
    """
    ind = "    " * indent
    unit = stmt.unit
    fmt = stmt.fmt

    # ── NAMELIST write ──
    # An INTERNAL file's "unit" is a CHARACTER object (F2018 12.6.2.2), so
    # the group is streamed into its characters rather than into a unit's
    # file — one record per element for a CHARACTER array.  Both forms take
    # the same builder chain, so the values are spelled identically.
    if stmt.nml_group:
        if stmt.internal_file:
            nml_parts = [f'{_RN("_WRITE_NAMELIST_INTERNAL")}'
                         f'({stmt.internal_file}, "{stmt.nml_group}")']
        else:
            nml_parts = [f'{_RN('_WRITE_NAMELIST')}({unit}, "{stmt.nml_group}")']
        for vn, vexpr in stmt.namelist_items:
            nml_parts.append(f'.add("{vn}", {vexpr.render(emit_type)})')
        if stmt.iostat_var:
            nml_parts.append(f".iostat({_render_iostat_arg(stmt.iostat_var)})")
        if stmt.iomsg_var:
            nml_parts.append(f".iomsg({_render_iostat_arg(stmt.iomsg_var)})")
        lines.append(ind + "".join(nml_parts) + ";")
        return

    # fmt is already C++-native (io_hir.fortran_fmt_to_cpp).  Use fmt_expr
    # (function call / expression) if present, else the string fmt.
    if stmt.fmt_expr is not None:
        fmt = stmt.fmt_expr.render(emit_type)
    if stmt.internal_file:
        _emit_internal_write(stmt, fmt, lines, ind)
        return

    # ── External (file) WRITE ──
    fmt_decl: List[str] = []
    if stmt.fmt_expr is not None and stmt.fmt_expr_is_char and stmt.fmt_expr_is_array:
        fmt_decl, fmt = _bind_format_expr(stmt.fmt_expr, fmt, is_char=True, is_array=True)
    chain = _write_chain_str(stmt, unit, fmt)

    item_renders = [_render_write_item(item, emit_type, stmt.unformatted,
                                       stmt.int_width)
                    for item in stmt.items if item is not None]

    # Literal-direct overload: WRITE(unit,'(literal only)') with no data
    # items and no specifier machinery emits f2c::write(unit, fmt,
    # f2c::literal) — the SAME write entry point as the data-carrying form,
    # statically dispatched by the trailing tag to the direct-emit overload
    # (no write_builder/memstream).  Conservative: any disqualifying feature
    # falls back to the full chain below, and the runtime overload re-verifies
    # internally (falls back on $ suppression, first write, unformatted, etc).
    if (_is_literal_direct_write(stmt) and not item_renders
            and not stmt.err_label and not stmt.end_label and not fmt_decl):
        lines.append(ind + f"{_RN('write')}({unit}, {fmt}, f2c::literal);")
        return

    if fmt_decl:
        lines.append(ind + "{")
        for dl in fmt_decl:
            lines.append(ind + "    " + dl)
        inner_ind = ind + "    "
    else:
        inner_ind = ind
    if stmt.err_label or stmt.end_label:
        _emit_write_label_handling(stmt, chain, item_renders, lines, inner_ind)
    elif item_renders:
        lines.append(inner_ind + f"{chain}, {', '.join(item_renders)};")
    else:
        lines.append(inner_ind + f"{chain};")
    if fmt_decl:
        lines.append(ind + "}")


def _render_write_item(item: CppExpression, emit_type: Callable[[CppType], str],
                       unformatted: bool, int_width: int = 4) -> str:
    """Render one WRITE item, widening bare INTEGER literals for unformatted I/O.

    Fortran default-kind INTEGER is 8 bytes under -i8 but a C++ literal is
    int (4 bytes); wrapping the literal in f2c_integer() makes the runtime
    write the compiler's INTEGER width so the unformatted record layout
    matches the Fortran runtime.  Only pure literals are wrapped — variables
    and expressions already carry f2c_* types of the correct width.  This is
    the same widening CppF2CArg applies to ABI call arguments.

    A literal that ALREADY states its Fortran type (``16_4`` lowered to
    ``f2c_i4(16)``) is left alone: the KIND the source wrote outranks this
    build's default, and re-wrapping it emitted ``f2c_i8(f2c_i4(16))`` — a
    4-byte item written as 8, which made a deliberately truncated unformatted
    file read back cleanly (gap_dg_unf_read_corrupted_1).
    """
    if unformatted and isinstance(item, CppLiteral) \
            and item.lit_type == "INTEGER" and not item.explicit_type:
        ct = default_int_type_name(int_width)
        return f"{ct}({item.value})"
    return item.render(emit_type)


def _bind_format_expr(fmt_expr: Optional[CppExpression], fmt: str,
                      var: str = "_f2c_fmt",
                      is_char: bool = True,
                      is_array: bool = False) -> Tuple[List[str], str]:
    """Bind an EXPRESSION FMT= operand to a name; return ``(decl_lines, operand)``.

    F2018 R1211/R1209 makes the format a ``default-char-expr``, so it is not
    always a literal or a bare name.  The C++ operand then comes from the
    expression lowering and is the expression's OWN type — a concatenation
    (``'(I'//trim(digits)//')'``) comes out as ``std::string``, an
    assumed-length dummy as ``fstring_view``, a fixed-length variable as
    ``fstring<N>`` — while the runtime takes the format as ``const char*``.
    Neither ``std::string`` nor ``fstring_view`` converts to that, which is why
    the concatenated form had NO viable overload at all while the literal and
    the bare name both resolved: the whole statement was missing from the
    output (016-json-fortran's ``string_to_integer`` read its value into
    nothing).

    The declarations therefore materialize the CHARACTER *value* as a NUL-
    terminated ``std::string`` built from the operand's own ``data()``/``size()``
    — the declared length is the authority (Fortran CHARACTER is space-padded
    and NOT NUL-terminated, so ``std::string(x)`` on such a buffer would scan
    past it: the reason ``f2c::_concat_operand`` and ``_has_data_and_size``
    exist).  The expression is bound to a reference FIRST so it is evaluated
    once (writing it into both ``data()`` and ``size()`` would evaluate it
    twice, and a call operand may not be repeatable), and a named local in a
    block is what bounds the copy's lifetime.

    One form serves every internal-I/O consumer: ``f2c::sprintf`` takes a
    ``const char*`` format, and so does ``f2c::sscanf`` — whose
    ``fstring_view``-format overload requires an ``fstring_view`` BUFFER, so a
    view operand would not resolve for the ``fstring<N>`` internal file at all.

    ``decl_lines`` is empty when the operand is not an expression (literal
    text / bare name / ``*``): those already have a runtime-accepted type and
    are passed through unchanged.
    """
    if fmt_expr is None or not fmt:
        return [], fmt
    if is_char and isinstance(fmt_expr, CppConditional):
        return [], fmt
    # A NUMERIC operand is a HOLLERITH format: a ``4HXXXX`` value stored in a
    # numeric object carries its characters in its own bytes (F2018 7.4.4 and
    # the legacy ``nH`` extension), so the format text is that storage — not a
    # ``data()``/``size()`` pair the number does not have (measured:
    # gap_dg_hollerith6's ``write(t, fmt=a(1,2))``).  Which operand is which
    # is its TYPE, never the spelling; only a CHARACTER object states a
    # length, so everything else is taken at its storage width.
    if not is_char:
        # An ARRAY ELEMENT's storage runs to the end of the array — see
        # f2c::hollerith_format_text.  The base is rendered from the
        # reference node's own name/mangling, so a module variable or a
        # keyword-escaped name is spelled exactly as the element is.
        if isinstance(fmt_expr, (CppArrayRef, CppFortranArrayRef)):
            base = (fmt_expr._named_base(fmt_expr.safe_name)
                    if isinstance(fmt_expr, CppFortranArrayRef)
                    else fmt_expr._named_base(fmt_expr.name))
            from alforce.abi.names import hollerith_format_text_fn_name as _hft
            return ([f"const auto& {var} = {fmt};",
                     f"const std::string {var}_s("
                     f"{_hft()}({base}, {var}));"],
                    f"{var}_s.c_str()")
        return ([f"const auto& {var} = {fmt};",
                 f"const std::string {var}_s("
                 f"reinterpret_cast<const char*>(&{var}), sizeof({var}));"],
                f"{var}_s.c_str()")
    if is_array:
        # A CHARACTER ARRAY operand is a format by CONCATENATION of its
        # elements (F2018 R1304 — an array of characters is a character
        # expression), not by its own storage: ``.data()``/``.size()`` on it
        # name an element pointer and an element count, and a
        # ``std::string`` built from those is not a format at all.  The
        # concatenation rule is stated ONCE, in the runtime
        # (``f2c::_array_fmt_text``), which walks any array representation
        # through the runtime's own array-operand accessors.
        return ([f"const char* {var}_s = f2c::_array_fmt_text({fmt});"],
                f"{var}_s")
    return ([f"const auto& {var} = {fmt};",
             f"const std::string {var}_s({var}.data(), {var}.size());"],
            f"{var}_s.c_str()")


def _format_operand_is_array(fmt_type: Optional[CppType]) -> bool:
    """Whether a FMT= operand's TYPE is an ARRAY of CHARACTER.

    Such an operand is a format by CONCATENATION of its elements
    (F2018 R1304), not by its own storage, so the binding that materializes
    the format text differs from the scalar one.  Asked of the type, never of
    the rendered C++.
    """
    return isinstance(fmt_type, CppArrayType)


def _format_operand_is_char(fmt_type: Optional[CppType]) -> bool:
    """Whether a FMT= operand's TYPE is CHARACTER (so it states a length).

    A ``CppStringType`` (``fstring<N>`` / ``fstring_view`` / ``fstring_dyn`` /
    ``fortran_char``) — including a CHARACTER ARRAY's element type — does;
    every other type carries no length type parameter and is a
    Hollerith-style format whose text is its storage.
    """
    if isinstance(fmt_type, CppArrayType):
        fmt_type = fmt_type.element_type
    return isinstance(fmt_type, CppStringType)


def _emit_io_body(body: List[str], decl_lines: List[str], ind: str,
                  lines: List[str], block: bool = False) -> None:
    """Append a statement body at *ind*; wrap it in a block when needed.

    The block is what bounds the lifetime of the format copy the declarations
    introduce (see :func:`_bind_format_expr`) and of the builder a label
    branch holds (see :func:`_emit_internal_write`): without it two such
    statements in one scope would declare the same name, and the builder must
    outlive the statement whose condition the branch reads.
    """
    if not decl_lines and not block:
        lines.extend(ind + b for b in body)
        return
    lines.append(ind + "{")
    lines.extend(ind + "    " + d for d in decl_lines)
    lines.extend(ind + "    " + b for b in body)
    lines.append(ind + "}")


def _emit_internal_write(stmt: CppWriteStmt, fmt: str, lines: List[str],
                         ind: str) -> None:
    """Emit an internal-file WRITE via ``f2c::sprintf`` (substring-aware)."""
    decl, fmt = _bind_format_expr(stmt.fmt_expr, fmt,
                                  is_char=stmt.fmt_expr_is_char,
                                  is_array=stmt.fmt_expr_is_array)
    if stmt.internal_file_array:
        # A CHARACTER ARRAY internal file: its RECORDS are its elements in
        # array element order (F2018 12.6.2.2).  The runtime formats the
        # statement's record stream exactly as the scalar form does and then
        # distributes the records across the elements, so the format,
        # specifiers and IOSTAT/ERR machinery are the same.
        if not fmt or fmt == "*":
            chain = f"{_RN('_SPRINTF_ARRAY')}({stmt.internal_file})"
        else:
            chain = (f"{_RN('_SPRINTF_ARRAY')}({stmt.internal_file}, {fmt})")
        if stmt.iostat_var:
            chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
        if stmt.iomsg_var:
            chain += f".iomsg({stmt.iomsg_var})"
        item_renders = [item.render(emit_type)
                        for item in stmt.items if item is not None]
        if stmt.err_label:
            var = "_f2c_ec"
            chain += f".err_condition({var})"
            body = [f"bool {var} = false;"]
            body.append(f"{chain}, {', '.join(item_renders)};" if item_renders
                        else f"{chain};")
            body.append(f"if ({var}) goto label_{stmt.err_label};")
            _emit_io_body(body, decl, ind, lines, block=True)
            return
        body = [f"{chain}, {', '.join(item_renders)};"] if item_renders \
            else [f"{chain};"]
        _emit_io_body(body, decl, ind, lines)
        return
    if stmt.internal_file_lo is not None and stmt.internal_file_hi is not None:
        lo_str = str(stmt.internal_file_lo) \
            if isinstance(stmt.internal_file_lo, int) \
            else stmt.internal_file_lo.render(emit_type)
        hi_str = str(stmt.internal_file_hi) \
            if isinstance(stmt.internal_file_hi, int) \
            else stmt.internal_file_hi.render(emit_type)
        if not fmt or fmt == "*":
            chain = f"{_RN('_SPRINTF')}({stmt.internal_file}, {lo_str}, {hi_str})"
        else:
            chain = f"{_RN('_SPRINTF')}({stmt.internal_file}, {lo_str}, {hi_str}, {fmt})"
    else:
        if not fmt or fmt == "*":
            chain = f"{_RN('_SPRINTF')}({stmt.internal_file})"
        else:
            chain = f"{_RN('_SPRINTF')}({stmt.internal_file}, {fmt})"
    # IOSTAT= is an io-control-spec of the WRITE statement (F2018 R1213), so
    # the variable must be bound on this chain exactly as it is on the
    # internal READ's (F2018 12.11.4: the statement defines it -- 0, or the
    # code of the error condition it met).  The builder assigns it in its
    # destructor, i.e. after the items below have been streamed.
    if stmt.iostat_var:
        chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
    if stmt.iomsg_var:
        chain += f".iomsg({stmt.iomsg_var})"
    item_renders = [item.render(emit_type)
                    for item in stmt.items if item is not None]
    if stmt.err_label:
        # ERR= (F2018 R1213) names the label the statement transfers control to
        # when it meets an ERROR CONDITION (F2018 12.11.5).  What counts as one
        # is the statement's own business, so the branch reads a flag the
        # builder assigns — bound on the chain and reported in its destructor
        # exactly as IOSTAT= is, which is also when the one condition the item
        # stream cannot see (a record that did not fit) is known.  The flag is
        # the generated statement's own local, so it cannot outlive it, and no
        # branch is keyed on the IOSTAT= code: the two reference processors
        # file the same internal-WRITE conditions differently (gfortran: the
        # record overflow is end-of-record with ios = -2 and does NOT transfer
        # control; ifort: it is an error, ios = 66, and DOES — both measured
        # on `write(s,'(I10)',iostat=ios,err=100) 12345` with s of length 3),
        # and the runtime reports each one as its reference does.
        var = "_f2c_ec"
        chain += f".err_condition({var})"
        body = [f"bool {var} = false;"]
        body.append(f"{chain}, {', '.join(item_renders)};" if item_renders
                    else f"{chain};")
        body.append(f"if ({var}) goto label_{stmt.err_label};")
        _emit_io_body(body, decl, ind, lines, block=True)
        return
    body = [f"{chain}, {', '.join(item_renders)};"] if item_renders \
        else [f"{chain};"]
    _emit_io_body(body, decl, ind, lines)


#: The IOMSG= buffer a defined-I/O procedure is handed.  The standard leaves
#: its length to the caller (F2018 12.6.4.8.2 passes a CHARACTER dummy of
#: whatever length the processor chose), so one width serves every call.
DTIO_IOMSG_LEN = 256


def _emit_iolength(stmt: 'CppIolengthStmt', lines: List[str],
                   indent: int) -> None:
    """Emit ``INQUIRE (IOLENGTH = var) io-list`` as the length assignment.

    The statement transfers no data: it assigns the item list's storage
    length to the variable (F2018 R1216), so the generated code is one
    assignment whose right-hand side the lowering already folded (a constant
    for static shapes, a runtime sum otherwise).
    """
    ind = "    " * indent
    length = stmt.length.render(emit_type) if stmt.length is not None else "0"
    lines.append(ind + f"{stmt.target} = {length};")


def _emit_defined_io_write(stmt: 'CppDefinedIoWriteStmt', lines: List[str],
                           indent: int) -> None:
    """Emit a WRITE of a derived-type item through its DEFINED-I/O procedure.

    F2018 12.6.4.8.2: the procedure is called with the fixed dummy list
    ``(dtv, unit, iotype, v_list, iostat, iomsg)``.  The generated callee is
    an ordinary ABI subroutine, so every argument crosses by address; the
    two CHARACTER dummies also carry their hidden lengths (a length slot is
    always ``f2c_i4`` — ``type_mapping.f2c_len_type_name``).

    An INTERNAL file has no unit number, so the block brackets the call with
    the runtime's internal-unit frame: the procedure's own transfers then
    reach the parent's CHARACTER object (see the runtime's
    ``internal_io_begin`` / ``internal_io_end``).
    """
    # Imported here for the same reason ``emit_type`` is (see its note):
    # ``src.type_mapping`` imports this package, so a module-level import of
    # it here closes a cycle that breaks whenever type_mapping is imported
    # first (the parser does, lazily, from an I/O specifier path).
    from alforce.type_mapping import (fortran_descriptor_type_name)
    abi_array_type_name = fortran_descriptor_type_name  # noqa: F841
    ind = "    " * indent
    itype = default_int_type_name(stmt.int_width)
    obj = stmt.object_expr.render(emit_type) if stmt.object_expr else ""
    iotype = stmt.iotype.replace('\\', '\\\\').replace('"', '\\"')
    body: List[str] = []
    # CONTINUE THE RECORD FIRST.  A list-directed item owes a SEPARATOR BEFORE
    # its value, and the value here is produced by the callee writing through
    # the unit itself — so the hook has to run before the call, not after it.
    # Emitted after, it wrote a TRAILING space and the value still ran into
    # the preceding item's text (measured: gap_dg_pr106731's
    # ``print *, 'n=',n,automatic`` → ``n= 1dummy`` where the reference writes
    # ``n= 1 dummy``).
    #
    # Stated only for a call that does NOT end its record: a terminating call
    # closes the record, and a list-directed record has no separator after its
    # last value.  An INTERNAL file has its own frame (no unit number to stage
    # the separator on).
    _continues = (not stmt.internal_file) and (
        (not stmt.terminate) or (stmt.advance or "").upper() == "NO")
    # ...and NOT for a READ: the hook writes a separator, which is an output
    # device.  Before a read it would consume a character the procedure's own
    # transfer needs.
    if getattr(stmt, 'is_read', False):
        _continues = False
    if _continues:
        body.append(f"{_RN('_LISTDIRECTED_CONTINUE')}({stmt.unit or '6'});")
    if stmt.internal_file:
        body.append(f"{_RN('_DEFINED_IO_BEGIN')}();")
        unit_init = _RN('_INTERNAL_UNIT_NUMBER')
    else:
        unit_init = stmt.unit or "6"
    _is_ext_dtio = not stmt.internal_file
    _is_ext_dtio_write = _is_ext_dtio and (not getattr(stmt, 'is_read', False))
    body.append(f"{itype} _f2c_dtio_unit = {unit_init};")
    if _is_ext_dtio:
        body.append(f"{dtio_child_begin_fn_name()}(_f2c_dtio_unit);")
    from alforce.type_mapping import fortran_descriptor_type_name as _fdt
    body.append(f"{_fdt(itype, 1)} _f2c_dtio_vlist = {{}};")
    if stmt.iostat_var is not None:
        iostat_arg = "&(" + _render_iostat_arg(stmt.iostat_var) + ")"
    else:
        body.append(f"{itype} _f2c_dtio_iostat = 0;")
        iostat_arg = "&_f2c_dtio_iostat"
    from alforce.type_mapping import fstring_type_name as _fst
    # The IOMSG buffer is the CALLER's variable when the statement declares
    # one: the procedure writes its message there and the Fortran code reads
    # it back after the statement (measured: gap_dg_dtio_4's
    # ``if (iomsg.ne.'SUCCESS') STOP 1``, which could never see the
    # procedure's message while the buffer was an emitter temporary).
    _iomsg_call_arg = "(void*)_f2c_dtio_iomsg.data()"
    _iomsg_len: Optional[Any] = DTIO_IOMSG_LEN
    if getattr(stmt, 'iomsg_var', None):
        _iomsg_call_arg = "((void*)(%s).data())" % stmt.iomsg_var
        # The LENGTH slot must be the CALLER's object's length, not the
        # emitter's buffer size: the procedure writes ``iomsg`` as a
        # ``character(*)`` and would run past a shorter caller object — it
        # carries its own blank padding.  (Measured: gap_dg_dtio_4's
        # ``character(25) :: iomsg`` got 256 bytes written into it and
        # clobbered the neighbour, so a later comparison read garbage even
        # though the value itself was right.)
        _iomsg_len = None
    else:
        body.append(f'{_fst(DTIO_IOMSG_LEN)} _f2c_dtio_iomsg = "";')
    body.append(f'char _f2c_dtio_iotype[] = "{iotype}";')
    if getattr(stmt, 'object_is_abi_arg', False):
        # The lowering already built the ABI slot expression — the callee's
        # DTV dummy is a ``class(t)`` descriptor, and a descriptor is what
        # crossed.  Wrapping it again would hand the callee the address of a
        # temporary holding the slot rather than the slot.
        pass
    elif stmt.object_is_descriptor:
        obj = f"{_RN('_TARGET_OBJECT')}({obj})"
    else:
        obj = f"(void*)(&({obj}))"
    if _iomsg_len is None:
        # ``.size()`` of the caller's own object — the length the procedure
        # is told it may write, and the one the object actually has.
        _iomsg_len_expr = f"static_cast<{itype}>(({stmt.iomsg_var}).size())"
    else:
        _iomsg_len_expr = str(_iomsg_len)
    _args = (f"{obj}, (void*)&_f2c_dtio_unit, "
             f"(void*)_f2c_dtio_iotype, (void*)&_f2c_dtio_vlist, "
             f"{iostat_arg}, {_iomsg_call_arg}, "
             f"{len(stmt.iotype)}, {_iomsg_len_expr}")
    if stmt.dispatch_binding:
        # The specific is DEFERRED (F2018 R446), so the implementor is the
        # DTV's DYNAMIC type's answer (12.6.4.8.2 with 15.5.2.4).  The
        # address comes from the runtime's binding table — the same
        # ``poly_binding_addr`` every other deferred reference uses, keyed by
        # the same descriptor object that crosses as the first argument — and
        # the call is spoken with the all-``void*`` signature every code
        # address in this build is called with.  The two CHARACTER dummies
        # each carry their hidden length slot (``f2c_i4``,
        # ``type_mapping.f2c_len_type_name``).
        _sig = ", ".join(["void*"] * 6 + [itype, itype])
        _lookup = stmt.dispatch_expr.render(emit_type) \
            if stmt.dispatch_expr is not None else obj
        body.append(
            f"(*reinterpret_cast<void(*)({_sig})>"
            f"({_RN('POLY_BINDING_ADDR')}({_lookup}, "
            f"\"{stmt.dispatch_binding}\")))({_args});")
    else:
        body.append(f"{stmt.proc_symbol}({_args});")
    if stmt.internal_file:
        body.append(f"{_RN('_DEFINED_IO_END')}({stmt.internal_file});")
    elif _is_ext_dtio:
        body.append(f"{dtio_child_end_fn_name()}(_f2c_dtio_unit);")
        if _is_ext_dtio_write and stmt.terminate and (stmt.advance or "").upper() != "NO":
            body.append(f"{_RN('_LISTDIRECTED_END')}(_f2c_dtio_unit);")
    _emit_io_body(body, [], ind, lines, block=True)


def _is_literal_direct_write(stmt: CppWriteStmt) -> bool:
    """True when a WRITE can use the f2c::write(..., f2c::literal) overload.

    Conservative gate — every disqualifying feature falls back to the full
    write_builder chain, and the runtime overload re-verifies internally.
    Only compile-time-literal formats with no data items and no specifier
    machinery qualify: fmt must be a literal string (stmt.fmt, not fmt_expr /
    "*" / empty), no data items, no NAMELIST, no internal file, no REC, no
    unformatted, no ADVANCE='NO', no IOSTAT/ERR/END label handling.
    """
    if stmt.fmt_expr is not None:
        return False                     # runtime/expression format
    if stmt.items:
        return False                     # has data items
    if not stmt.fmt or stmt.fmt == "*":
        return False                     # list-directed
    if stmt.unformatted:
        return False
    if stmt.rec or stmt.internal_file:
        return False
    if stmt.pos:
        return False                     # POS= is specifier machinery
    if stmt.nml_group or stmt.namelist_items:
        return False
    if stmt.advance and stmt.advance.upper() == "NO":
        return False
    if getattr(stmt, 'iomsg_var', ""):
        return False                     # IOMSG= needs the builder
    # stmt.fmt is a C++ string literal only when it carries no format
    # expression and is not a bare label reference; a quoted literal (the
    # fortran_fmt_to_cpp output) is what the overload expects.
    return bool(stmt.fmt.startswith('"'))


def _write_chain_str(stmt: CppWriteStmt, unit: str, fmt: str) -> str:
    """Build the ``f2c::write`` chain prefix with specifier modifiers."""
    chain = f"{_RN('write')}({unit}"
    if fmt and fmt != "*":
        chain += f", {fmt}"
    chain += ")"
    if stmt.unformatted:
        chain += ".unformatted()"
    if stmt.rec:
        chain += f".rec({stmt.rec})"
    if stmt.pos:
        chain += f".pos({stmt.pos})"
    if stmt.iostat_var:
        chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
    if getattr(stmt, 'iomsg_var', ""):
        chain += f".iomsg({stmt.iomsg_var})"
    if stmt.advance and stmt.advance.upper() == "NO":
        chain += '.advance("NO")'
    return chain


def _emit_write_label_handling(stmt: CppWriteStmt, chain: str,
                               item_renders: List[str], lines: List[str],
                               ind: str) -> None:
    """Emit a WRITE with ERR/END label branches (iostat-aware)."""
    if stmt.iostat_var:
        iostat_arg = _render_iostat_arg(stmt.iostat_var)
        # With IOSTAT the destructor sets iostat_var at the end of the full
        # expression; use the chain inline (iostat_var is set after `;`).
        if item_renders:
            lines.append(ind + f"{chain}, {', '.join(item_renders)};")
        else:
            lines.append(ind + f"{chain};")
        if stmt.end_label:
            lines.append(
                ind + f"if ({iostat_arg} < 0) goto label_{stmt.end_label};")
        if stmt.err_label:
            lines.append(
                ind + f"if ({iostat_arg} != 0) goto label_{stmt.err_label};")
    else:
        # No IOSTAT: hold the builder via universal ref to extend lifetime,
        # check ok() after writing.  Block scope so multiple such statements
        # in the same scope don't conflict on the variable name.
        var = "_f2c_w"
        lines.append(ind + "{")
        lines.append(ind + f"    auto&& {var} = {chain};")
        if item_renders:
            lines.append(ind + f"    {var}, {', '.join(item_renders)};")
        if stmt.end_label:
            lines.append(ind + f"    if ({var}.was_eof()) goto label_{stmt.end_label};")
        if stmt.err_label:
            lines.append(ind + f"    if (!{var}.ok()) goto label_{stmt.err_label};")
        lines.append(ind + "}")


def _emit_read(stmt: CppReadStmt, lines: List[str], indent: int) -> None:
    """Emit a READ I/O statement.

    Generates: f2c::read(unit, fmt).rec(rec).iostat(ios), items;
    Handles internal READ, NAMELIST, unformatted, END/ERR/IOSTAT.
    """
    ind = "    " * indent
    unit = stmt.unit
    fmt = stmt.fmt  # C++-native; converted during lowering

    # ── NAMELIST read ──
    # See the WRITE branch above: an internal file is a CHARACTER object and
    # its characters become the stream the reader consumes.
    if stmt.nml_group:
        if stmt.internal_file:
            nml_parts = [f'{_RN("_READ_NAMELIST_INTERNAL")}'
                         f'({stmt.internal_file}, "{stmt.nml_group}")']
        else:
            nml_parts = [f'{_RN('_READ_NAMELIST')}({unit}, "{stmt.nml_group}")']
        adds = [f'.add("{vn}", {vexpr.render(emit_type)})'
                for vn, vexpr in stmt.namelist_items]
        iostat = (f".iostat({_render_iostat_arg(stmt.iostat_var)})"
                  if stmt.iostat_var else "")
        iomsg = (f".iomsg({_render_iostat_arg(stmt.iomsg_var)})"
                 if stmt.iomsg_var else "")
        if stmt.err_label or stmt.end_label:
            # END=/ERR= branch on the same two conditions every other READ
            # branches on — "the stream ended" and "the read failed" — read
            # off the builder after its whole group has been consumed.  The
            # builder needs a NAME for that (the chain is otherwise one
            # temporary), so it is bound to a local, exactly like the
            # list-directed form in ``_emit_read_label_handling``.  A jump
            # out of the block runs the destructor, which is what assigns
            # IOSTAT=.
            var = "_f2c_nml"
            lines.append(ind + "{")
            lines.append(ind + f"    auto {var} = {''.join(nml_parts)};")
            for add in adds:
                lines.append(ind + f"    {var}{add};")
            if iostat:
                lines.append(ind + f"    {var}{iostat};")
            if iomsg:
                lines.append(ind + f"    {var}{iomsg};")
            if stmt.end_label:
                lines.append(
                    ind + f"    if ({var}.was_eof()) goto label_{stmt.end_label};")
            if stmt.err_label:
                lines.append(
                    ind + f"    if (!{var}.ok()) goto label_{stmt.err_label};")
            lines.append(ind + "}")
            return
        lines.append(ind + "".join(nml_parts + adds) + iostat + iomsg + ";")
        return

    # ── Internal READ ──
    if stmt.internal_file:
        # F2018 R1211/R1209: FMT= is a default-char-expr, so when it is one
        # the operand is the RENDERED EXPRESSION, never stmt.fmt (which holds
        # only literal text or a plain name).  Only the internal form carries
        # one here: an expression operand for the external
        # ``f2c::read(unit, fmt)`` would need the same treatment on a path
        # whose format parameter the runtime declares ``const char*`` only —
        # a separate change, not this one.
        if stmt.fmt_expr is not None:
            fmt = stmt.fmt_expr.render(emit_type)
        _emit_internal_read(stmt, fmt, lines, ind)
        return

    # ── External (file) READ ──
    decl: List[str] = []
    if stmt.fmt_expr is not None:
        decl, fmt = _bind_format_expr(stmt.fmt_expr, stmt.fmt_expr.render(emit_type),
                                      is_char=stmt.fmt_expr_is_char,
                                      is_array=stmt.fmt_expr_is_array)
    chain = _read_chain_str(stmt, unit, fmt)

    item_renders = [item.render(emit_type) for item in stmt.items if item is not None]

    if (stmt.err_label or stmt.end_label or stmt.iostat_var
            or getattr(stmt, 'eor_label', None)):
        # Every condition the statement can meet (ERR=, END=, EOR=, or a
        # plain IOSTAT= that must be set BEFORE the next statement reads it)
        # is decided in the builder's destructor, which runs after the
        # enclosed statement.  Holding the builder in its own block makes
        # that happen at the right point; without it IOSTAT=/SIZE= were
        # written after the program had already tested them.
        _emit_read_label_handling(stmt, chain, item_renders, lines, ind, decl=decl)
    else:
        body = [f"{chain}, {', '.join(item_renders)};"] if item_renders else [f"{chain};"]
        _emit_io_body(body, decl, ind, lines)


def _emit_internal_read(stmt: CppReadStmt, fmt: str, lines: List[str],
                        ind: str) -> None:
    """Emit an internal-file READ via ``f2c::sscanf``.

    ``CppReadStmt.internal_file`` is ``Optional[str]``: an internal read with
    no source CHARACTER variable is not emittable, so the caller never routes
    one here.  ``or ""`` keeps that from becoming a C++ ``str + None``
    TypeError if the invariant is ever broken — the generated ``_SSCANF()``
    is then visibly malformed rather than silently reading a different file.
    """
    src = stmt.internal_file or ""
    decl, fmt = _bind_format_expr(stmt.fmt_expr, fmt,
                                  is_char=stmt.fmt_expr_is_char,
                                  is_array=stmt.fmt_expr_is_array)
    _helper = _RN("_SSCANF_ARRAY") if stmt.internal_file_array \
        else _RN("_SSCANF")
    if not fmt or fmt == "*":
        chain = _helper + "(" + src + ")"
    else:
        chain = f"{_helper}({src}, {fmt})"
    if stmt.iostat_var:
        chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
    if stmt.iomsg_var:
        chain += f".iomsg({stmt.iomsg_var})"
    # DECIMAL= (F2018 R1215) applies to an internal read exactly as to an
    # external one: it decides which character separates values.
    _dec = getattr(stmt, 'decimal_expr', None)
    if _dec is not None:
        chain += f".decimal({_dec.render()})"
    elif getattr(stmt, 'decimal', ""):
        chain += f'.decimal("{stmt.decimal}")'
    # The END=/ERR= handler must be recorded on the builder HERE too — an
    # internal READ returns the same builder type, and the runtime's
    # "unhandled-EOF terminates the program" rule reads exactly this
    # (``_handler_chain``).  Without it the builder believed it had nowhere
    # to go and exited the process before the ``was_eof()`` branch below
    # could jump, so every internal READ with END= died instead of branching
    # (measured: gap_dg_list_read_5's ``read(str,*,end=10) i,j``).
    chain += _handler_chain(stmt)
    item_renders = [item.render(emit_type)
                    for item in stmt.items if item is not None]
    if stmt.err_label or stmt.end_label:
        # Block scope so multiple internal READs can coexist.  The block is
        # mandatory here (unlike the plain form below, whose single statement
        # needs no scope): two such READs in one scope would both declare
        # ``_f2c_rd``, and a label the branches jump to must not be crossed by
        # an initialization.
        var = "_f2c_rd"
        lines.append(ind + "{")
        lines.extend(ind + "    " + d for d in decl)
        lines.append(ind + f"    auto {var} = {chain};")
        if item_renders:
            lines.append(ind + f"    {var}, {', '.join(item_renders)};")
        if stmt.end_label:
            lines.append(
                ind + f"    if ({var}.was_eof()) goto label_{stmt.end_label};")
        if stmt.err_label:
            lines.append(
                ind + f"    if (!{var}.ok()) goto label_{stmt.err_label};")
        lines.append(ind + "}")
    else:
        body = [f"{chain}, {', '.join(item_renders)};"] if item_renders \
            else [f"{chain};"]
        _emit_io_body(body, decl, ind, lines)


def _read_chain_str(stmt: CppReadStmt, unit: str, fmt: str) -> str:
    """Build the ``f2c::read`` chain prefix with specifier modifiers."""
    chain = f"{_RN('read')}({unit}"
    if fmt and fmt != "*":
        chain += f", {fmt}"
    chain += ")"
    if stmt.unformatted:
        chain += ".unformatted()"
    if stmt.rec:
        chain += f".rec({stmt.rec})"
    if stmt.pos:
        chain += f".pos({stmt.pos})"
    if stmt.iostat_var:
        chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
    if getattr(stmt, 'iomsg_var', ""):
        chain += f".iomsg({stmt.iomsg_var})"
    # Non-advancing input (F2018 R1213): the statement resumes the record the
    # previous non-advancing one left open, reports its character count, and
    # raises the end-of-record condition EOR= catches.
    if stmt.advance and stmt.advance.upper() == "NO":
        chain += '.advance("NO")'
    # DECIMAL= (F2018 R1215): which character separates a decimal fraction,
    # and therefore which one separates VALUES in a list-directed read.
    _dec = getattr(stmt, 'decimal_expr', None)
    if _dec is not None:
        chain += f".decimal({_dec.render()})"
    elif getattr(stmt, 'decimal', ""):
        chain += f'.decimal("{stmt.decimal}")'
    if getattr(stmt, 'eor_label', None):
        chain += f".eor({stmt.eor_label})"
    if getattr(stmt, 'size_var', ""):
        chain += f".size({stmt.size_var})"
    chain += _handler_chain(stmt)
    return chain


def _handler_chain(stmt: CppReadStmt) -> str:
    """Record on the builder that this READ *has* somewhere to go on failure.

    Fortran requires an unhandled read failure to terminate the program, and
    the runtime does exactly that (``Fortran runtime error: End of file``,
    exit 2 — see tests/unit/test_unhandled_eof_terminates.py).  The builder
    cannot otherwise tell a READ with ``END=``/``ERR=``/``IOSTAT=`` from one
    without, because the branches below are emitted *after* the read; this is
    what carries that fact across.

    It is not redundant with the emitted ``if (…was_eof()) goto …``: the
    branch does the jumping, this only stops the runtime from exiting first.

    Also emitted for an internal (``f2c::sscanf``) READ, which returns the
    same builder type.
    """
    out = ""
    if stmt.end_label:
        out += f".end({stmt.end_label})"
    if stmt.err_label:
        out += f".err({stmt.err_label})"
    return out


def _emit_read_label_handling(stmt: CppReadStmt, chain: str,
                              item_renders: List[str], lines: List[str],
                              ind: str,
                              decl: Optional[List[str]] = None) -> None:
    """Emit a READ with ERR/END label branches (block-scoped builder)."""
    var = "_f2c_r"
    lines.append(ind + "{")
    if decl:
        lines.extend(ind + "    " + d for d in decl)
    lines.append(ind + f"    auto {var} = {chain};")
    if item_renders:
        lines.append(ind + f"    {var}, {', '.join(item_renders)};")
    else:
        lines.append(ind + f"    {var}._consume_record();")
    if stmt.end_label:
        lines.append(ind + f"    if ({var}.was_eof()) goto label_{stmt.end_label};")
    # EOR= (non-advancing input): the statement met the end of its record
    # while more items were owed.
    if getattr(stmt, 'eor_label', None):
        lines.append(ind + f"    if ({var}.eor()) goto label_{stmt.eor_label};")
    if stmt.err_label:
        lines.append(ind + f"    if (!{var}.ok()) goto label_{stmt.err_label};")
    lines.append(ind + "}")


def _emit_open(stmt: CppOpenStmt, lines: List[str], indent: int) -> None:
    """Emit an OPEN statement as a method chain."""
    ind = "    " * indent
    if stmt.newunit_var:
        parts = [f"{_RN('open')}().newunit({_render_iostat_arg(stmt.newunit_var)})"]
    elif stmt.unit:
        parts = [f"{_RN('open')}({stmt.unit})"]
    else:
        parts = [_RN("open") + "(6)"]

    if stmt.file_expr:
        parts.append(f".file({stmt.file_expr.render()})")
    elif stmt.file:
        parts.append(f'.file("{stmt.file}")' if '(' not in stmt.file
                     else f".file({stmt.file})")
    if stmt.status_expr:
        parts.append(f".status({stmt.status_expr.render()})")
    elif stmt.status:
        parts.append(f'.status("{stmt.status}")')
    if stmt.access_expr:
        parts.append(f".access({stmt.access_expr.render()})")
    elif stmt.access:
        parts.append(f'.access("{stmt.access}")')
    if stmt.form_expr:
        parts.append(f".form({stmt.form_expr.render()})")
    elif stmt.form:
        parts.append(f'.form("{stmt.form}")')
    if stmt.recl:
        parts.append(f".recl({stmt.recl})")
    if stmt.action_expr:
        parts.append(f".action({stmt.action_expr.render()})")
    elif stmt.action:
        parts.append(f'.action("{stmt.action}")')
    if stmt.position_expr:
        parts.append(f".position({stmt.position_expr.render()})")
    elif stmt.position:
        parts.append(f'.position("{stmt.position}")')
    if stmt.delim_expr:
        parts.append(f".delim({stmt.delim_expr.render()})")
    elif stmt.delim:
        parts.append(f'.delim("{stmt.delim}")')
    if stmt.sign_expr:
        parts.append(f".sign({stmt.sign_expr.render()})")
    elif stmt.sign:
        parts.append(f'.sign("{stmt.sign}")')
    if stmt.pad_expr:
        parts.append(f".pad({stmt.pad_expr.render()})")
    elif stmt.pad:
        parts.append(f'.pad("{stmt.pad}")')
    if stmt.blank_expr:
        parts.append(f".blank({stmt.blank_expr.render()})")
    elif stmt.blank:
        parts.append(f'.blank("{stmt.blank}")')
    if stmt.iostat_var:
        parts.append(f".iostat({_render_iostat_arg(stmt.iostat_var)})")

    if stmt.err_label:
        # ERR= branch: execute the OPEN eagerly via exec() so the result can
        # be checked before the temporary builder is destroyed.  Mirrors the
        # REWIND/BACKSPACE ERR= handling — works with or without IOSTAT=.
        lines.append(
            ind + f"if (!{''.join(parts)}.exec()) goto label_{stmt.err_label};")
    else:
        lines.append(ind + "".join(parts) + ";")


def _emit_close(stmt: CppCloseStmt, lines: List[str], indent: int) -> None:
    """Emit a CLOSE statement."""
    ind = "    " * indent
    parts = [f"{_RN('close')}({stmt.unit})"]
    if stmt.status_expr:
        parts.append(f".status({stmt.status_expr.render()})")
    elif stmt.status:
        parts.append(f'.status("{stmt.status}")')
    if stmt.iostat_var:
        parts.append(f".iostat({_render_iostat_arg(stmt.iostat_var)})")
    if stmt.iomsg_var:
        parts.append(f".iomsg({stmt.iomsg_var})")
    if stmt.err_label:
        lines.append(ind + f"if (!{''.join(parts)}.exec()) goto label_{stmt.err_label};")
    else:
        lines.append(ind + "".join(parts) + ";")


def _emit_inquire(stmt: CppInquireStmt, lines: List[str], indent: int) -> None:
    """Emit an INQUIRE statement."""
    ind = "    " * indent
    if stmt.file_expr:
        chain = f'{_RN('_INQUIRE_FILE')}({stmt.file_expr.render()})'
    elif stmt.file:
        chain = f'{_RN('_INQUIRE_FILE')}("{stmt.file}")'
    elif stmt.unit:
        chain = f"{_RN('_INQUIRE')}({stmt.unit})"
    else:
        lines.append(ind + "// INQUIRE: no unit or file")
        return

    # Boolean/INTEGER specifiers
    for spec_key, var in [
        ("exist", stmt.exist_var), ("opened", stmt.opened_var),
        ("named", stmt.named_var), ("number", stmt.number_var),
        ("recl", stmt.recl_var), ("nextrec", stmt.nextrec_var),
        # POS=/SIZE= are INTEGER queries too (round-24 audit, F-8).
        ("pos", getattr(stmt, 'pos_var', "")),
        ("size", getattr(stmt, 'size_var', "")),
    ]:
        if var:
            chain += f".{spec_key}({var})"

    # String/CHARACTER specifiers
    for spec_key, var in [
        ("name", stmt.name_var), ("sequential", stmt.sequential_var),
        ("direct", stmt.direct_var), ("access", stmt.access_var),
        ("blank", stmt.blank_var), ("formatted", stmt.formatted_var),
        ("form", stmt.form_var),
        # Round-25 audit, F4 — the four CHARACTER-valued queries, same
        # buffer+length ABI as the rest of this list.
        ("action", getattr(stmt, 'action_var', "")),
        ("position", getattr(stmt, 'position_var', "")),
        ("delim", getattr(stmt, 'delim_var', "")),
        ("pad", getattr(stmt, 'pad_var', "")),
        ("unformatted", getattr(stmt, 'unformatted_var', "")),
        ("stream", getattr(stmt, 'stream_var', "")),
    ]:
        if var:
            chain += f".{spec_key}({var}.data(), {var}.capacity())"

    if stmt.iostat_var:
        chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
    if stmt.err_label:
        lines.append(ind + f"if (!{chain}.exec()) goto label_{stmt.err_label};")
    else:
        lines.append(ind + chain + ";")


def _emit_rewind(stmt: CppRewindStmt, lines: List[str], indent: int) -> None:
    """Emit a REWIND statement."""
    ind = "    " * indent
    has_err = bool(stmt.err_label)
    has_iostat = bool(stmt.iostat_var)
    if has_err:
        # Use builder with exec() so goto can check result in caller scope
        chain = f"{_RN('rewind')}({stmt.unit})"
        if has_iostat:
            chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
            if getattr(stmt, 'iomsg_var', ""):
                chain += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + f"if (!{chain}.exec()) goto label_{stmt.err_label};")
    elif has_iostat:
        _ch = (f"{_RN('rewind')}({stmt.unit})"
               f".iostat({_render_iostat_arg(stmt.iostat_var)})")
        if stmt.iomsg_var:
            _ch += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + _ch + ";")
    else:
        lines.append(ind + f"{_RN('rewind')}({stmt.unit});")


def _emit_backspace(stmt: CppBackspaceStmt, lines: List[str], indent: int) -> None:
    """Emit a BACKSPACE statement."""
    ind = "    " * indent
    has_err = bool(stmt.err_label)
    has_iostat = bool(stmt.iostat_var)
    if has_err:
        # Use builder with exec() so goto can check result in caller scope
        chain = f"{_RN('backspace')}({stmt.unit})"
        if has_iostat:
            chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
            if getattr(stmt, 'iomsg_var', ""):
                chain += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + f"if (!{chain}.exec()) goto label_{stmt.err_label};")
    elif has_iostat:
        _ch = (f"{_RN('backspace')}({stmt.unit})"
               f".iostat({_render_iostat_arg(stmt.iostat_var)})")
        if stmt.iomsg_var:
            _ch += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + _ch + ";")
    else:
        lines.append(ind + f"{_RN('backspace')}({stmt.unit});")


def _emit_endfile(stmt: CppEndfileStmt, lines: List[str], indent: int) -> None:
    """Emit an ENDFILE statement."""
    ind = "    " * indent
    has_err = bool(stmt.err_label)
    has_iostat = bool(stmt.iostat_var)
    if has_err:
        chain = f"{_RN('endfile')}({stmt.unit})"
        if has_iostat:
            chain += f".iostat({_render_iostat_arg(stmt.iostat_var)})"
            if stmt.iomsg_var:
                chain += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + f"if (!{chain}.exec()) goto label_{stmt.err_label};")
    elif has_iostat:
        chain = (f"{_RN('endfile')}({stmt.unit})"
                 f".iostat({_render_iostat_arg(stmt.iostat_var)})")
        if stmt.iomsg_var:
            chain += f".iomsg({stmt.iomsg_var})"
        lines.append(ind + chain + ";")
    else:
        lines.append(ind + f"{_RN('endfile')}({stmt.unit});")


