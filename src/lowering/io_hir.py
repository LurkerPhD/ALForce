"""
HIR I/O statement lowering: HirIoStmt → CppStatement(s).

Direct HIR processing — no dict-AST bridge.  Produces CppIR nodes
with rich I/O semantics (typed specifiers, not raw strings).

Covers: WRITE, PRINT, READ, OPEN, CLOSE, INQUIRE, REWIND, BACKSPACE, ENDFILE.
"""

from __future__ import annotations
from typing import (Any, Callable, Dict, Iterator, List, Optional,
                    Tuple, Union)
import re

from src.cpp_ir.nodes import (
    CppStatement, CppExprStmt, CppWriteStmt, CppReadStmt,
    CppDefinedIoWriteStmt, CppIolengthStmt,
    CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt,
)
from src.cpp_ir.cpp_types import (
    CppNamedType, CppArrayType, CppStringType, CppType,
    is_aliased_logical_cpp_type, is_logical_cpp_type,
    is_scalar_descriptor_type,
)
from src.cpp_ir.expressions import (
    CppAsLogical, CppF2CArg, CppFunctionCall, CppLiteral, CppExpression,
    CppVariableRef, CppLambdaExpr, CppMemberAccess, CppMethodCall,
    CppBinaryOp,
)
from src.hir.nodes import (
    HirMemberAccess, HirVariable, HirArrayRef, HirFunctionCall, HirExpr,
    HirIoStmt, HirStmt, HirSubstringRef, HirLiteral,
)
from src.hir.bindings import (DEFINED_IO_WRITE_FORMATTED,
                              DEFINED_IO_READ_FORMATTED,
                              defined_io_binding, defined_io_specific)
from src.hir.owning import descriptor_element_type as _descriptor_element_type
from src.hir.proc_owner import module_proc_owner as _module_proc_owner
from src.pipeline_utils import try_int as _try_int
from src.abi.mangle import safe_ident as _safe_ident
from src.lowering.expr_hir import lower_expr, LowerContext, external_module_var_ref
from src.intrinsics import (FORTRAN_INTRINSIC_TO_C, intrinsic_module_constant_ref,
                           intrinsic_module_constant_value)
from src.intrinsics import runtime_name as _rn


# ── Fortran format string → C++ string literal conversion ─────────

def is_output_io_stmt(io_type: str) -> bool:
    """Whether *io_type* names one of the OUTPUT statements.

    Fortran spells "write to the default unit" three ways and gives them one
    meaning: ``WRITE`` (with a unit), ``PRINT`` (F2018 12.6.1), and ``TYPE``
    (12.6.2 — PRINT without a unit, lexical apart).  Every rule that asks
    "is this statement producing output?" — the implicit unit, the NAMELIST
    form, the zero-format operand — must answer for all three, so the set is
    stated ONCE here and read by each of them.  Gating on two of the three
    dropped a ``TYPE`` statement's item list entirely (measured:
    gap_dg_dec_type_print).
    """
    return io_type.upper() in ("WRITE", "PRINT", "TYPE")


def fortran_fmt_to_cpp(fmt: str) -> str:
    """Convert a Fortran format literal to a C++ string literal.

    Fortran inline format strings use single quotes (e.g. ``'(i1)'``),
    but C++ requires double quotes for string literals.  If *fmt* is
    already a C string (double-quoted), a label number, or ``*``, it is
    returned unchanged.

    Parenthesized format strings from FORMAT labels (e.g. ``(13X,'...')``)
    are wrapped in double quotes so the runtime parser receives them as
    a C string literal.

    Called once at lowering time so that CppIR stores C++-native format
    strings and the emitter has no Fortran syntax knowledge.
    """
    if not fmt or fmt == "*":
        return fmt
    if fmt.startswith('"') and fmt.endswith('"'):
        return fmt
    if fmt.startswith("'") and fmt.endswith("'"):
        inner = fmt[1:-1]
        # If inner starts with '(', it's an inline format specifier like '(I5)'.
        # Strip the Fortran single quotes and wrap in C++ double quotes.
        # If inner does NOT start with '(', it's a Hollerith literal like 'b'
        # or 'dE' — preserve the single quotes as content so the runtime
        # parses them as a FORMAT string literal and outputs the raw characters.
        if inner.startswith('('):
            inner = inner.replace("''", "'")
            inner = inner.replace("\\", "\\\\").replace('"', '\\"')
            return '"' + inner + '"'
        else:
            escaped = fmt.replace("\\", "\\\\").replace('"', '\\"')
            return '"' + escaped + '"'
    # Bare parenthesized format: wrap in double quotes (e.g. "(1H1,20A4)" → "\"(1H1,20A4)\"")
    # Must C-escape backslashes and double quotes inside the format string
    # so that e.g. ('Text with "quote" \ and \ backslashes.') becomes
    # "('Text with \"quote\" \\ and \\ backslashes.')"
    # Fortran permits trailing blanks after the closing ')' of a format
    # specifier (they are ignored by the runtime format parser), so judge
    # the parenthesized shape on the blank-stripped form while preserving
    # the original content in the emitted literal.
    if fmt.startswith("(") and fmt.rstrip().endswith(")"):
        escaped = fmt.replace("\\", "\\\\").replace('"', '\\"')
        return '"' + escaped + '"'
    # Label number: return as-is (will be looked up later)
    return fmt


# ═══════════════════════════════════════════════════════════════════
# Hollerith FORMAT conversion
# ═══════════════════════════════════════════════════════════════════

def _replace_hollerith_tokens(fmt: str) -> str:
    """Iteratively replace each ``nH<chars>`` token with just the characters."""
    result = fmt
    while True:
        m = re.search(r'(\d+)[hH]', result)
        if not m:
            break
        count = int(m.group(1))
        start = m.start()
        after_h = m.end()
        if after_h + count > len(result):
            break  # malformed, bail
        chars = result[after_h:after_h + count]
        result = result[:start] + chars + result[after_h + count:]
    return result

def _finalize_hollerith_format(result: str, original: str) -> str:
    """Strip one outer paren pair, preserve pure numbers, quote plain strings."""
    # Strip ONE outer pair of parentheses
    if result.startswith('(') and result.endswith(')'):
        inner = result[1:-1]
    else:
        inner = result

    # If the content is purely a number (from ``1H1`` → ``1``), the
    # converted form collides with a format repeat count (``(1)`` prints
    # nothing).  Keep the ORIGINAL ``nH`` form so the runtime H-format
    # parser prints the digit — the runtime is the authority for nH
    # content (铁律 0).
    if inner.lstrip('-').isdigit():
        return original

    # If there are still format edit descriptors, return as quoted string
    has_fmt = bool(re.search(r'\d+[ifedalgx]|[ifedalg]\d+', inner, re.IGNORECASE))
    if inner and not has_fmt and '/' not in inner and ',' not in inner:
        return f"'{inner}'"
    return result

def convert_hollerith_format(fmt: str) -> str:
    """Convert Hollerith format specifiers like (3HXuW) to 'XuW'.

    Iteratively replaces each ``nH<chars>`` pattern with just the
    characters.  Nested parentheses and multi-descriptor formats
    (containing commas) are left untouched — the runtime write.h
    handles those via its H-format parser.

    Returns the (possibly converted) format string.
    """
    if not fmt or not re.search(r'\d+[hH]', fmt):
        return fmt

    # Multi-descriptor format (has commas) → let runtime handle it
    if ',' in fmt:
        return fmt

    # Nested parentheses → let runtime handle it
    depth = 0
    for ch in fmt:
        if ch == '(':
            depth += 1
        elif ch == ')':
            depth -= 1
        if depth > 1:
            return fmt

    result = _replace_hollerith_tokens(fmt)
    return _finalize_hollerith_format(result, fmt)


# ═══════════════════════════════════════════════════════════════════
# Helpers
# ═══════════════════════════════════════════════════════════════════

def _cpp_var_name(name: str, ctx: Optional[LowerContext]) -> str:
    """Map a Fortran variable name to its C++ identifier.

    Reads the symbol table's ``cpp_name`` — computed upstream by
    DeclResolutionPass (safe_ident keyword / C-library collision rules) — so
    I/O operands (unit, internal file) escape identically to every other
    variable reference.  Falls back to plain lowercase when the name is not
    a known symbol (e.g. a numeric unit string like ``"6"``).
    """
    if not name:
        return name
    gs = ctx.global_symbols if ctx is not None else None
    sym = gs.get(name.lower()) if gs is not None else None
    if sym is not None:
        cpp_name: str = getattr(sym, 'cpp_name', '') or ''
        if cpp_name:
            return cpp_name
    return name.lower()


def _io_object_name(name: str, ctx: Optional[LowerContext]) -> str:
    """The C++ spelling of an I/O OBJECT designator's base name.

    The internal file of a READ/WRITE (F2018 12.6.2 / R1203) is an OBJECT, so
    the statement must name the very object its DECLARATION created — exactly
    as an assignment target or an I/O output-list item does.  That answer
    belongs to the one reference authority, ``lower_expr`` on a
    ``HirVariable`` (``expr_hir._lower_variable``), which applies the unit's
    naming rules in Fortran's resolution order: the result-variable mapping
    (``_ret_<unit>_``), own-module mangling (``F2C_ABI_MODULE``), the
    USE-imported external-module symbol, host association, and the symbol
    table's ``cpp_name`` escapes (``safe_ident`` keyword / C-library names).

    Asking the symbol table's ``cpp_name`` column INSTEAD — which
    ``_cpp_var_name`` does, and which is what this path used — is a proxy for
    that answer: it agrees on an ordinary local and differs on every name one
    of the rules above renames.  Measured on the generated code of two stems:

    * ``WRITE (s, '(a)')`` inside FUNCTION FOO whose result variable is ``s``
      emitted ``f2c::sprintf(s, "(a)")`` while the body declares only
      ``_ret_foo_`` (gap_dg_write_recursive; same for a RESULT clause —
      gap_dg_fmt_fw_d, gap_dg_pr61335).
    * a module procedure writing its own module's CHARACTER array emitted
      ``f2c::sprintf(buffer, ...)`` for an object the same body spells
      ``F2C_ABI_MODULE(y, buffer)`` (gap_dg_finalize_48, gap_dg_dtio_19).

    Both times the statement named an identifier no declaration introduces,
    while every other reference to the same object in the same body named the
    declared one.  A designator that is not a single identifier (an OPTIONAL
    dummy's inline deref, a substring/array form) keeps the historical
    spelling from ``_cpp_var_name``.
    """
    if ctx is not None and name:
        ref = lower_expr(HirVariable(name=name), ctx)
        if isinstance(ref, CppVariableRef) and ref.name.isidentifier():
            return ref.render()
    return _cpp_var_name(name, ctx)


def _render_io_input_ref(raw: Any, ctx: LowerContext) -> str:
    """Render a scalar-int-expr I/O INPUT specifier (POS=/REC=) to C++ text.

    Shapes that reach here: an empty marker (``None`` / ``""``), an INTEGER
    literal (``int``, or a ``HirLiteral`` carrying ``value``), a bare variable
    name (``str``, mapped through the symbol table), or a full HIR expression —
    an array element or a derived-type component designator ``r%ipos``.
    Reading only ``.value`` / ``str(...)`` (the old behaviour) flattened the
    designator to its base name, so ``read(pos=r%ipos)`` emitted ``pos(r)`` and
    the component name fell into the neighbouring slot.
    """
    if raw is None or raw == "":
        return ""
    if isinstance(raw, bool):
        return str(int(raw))
    if isinstance(raw, (int, float)):
        return str(int(raw))
    if isinstance(raw, str):
        return _cpp_var_name(raw, ctx)
    if hasattr(raw, 'value'):
        val = getattr(raw, 'value')
        if isinstance(val, bool):
            return str(int(val))
        if isinstance(val, (int, float)):
            return str(int(val))
    e = lower_expr(raw, ctx)
    return e.render() if e is not None else ""


def _lower_iostat_spec(value: Any, ctx: LowerContext
                       ) -> Union[str, CppExpression]:
    """Lower an IOSTAT specifier to a C++ variable name or expression.

    The AST→HIR bridge converts ``IOSTAT=ios(1)`` into a typed
    ``HirArrayRef``; scalar ``IOSTAT=ios`` remains the existing plain
    string form so the common case stays unchanged.  Every caller passes the
    statement's ``LowerContext`` — both the name and the expression path need
    it (the symbol table for ``cpp_name``; ``lower_expr`` for the array form).
    """
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return _cpp_var_name(value, ctx)
    return lower_expr(value, ctx) or ""


def _lower_iomsg_spec(value: Any, ctx: LowerContext) -> str:
    """Render an IOMSG= target to the C++ object that names it.

    IOMSG= is a default-CHARACTER variable (F2018 R1213), not an integer
    code, so the emitted chain receives the OBJECT (the runtime sink binds
    its data()/capacity()).  The name is resolved through the same reference
    authority every other I/O object uses; an expression-dict designator
    (array element / component) goes through ``lower_expr``.
    """
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        return _io_object_name(value, ctx)
    expr = lower_expr(value, ctx)
    return expr.render() if expr is not None else ""


def _intrinsic_module_constant(name: str) -> Optional[str]:
    """C++ text for a USE, INTRINSIC-module named constant, else ``None``.

    Either the constant's own VALUE (``ERROR_UNIT`` → ``"0"``) or the C++
    runtime entity that denotes it (``IEEE_QUIET_NAN`` →
    ``f2c::ieee_quiet_nan``).  That two-answer split is stated by
    ``src/intrinsics.py``'s tables — read from there rather than re-derived
    here, so this site cannot disagree with the expression lowering about
    what a given entity is.
    """
    entry = intrinsic_module_constant_value(name)
    if entry is not None:
        return entry[1]
    return intrinsic_module_constant_ref(name)


def _unit_str(unit: Any, ctx: Optional[LowerContext] = None,
              io_type: str = "") -> str:
    """Resolve I/O unit to a C++ string.

    *io_type* decides what a ``*`` unit means, and it is NOT the same for both
    directions: in the unit position ``*`` is INPUT_UNIT for an input
    statement and OUTPUT_UNIT for an output one (F2018 12.5.6.2).  Both are
    ISO_FORTRAN_ENV named constants, so this asks that authority for the value
    rather than spelling a number.  Emitting 6 for a READ sent it to stdout,
    where it read nothing: `READ(*,*) M` in the `*dmd` drivers left M at 0 and
    they stopped with "Bad dimensions" while the reference build ran the whole
    test (`ddmd.in` supplies M=10, N=5).

    ``ctx`` is Optional in the signature for the unit-literal callers
    (``*`` / numeric unit); every path that reaches ``lower_expr`` or the
    symbol-table lookups requires it and raises ``ValueError`` when it is
    absent — a call site that wants a name resolved must pass the context.
    """
    if unit is None or (isinstance(unit, str) and unit == "*"):
        # The unit was omitted entirely (`READ fmt, list` / `WRITE fmt, list`)
        # or spelled `*` — the same rule for both (F2018 12.5.6.2): input for
        # READ, output otherwise.
        _star = _intrinsic_module_constant(
            "INPUT_UNIT" if io_type.upper() == "READ" else "OUTPUT_UNIT")
        if _star is None:
            # The intrinsic tables define both constants, so a miss means the
            # authority no longer answers — fail as loudly as the sibling
            # branches below instead of emitting `None` as a C++ unit.
            from src.pipeline_utils import PipelineError
            raise PipelineError(
                "the ISO_FORTRAN_ENV preconnected unit constants are missing "
                "from the intrinsic tables — cannot resolve the '*' unit")
        return _star
    if isinstance(unit, (int, float)):
        return str(int(unit))
    if ctx is None:
        # Only the literal cases above can be resolved without a context.
        raise ValueError(
            f"unit {unit!r} requires a LowerContext to be resolved")
    from src.hir.nodes import HirExpr
    if isinstance(unit, HirExpr):
        # Expression unit (OPEN/CLOSE/REWIND/BACKSPACE/ENDFILE unit slot
        # lowered to HIR): the unit is a scalar-int-expr — array element,
        # variable or function call.  Lower through the same expression
        # authority as every other reference (symbol-table driven), never a
        # bare-name fallback that would drop the subscript.
        expr = lower_expr(unit, ctx)
        if expr is None:
            # lower_expr never returns None for a known HirExpr — a None
            # here means an expression kind that cannot be lowered.  Fail
            # loudly instead of emitting the node repr as a unit.
            from src.pipeline_utils import PipelineError
            raise PipelineError(
                f"cannot lower I/O unit expression {unit!r}")
        return expr.render()
    if hasattr(unit, 'name'):
        # USE, INTRINSIC-module constant used as the unit (error_unit,
        # output_unit, ...) — its value, per the intrinsic tables.
        c_ref = _intrinsic_module_constant(unit.name)
        if c_ref is not None:
            return c_ref
        # USE-imported external-module variable: reference its Fortran-mangled
        # linker symbol (F2C_ABI_MODULE) — same authority as expression lowering.
        ext_ref = external_module_var_ref(unit.name, ctx)
        if ext_ref is not None:
            return ext_ref.render()
        return _cpp_var_name(unit.name, ctx)
    if isinstance(unit, str):
        # Variable name as unit — resolve through the ONE reference authority,
        # not the symbol table's cpp_name column: a unit named by a bare
        # identifier is that object, and the rules that rename it (the
        # result-variable ``_ret_<unit>_`` mapping, own-module mangling,
        # host association, keyword escapes) live in ``lower_expr``.  Asking
        # cpp_name agreed on ordinary locals and disagreed on every renamed
        # one — measured: gap_dg_make_unit's contained ``result(unit_number)``
        # function counted ``_ret_get_unit_number_`` while INQUIRE/OPEN on
        # the same name still read an undeclared ``unit_number``.
        c_ref = _intrinsic_module_constant(unit)
        if c_ref is not None:
            return c_ref
        ext_ref = external_module_var_ref(unit, ctx)
        if ext_ref is not None:
            return ext_ref.render()
        return _io_object_name(unit, ctx)
    return str(unit)


def _resolve_fmt(fmt: str, fmt_label: int,
                 format_labels: Dict[int, str]) -> str:
    """Resolve a format specifier.  If a label reference, look up the format string.
    Apply Hollerith conversion when possible."""
    if fmt_label and format_labels:
        resolved = format_labels.get(fmt_label)
        if resolved:
            return convert_hollerith_format(resolved)
    raw = fmt or "*"
    if raw and raw != "*":
        # Strip the literal's outer delimiter pair before Hollerith conversion,
        # so convert_hollerith_format always operates on a clean format spec.
        # Inline format strings like '(1hb)' come from the parser WITH their
        # outer quotes; we strip them here and let fortran_fmt_to_cpp
        # re-add the C++ string delimiters.
        #
        # ONE rule for both quote characters, because the rule is about the
        # literal's OWN delimiter (F2018 7.4.4/R724): the interior with each
        # DOUBLED DELIMITER replaced by one delimiter character.  Only that
        # character doubles into an escape -- the other quote character's
        # doubling is part of the format's VALUE and stays, to be folded by
        # whoever scans a quoted literal inside the format text (the runtime
        # FORMAT parser does).  So `"(""A"")"` is the value `("A")`, while
        # `'("A""B")'` is the value `("A""B")`: folding the `"` pair of the
        # latter would rewrite the embedded literal as `"A"B"` and lose it.
        clean = raw
        for delim in ("'", '"'):
            if clean.startswith(delim) and clean.endswith(delim):
                clean = clean[1:-1].replace(delim * 2, delim)
                break
        return convert_hollerith_format(clean)
    return raw


def _char_kind_of_expr(expr: Any) -> str:
    """CHARACTER kind from the EXPRESSION's own resolved type.

    The symbol table answers every declared entity, but a FUNCTION RESULT
    variable is not among them: its slot is declared by the unit prologue
    from the unit's return type.  ``ExprTypeResolutionPass`` still records
    the type on every expression (invariant 7), so the internal-file
    question is asked of that when the name lookup is inconclusive — the
    same typed-expression authority every other consumer reads.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    t = getattr(expr, 'cpp_type', None)
    if isinstance(t, CppStringType):
        return "scalar"
    if isinstance(t, CppArrayType) and isinstance(t.element_type,
                                                  CppStringType):
        return "array"
    return ""


def _char_internal_file_is_array(internal_file: Any, iname: str,
                                 ctx: LowerContext) -> bool:
    """True when the internal-file reference denotes MORE THAN ONE element.

    F2018 12.4: a character-array internal file is a sequence of its
    elements — each element is a record — and a subscripted designator
    selects ONE of them, so that one element is the whole file.

    TWO questions, asked of two different authorities, in this order:

    1. Is the OBJECT a character array at all?  A scalar character
       variable is ONE record even when it is substring-designated:
       ``s(2:5)`` names a window of the single record, NOT a section.  The
       declaration answers this (``_char_kind_of`` for a unit symbol, the
       expression's resolved type for a function result), and a scalar
       answer is final.
    2. Given an array object, does THIS designator select more than one
       element?  That is exactly ``_is_array_designator``'s question, and
       the answer must not depend on how the reference was spelled: the
       parser cannot see a cross-unit module symbol, so ``rec(k)`` over a
       module array arrives as an ``HirFunctionCall`` carrying the
       subscript in its ARGUMENT list.  Reading ``indices`` alone answered
       "no subscripts" — i.e. the whole array — for a single element; the
       cost was a build failure in the element's own type (the array
       builder asked a ``char`` for ``capacity()``/``data()``) and, where
       it did compile, a record written into element 1 instead of the one
       named.  Measured on MYSTRAN's ``WRITE (TXT_ACCE(IROW_FILE), ...)``.
    """
    from src.lowering.expr_hir import _is_array_designator
    kind = _char_kind_of(iname, ctx)
    if kind != "array":
        # A SCALAR object is one record, whatever the substring; an
        # unknown name falls back to the expression's own resolved type,
        # which is the only authority a function result has.
        return _char_kind_of_expr(internal_file) == "array"
    return _is_array_designator(internal_file, ctx)


def _char_kind_of(name: str, ctx: LowerContext) -> str:
    """Classify a name's CHARACTER kind (for internal-I/O disambiguation).

    Returns ``"scalar"`` for a CHARACTER variable, ``"array"`` for a
    CHARACTER array, and ``""`` otherwise.  ``global_symbols`` is
    program-unit scoped, so ``get()`` resolves the variable against the
    current unit's own declaration (innermost-first).
    """
    if not name:
        return ""
    sym = ctx.global_symbols.get(name.lower())
    if sym is None:
        return ""
    cpp_type = getattr(sym, 'cpp_type', None)
    if cpp_type is None:
        return ""
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    if isinstance(cpp_type, CppStringType):
        return "scalar"
    if isinstance(cpp_type, CppArrayType) \
            and isinstance(cpp_type.element_type, CppStringType):
        return "array"
    return ""


# ═══════════════════════════════════════════════════════════════════
# Main entry point
# ═══════════════════════════════════════════════════════════════════

def _fmt_operand_is_char(stmt: HirIoStmt) -> bool:
    """Whether the FMT= expression operand is CHARACTER.

    F2018 R1209 makes FMT= a character expression, but the legacy ``nH``
    Hollerith form stores the format's characters in a NUMERIC object
    (``integer :: a(1,3); write(t, fmt=a(1,2))``), so the operand's declared
    type is what says how its text is read: a CHARACTER object states a
    length, every other type carries its characters in its own storage bytes.
    """
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CATf, CppStringType as _CSTf)
    t = getattr(getattr(stmt, 'fmt_expr', None), 'cpp_type', None)
    if isinstance(t, _CATf):
        t = t.element_type
    return isinstance(t, _CSTf)


def _fmt_operand_type(stmt: HirIoStmt) -> Any:
    """The FMT= expression operand's declared C++ type (``None`` if unset)."""
    return getattr(getattr(stmt, 'fmt_expr', None), 'cpp_type', None)


def _fmt_operand_is_array(stmt: HirIoStmt) -> bool:
    """Whether the FMT= expression operand is an ARRAY of CHARACTER.

    Such an operand states its format by CONCATENATING its elements in array
    element order (F2018 R1304 — an array of characters is a character
    expression), so it is not read through a length the way a scalar
    CHARACTER object is.  The element type decides it is a format at all
    (a NUMERIC array is the Hollerith form), and the ARRAY-ness decides which
    of the two character readings applies.
    """
    from src.cpp_ir.cpp_types import (
        CppArrayType as _CATa, CppStringType as _CSTa)
    t = _fmt_operand_type(stmt)
    return isinstance(t, _CATa) and isinstance(t.element_type, _CSTa)


def _resolve_io_fmt(stmt: HirIoStmt, fmt_raw_orig: str,
                    format_labels: Dict[int, str], ctx: LowerContext
                    ) -> Tuple[str, Optional[CppExpression], str]:
    """Resolve the FORMAT raw string, optional format expression, and C++ fmt string."""
    # Keep the original case for Hollerith string preservation; the
    # assign-targets check needs lowercase (Fortran is case-insensitive).
    fmt_raw_orig = stmt.fmt or "*"
    fmt_raw = fmt_raw_orig.lower()
    # Resolve ASSIGN-format variable to its compile-time format string
    if (fmt_raw and fmt_raw != "*" and not stmt.fmt_label and
        fmt_raw in ctx.assigned_targets):
        targets = ctx.assigned_targets[fmt_raw]
        if len(targets) == 1:
            label = next(iter(targets))
            if label in format_labels:
                fmt_raw = format_labels[label]
                stmt.fmt_label = label
    else:
        # Not an ASSIGN target — could be inline format or variable reference.
        # Format literals start with quote or paren; bare identifiers are
        # variable names and must be lowercased for C++ variable access.
        if (fmt_raw_orig and fmt_raw_orig != "*" and
            not (fmt_raw_orig.startswith("'") or
                 fmt_raw_orig.startswith('"') or
                 fmt_raw_orig.startswith("("))):
            fmt_raw = _cpp_var_name(fmt_raw_orig, ctx)
        else:
            fmt_raw = fmt_raw_orig
    # If fmt_expr is set (function-call-as-format), lower it and skip string resolution
    fmt_expr = None
    if stmt.fmt_expr is not None:
        fmt_expr = lower_expr(stmt.fmt_expr, ctx)
        fmt = ""  # fmt string is just the function name, not usable directly
    else:
        fmt = _resolve_fmt(fmt_raw, stmt.fmt_label, format_labels)
        fmt = fortran_fmt_to_cpp(fmt)  # Fortran→C++ string literal conversion
    return fmt_raw, fmt_expr, fmt

def _io_item_element_type(item: HirExpr) -> Optional[CppType]:
    """Element CppType of an I/O list item, unwrapping array items.

    An array (or array component) item carries its element type under
    ``CppArrayType``; the ``f2c::as_logical`` tag takes the whole array and
    emits one T/F field per element, so the classification predicates below
    look through it.
    """
    t = getattr(item, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        t = t.element_type
    return t


def _is_aliased_logical_item(item: HirExpr) -> bool:
    """True if an I/O list item's type is a LOGICAL kind aliasing an INTEGER.

    These are the kinds whose EXTERNAL list-directed output must be tagged
    with ``f2c::as_logical`` — see ``is_aliased_logical_cpp_type``: the
    external value path (``write_default_fp``) has ``f2c_logical`` /
    ``f2c_l8`` branches of its own, so the remaining kinds collide with
    their INTEGER storage type and need the emitter-side tag.
    """
    return is_aliased_logical_cpp_type(_io_item_element_type(item))


def _is_logical_item(item: HirExpr) -> bool:
    """True if an I/O list item's type is any Fortran LOGICAL kind.

    The INTERNAL list-directed value path (``sprintf_list_builder``) has no
    LOGICAL branch at all — every kind, LOGICAL*4 / *8 included, reaches it
    as a bare storage value — so internal output tags all of them.
    """
    return is_logical_cpp_type(_io_item_element_type(item))


def _narrow_integer_item(item: HirExpr, lowered: CppExpression
                         ) -> CppExpression:
    """Restate a NARROW INTEGER item at its declared width.

    A Fortran INTEGER(1)/(2) expression is a C++ narrow type, but C++'s
    integral PROMOTION widens it in any arithmetic (``-i1`` is an ``int``,
    ``i1 + i2`` is an ``int``), so the value handed to the I/O runtime is a
    4-byte int.  The Z/O/B edit descriptors output the value's STORED bit
    pattern, whose width is the declared one (F2018 13.7.5; gfortran prints
    ``-1_1`` under ``Z4`` as ``  FF``, ``-1_2`` under ``Z5`` as `` FFFF``),
    and the runtime selects that width from the C++ type it receives
    (``sizeof(T)`` in write.h's Z marker path).  Restating the declared width
    is therefore the lowering's job — the same widening rule the unformatted
    path applies in the opposite direction — and it reads the width from the
    item's resolved TYPE, never from the expression's spelling.
    """
    from src.cpp_ir.cpp_types import (CppFundamentalType as _CFT,
                                      is_integer_cpp_type as _is_int)
    from src.abi.names import int_cast_type_name as _icn
    t = getattr(item, 'cpp_type', None)
    if not _is_int(t):
        return lowered
    # The width is the type's own SIZE (bytes), the structured fact the type
    # carries — never a comparison against a rendered type name.  Only the
    # kinds NARROWER than C++'s promoted int need the restatement; a 4-byte
    # (or wider) value already arrives at its declared width.
    width = getattr(t, 'size', 0) or 0
    if width not in (1, 2):
        return lowered
    return CppFunctionCall(name=_icn(width), args=[lowered], is_intrinsic=True)


def _lower_io_items(io_type: str, io_items: List[Optional[HirExpr]],
                    ctx: LowerContext,
                    is_formatted: bool = True,
                    logical_tag: Optional[Callable[[HirExpr], bool]] = None
                    ) -> List[CppExpression]:
    """Lower I/O list items; READ context captures implied-DO lambdas by reference.

    Formatted / list-directed items that are derived-type expressions are
    expanded component-by-component first (Fortran derived-type I/O, see
    ``_expand_derived_type_item``) so each component consumes its own data
    edit descriptor — the runtime has no Fortran knowledge of which fields
    a ``struct`` carries.

    ``logical_tag`` → predicate selecting the LOGICAL items to wrap in
    ``f2c::as_logical`` (src/runtime/write.h), so list-directed output
    spells " T"/" F" instead of the item's storage value.  Which items need
    it depends on the value path the target selects — see ``lower_io``.

    ``io_items`` is ``HirIoStmt.io_list``'s declared shape — an item slot may
    be None when its subtree failed to convert, and is skipped.
    """
    # ── Build item expressions ──
    # READ context: implied-DO lambdas must capture by reference so that
    # values are read INTO the original array elements.
    #
    # I/O-LIST context: an implied-DO whose item is the bare loop variable
    # (``(i, i=1,n)``) shares that variable with the enclosing scope here —
    # both reference compilers leave it at the terminating value after the
    # statement (measured: ``i = 10; write(*,*) (i, i=1,3)`` leaves i == 4,
    # ifort 2021.4 and gfortran agree).  Outside an I/O list the counter is
    # local to the construct instead (the same two compilers leave i == 10
    # for every array-constructor spelling of the same implied-DO), which is
    # what the flag tells ``expr_hir._lower_implied_do``.
    ctx.in_io_list = True
    if io_type == "READ":
        ctx.is_read_context = True
    item_exprs: List[CppExpression] = []
    for item in io_items:
        if item is None:
            continue
        for sub in _expand_derived_type_item(item, ctx, is_formatted):
            # An ARRAY of a derived type is expanded component-wise too
            # (F2018 12.6.4.8: each element contributes its components, in
            # element order).  ``_expand_derived_type_item`` cannot state
            # that for a CARRIER it cannot subscript — an array-valued
            # function result, a section — so the component walk is spelled
            # here as the runtime's ``part_ref_rows`` group over the whole
            # array, which is the same view family a whole-array part
            # reference emits.  The runtime has no Fortran knowledge of a
            # struct's fields, which is why this must happen here.
            #
            # ONE group, not one view per component: the elements are the
            # OUTER walk (F2018 12.6.4.8 — "in element order"), so emitting
            # a separate view per component made the write path visit the
            # array once per component, i.e. component-major (measured:
            # gap_dg_array_memcpy_5's ``print *, a`` gave ``0 0 uvwxyz``
            # where gfortran gives ``0 uvw 0 xyz``).
            _paths = _derived_array_component_paths(sub, ctx) \
                if is_formatted else None
            if _paths:
                _arr = lower_expr(sub, ctx)
                if _arr is not None:
                    item_exprs.append(_part_ref_row_group(_arr, _paths))
                    continue
            e = lower_expr(sub, ctx)
            if e is not None:
                if is_output_io_stmt(io_type):
                    e = _narrow_integer_item(sub, e)
                if logical_tag is not None and logical_tag(sub):
                    e = CppAsLogical(inner=e)
                item_exprs.append(e)
    if io_type == "READ":
        ctx.is_read_context = False
    ctx.in_io_list = False
    return item_exprs


# ── Derived-type I/O list item expansion ────────────────────────────

# Expression forms that are valid member-access carriers in C++: a derived
# type written through one of these expands to ``obj.member`` accesses.
# Composite forms (HirImpliedDo → ``f2c::ido`` lambda, HirArrayConstructor,
# HirSubstringRef) are NOT carriers — a member access cannot attach to their
# lowered shape, so they stay single items (their element-level expansion is
# a separate concern from derived-type I/O item expansion).
_OBJECT_EXPR_TYPES = (HirVariable, HirArrayRef, HirMemberAccess,
                      HirFunctionCall)


def _derived_type_components(expr: HirExpr, ctx: LowerContext
                             ) -> Optional[List[Tuple[Tuple[str, ...],
                                                     CppType, list]]]:
    """Return ``(member_path, CppType, extents)`` in declaration order if
    *expr* is a derived-type expression; ``None`` otherwise.

    The component layout authority is the lowering context's struct tables
    (built by ``LowerToCppIRPass`` from ``ctx.struct_defs``):
    ``struct_types`` gives declaration order (each entry a
    ``(component_name, declared_default)`` pair) and, in its ``layout``, how
    those components are grouped in the generated C++ struct;
    ``struct_members`` gives each member's CppType and C-array extents.
    Never re-derive the layout from the HIR.

    The path is a TUPLE because an EXTENDS parent's components are not
    members of the child type: F2018 7.5.1 makes a child object CONTAIN a
    parent component, which the emitter spells as a member named after the
    parent type, so ``comp2``'s inherited ``i`` is reached as
    ``comp2.parent.i`` — reading it as a direct member of the child found
    nothing and the component silently vanished from a derived-type I/O list
    (measured: gap_dg_defined_assignment_8 printed only the child's own
    ``aa`` where gfortran printed ``i`` and ``aa``).
    """
    t = getattr(expr, 'cpp_type', None)
    # A POINTER/ALLOCATABLE derived-type entity is a DESCRIPTOR whose
    # ``element_type`` is the declared type — the object it designates.  The
    # components a derived-type I/O item contributes are the DECLARED type's
    # (F2018 12.6.4.8, which says nothing about the attribute), so the
    # descriptor is unwrapped with the one predicate that says where a
    # wrapper's member chain continues (``hir.owning.descriptor_element_type``)
    # rather than being left whole.
    #
    # Leaving it whole made the member a single ``add("g", g)`` of a
    # ``class_desc<t>`` / ``ptr_array<t>``, which the runtime's builders
    # cannot take at all — the namelist group of
    # ``type(t), pointer :: i`` or ``type(t), allocatable :: g`` failed to
    # compile ("no matching function for call to add(const char*, const
    # f2c::class_desc<t>&)"), where an intrinsic-typed wrapper is merely
    # written whole (measured: gap_dg_namelist_69).
    t = _descriptor_element_type(t) if t is not None else None
    if not isinstance(t, CppNamedType) or not t.name:
        return None
    return _components_of_type(t.name, ctx)


def _components_of_type(type_name: str, ctx: LowerContext
                        ) -> Optional[List[Tuple[Tuple[str, ...],
                                                 CppType, list]]]:
    """``_derived_type_components``' answer for a named type.

    Split out because an I/O list item can be an ARRAY of a derived type
    whose own ``cpp_type`` is the container, not the element — the
    component layout it needs is the ELEMENT type's.
    """
    sm = (ctx.struct_members or {}).get(type_name.lower())
    if not sm:
        return None
    order = (ctx.struct_types or {}).get(type_name.lower())
    if not order:
        return None
    comps: List[Tuple[Tuple[str, ...], CppType, list]] = []

    def collect(nodes: Any, table: Dict[str, Any],
                prefix: Tuple[str, ...]) -> None:
        for node in nodes:
            if node[0] == "group":
                _pname = str(node[1]).lower()
                collect(node[2],
                        (ctx.struct_members or {}).get(_pname) or {},
                        prefix + (_pname,))
                continue
            info = table.get(node[1])
            if info is None:
                continue
            comps.append((prefix + (node[1],), info[0],
                          list(info[1]) if info[1] else []))

    layout = getattr(order, 'layout', None)
    if layout:
        collect(layout, sm, ())
    else:
        for mname, _declared_default in order:
            info = sm.get(mname)
            if info is None:
                continue
            comps.append(((mname,), info[0], list(info[1]) if info[1] else []))
    return comps or None


def _derived_array_bundle(ref: HirExpr, name: str,
                          ctx: LowerContext) -> Optional[CppExpression]:
    """``f2c::nml_rows(<array>, f2c::nml_member_of("<c>", <accessor>), ...)``
    — an ARRAY of a derived type as one namelist object, or ``None``.

    A group member of that shape contributes every element's components under
    each element's own designator (F2018 12.6.4.8), and the ELEMENT COUNT is
    the array's fact: an ALLOCATABLE's, a POINTER's, a dummy's.  Enumerating
    the elements here required a constant shape, so every other shape reached
    the builder as a whole object — a value the builder cannot represent and
    refuses (measured: gap_dg_namelist_69).  Handing over the array plus one
    named accessor per LEAF component lets the container enumerate; the
    component names, which are the declaration's fact, stay here.

    ``None`` when the member is not an array of a derived type, so the caller
    keeps its ordinary path.
    """
    t = getattr(ref, 'cpp_type', None)
    if t is None:
        return None
    # A POINTER/ALLOCATABLE array is a CONTAINER of the derived type, not a
    # descriptor around one object: its elements are the declared type's.
    elem = None
    if isinstance(t, CppArrayType):
        elem = t.element_type
    elif getattr(t, 'kind', '') == 'ptr_array':
        elem = getattr(t, 'element_type', None)
    if not isinstance(elem, CppNamedType) or not _is_struct_cpp_type(elem, ctx):
        return None
    members = _nml_member_tree(elem.name, ctx)
    if not members:
        return None
    base = lower_expr(ref, ctx)
    if base is None:
        return None
    return CppFunctionCall(name=_rn("NML_ROWS"),
                           args=[base] + [_nml_member_node(n)
                                          for n in members],
                           is_intrinsic=True)


def _nml_member_node(node: Any) -> CppExpression:
    """One entry of ``_nml_member_tree`` as the runtime's member node."""
    path, _mtype, subs = node
    args: List[CppExpression] = [
        CppLiteral(value=f'"{'%'.join(path)}"'), _part_accessor(path)]
    args.extend(_nml_member_node(sub) for sub in subs)
    return CppFunctionCall(name=_rn("NML_MEMBER_OF"), args=args,
                           is_intrinsic=True)


# One entry of a member tree: ``(path, type, subs)``.  *subs* is empty for a
# LEAF — a component the namelist builder has an ``add`` for — and the nested
# member list for a component that is itself a derived type.
NmlMemberNode = Tuple[Tuple[str, ...], Any, List[Any]]


def _nml_member_tree(type_name: str, ctx: LowerContext
                     ) -> List[NmlMemberNode]:
    """The component tree of a derived type, for a namelist group member.

    F2018 12.6.4.8: a derived-type group member contributes its COMPONENTS,
    recursively, and an array component contributes every element's
    components under that element's own designator (``x(2)%m(1)%ch(2)``).
    The tree states exactly that shape, so the runtime can walk it with the
    containers' own extents.

    A component that is a SCALAR derived type is folded into its children's
    paths (``parent%i``) — its designator part is just the member name, and
    the accessor chain reaches the leaf in one expression.

    An ARRAY of a derived type is a NODE of its own, because its walk is a
    loop the lowering cannot unroll: the extent belongs to the container.
    Stating it as a leaf was the earlier answer and it is not a value a
    namelist builder has an ``add`` for, so the group failed to build
    (measured: gap_dg_namelist_15's ``type(mt) :: m(2)`` inside ``type(bt)``).
    """
    comps = _components_of_type(type_name, ctx)
    if not comps:
        return []
    out: List[NmlMemberNode] = []
    for path, mtype, _ext in comps:
        _elem_type = (mtype.element_type
                      if isinstance(mtype, CppArrayType) else mtype)
        if (isinstance(_elem_type, CppNamedType)
                and _is_struct_cpp_type(_elem_type, ctx)):
            if isinstance(mtype, CppArrayType):
                out.append((path, mtype,
                            _nml_member_tree(_elem_type.name, ctx)))
                continue
            for sub_path, sub_type, sub_subs in _nml_member_tree(
                    _elem_type.name, ctx):
                out.append((path + sub_path, sub_type, sub_subs))
            continue
        out.append((path, mtype, []))
    return out


def _derived_array_component_paths(item: HirExpr, ctx: LowerContext
                                   ) -> Optional[List[Tuple[str, ...]]]:
    """Component paths of an ARRAY of a derived type, or ``None``.

    The rule is ``_expand_derived_type_item``'s, applied to the array's
    ELEMENT type: an array of a derived type contributes every element's
    components, in element order (F2018 12.6.4.8).  Answering the paths
    (rather than spelled member accesses) lets the caller emit the runtime's
    ``part_ref`` view over the whole array, which is the one form that works
    when the array is not a nameable designator — an array-valued function
    result or a section.

    An intrinsic-element array answers ``None``: it is one item already.
    """
    t = getattr(item, 'cpp_type', None)
    t = _descriptor_element_type(t) if t is not None else None
    if not isinstance(t, CppArrayType):
        return None
    elem = t.element_type
    if not _is_struct_cpp_type(elem, ctx):
        return None
    if not isinstance(elem, CppNamedType):
        return None
    comps = _components_of_type(elem.name, ctx)
    if comps is None:
        return None
    return [path for path, _mtype, _ext in comps]


def _part_ref_component(arr: CppExpression,
                        path: Tuple[str, ...]) -> CppExpression:
    """``f2c::part_ref(arr, [](auto& _e) { return _e.<path>; })``."""
    return CppFunctionCall(
        name=_rn("PART_REF"),
        args=[arr, _part_accessor(path)],
        is_intrinsic=True)


def _part_ref_row_group(arr: CppExpression,
                        paths: List[Tuple[str, ...]]) -> CppExpression:
    """``f2c::part_ref_rows_of(arr, <accessor>, <accessor>, ...)``.

    ONE item whose walk is PER ELEMENT over every accessor — what a
    derived-type array's I/O list contribution requires (F2018 12.6.4.8:
    each element's components, in element order).  See ``part_ref_rows`` in
    part_ref.h for why per-component views cannot state that.
    """
    return CppFunctionCall(
        name=_rn("PART_REF_ROWS"),
        args=[arr] + [_part_accessor(path) for path in paths],
        is_intrinsic=True)


def _part_accessor(path: Tuple[str, ...]) -> CppExpression:
    """``[](auto& _e) -> auto& { return _e.<path>; }`` — one component.

    The accessor is a CHAIN of member accesses rooted at the lambda
    parameter; each link takes the previous NODE as its target.  Wrapping it
    in a ``CppLiteral`` again rendered the node's own repr, so a path of two
    or more links emitted ``CppMemberAccess(target=CppLiteral(...),
    member='a').b`` — an expression the C++ compiler cannot parse (measured:
    gap_dg_dtio_7's inherited component of an array of an extension type).
    """
    body: CppExpression = CppLiteral(value="_e")
    for mname in path:
        body = CppMemberAccess(target=body, member=_safe_ident(mname))
    return CppLambdaExpr(capture="&", params=["auto& _e"], body=body,
                         return_type="auto&")


def _component_access(item: HirExpr, path: Tuple[str, ...],
                      cpp_type: CppType) -> HirMemberAccess:
    """The member access *path* names, rooted at *item*.

    A base that is a DESCRIPTOR (``class_desc<t>`` / ``scalar_ptr<t>`` /
    ``ptr_array<t>`` / the native mirror) reaches its components THROUGH the
    descriptor, on the object it designates — so the FIRST link carries
    ``via_pointer``.  That is the same fact ``ExprTypeResolutionPass``
    records for a reference it types (``_note_descriptor_reach``), stated
    here for the links this module SYNTHESIZES: the HIR it builds was never
    walked by the typer, and without the flag the emitted spelling was
    ``g.c1`` against a ``scalar_ptr<t>``, which has no such member
    (measured: gap_dg_namelist_69's ``type(t), pointer :: i``).  C++ looks a
    member up in the wrapper's own type before any conversion, so the
    ``->`` is not optional.
    """
    from src.cpp_ir.cpp_types import is_scalar_ptr_like, \
        is_ptr_array_descriptor_type, is_native_array_descriptor_type
    _base = getattr(item, 'cpp_type', None)
    # A ``ptr_array<t>`` is an ARRAY of the derived type, not a pointer to one
    # value: reaching a component of it means reaching an ELEMENT first, which
    # its own ``operator()`` spells and its ``operator->`` does not exist for
    # (measured: gap_dg_namelist_69's ``type(t), pointer :: x11(:)``, whose
    # group member emitted ``x11->c1`` — "base operand of '->' has non-pointer
    # type 'f2c::ptr_array<t>'").  The per-element expansion is the caller's
    # job (``_lower_namelist_items``); a component access built OVER an
    # element is the plain case, so the flag is not set for this container.
    _through = (is_scalar_ptr_like(_base)
                or is_native_array_descriptor_type(_base))
    node: HirExpr = item
    last = len(path) - 1
    for i, mname in enumerate(path):
        node = HirMemberAccess(target=node, member=mname,
                               cpp_type=cpp_type if i == last else None,
                               via_pointer=bool(_through and i == 0))
    assert isinstance(node, HirMemberAccess)
    return node


def _const_extent_ints(extents: list) -> Optional[List[int]]:
    """The extents as integers, or ``None`` when any is not a constant.

    Only a constant extent lets the caller ENUMERATE an array's elements,
    which is what expanding an array of a derived type requires.  A
    run-time extent has no such enumeration, and its caller keeps the
    object whole rather than guessing a count (invariant 8).
    """
    out: List[int] = []
    for e in extents or []:
        s = str(e).strip()
        if not re.fullmatch(r"\d+", s):
            return None
        out.append(int(s))
    return out or None


def _is_struct_cpp_type(t: Any, ctx: LowerContext) -> bool:
    """Whether *t* names a derived type this build has a component layout for."""
    return (isinstance(t, CppNamedType) and bool(t.name)
            and bool((ctx.struct_members or {}).get(t.name.lower())))


def _expand_derived_type_item(item: HirExpr, ctx: LowerContext,
                              is_formatted: bool) -> List[HirExpr]:
    """Expand a derived-type I/O list item into its component sequence.

    Fortran semantics (F2018 12.6.4.8 "Derived-type input/output"): in
    formatted / list-directed I/O a derived-type item without defined I/O
    is transferred component by component, each component consuming one
    data edit descriptor; nested derived-type components expand
    recursively.  An array of an INTRINSIC type stays a single item — the
    runtime's array path already consumes one descriptor per element.  An
    array whose ELEMENT is a DERIVED type is expanded per element, which is
    the same rule one level down: its elements are derived-type objects, so
    each of them contributes its own components (and its own designator,
    ``d(1)%k%j`` — F2018 12.6.4.8).  Enumeration needs constant extents;
    a run-time extent keeps the object whole.
    """
    if not is_formatted:
        return [item]
    # Only member-access carriers can be expanded; other expression forms
    # (implied-DO, array constructor, ...) stay single items.
    if not isinstance(item, _OBJECT_EXPR_TYPES):
        return [item]
    comps = _derived_type_components(item, ctx)
    if comps is None:
        return [item]
    expanded: List[HirExpr] = []
    for path, mtype, extents in comps:
        _elem_type = (mtype.element_type
                      if isinstance(mtype, CppArrayType) else mtype)
        _is_array = bool(extents) or isinstance(mtype, CppArrayType)
        if _is_array and not _is_struct_cpp_type(_elem_type, ctx):
            # Intrinsic-element array component: one item — the runtime
            # iterates its elements, one descriptor per element.
            expanded.append(_component_access(item, path, mtype))
            continue
        if _is_array:
            # Array of a DERIVED type: one item per ELEMENT, each expanded
            # like any other derived-type object.  The element type's own
            # rank is 0, so the recursion terminates.
            _dims = _const_extent_ints(extents or getattr(mtype, 'extents', []))
            if _dims is None:
                expanded.append(_component_access(item, path, mtype))
                continue
            for _idx in sorted(
                    _iter_extent_indices(_dims),
                    key=lambda ix: tuple(ix)):
                child = _component_access(item, path, _elem_type)
                child.indices = [HirLiteral(value=i, lit_type="INTEGER")
                                 for i in _idx]
                child.has_subscript = True
                sub = _expand_derived_type_item(child, ctx, is_formatted)
                if sub == [child] and _derived_type_components(child, ctx):
                    continue
                expanded.extend(sub)
            continue
        child = _component_access(item, path, mtype)
        if _derived_type_components(child, ctx) is None:
            expanded.append(child)
        else:
            # Nested derived-type component: recurse.
            expanded.extend(_expand_derived_type_item(child, ctx,
                                                      is_formatted))
    return expanded


def _iter_extent_indices(dims: List[int]) -> Iterator[Tuple[int, ...]]:
    """Every 1-based subscript tuple of a constant-shape array."""
    if not dims:
        yield ()
        return
    for _sub in _iter_extent_indices(dims[1:]):
        for _i in range(1, dims[0] + 1):
            yield (_i,) + _sub


def _namelist_designator(item: HirExpr) -> str:
    """The designator a NAMELIST group's data lines use for *item*.

    A group member is named by its own designator, and a derived-type
    member by its parent's designator followed by the component name — the
    deck writes ``A%A`` for component ``a`` of group member ``a`` (F2018
    12.6.4.8, "Derived-type input/output"), and gfortran's own output
    spells it the same way.  This is the name the runtime's builder is
    KEYED BY (``add(name, value)``), so it must be the Fortran designator —
    never the C++ spelling, which is what the value expression carries.
    """
    if isinstance(item, HirMemberAccess):
        # Every construction site sets ``target`` (ast_to_hir builds it from a
        # parses designator); the field is Optional only because the dataclass
        # defaults it.  Asserting rather than defaulting is invariant 8: an
        # unresolved member access must fail loudly, never lower to a name-less
        # designator that the runtime would silently key on "".
        assert item.target is not None, "a member access without a target"
        _subs = ""
        if item.indices:
            _parts = [str(i.value) if isinstance(i, HirLiteral) else None
                      for i in item.indices]
            if all(p is not None for p in _parts):
                _subs = "(" + ",".join(str(p) for p in _parts) + ")"
        return _namelist_designator(item.target) + "%" + item.member + _subs
    if isinstance(item, HirArrayRef):
        # An ELEMENT of an array of a derived type is a designator in its own
        # right: the group's data lines name `tracer(1)%sname`, so the
        # subscript is part of the key the runtime matches on.
        _parts = [str(i.value) if isinstance(i, HirLiteral) else None
                  for i in item.indices]
        if item.indices and all(p is not None for p in _parts):
            return (f"{getattr(item, 'name', '') or ''}"
                    f"({','.join(str(p) for p in _parts)})")
    return getattr(item, 'name', '') or ''


def _lower_namelist_items(names: List[str], ctx: LowerContext
                          ) -> List[Tuple[str, CppExpression]]:
    """Lower a NAMELIST group's member list to ``(designator, value)`` pairs.

    A group's members are transferred component by component exactly like
    every other I/O list item (``_expand_derived_type_item``), because a
    derived-type member contributes its COMPONENTS to the group, not the
    whole object: gfortran's group for ``namelist /nl/ a`` with
    ``type(foo) :: a`` is named ``a%a``/``a%b``, and the only way a
    component can be reached is its own expression.  Emitting the whole
    object instead is what produced ``add("a", a)`` — a call the runtime's
    scalar builders cannot resolve for a ``struct``.

    Each member's type comes from the symbol table, the authority every
    other name reference resolves through (rule #8), so the expansion needs
    no separate walk here: ``_derived_type_components`` reads the same
    struct tables.

    ``names`` is the group's member list as ``NamelistResolvePass`` recorded
    it (Fortran names, in declaration order).
    """
    out: List[Tuple[str, CppExpression]] = []
    for name in names:
        if not name:
            continue
        ref = HirVariable(name=name)
        sym = ctx.global_symbols.get(name.lower()) if ctx.global_symbols else None
        ref.cpp_type = getattr(sym, 'cpp_type', None)
        # A group member that is an ARRAY of a derived type is the same rule
        # one element down: each element is a derived-type object and
        # contributes its components under its own designator
        # (``tracer(1)%sname`` — F2018 12.6.4.8).
        #
        # WHICH elements there are, though, is the container's fact, not this
        # lowerer's.  Enumerating here only worked for a shape written as
        # integer literals; an ALLOCATABLE, a POINTER, an assumed-shape dummy
        # and an explicit-shape dummy whose bound is a variable all state
        # their extent at run time, and for those this function fell through
        # to the object form — one ``add(name, <container>)``, which the
        # builders refuse because a namelist knows only intrinsic values
        # (measured: gap_dg_namelist_69, whose ``type(t), pointer :: j(:)``
        # and ``type(t), allocatable :: h(:)`` failed to build, as did the
        # assumed-shape ``x9`` and the variable-bound ``x12``).
        #
        # So the member is handed to the builder as ONE bundled object
        # (``f2c::nml_rows``): the array plus one named accessor per leaf
        # component.  The builder walks the elements with the container's own
        # ``size()``/``extent()``/``lbound()``, so every shape form takes the
        # same path, and the designators come out exactly as the constant
        # case used to spell them.  The COMPONENT list stays here: component
        # names are the declaration's fact and the runtime does not speak
        # about Fortran declarations.
        _bundle = _derived_array_bundle(ref, name, ctx)
        if _bundle is not None:
            out.append((name, _bundle))
            continue
        for sub in _expand_derived_type_item(ref, ctx, True):
            expr = lower_expr(sub, ctx)
            if expr is not None:
                out.append((_namelist_designator(sub), expr))
    return out


def _resolve_internal_substring_bounds(internal_file: HirExpr,
                                       ctx: LowerContext
                                       ) -> Tuple[Optional[CppExpression], Optional[CppExpression], bool]:
    """Extract substring bounds from an internal-file HirSubstringRef.

    Returns ``(substring_lo, substring_hi, has_substring)``.  Bounds are
    lowered through ``lower_expr`` — the same expression authority as every
    other HIR expression — so arithmetic bounds (``BUF(I+1:J+2)``) render
    correctly instead of being dropped or leaking their HIR repr.

    ``internal_file`` is an ``Any``-typed HIR slot (``HirIoStmt.internal_file``
    is a ``HirVariable`` or ``HirSubstringRef`` depending on the source form),
    so the ``start``/``end`` attributes exist only for the substring node.
    ``has_substring`` therefore states exactly "this is the substring node"
    (the old ``hasattr`` pair tested the class, not the bound values).
    """
    substring_lo = None
    substring_hi = None
    if isinstance(internal_file, HirSubstringRef):
        has_substring = True
        lo_node = internal_file.start
        hi_node = internal_file.end
        if lo_node is not None and hi_node is not None:
            lo_expr = lower_expr(lo_node, ctx)
            hi_expr = lower_expr(hi_node, ctx)
            if lo_expr is not None and hi_expr is not None:
                substring_lo = lo_expr
                substring_hi = hi_expr
    else:
        has_substring = False
    return substring_lo, substring_hi, has_substring

def _resolve_internal_file_indexed(iname: str, internal_file: HirExpr,
                                   ctx: LowerContext,
                                   substring_lo: Optional[CppExpression],
                                   substring_hi: Optional[CppExpression],
                                   has_substring: bool
                                   ) -> Tuple[str, Optional[Union[int, CppExpression]], Optional[Union[int, CppExpression]]]:
    """Resolve an internal file with array indices or substring ranges."""
    internal_file_str = ""
    internal_file_lo: Optional[Union[int, CppExpression]] = None
    internal_file_hi: Optional[Union[int, CppExpression]] = None
    indices = getattr(internal_file, 'indices', None) or []
    # Check if indices[0] is old-style substring range tuple
    is_old_substr = (indices and len(indices) == 1
                     and isinstance(indices[0], (list, tuple))
                     and len(indices[0]) == 2)
    if is_old_substr and not has_substring:
        # Old-style substring: buf(lo:hi)
        lo_hir, hi_hir = indices[0]
        if hasattr(lo_hir, 'value') and hasattr(hi_hir, 'value'):
            internal_file_lo = int(lo_hir.value)
            internal_file_hi = int(hi_hir.value)
            internal_file_str = _io_object_name(iname, ctx)
        else:
            lo_name = lo_hir.get('name', '') if isinstance(lo_hir, dict) else getattr(lo_hir, 'name', '')
            hi_name = hi_hir.get('name', '') if isinstance(hi_hir, dict) else getattr(hi_hir, 'name', '')
            if lo_name and hi_name:
                internal_file_lo = CppVariableRef(name=_cpp_var_name(lo_name, ctx))
                internal_file_hi = CppVariableRef(name=_cpp_var_name(hi_name, ctx))
                internal_file_str = _io_object_name(iname, ctx)
            else:
                internal_file_str = _io_object_name(iname, ctx)
    elif indices and len(indices) > 0:
        # Array element access.  The target comes from the EXPRESSION
        # authority, which is what knows how the element is spelled: a local
        # array is ``loc_(k)``, while a USE-imported module array's element is
        # ``F2C_ABI_MODULE(m, rec)(k)`` — the mangled symbol its declaration
        # made.  Re-deriving the name here from the subscripts produced the
        # right local spelling and, for a cross-unit symbol, either the
        # unmangled name or — when the subscripts were recorded in the call
        # node's argument list rather than in ``indices`` — a lost subscript.
        # Only a SUBSTRING-designated element keeps the hand-built form: its
        # target must stay the plain object while ``lo``/``hi`` travel
        # separately to ``sprintf``, which owns the window.
        if substring_lo is not None:
            idx_strs = []
            for idx in indices:
                idx_expr = lower_expr(idx, ctx)
                if idx_expr is None:
                    from src.pipeline_utils import PipelineError
                    raise PipelineError(
                        f"cannot lower internal-file array index: {idx!r}")
                idx_strs.append(idx_expr.render())
            internal_file_str = \
                f"{_io_object_name(iname, ctx)}({', '.join(idx_strs)})"
            internal_file_lo = substring_lo
            internal_file_hi = substring_hi
        else:
            elem_expr = lower_expr(internal_file, ctx)
            if elem_expr is None:
                from src.pipeline_utils import PipelineError
                raise PipelineError(
                    f"cannot lower internal-file array element {iname!r}")
            internal_file_str = elem_expr.render()
    elif substring_lo is not None:
        # Simple variable with substring range
        internal_file_str = _io_object_name(iname, ctx)
        internal_file_lo = substring_lo
        internal_file_hi = substring_hi
    elif _char_kind_of(iname, ctx) == "array":
        # A declared ARRAY that the predicate judged NOT to denote more than
        # one element, so this is ONE element — selected by a spelling whose
        # subscripts are not in ``indices`` (the parser records a cross-unit
        # module array's subscript in the CALL node's argument list, so
        # ``rec(k)`` over a module array lands here with ``indices`` empty).
        # A WHOLE array never reaches this branch: it is an array designator,
        # so ``_resolve_internal_file`` routes it to the array builder where
        # its records are its elements.  The element is spelled by the
        # expression authority, which is what knows a local is ``loc_(k)``
        # and a USE-imported one is ``F2C_ABI_MODULE(m, rec)(k)``.  Writing
        # element ``1`` here put the record in the wrong storage and still
        # compiled — a silent wrong answer, measured on MYSTRAN's
        # ``WRITE (TXT_ACCE(IROW_FILE), ...)``.
        elem_expr = lower_expr(internal_file, ctx)
        if elem_expr is None:
            from src.pipeline_utils import PipelineError
            raise PipelineError(
                f"cannot lower internal-file array element {iname!r}")
        internal_file_str = elem_expr.render()
    else:
        internal_file_str = _io_object_name(iname, ctx)
    return internal_file_str, internal_file_lo, internal_file_hi

def _resolve_internal_file(stmt: HirIoStmt, ctx: LowerContext
                           ) -> Tuple[str, Optional[Union[int, CppExpression]], Optional[Union[int, CppExpression]], str, bool]:
    """Resolve an internal-file unit into ``(file_str, lo, hi, unit, array)``.

    ``array`` is True when the internal file is a CHARACTER ARRAY (or a
    section of one).  Such a file's RECORDS are its elements, in array
    element order (F2018 12.6.2.2) — a different transfer than one record
    written into a scalar, so the emitter must stream records across the
    elements rather than treat the object as one record.

    Returns ``(internal_file_str, internal_file_lo, internal_file_hi,
    unit_override)``.  ``unit_override`` is the C++ expression to use as the
    external I/O unit when the "internal file" slot actually holds a
    non-CHARACTER expression — the parser records any leading parenthesized
    expression in ``internal_file`` while ``stmt.unit`` carries only the bare
    array name (``WRITE(OUNT(I),900)`` → unit ``"OUNT"``).  The unit is a
    file-unit-number, a scalar-int-expr (F2018 R1201/R1202): array element
    (HirArrayRef), module-array element disguised as a call (HirFunctionCall
    — the parser cannot see cross-unit module symbols), a plain integer
    variable, or any other expression.  It is empty for true CHARACTER
    internal files and scalar-unit statements.
    """
    # ── Internal file detection ──
    internal_file = stmt.internal_file
    if internal_file is None and isinstance(stmt.unit, str) and stmt.unit \
            and stmt.io_type.upper() in ("READ", "WRITE"):
        # F2018 R1201/R1202/R1203: the io-unit of a READ/WRITE is an INTERNAL
        # FILE exactly when it is a character variable (R1203), and the two
        # spellings
        # ``WRITE(u,fmt)`` and ``WRITE(UNIT=u,FMT=fmt)`` are the same
        # statement.  The parser fills the ``internal_file`` slot with the
        # unit EXPRESSION only for the positional spelling (a leading
        # parenthesized expression); a bare ``UNIT=`` name arrives here as a
        # plain string in ``stmt.unit``, whatever its type.  Whether the unit
        # is an internal file is a TYPE question, and the symbol table is its
        # authority — the same query the two branches below already make, so
        # this reclassifies nothing that is not a character variable: an
        # integer unit falls through to the external-file path unchanged.
        if _char_kind_of(stmt.unit, ctx):
            internal_file = stmt.unit
    internal_file_str = ""
    internal_file_lo = None
    internal_file_hi = None
    unit_override = ""
    unit_is_array = False
    if internal_file is not None:
        # A MEMBER-CHAIN designator (``d%date(1:4)``, F2018 R1203 through a
        # component) names an object the bare name does not: ``d%date`` is a
        # component of EVERY element when ``d`` is an array (a part reference,
        # 9.7.2), and the substring range applies to each.  The expression
        # authority already spells every such shape (member access, part
        # reference, substring window), so it decides — reading ``name``
        # alone emitted the component name as a free identifier
        # (measured: gap_dg_arrayio_11's ``d%date(1:4)`` became ``date_``).
        if isinstance(internal_file, HirSubstringRef) \
                and internal_file.target is not None:
            # A PART REFERENCE (F2018 9.7.2 — ``d%date`` with ``type(t) ::
            # d(3)``, optionally substring-designated) denotes an ARRAY, so
            # its records are its elements and the array builder takes it.
            # The test is the one every part-reference decision uses.
            from src.lowering.expr_hir import (
                _is_array_designator as _iad, _elem_substr_section_expr,
                _part_ref_view)
            from src.intrinsics import runtime_name as _rn2
            _is_arr = _iad(internal_file.target, ctx)
            _mref: Optional[CppExpression] = None
            if _is_arr and (internal_file.start is not None
                            or internal_file.end is not None):
                # A WRITE must land in the elements, so the target is the
                # WRITE-THROUGH view of the same designator — the read-side
                # helper materializes a copy (``elem_substr`` returns an
                # owning array), which would swallow every character.
                _sec = _part_ref_view(internal_file, ctx)
                _lo = (lower_expr(internal_file.start, ctx)
                       if internal_file.start is not None
                       else CppLiteral(value="1"))
                _hi = (lower_expr(internal_file.end, ctx)
                       if internal_file.end is not None
                       else CppLiteral(value="-1"))
                if _sec is not None and _lo is not None and _hi is not None:
                    _mref = CppFunctionCall(
                        name=_rn2("ELEM_SUBSTR_VIEW"),
                        args=[_sec, _lo, _hi], is_intrinsic=True)
            elif _is_arr:
                _mref = _part_ref_view(internal_file, ctx)
            else:
                _mref = lower_expr(internal_file, ctx)
            if _mref is None:
                from src.pipeline_utils import PipelineError
                raise PipelineError(
                    "cannot lower internal-file member designator")
            return (_mref.render(), None, None, "", _is_arr)
        if isinstance(internal_file, HirMemberAccess):
            # A COMPONENT as the internal file (``write(tp%mess, *) x``,
            # F2018 R1203 through a component).  Like the part-reference
            # branch above, the designator is lowered by the expression
            # authority and its RECORDS are its elements exactly when the
            # component is an array — read from the DECLARED member type,
            # never from the spelling.
            from src.lowering.expr_hir import _member_declared_type
            _mtype = _member_declared_type(ctx, internal_file)
            _elem = _mtype.element_type \
                if isinstance(_mtype, CppArrayType) else _mtype
            if isinstance(_elem, CppStringType):
                _mref = lower_expr(internal_file, ctx)
                if _mref is None:
                    from src.pipeline_utils import PipelineError
                    raise PipelineError(
                        "cannot lower internal-file component designator")
                return (_mref.render(), None, None, "",
                        isinstance(_mtype, CppArrayType))
        if hasattr(internal_file, 'name'):
            iname = internal_file.name.lower()
            substring_lo, substring_hi, has_substring = \
                _resolve_internal_substring_bounds(internal_file, ctx)
            # CHARACTER at all?  Then whether its records are ONE element or
            # several (see _char_internal_file_is_array — the reference, not
            # the name, decides).
            _ikind = _char_kind_of(iname, ctx) or \
                _char_kind_of_expr(internal_file)
            if _ikind:
                if _char_internal_file_is_array(internal_file, iname, ctx):
                    # More than one element (whole array or SECTION): the
                    # reference IS the target — its records are its elements
                    # — so it lowers through the ordinary expression
                    # authority, which renders a whole name and every section
                    # spelling (`.col`, `.slice`, strides) with one rule.  The
                    # per-index path below reads each index as a scalar
                    # expression, which a triplet is not.
                    _arr_expr = lower_expr(internal_file, ctx)
                    if _arr_expr is None:
                        from src.pipeline_utils import PipelineError
                        raise PipelineError(
                            f"cannot lower internal-file array reference "
                            f"{iname!r}")
                    if getattr(internal_file, 'elem_substr_section', False):
                        # A substring-designated SECTION (``cdate(:)(1:4)``,
                        # F2018 R918): its records are the selected windows
                        # of the elements, and a WRITE must land in them.
                        # Materializing the range would write into a copy,
                        # so the target is the write-through view of the
                        # same designator.
                        from src.lowering.expr_hir import (
                            _elem_substr_section_expr)
                        from src.intrinsics import runtime_name as _rn
                        _sec = _elem_substr_section_expr(internal_file, ctx)
                        _lo = (lower_expr(internal_file.start, ctx)
                               if internal_file.start is not None
                               else CppLiteral(value="1"))
                        _hi = (lower_expr(internal_file.end, ctx)
                               if internal_file.end is not None
                               else CppLiteral(value="-1"))
                        if _sec is None or _lo is None or _hi is None:
                            from src.pipeline_utils import PipelineError
                            raise PipelineError(
                                f"cannot lower internal-file substring "
                                f"section {iname!r}")
                        internal_file_str = CppFunctionCall(
                            name=_rn("ELEM_SUBSTR_VIEW"),
                            args=[_sec, _lo, _hi],
                            is_intrinsic=True).render()
                    else:
                        internal_file_str = _arr_expr.render()
                    unit_is_array = True
                else:
                    internal_file_str, internal_file_lo, internal_file_hi = \
                        _resolve_internal_file_indexed(
                            iname, internal_file, ctx, substring_lo,
                            substring_hi, has_substring)
            else:
                # Non-CHARACTER expression used as the external unit — lower
                # it through the same expression authority as every other
                # unit reference (symbol-table driven), never a bare-name
                # fallback: the subscript would be dropped, emitting
                # write(scr, ...) instead of write(scr(1), ...).
                unit_expr = lower_expr(internal_file, ctx)
                if unit_expr is not None:
                    unit_override = unit_expr.render()
        elif isinstance(internal_file, str):
            kind = _char_kind_of(internal_file, ctx)
            if kind == "array":
                # A `UNIT=`-spelled CHARACTER array is the same array internal
                # file: its records are its elements.
                internal_file_str = _io_object_name(internal_file, ctx)
                unit_is_array = True
            elif kind == "scalar":
                internal_file_str = _io_object_name(internal_file, ctx)
    return (internal_file_str, internal_file_lo, internal_file_hi,
            unit_override, unit_is_array)

def _extract_io_specifiers(stmt: HirIoStmt, ctx: LowerContext
                           ) -> Tuple[str, Union[str, CppExpression], int, int, str]:
    """Extract REC/IOSTAT/ERR/END/ADVANCE specifier values from the I/O statement."""
    # ── Extract specifier values ──
    rec_str = _render_io_input_ref(stmt.rec, ctx)

    iostat_var = _lower_iostat_spec(stmt.iostat_var or "", ctx)
    err_label = stmt.err_label or 0
    end_label = stmt.end_label or 0
    advance = getattr(stmt, 'advance', '') or ""
    return rec_str, iostat_var, err_label, end_label, advance

def _dispatch_io_statement(io_type: str, stmt: HirIoStmt, ctx: LowerContext,
                            unit: str, fmt: str,
                            item_exprs: List[CppExpression],
                            iostat_var: Union[str, CppExpression],
                            err_label: int, end_label: int, advance: str,
                            rec_str: str, internal_file_str: str,
                            internal_file_lo: Optional[Union[int, CppExpression]],
                            internal_file_hi: Optional[Union[int, CppExpression]],
                            fmt_expr: Optional[CppExpression],
                            internal_file_is_array: bool = False
                            ) -> Optional[List[CppStatement]]:
    """Dispatch an I/O statement to its lowering handler."""
    # ── Dispatch ──
    if is_output_io_stmt(io_type):
        return _lower_write(stmt, ctx, unit, fmt, item_exprs,
                           iostat_var, err_label, end_label, advance,
                           rec_str, internal_file_str,
                           internal_file_lo, internal_file_hi,
                           fmt_expr=fmt_expr,
                           internal_file_is_array=internal_file_is_array)
    elif io_type == "READ":
        # DEFINED DERIVED-TYPE I/O, the READING direction (F2018 12.6.4.8).
        # A formatted or list-directed READ of an object whose type declares
        # ``generic :: read(formatted) => p`` transfers it by CALLING ``p``
        # with the same dummy list the write direction uses — never by
        # reading its components.  Checked before the item expansion for the
        # same reason as the write arm: a defined-I/O type's components are
        # not its transfer representation.
        #
        # Measured cost of not having this arm: gap_dg_dtio_4 generated
        # ``f2c::read(10, "(dt)").iomsg(iomsg).advance("NO"), udt1.myarray``
        # — it read the COMPONENTS and never called ``user_defined_read``,
        # which was emitted but unreferenced; ``iomsg`` therefore stayed
        # unset and the program's own ``if (iomsg.ne.'SUCCESS') STOP 1``
        # fired, while the reference (which does call the procedure) exits 0.
        _dtio_read = _defined_io_write(
            stmt, ctx, fmt, fmt_expr, unit, internal_file_str,
            advance=getattr(stmt, 'advance', '') or '',
            terminate=(getattr(stmt, 'advance', '') or '').upper() != "NO",
            is_read=True)
        if _dtio_read is not None:
            return _dtio_read
        return _lower_read(stmt, ctx, unit, fmt, item_exprs,
                          iostat_var, err_label, end_label,
                          rec_str, internal_file_str,
                          fmt_expr=fmt_expr,
                          internal_file_is_array=internal_file_is_array)
    elif io_type == "OPEN":
        return _lower_open(stmt, unit, ctx)
    elif io_type == "CLOSE":
        return _lower_close(stmt, unit, ctx)
    elif io_type == "INQUIRE":
        # IOLENGTH= (F2018 R1216) transfers nothing: it reports the item
        # list's storage length, so it is a different statement from the
        # unit-based INQUIRE and has its own node.
        iolength = _iolength(stmt, ctx)
        if iolength is not None:
            return iolength
        return _lower_inquire(stmt, unit, ctx)
    elif io_type == "REWIND":
        return _lower_rewind(stmt, unit, ctx)
    elif io_type == "BACKSPACE":
        return _lower_backspace(stmt, unit, ctx)
    elif io_type == "ENDFILE":
        return _lower_endfile(stmt, unit, ctx)

    # ── Generic runtime calls for unrecognized I/O ──
    if io_type in FORTRAN_INTRINSIC_TO_C:
        fn_name = FORTRAN_INTRINSIC_TO_C[io_type]
        args: List[CppExpression] = [CppLiteral(value=unit)]
        for item in item_exprs:
            args.append(item)
        return [CppExprStmt(expr_obj=CppFunctionCall(name=fn_name, args=args))]
    return None

def lower_io(stmt: HirIoStmt, ctx: LowerContext,
             format_labels: Optional[Dict[int, str]] = None,
             hir_units: Optional[list] = None
             ) -> Optional[List[CppStatement]]:
    """Lower a HirIoStmt to typed CppStatement(s).

    Routes to the appropriate handler based on ``io_type``.
    Each handler produces CppIR nodes — no raw C++ string building.
    """
    if format_labels is None:
        format_labels = {}

    io_type = stmt.io_type.upper()
    unit = _unit_str(stmt.unit, ctx, io_type)
    fmt_raw_orig = stmt.fmt or "*"
    nml_group = getattr(stmt, 'nml_group', '') or ''

    fmt_raw, fmt_expr, fmt = _resolve_io_fmt(
        stmt, fmt_raw_orig, format_labels, ctx)
    io_items = stmt.io_list or []
    # Derived-type expansion applies to formatted / list-directed I/O only;
    # unformatted records transfer the whole value as one binary record.
    no_format = not (getattr(stmt, 'fmt', '') or '') and not stmt.fmt_label
    is_formatted = (not no_format) or fmt_expr is not None

    internal_file_str, internal_file_lo, internal_file_hi, unit_override, \
        internal_file_is_array = _resolve_internal_file(stmt, ctx)
    # List-directed output — an explicit "*" with no format expression —
    # formats LOGICAL items as " T"/" F" only when the emitter tags them
    # with f2c::as_logical; which items need the tag follows the value path
    # the write target selects:
    #   * external (WRITE(*,*)/PRINT *) → write_default_fp, which spells
    #     T/F for f2c_logical / f2c_l8 already, so only the kinds that
    #     alias an INTEGER storage type need it (is_aliased_logical_item);
    #   * internal (WRITE(char_var,*)) → sprintf_list_builder, which has no
    #     LOGICAL branch at all, so every kind needs it (is_logical_item).
    # READ never tags: the tag is an output-formatting device and reading
    # is a different mechanism.
    logical_tag = None
    if (is_output_io_stmt(io_type) and is_formatted and fmt_expr is None
            and fmt_raw_orig.strip() == "*"):
        logical_tag = _is_logical_item if internal_file_str \
            else _is_aliased_logical_item
    # DEFINED DERIVED-TYPE I/O (F2018 12.6.4.8): a formatted or
    # list-directed WRITE of an object whose type declares
    # ``generic :: write(formatted)`` transfers it by CALLING that procedure
    # (with unit / iotype / v_list / iostat / iomsg), not by handing the
    # object to the ordinary writer.  Checked before the item expansion: a
    # defined-I/O type's components are not its transfer representation.
    if is_output_io_stmt(io_type) and not nml_group:
        dtio = _defined_io_write(stmt, ctx, fmt, fmt_expr, unit,
                                 internal_file_str)
        if dtio is not None:
            return dtio
        # ── A LIST-DIRECTED list that MIXES defined-I/O items with ordinary
        # ones ──
        #
        # F2018 12.6.4.8.2 transfers each defined-I/O data item as if its
        # edit descriptor had been reached, so in a list-directed statement
        # every item transfers in list order and the defined-I/O ones call
        # their procedure where they stand.  The scalar path above refuses
        # anything but a one-item list, so such a statement fell to the
        # component expansion — which is not the transfer representation of a
        # defined-I/O type at all (measured: gap_dg_pr106731's
        # ``print *, 'n=',n,automatic`` over ``type(t) :: automatic(n)``,
        # where the reference prints the procedure's own text and we printed
        # the expanded component).
        #
        # Splitting is equivalent only for LIST-DIRECTED output: a FORMATTED
        # statement's edit descriptors cycle across the whole list, so
        # dividing it would change which descriptor each item takes.  Every
        # other shape keeps the path it has always had.
        _split = _split_list_directed_defined_io(
            stmt, ctx, fmt, fmt_expr, unit, internal_file_str,
            format_labels=format_labels)
        if _split is not None:
            return _split
    item_exprs = _lower_io_items(io_type, io_items, ctx,
                                 is_formatted=is_formatted,
                                 logical_tag=logical_tag)

    if unit_override:
        unit = unit_override

    rec_str, iostat_var, err_label, end_label, advance = \
        _extract_io_specifiers(stmt, ctx)

    result = _dispatch_io_statement(
        io_type, stmt, ctx, unit, fmt, item_exprs,
        iostat_var, err_label, end_label, advance,
        rec_str, internal_file_str, internal_file_lo, internal_file_hi,
        fmt_expr, internal_file_is_array)
    if result is not None:
        return result

    return None


# ═══════════════════════════════════════════════════════════════════
# WRITE / PRINT lowering
# ═══════════════════════════════════════════════════════════════════

# ── DEFINED DERIVED-TYPE I/O (F2018 12.6.4.8) ──────────────────────

# A DT edit descriptor inside a format: ``DT``, ``DT'iotype'`` or
# ``DT"iotype"``.  The mode word and the quoted iotype are the descriptor's
# own syntax (R1306), and the iotype string handed to the defined-I/O
# procedure is ``"DT"`` followed by that literal's characters (measured on
# gfortran: ``(DT'abc')`` passes ``DTabc``).
_DT_DESCRIPTOR_RE = re.compile(
    r"(?i)(?<![A-Z0-9_])DT(?:'([^']*)'|\"([^\"]*)\")?(?=\s*[,)/])")


def _dt_iotype(fmt_literal: str) -> Optional[str]:
    """The iotype string of a literal format's DT edit descriptor, or ``None``.

    ``None`` means the format carries no DT descriptor — the write is then an
    ordinary formatted transfer, even for a type that declares defined I/O
    (F2018 12.6.4.8 applies to the DT edit descriptor and to list-directed
    formatting only).
    """
    if not fmt_literal or len(fmt_literal) < 2:
        return None
    if not (fmt_literal.startswith('"') and fmt_literal.endswith('"')):
        return None
    m = _DT_DESCRIPTOR_RE.search(fmt_literal[1:-1])
    if m is None:
        return None
    if m.group(1) is not None:
        return "DT" + m.group(1)
    if m.group(2) is not None:
        return "DT" + m.group(2)
    return "DT"


def _split_list_directed_defined_io(
        stmt: HirIoStmt, ctx: LowerContext, fmt: str,
        fmt_expr: Optional[CppExpression], unit: str,
        internal_file: str,
        format_labels: Optional[Dict[int, str]] = None
        ) -> Optional[List[CppStatement]]:
    """Split a LIST-DIRECTED io-list that mixes defined-I/O items.

    ``None`` unless that is exactly this statement: list-directed output, a
    list of two or more items, at least one of them an object whose type
    declares ``generic :: write(formatted)``.

    The split is a statement per maximal RUN of items, so a run of ordinary
    items transfers through the ordinary writer it always did (the same
    lowered statement, with that run as its list) and each defined-I/O item
    transfers through its own procedure call.  List-directed output
    concatenates its items with value separators, so dividing the list
    leaves each item's transfer — and their order — unchanged; that is what
    makes this a rewrite rather than a change of meaning (F2018 12.6.4.8.2
    applies its descriptor where the item stands).

    A FORMATTED statement is deliberately refused: its edit descriptors
    cycle across the whole list, so dividing it would change which
    descriptor each item takes.
    """
    if (getattr(stmt, 'fmt', '') or '') != "*" or stmt.fmt_label \
            or fmt_expr is not None or internal_file:
        return None
    if getattr(stmt, 'err_label', 0) or getattr(stmt, 'end_label', 0) \
            or getattr(stmt, 'rec', None) or getattr(stmt, 'pos', None) \
            or (getattr(stmt, 'advance', '') or ''):
        return None
    live = [i for i in (stmt.io_list or []) if i is not None]
    if len(live) < 2:
        return None
    kinds = [_is_defined_io_object(it, ctx) for it in live]
    if not any(kinds):
        return None
    out: List[CppStatement] = []
    start = 0
    for idx in range(len(live) + 1):
        at_end = idx == len(live)
        # ``at_end`` has no item, so there is nothing for it to be "the same
        # as": only an in-range index can continue a run, and the sentinel
        # always CLOSES it.  Reading ``kinds[idx]`` unconditionally indexed one
        # past the end and, worse, the run it closed was recorded as the last
        # one — so the middle piece of a list-directed statement advanced its
        # record and the pieces landed on separate lines.
        same = (not at_end) and kinds[idx] == kinds[start]
        if at_end or not same:
            run = live[start:idx]
            # A LIST-DIRECTED record is ONE record: the pieces of this
            # statement continue it, so every run but the last must not
            # advance the record.  The defined-I/O procedure's own transfers
            # continue it for the same reason — it writes through the same
            # unit, and the reference compilers emit the whole statement as
            # one record (measured: gap_dg_pr106731's ``print *, 'n=',n,
            # automatic`` printed ``n= 1 dummy  42.34675`` on ONE line).
            _last = at_end
            adv = "" if _last else "NO"
            if kinds[start]:
                for one in run:
                    piece = _io_stmt_with_list(stmt, [one])
                    got = _defined_io_write(piece, ctx, fmt, fmt_expr, unit,
                                            internal_file,
                                            advance=adv,
                                            terminate=(one is run[-1] and _last))
                    if got is None:
                        return None
                    out.extend(got)
            else:
                sub = _io_stmt_with_list(stmt, run, advance=adv)
                got = lower_io(sub, ctx, format_labels=format_labels)
                if got is None:
                    return None
                out.extend(got)
            start = idx
    return out or None


def _io_stmt_with_list(stmt: HirIoStmt, items: List[Any],
                       advance: str = "") -> HirIoStmt:
    """A copy of *stmt* whose io-list is *items* — every other specifier kept.

    The list is the only thing a split run changes; rebuilding the statement
    from scratch would drop the specifiers (IOSTAT=, an internal file, ...)
    that this function's callers have already resolved.
    """
    from dataclasses import replace as _replace
    return _replace(stmt, io_list=list(items),
                    advance=advance or getattr(stmt, 'advance', ''))


def _is_defined_io_object(item: Any, ctx: LowerContext) -> bool:
    """Whether *item* is an object whose type declares defined-I/O WRITE.

    An ARRAY of such a type is one too: F2018 12.6.4.8.2 applies the rule to
    each element, and the array's element type is what declares the generic.
    """
    t = getattr(item, 'cpp_type', None)
    if isinstance(t, CppArrayType):
        t = t.element_type
    if not isinstance(t, CppNamedType) or not t.name:
        return False
    return bool(defined_io_specific(ctx.struct_bindings, t.name.lower(),
                                    DEFINED_IO_WRITE_FORMATTED))


def _defined_io_write(stmt: HirIoStmt, ctx: LowerContext, fmt: str,
                      fmt_expr: Optional[CppExpression], unit: str,
                      internal_file: Optional[str],
                      advance: str = "",
                      terminate: bool = True,
                      is_read: bool = False) -> Optional[List[CppStatement]]:
    """Lower a WRITE (or READ) of a defined-I/O object to a call of its procedure.

    F2018 12.6.4.8.2: a formatted or list-directed WRITE of an object whose
    type declares ``generic :: write(formatted) => p`` transfers it by calling
    ``p(dtv, unit, iotype, v_list, iostat, iomsg)`` — never by transferring
    the object's components, and never by handing the C++ struct to the
    ordinary writer (which has no arm for it).

    ``None`` means this statement is not that case: the item list is not the
    single scalar object the call form handles, the type declares no such
    generic, or its specific is DEFERRED (the implementing procedure is then
    chosen by the dynamic type, which this build does not carry for a
    ``class(t)`` dummy).  Every one of those is read from the declaration —
    the binding table and the format's own DT descriptor — never inferred
    from a name.
    """
    live = [i for i in (stmt.io_list or []) if i is not None]
    # An ITEM that is a WHOLE derived-type object is one transfer, however many
    # COMPONENTS its expansion would produce: the DT edit descriptor applies to
    # it, and its components are not its transfer representation (F2018
    # 12.6.4.8).  ``write(10,'(dt)') more1`` reaches here as ONE item; the
    # component expansion happens later, downstream of this decision, so the
    # count that matters is of OBJECTS that are defined-I/O types.
    if len(live) != 1:
        return None
    # A DT edit descriptor is written in a LITERAL format; a list-directed
    # transfer is the other defined-I/O case.  ``fmt_expr`` (a run-time
    # format) could hold a DT this translation cannot see, so it keeps the
    # ordinary path — but an ARRAY item is handled below and a run-time
    # format is not what decides that, so the format test is only a refusal
    # for the scalar form.
    _is_array_item = isinstance(
        getattr(live[0], 'cpp_type', None), CppArrayType)
    if fmt_expr is not None:
        return None
    # Every control specifier this node does not carry would be silently
    # dropped, which is worse than leaving the statement to the path that
    # fails loudly.  (None of them changes what the procedure is called
    # with; they change what the statement does around it.)
    # ADVANCE= is NOT in this list any more: the node carries it (``advance``
    # / ``terminate``, and the emitter opens the runtime frame with it), so
    # refusing it dropped a whole class of statements on the floor —
    # ``read (10, fmt='(dt)', advance='no', iomsg=iomsg) udt1`` among them,
    # which then read its COMPONENTS instead of calling the procedure
    # (measured: gap_dg_dtio_4).
    if (getattr(stmt, 'err_label', 0) or getattr(stmt, 'end_label', 0)
            or getattr(stmt, 'rec', None) or getattr(stmt, 'pos', None)):
        return None
    # A list-directed transfer is the other defined-I/O case (F2018
    # 12.6.4.8.2); iotype is LISTDIRECTED.  Anything else must carry a DT
    # edit descriptor in a LITERAL format — a run-time format could hold one
    # this translation cannot see, and guessing it would be wrong.
    iotype: Optional[str] = None
    if (getattr(stmt, 'fmt', '') or '') == "*" and not stmt.fmt_label:
        iotype = "LISTDIRECTED"
    else:
        iotype = _dt_iotype(fmt)
        if iotype is None:
            return None
    item = live[0]
    _item_t = getattr(item, 'cpp_type', None)
    #: Whether the ITEM ITSELF is a polymorphic array (``class(t) :: v(:)``
    #: → ``f2c::poly_array<N>``).  Its elements share ONE dynamic type — the
    #: array's (F2018 7.3.2.2) — so their per-element DTV descriptors must
    #: take that tag from the array, not from the element's declared type.
    #: Read before ``t`` is narrowed to the element, and through the one
    #: predicate that says what the object is.
    from src.cpp_ir.cpp_types import is_poly_array_cpp_type as _is_poly_arr
    _item_is_poly_array = bool(_is_array_item
                               and _is_poly_arr(_item_t))
    t = _item_t
    if _is_array_item:
        # The ELEMENT's type decides which procedure is called, because the
        # rule is applied to each element (F2018 12.6.4.8.2).  An array
        # whose element is not a derived type declares no such generic, so
        # the ordinary item path keeps it.
        t = getattr(t, 'element_type', None)
    # A POLYMORPHIC item (``class(object) :: a``) is spelled as the
    # tag-carrying descriptor, whose ``element_type`` is the DECLARED type —
    # and the declared type is the one that declares the generic (F2018
    # 12.6.4.8.2 asks about the object's type, and a polymorphic entity's
    # declared type is what its declaration wrote).  Read through the one
    # predicate that says where a wrapper's element type is, rather than
    # testing for a descriptor here: ``class(object)`` is the shape whose
    # generic may be DEFERRED, so without this the item never reached the
    # dispatch below at all (measured: gap_dg_dtio_19's
    # ``write(buffer,'(DT)') a`` inside ``subroutine assert(a)`` with
    # ``class(object) :: a``).
    t = _descriptor_element_type(t) if t is not None else None
    if not isinstance(t, CppNamedType) or not t.name:
        return None
    type_name = t.name.lower()
    _generic = (DEFINED_IO_READ_FORMATTED if is_read
                else DEFINED_IO_WRITE_FORMATTED)
    # The chain is needed on BOTH lookups: a type that EXTENDS the declaring
    # type inherits the generic (F2018 7.5.1) and declares none of its own.
    _extends = getattr(ctx, 'struct_extends', None) or {}
    specific = defined_io_specific(ctx.struct_bindings, type_name, _generic,
                                   _extends)
    # The MODULE-LEVEL form: ``interface write(formatted) / module procedure
    # s / end interface`` declares the generic for the whole module, not in
    # any type definition, so ``struct_bindings`` cannot answer it.  It is
    # consulted only when the type-bound lookup found nothing — a type's own
    # generic is more specific than a module-wide one.
    if not specific:
        specific = ((getattr(ctx, 'defined_io_interface', None) or {})
                    .get(_generic))
        if specific:
            _extends = {}   # a module procedure names its own owner
    _binding = None
    if not specific:
        # The generic's specific may be DEFERRED (F2018 R446): it names an
        # INTERFACE, so no procedure of this code performs the transfer and
        # the DTV's DYNAMIC type decides which one does (15.5.2.4).  That is
        # not a reason to refuse — a polymorphic item carries the tag the
        # runtime's table is keyed by, and the binding table published beside
        # the struct states every implementor's address.  The ITEM's type is
        # the one that declares the generic; the dynamic type is a run-time
        # fact this lowering only names.
        _binding = defined_io_binding(ctx.struct_bindings, type_name,
                                      _generic, _extends)
        if _binding is None or not getattr(_binding, 'deferred', False):
            return None
        _iface = (getattr(_binding, 'iface', '') or '').lower()
        if not _iface or not (ctx.iface_param_types or {}).get(_iface):
            # No interface in scope means no signature to type the indirect
            # call with, and guessing one would emit a call into a function
            # of the wrong shape.
            return None
    # ``_static_specific`` is the procedure a DIRECT transfer calls.  It is
    # empty exactly when the generic's specific is DEFERRED, and the three
    # sites below that need it are all gated on ``_binding is None`` — the
    # same fact, stated once here so the type checker can see it too.
    _static_specific = "" if _binding is not None else (specific or "")
    module = ("" if _binding is not None
              else _module_proc_owner(
                  _static_specific, ctx,
                  declaring_module=(ctx.struct_modules or {}).get(type_name,
                                                                 '')))
    obj = lower_expr(item, ctx)
    if obj is None:
        return None
    # The DTV dummy is ``class(t)`` in the reference processors' defined-I/O
    # dummy list (F2018 12.6.4.8.2 spells it ``dtv`` and every implementation
    # takes it polymorphic), and this build renders such a dummy as the
    # tag-carrying descriptor — the CALLEE here is the very procedure this
    # conversion just emitted, whose prologue restores
    # ``const f2c::class_desc<t>& this_`` from its slot.  Handing it the plain
    # object's address made the callee read the struct's first fields as a
    # descriptor: ``this_.data`` became the struct's own first member and the
    # dereference SEGV'd (measured: gap_dg_pr107872, whose
    # ``generic :: write(formatted) => write_t`` recurses into itself).
    #
    # Whether that is the dummy's form is read from the SAME authority the
    # call site reads — the generic's own specific's declared parameter — so
    # a type-bound procedure declared with a non-polymorphic DTV (legal: the
    # standard requires only that it be of the derived type) keeps the plain
    # address.
    _dtv_poly = (_defined_io_iface_dtv_is_polymorphic(
        (getattr(_binding, 'iface', '') or '').lower(), ctx)
        if _binding is not None
        else _defined_io_dtv_is_polymorphic(_static_specific, module, ctx))
    # A DEFERRED binding's dispatch reads the DTV's dynamic type, so the item
    # must BE a polymorphic descriptor — the thing that carries a tag.  A
    # non-polymorphic item of such a type is a program with no implementor at
    # all (the type is abstract), and refusing it keeps the loud build
    # failure instead of a lookup that can only answer null.
    if _binding is not None:
        # A DEFERRED dispatch reads the DTV's dynamic type, so the item must
        # BE a polymorphic descriptor — the thing that carries a tag.  The
        # declared type is the authority, and it is the one this function
        # already unwrapped above.
        from src.cpp_ir.cpp_types import (CppTemplateType as _CT2,
                                          KIND_CLASS_DESC as _KCD2,
                                          KIND_POLY as _KP2)
        _decl_t = getattr(item, 'cpp_type', None)
        if not (isinstance(_decl_t, _CT2)
                and getattr(_decl_t, 'kind', None) in (_KCD2, _KP2)):
            return None
    _obj_expr: Optional[CppExpression] = obj
    _obj_is_arg = False
    # An item whose DECLARED type already IS a finite-polymorphic descriptor
    # (``class(object) :: a``) carries the very two words the DTV dummy is —
    # its data pointer and its dynamic type — so it crosses AS ITSELF and the
    # dispatch lookup can key on that same object.  Rebuilding a descriptor
    # around its pointee (the branch below) threw the tag away: the callee
    # then saw a descriptor with no dynamic type and the transfer reached
    # nothing (measured: gap_dg_dtio_19's ``write(buffer,'(DT)') a``, whose
    # DTV came out as ``make_class_desc_tagged(target_value(a))``).
    _declares_poly_desc = False
    if _binding is not None:
        from src.cpp_ir.cpp_types import (CppTemplateType as _CT3,
                                          KIND_CLASS_DESC as _KCD3,
                                          KIND_POLY as _KP3)
        _dt3 = getattr(item, 'cpp_type', None)
        _declares_poly_desc = (isinstance(_dt3, _CT3)
                               and getattr(_dt3, 'kind', None)
                               in (_KCD3, _KP3))
    if _dtv_poly and _declares_poly_desc:
        # The descriptor is the argument, exactly as ``class_descriptor_arg``
        # forwards a ``class(t)`` actual it is handed (F2018 15.5.2.4: the
        # callee denotes the caller's object, so a rebuilt descriptor would
        # be a copy).
        _obj_expr = CppF2CArg(inner=obj, int_width=ctx.int_width,
                              real_width=ctx.real_width)
        _obj_is_arg = True
    elif _dtv_poly:
        from src.abi.call_lowering import (class_descriptor_arg,
                                           descriptor_value_expr)
        from src.hir.owning import descriptor_element_type
        if _is_pointer_object(item, ctx):
            # A POINTER/ALLOCATABLE item: the descriptor's POINTEE is the
            # object the DTV dummy denotes, and the descriptor must address
            # that pointee — so its VALUE is taken first and the descriptor
            # built around it, exactly as the parenthesized-actual rule does
            # for the same shape.
            _elem = descriptor_element_type(t) or t
            _obj_expr = class_descriptor_arg(descriptor_value_expr(obj),
                                             ctx.int_width, ctx.real_width,
                                             tagged=True, actual_cpp_type=_elem)
        else:
            _obj_expr = class_descriptor_arg(obj, ctx.int_width, ctx.real_width,
                                             tagged=True, actual_cpp_type=t)
        _obj_is_arg = True
    _dtio = CppDefinedIoWriteStmt(
        proc_symbol=(_module_symbol(module, _static_specific)
                     if _binding is None else ""),
        # The deferred case: the DTV descriptor itself is what the runtime's
        # table is keyed by, so the SAME object that crosses as the first
        # argument is the lookup's first argument — one expression, so the
        # lookup and the call cannot disagree about which object's dynamic
        # type decides the implementor.
        dispatch_binding=(_binding.name.lower() if _binding is not None
                          else ""),
        dispatch_expr=(obj if _binding is not None else None),
        object_expr=_obj_expr,
        object_is_descriptor=_is_pointer_object(item, ctx),
        object_is_abi_arg=_obj_is_arg,
        unit=unit,
        internal_file=internal_file or None,
        iotype=iotype,
        iostat_var=_lower_iostat_spec(stmt.iostat_var or "", ctx) or None,
        # IOMSG= names the object the procedure's message must land in; the
        # caller reads that same variable after the statement.
        iomsg_var=_lower_iomsg_spec(
            getattr(stmt, 'iomsg_var', '') or "", ctx) or None,
        int_width=ctx.int_width,
        # Whether this call ENDS the record.  A defined-I/O procedure writes
        # through the unit itself, so the record terminator is a transfer
        # this call site owns: a piece of a larger list-directed statement
        # must continue the record instead of ending it (F2018 12.6.4.8.2
        # applies the item's transfer where it stands).
        terminate=terminate,
        advance=advance,
        is_read=is_read,
    )
    if not _is_array_item:
        return [_dtio]
    # ── An ARRAY item: the procedure once PER ELEMENT, in array order ──
    #
    # F2018 12.6.4.8.2 states the transfer in terms of the data edit
    # descriptor applied to the item, and an array of a defined-I/O type is
    # an array of such items — each element is transferred by its own call,
    # in array element order.  Emitting the scalar statement once with the
    # ARRAY as the object is not that: the DTV dummy is a ``class(t)``
    # descriptor over ONE ``t``, and the array is not one (measured:
    # gap_dg_pr106731's ``print *, 'n=',n,automatic`` over
    # ``type(t) :: automatic(n)`` — we expanded the components and printed
    # ``42.346750000000000`` where the procuedure prints ``dummy   42.34675``).
    #
    # The loop walks the object's own element accessors — ``size()`` and
    # ``flat_elem(i)``, the pair every array representation here states — so
    # no shape is re-derived, and the INDEX is a runtime counter because the
    # extent may be one (``automatic(n)`` above).
    from src.cpp_ir.nodes import CppFor
    ctx.select_counter += 1
    _idx = f"_f2c_dtio_i_{ctx.select_counter}"
    from src.type_mapping import int_type_name as _itn
    _elem_stmt = CppDefinedIoWriteStmt(
        proc_symbol=_dtio.proc_symbol,
        # The element is a plain object, never the array: its address is what
        # the DTV slot takes when the dummy is non-polymorphic, and a
        # descriptor over it when it is.
        #
        # POLYMORPHIC item: the descriptor must carry the ARRAY's dynamic
        # type, not the element's DECLARED one (F2018 7.3.2.2 — a polymorphic
        # array has ONE dynamic type, the one it was allocated with).  So it
        # is built by ``flat_elem_desc``, the accessor that pairs the flat
        # element address with the array's own tag.  Wrapping ``flat_elem``
        # instead tagged every element ``tag_of<declared>()``, and a
        # ``class(person) :: committee(:)`` holding ``officer`` objects sent
        # every element to the defined-I/O procedure's ``class default``
        # (measured: gap_dg_dtio_7's ``STOP 1`` on the read-back).
        object_expr=(
            CppF2CArg(
                inner=CppMethodCall(target=obj, method="flat_elem_desc", args=[
                    CppVariableRef(name=_idx)]),
                int_width=ctx.int_width, real_width=ctx.real_width)
            if (_dtv_poly and _item_is_poly_array) else
            class_descriptor_arg(
                CppMethodCall(target=obj, method="flat_elem", args=[
                    CppVariableRef(name=_idx)]),
                ctx.int_width, ctx.real_width, tagged=True,
                actual_cpp_type=t)
            if _dtv_poly else
            CppMethodCall(target=obj, method="flat_elem",
                          args=[CppVariableRef(name=_idx)])),
        object_is_descriptor=False,
        object_is_abi_arg=_dtv_poly,
        unit=unit,
        internal_file=internal_file or None,
        iotype=iotype,
        iostat_var=_dtio.iostat_var,
        int_width=ctx.int_width,
        # EVERY element continues the record; the loop ends it afterwards.
        #
        # Which element is the LAST one is a run-time fact (``size(item)``),
        # so the call sites cannot decide it.  Passing the item's own flags to
        # all of them meant the whole loop either advanced the record on every
        # element — putting them on separate lines and skipping the separator
        # this item owed, so ``print *, 'n=',n,automatic`` emitted
        # ``n= 1dummy`` where both reference compilers write ``n= 1 dummy``
        # (measured: gap_dg_pr106731) — or left the record unterminated.
        terminate=False,
        advance=advance,
        is_read=is_read,
    )
    # ...and the record is closed ONCE, after the run, by the statement's own
    # terminator.  ``advance='NO'`` means the enclosing statement continues,
    # so there is nothing to close.
    body: List[CppStatement] = [CppFor(
        init=f"{_itn(ctx.int_width)} {_idx} = 0",
        cond_obj=CppBinaryOp(
            left=CppVariableRef(name=_idx), op=" < ",
            right=CppMethodCall(target=obj, method="size", args=[])),
        incr=f"++{_idx}",
        body=[_elem_stmt])]
    if terminate and (advance or "").upper() != "NO" and not internal_file:
        body.append(CppExprStmt(expr_obj=CppFunctionCall(
            name=_rn("_LISTDIRECTED_END"),
            args=[CppVariableRef(name=unit or "6")])))
    return body


def _defined_io_iface_dtv_is_polymorphic(iface: str,
                                        ctx: LowerContext) -> bool:
    """Whether a DEFERRED defined-I/O binding's DTV dummy is polymorphic.

    The same question ``_defined_io_dtv_is_polymorphic`` asks of a named
    procedure, asked of the INTERFACE a deferred binding names — which, for
    a binding with no procedure of this code, is the only declaration of the
    dummy list (F2018 R446, 12.6.4.8.2).  A missing interface answers
    ``False``; the caller refuses the dispatch before it gets here, so this
    ``False`` never reaches an emitted call.
    """
    from src.hir.iface_dummies import iface_dummy_class_descriptor
    params = (ctx.iface_param_types or {}).get(iface) or []
    if not params:
        return False
    # The entry is ``(dummy name, declared type TEXT, rank, optional, dims)``
    # — an interface body's dummies have no ``HirParam`` — so the type is the
    # body's own spelling, read through the ONE predicate that answers "does
    # this declaration make the dummy a finite-polymorphic descriptor"
    # (``iface_dummies.iface_dummy_class_descriptor``).  Re-testing the text
    # here would be a second statement of the same rule.
    first = params[0]
    _text = first[1] if isinstance(first, (tuple, list)) and len(first) > 1 \
        else ""
    return iface_dummy_class_descriptor(str(_text))


def _defined_io_dtv_is_polymorphic(specific: str, module: str,
                                   ctx: LowerContext) -> bool:
    """Whether the defined-I/O procedure's FIRST dummy is polymorphic.

    Read from the callee's own declaration — the signature the call site
    binds against, keyed by the procedure's name exactly as every other call
    is — never from the argument this statement happens to be writing.  A
    missing signature (a specific this conversion never saw) answers
    ``False``, leaving the historical plain-address crossing.
    """
    sig = (getattr(ctx, 'callee_signatures', None) or {}).get(
        (specific or '').lower()) or {}
    params = sig.get('params') or []
    if not params:
        return False
    first = params[0]
    from src.cpp_ir.cpp_types import CppTemplateType, KIND_CLASS_DESC
    ct = getattr(first, 'cpp_type', None)
    return isinstance(ct, CppTemplateType) and ct.kind == KIND_CLASS_DESC


def _is_pointer_object(item: HirExpr, ctx: LowerContext) -> bool:
    """Whether an I/O item's DECLARED object is a pointer descriptor.

    The item's own ``cpp_type`` is the object's declared TYPE (the derived
    type), so it cannot answer this — a pointer and a plain object of the
    same type have the same one.  The DECLARATION does, and it is the same
    authority every other argument-association decision reads: the symbol
    table for a name, the owning type's member table for a component.
    """
    if isinstance(item, HirVariable):
        sym = ctx.global_symbols.get(item.name.lower())
        return is_scalar_descriptor_type(getattr(sym, 'cpp_type', None))
    from src.lowering.expr_hir import _member_declared_type
    return is_scalar_descriptor_type(_member_declared_type(ctx, item))


def _module_symbol(module: str, name: str) -> str:
    """The ABI symbol a module procedure is called through."""
    from src.abi.target import DEFAULT_TARGET
    return DEFAULT_TARGET.call_symbol(name, module)


def _lower_write(stmt: HirIoStmt, ctx: LowerContext,
                 unit: str, fmt: str,
                 item_exprs: List[CppExpression],
                 iostat_var: Union[str, CppExpression], err_label: int,
                 end_label: int, advance: str,
                 rec_str: str, internal_file_str: str,
                 internal_file_lo: Optional[Union[int, CppExpression]] = None,
                 internal_file_hi: Optional[Union[int, CppExpression]] = None,
                 fmt_expr: Optional[CppExpression] = None,
                 internal_file_is_array: bool = False) -> List[CppStatement]:
    """Lower WRITE/PRINT to CppWriteStmt."""
    is_print = stmt.io_type.upper() in ("PRINT", "TYPE")
    actual_unit = "6" if is_print else unit

    # Detect NAMELIST
    nml_group = getattr(stmt, 'nml_group', '') or ''
    namelist_items = _lower_namelist_items(
        getattr(stmt, 'namelist_vars', []) or [], ctx)

    # Detect unformatted: a WRITE with NO format specifier writes
    # unformatted records.  The resolved `fmt` collapses both "no format"
    # and list-directed "*" to "*", so judge from the raw stmt.fmt:
    # "" (and no label) = unformatted; "*" = list-directed; else formatted.
    no_format = not (getattr(stmt, 'fmt', '') or '') and not stmt.fmt_label
    if fmt_expr is not None:
        unformatted = False  # Format expression → formatted output
    else:
        unformatted = no_format

    # POS= is a scalar-int-expr (F2018 R1209) — the same three shapes the
    # READ path renders.  A WRITE carries it as a positioning request even
    # when its data list is empty (``WRITE(u, POS=n)``).
    pos_str = _render_io_input_ref(getattr(stmt, 'pos', None), ctx)

    return [CppWriteStmt(
        unit=actual_unit,
        fmt=fmt,
        fmt_expr=fmt_expr,
        fmt_expr_is_char=_fmt_operand_is_char(stmt),
        fmt_expr_is_array=_fmt_operand_is_array(stmt),
        items=item_exprs,
        iostat_var=iostat_var if iostat_var else None,
        iomsg_var=_lower_iomsg_spec(getattr(stmt, 'iomsg_var', ''), ctx),

        err_label=err_label if err_label else None,
        end_label=end_label if end_label else None,
        advance=advance,
        rec=rec_str if rec_str else None,
        pos=pos_str if pos_str else None,
        internal_file=internal_file_str if internal_file_str else None,
        internal_file_array=bool(internal_file_is_array),
        internal_file_lo=internal_file_lo,
        internal_file_hi=internal_file_hi,
        nml_group=nml_group,
        namelist_items=namelist_items,
        unformatted=unformatted,
        int_width=ctx.int_width,
        real_width=ctx.real_width,
    )]


# ═══════════════════════════════════════════════════════════════════
# READ lowering
# ═══════════════════════════════════════════════════════════════════

def _lower_read(stmt: HirIoStmt, ctx: LowerContext,
                unit: str, fmt: str,
                item_exprs: List[CppExpression],
                iostat_var: Union[str, CppExpression], err_label: int,
                end_label: int, rec_str: str,
                internal_file_str: str,
                fmt_expr: Optional[CppExpression] = None,
                internal_file_is_array: bool = False) -> List[CppStatement]:
    """Lower READ to CppReadStmt."""
    # Detect NAMELIST
    nml_group = getattr(stmt, 'nml_group', '') or ''
    namelist_items = _lower_namelist_items(
        getattr(stmt, 'namelist_vars', []) or [], ctx)

    # Detect unformatted: same rule as WRITE — a READ with no format
    # specifier reads unformatted records (raw stmt.fmt "" vs "*").
    no_format = not (getattr(stmt, 'fmt', '') or '') and not stmt.fmt_label
    unformatted = no_format

    pos_str = _render_io_input_ref(getattr(stmt, 'pos', None), ctx)

    return [CppReadStmt(
        unit=unit,
        fmt=fmt,
        # F2018 R1211/R1209: FMT= is a default-char-expr, so the operand may
        # be an expression (``'(I'//trim(digits)//')'``) whose C++ type the
        # expression lowering decides — ``fmt`` carries only the literal text
        # or the plain name.  Mirrors the WRITE path.
        fmt_expr=fmt_expr,
        fmt_expr_is_char=_fmt_operand_is_char(stmt),
        fmt_expr_is_array=_fmt_operand_is_array(stmt),
        items=item_exprs,
        iostat_var=iostat_var if iostat_var else None,
        iomsg_var=_lower_iomsg_spec(getattr(stmt, 'iomsg_var', ''), ctx),
        err_label=err_label if err_label else None,
        end_label=end_label if end_label else None,
        # Non-advancing input (F2018 R1213): EOR= transfers control at an
        # end-of-record condition, SIZE= receives the character count.
        eor_label=getattr(stmt, 'eor_label', 0) or None,
        size_var=(_lower_iostat_spec(stmt.size_out_var, ctx)
                  if getattr(stmt, 'size_out_var', '') else ""),
        advance=getattr(stmt, 'advance', '') or "",
        # DECIMAL= (F2018 R1215) is a scalar-default-char-expr like the OPEN
        # specifier of the same name: a literal stays text, an expression is
        # rendered by the expression lowering.
        decimal=getattr(stmt, 'decimal', '') or '',
        decimal_expr=(lower_expr(stmt.decimal_expr, ctx)
                      if getattr(stmt, 'decimal_expr', None) is not None
                      else None),
        rec=rec_str if rec_str else None,
        pos=pos_str if pos_str else None,
        internal_file=internal_file_str if internal_file_str else None,
        internal_file_array=bool(internal_file_is_array),
        nml_group=nml_group,
        namelist_items=namelist_items,
        unformatted=unformatted,
        int_width=ctx.int_width,
        real_width=ctx.real_width,
    )]


# ═══════════════════════════════════════════════════════════════════
# OPEN lowering
# ═══════════════════════════════════════════════════════════════════

def _lower_open(stmt: HirIoStmt, unit: str,
                ctx: LowerContext) -> List[CppStatement]:
    """Lower OPEN to CppOpenStmt with all specifiers.

    ``ctx`` is required: the IOSTAT/NEWUNIT names and every ``_spec_expr``
    slot resolve through it (the one caller in ``lower_io`` always passes it).
    """
    def _spec_expr(attr: str) -> Optional[CppExpression]:
        """Lower a char-expr specifier's expression slot (e.g. ``form_expr``).

        Mirrors the file/status literal-vs-expression split: a variable
        reference (FORM=FORMAT) lowers to an unquoted CppExpression while a
        quoted literal stays in the plain string slot.
        """
        expr = getattr(stmt, attr, None)
        if expr is not None and ctx is not None:
            return lower_expr(expr, ctx)
        return None

    file_raw = getattr(stmt, 'file', '') or ''
    return [CppOpenStmt(
        unit=unit,
        file=file_raw,
        file_expr=_spec_expr('file_expr'),
        status=getattr(stmt, 'status', '') or '',
        status_expr=_spec_expr('status_expr'),
        access=getattr(stmt, 'access', '') or '',
        access_expr=_spec_expr('access_expr'),
        form=getattr(stmt, 'form', '') or '',
        form_expr=_spec_expr('form_expr'),
        # RECL= is a scalar-int-expr (F2018 R1209) like REC=/POS=, so it is
        # rendered by the same authority — a constant folds to its text, a
        # designator keeps its whole reference.
        recl=_render_io_input_ref(getattr(stmt, 'recl', None), ctx),
        action=getattr(stmt, 'action', '') or '',
        action_expr=_spec_expr('action_expr'),
        position=getattr(stmt, 'position', '') or '',
        position_expr=_spec_expr('position_expr'),
        delim=getattr(stmt, 'delim', '') or '',
        delim_expr=_spec_expr('delim_expr'),
        sign=getattr(stmt, 'sign', '') or '',
        sign_expr=_spec_expr('sign_expr'),
        pad=getattr(stmt, 'pad', '') or '',
        pad_expr=_spec_expr('pad_expr'),
        blank=getattr(stmt, 'blank', '') or '',
        blank_expr=_spec_expr('blank_expr'),
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
        newunit_var=_cpp_var_name(getattr(stmt, 'newunit', '') or '', ctx),
        err_label=getattr(stmt, 'err_label', 0) or None,
    )]


# ═══════════════════════════════════════════════════════════════════
# CLOSE lowering
# ═══════════════════════════════════════════════════════════════════

def _lower_close(stmt: HirIoStmt, unit: str,
                 ctx: LowerContext) -> List[CppStatement]:
    """Lower CLOSE to CppCloseStmt."""
    status_expr = None
    if getattr(stmt, 'status_expr', None) is not None and ctx is not None:
        status_expr = lower_expr(stmt.status_expr, ctx)
    return [CppCloseStmt(
        unit=unit,
        status=getattr(stmt, 'status', '') or '',
        status_expr=status_expr,
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
        err_label=getattr(stmt, 'err_label', 0) or None,
    )]


# ═══════════════════════════════════════════════════════════════════
# INQUIRE lowering
# ═══════════════════════════════════════════════════════════════════

def _iolength(stmt: HirIoStmt, ctx: LowerContext) -> Optional[List[CppStatement]]:
    """``INQUIRE (IOLENGTH=var) io-list`` (F2018 R1216), or ``None``.

    The result is the number of file storage units the item list occupies,
    which is the sum of the items' FORTRAN storage sizes — the declared
    shapes, with no inter-component padding (a derived type is the sum of its
    components, not the C++ struct's ``sizeof``).  A size that is static is
    folded here; anything else (an item whose extent is a run-time value)
    becomes the runtime's own walk over the item.

    ``None`` means this is not an IOLENGTH statement — every other INQUIRE
    keeps its unit-based lowering.
    """
    target = getattr(stmt, 'iolength_var', None)
    if target is None:
        return None
    if isinstance(target, str):
        name = _cpp_var_name(target, ctx)
    else:
        # An expression designator (``iolength = n%len``) is lowered through
        # the one expression authority, like every other INQUIRE result slot.
        _t = lower_expr(target, ctx)
        name = _t.render() if _t is not None else ""
    if not name:
        return None
    items = [i for i in (stmt.io_list or []) if i is not None]
    terms: List[str] = []
    for item in items:
        size = _static_storage_size(getattr(item, 'cpp_type', None), ctx)
        if size is not None and size > 0:
            terms.append(str(size))
            continue
        expr = lower_expr(item, ctx)
        if expr is None:
            return None
        terms.append(CppFunctionCall(
            name=_rn("_IO_ITEM_LENGTH"), args=[expr]).render())
    length = CppLiteral(value=" + ".join(terms) if terms else "0")
    return [CppIolengthStmt(target=name, length=length,
                            int_width=ctx.int_width)]


def _static_storage_size(t: Any, ctx: LowerContext,
                         seen: Tuple[str, ...] = ()) -> Optional[int]:
    """The ForTRAN storage size of declared type *t*, via the shared authority.

    ``hir.storage_size`` is the ONE rule for "how many bytes does the
    reference implementation give this declared type" — this module reads it
    to size an unformatted I/O item, and ``lower_to_cppir`` reads the same
    rule to fold a named constant's STORAGE_SIZE (F2018 12.5.6.4).
    """
    from src.hir.storage_size import static_storage_size
    return static_storage_size(t, ctx.struct_members, seen)


def _lower_inquire(stmt: HirIoStmt, unit: str,
                   ctx: LowerContext) -> List[CppStatement]:
    """Lower INQUIRE to CppInquireStmt with all specifiers."""
    def _var_name(val: Any) -> str:
        """Render an INQUIRE value specifier to its C++ text.

        A HIR expression (array element, function call, or a derived-type
        component designator ``x%filesize``) is lowered with ``lower_expr`` so
        the full designator survives; a bare name is mapped through the symbol
        table's ``cpp_name``.  Reading only ``.name`` (the old behaviour)
        silently dropped the subscript / component and asked the WRONG object.
        """
        if val is None:
            return ""
        if not isinstance(val, (dict, str)):
            # HirExpr (HirVariable / HirMemberAccess / HirArrayRef / ...).
            e = lower_expr(val, ctx)
            return e.render() if e is not None else ""
        if isinstance(val, dict):
            return _cpp_var_name(val.get("name", ""), ctx)
        return _cpp_var_name(val, ctx)

    file_expr = None
    file_raw = getattr(stmt, 'file', '') or ''
    if hasattr(stmt, 'file_expr') and stmt.file_expr is not None and ctx is not None:
        file_expr = lower_expr(stmt.file_expr, ctx)

    return [CppInquireStmt(
        unit=unit,
        file=file_raw,
        file_expr=file_expr,
        exist_var=_var_name(getattr(stmt, 'exist_var', None)),
        opened_var=_var_name(getattr(stmt, 'opened_var', None)),
        named_var=_var_name(getattr(stmt, 'named_var', None)),
        number_var=_var_name(getattr(stmt, 'number_var', None)),
        recl_var=_var_name(getattr(stmt, 'recl_var', None)),
        nextrec_var=_var_name(getattr(stmt, 'nextrec_var', None)),
        name_var=_var_name(getattr(stmt, 'name_var', None)),
        sequential_var=_var_name(getattr(stmt, 'sequential_var', None)),
        direct_var=_var_name(getattr(stmt, 'direct_var', None)),
        access_var=_var_name(getattr(stmt, 'access_var', None)),
        blank_var=_var_name(getattr(stmt, 'blank_var', None)),
        formatted_var=_var_name(getattr(stmt, 'formatted_var', None)),
        form_var=_var_name(getattr(stmt, 'form_var', None)),
        pos_var=_var_name(getattr(stmt, 'pos_var', None)),
        size_var=_var_name(getattr(stmt, 'size_var', None)),
        # Round-25 audit, F4 — the four CHARACTER-valued queries.
        action_var=_var_name(getattr(stmt, 'action_var', None)),
        position_var=_var_name(getattr(stmt, 'position_var', None)),
        delim_var=_var_name(getattr(stmt, 'delim_var', None)),
        pad_var=_var_name(getattr(stmt, 'pad_var', None)),
        unformatted_var=_var_name(getattr(stmt, 'unformatted_var', None)),
        stream_var=_var_name(getattr(stmt, 'stream_var', None)),
        err_label=getattr(stmt, 'err_label', 0) or None,
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
    )]


# ═══════════════════════════════════════════════════════════════════
# REWIND / BACKSPACE / ENDFILE lowering
# ═══════════════════════════════════════════════════════════════════

def _lower_rewind(stmt: HirIoStmt, unit: str,
                  ctx: LowerContext) -> List[CppStatement]:
    return [CppRewindStmt(
        unit=unit,
        err_label=getattr(stmt, 'err_label', 0) or None,
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
        iomsg_var=_lower_iomsg_spec(getattr(stmt, 'iomsg_var', ''), ctx),
    )]


def _lower_backspace(stmt: HirIoStmt, unit: str,
                     ctx: LowerContext) -> List[CppStatement]:
    return [CppBackspaceStmt(
        unit=unit,
        err_label=getattr(stmt, 'err_label', 0) or None,
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
        iomsg_var=_lower_iomsg_spec(getattr(stmt, 'iomsg_var', ''), ctx),
    )]


def _lower_endfile(stmt: HirIoStmt, unit: str,
                   ctx: LowerContext) -> List[CppStatement]:
    return [CppEndfileStmt(
        unit=unit,
        err_label=getattr(stmt, 'err_label', 0) or None,
        iostat_var=_lower_iostat_spec(getattr(stmt, 'iostat_var', '') or '', ctx),
        iomsg_var=_lower_iomsg_spec(getattr(stmt, 'iomsg_var', ''), ctx),
    )]
