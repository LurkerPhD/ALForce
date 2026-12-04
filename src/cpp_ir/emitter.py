"""
C++ code emitter — maps CppIR nodes to C++ source text.

Stateless: each ``emit_*`` function creates its own state internally.
No shared mutable state between calls.
"""

from __future__ import annotations
import os
import re
from typing import Any, Callable, Dict, List, Optional, Set, Tuple, Union

from src.cpp_ir.cpp_types import (
    CppType, CppArrayType,
    CppFundamentalType,
    CppNamedType,
    CppPointerType,
    CppTemplateType, KIND_CLASS_DESC, KIND_COMMON_REF, KIND_POLY, KIND_SCALAR_PTR,
    CppStringType, is_void_cpp_type,
    is_auto_cpp_type,
    is_scalar_descriptor_type,
    CppReferenceType,
)
from src.intrinsics import runtime_name as _RN
from src.cpp_ir.nodes import (
    CppTranslationUnit,
    CppStructDef,
    CppStructMember,
    CppFunction,
    CppGlobalVar,
    CppStatement, CppCompound, CppPreprocessorChoice, CppVarDecl, CppExprStmt, CppUsingStmt, CppReturn, CppParam,
    CppPreprocDirective,
    CppOmpDirective,
    CppFor, CppIf, CppWhile, CppGoto, CppContinue, CppBreak, CppLabel, CppSwitch,
    CppLambda,
    CppWriteStmt, CppReadStmt, CppDefinedIoWriteStmt, CppIolengthStmt,
    CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt,
    CppWhereStmt, CppForallStmt, CppCommonBlock,
)
from src.cpp_ir.expressions import (CppLiteral, CppVariableRef, CppExpression,
                                    CppConditional,
                                    CppArrayRef, CppFortranArrayRef, CppTemplateInstantiation)
from src.abi.names import (
    ARRAY_AGGREGATE_PREFIXES,
    common_scalar_layout,
    default_int_type_name,
    module_namespace_name,
)
from src.abi.mangle import compiler_header_macros, safe_ident
from src.abi.target import DEFAULT_TARGET
from src.abi.calling import param_void_ptr_name, expand_void_params
from src.pipeline_utils import PipelineError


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

def emit_type(t: CppType) -> str:
    """Lazy wrapper around ``src.abi.types.type_to_string``."""
    from src.abi.types import type_to_string
    return type_to_string(t)


def local_array_is_farrs(t: CppType) -> bool:
    """Whether a body-local array is declared ``f2c::farrs``.

    Thin forwarder to the single authority in ``src.type_mapping``, so the
    declaration side and any lowering reader share one answer — the same
    arrangement ``module_array_is_farrs`` below has.
    """
    from src.type_mapping import local_array_is_farrs as _f
    return _f(t)


def module_array_is_farrs(t: CppType) -> bool:
    """Whether a module explicit-shape array is declared ``f2c::farrs``.

    Thin forwarder to the single authority in ``src.type_mapping`` — the
    LOWERING calls the same function to decide whether the name may be
    subscripted the Fortran way, and the two must never disagree about a
    symbol whose type every translation unit shares.
    """
    from src.type_mapping import module_array_is_farrs as _f
    return _f(t)


class _LineBuffer(list):
    """A list of emitted source lines carrying per-emission state.

    ``last_loc`` tracks the most recent ``#line`` source position so the
    stateless emitter can dedupe consecutive directives without any
    module-level mutable state (each emit call owns its own buffer).
    ``source_map`` gates ``#line`` directive emission (opt-in).
    """

    last_loc: Optional[tuple] = None
    source_map: bool = False


_LINE_DIRECTIVE_RE = re.compile(
    r'^#line\s+(\d+)(?:\s+"((?:[^"\\]|\\.)*)")?\s*$', re.MULTILINE)


def extract_line_map(cpp_text: str) -> List[dict]:
    """Extract the Fortran source mapping from emitted ``#line`` directives.

    Returns a list of ``{"out_line", "in_file", "in_line"}`` entries, one per
    ``#line`` directive in the generated ``.cpp``.  ``out_line`` is the 1-based
    line in the generated file where the directive appears; ``in_line`` is the
    1-based line in the Fortran source (``in_file``).
    """
    out = []
    for m in _LINE_DIRECTIVE_RE.finditer(cpp_text):
        in_line = int(m.group(1))
        in_file = (m.group(2) or "").replace('\\\\', '\\').replace('\\"', '"')
        out_line = cpp_text.count("\n", 0, m.start()) + 1
        out.append({"out_line": out_line, "in_file": in_file,
                    "in_line": in_line})
    return out


def _emit_source_line_directive(stmt: CppStatement, lines: List[str]) -> None:
    """Emit a ``#line`` directive when the statement's Fortran source
    position advances (audit A1 — source mapping for debugging).

    ``#line`` is a standard C/C++ preprocessor directive: it changes the
    reported ``__FILE__``/``__LINE__`` for the remainder of the TU without
    affecting the generated program's behavior, giving debuggers and error
    messages the originating Fortran position.

    Gated on the buffer's ``source_map`` flag — directives are only emitted
    when source mapping is explicitly requested (``--source-map``).
    """
    if not getattr(lines, 'source_map', False):
        return
    loc = getattr(stmt, 'source_loc', None)
    if loc is None:
        return
    file = getattr(loc, 'file', '') or ''
    line = getattr(loc, 'line', 0) or 0
    if not line:
        return
    last = getattr(lines, 'last_loc', None)
    cur = (file, line)
    if last == cur:
        return
    if file:
        esc = file.replace('\\', '\\\\').replace('"', '\\"')
        lines.append(f'#line {line} "{esc}"')
    else:
        lines.append(f'#line {line}')
    try:
        # setattr, not attribute assignment: the buffer may be a plain list
        # (no per-emission state — see the class docstring), and only the
        # _LineBuffer subclass can hold last_loc.  Same read/write idiom as
        # the getattr() calls above, and the except stays the same.
        setattr(lines, 'last_loc', cur)
    except AttributeError:
        pass  # plain list buffer (no mapping tracking) — directive still emitted


# ── Statement / body emission helpers ───────────────────────────

def _is_scalar_fill_init(text: str) -> bool:
    """Whether an array declaration's initializer is a scalar FILL value.

    ``INTEGER :: A(4) = 0`` fills every element with one value, which the
    container's ``(dims, value)`` constructor spells.  Anything else — a
    ``RESHAPE(...)`` call, a function reference, an array variable — is an
    ARRAY-VALUED initializer and initializes the object itself.
    """
    import re as _re
    t = (text or "").strip()
    if not t:
        return False
    if (t.startswith('{"') or t.startswith('{ "')) and t.endswith("}"):
        # A one-element fill value spelled as a brace list is the ELEMENT's
        # initializer, not an array value: `A(4) = {"x"}`.
        return t.count(',') == 0
    # A C++ numeric literal may carry a SUFFIX — the lowering renders a REAL
    # with its width (`5.4321f`, `1.0`, `2.5l`) and an INTEGER with its own
    # (`7u`).  Reading only the bare form classified ``REAL :: array(5) =
    # 5.4321`` as ARRAY-VALUED and emitted ``arr<float> array = 5.4321f``,
    # which no constructor accepts (measured: gap_dg_write_check3).
    if _re.fullmatch(
            r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eEdD][-+]?\d+)?'
            r'(?:[fFlL]|[uU][lL]{0,2}|[lL]{1,2}[uU])?', t):
        return True
    if _re.fullmatch(r'[-+]?\d+[uU][lL]{0,2}', t):
        return True
    low = t.lower()
    if low in (".true.", ".false.", "true", "false", "nullptr"):
        return True
    if _re.fullmatch(r'"(?:[^"\\]|\\.)*"', t):
        return True
    if _is_scalar_aggregate_init(t):
        # A TYPE-NAMED brace list is one VALUE of that type — a structure
        # constructor (``dt{}``, ``outer{inner{}, 1}``) or a fixed-width
        # string (``f2c::fstring<2>{"ab"}``) — not an array's element list.
        # It fills every element exactly as a numeric literal does.  A bare
        # ``{...}`` (no type name) stays array-valued: that IS the element
        # list.
        return True
    return False


def _is_scalar_aggregate_init(text: str) -> bool:
    """Whether *text* is ``TypeName{...}`` — ONE value of a named type.

    The braces must BALANCE (a nested constructor is still one value), and
    the prefix must be a type spelling — an identifier, possibly qualified
    or templated (``f2c::fstring<2>``) — never a call or an operator.
    """
    import re as _re
    if text.startswith(ARRAY_AGGREGATE_PREFIXES):
        return False
    m = _re.match(r'[A-Za-z_][A-Za-z0-9_:<>, *]*\{', text)
    if m is None or not text.endswith("}"):
        return False
    depth = 0
    for ch in text[m.end() - 1:]:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _emit_var_decl(stmt: CppVarDecl, lines: List[str], indent: int) -> None:
    """Emit a variable declaration.  Uses ``init_expr`` exclusively.

    Legacy ``init`` strings are auto-converted to ``CppLiteral`` by
    ``CppVarDecl.__post_init__`` (architecture audit M-1b).
    """
    if stmt.lead_comment:
        lines.append("    " * indent + f"// {stmt.lead_comment}")
    prefix = _var_decl_prefix(stmt)
    cpp_type_str = emit_type(stmt.type)
    cpp_type = stmt.type
    comment = f"  // {stmt.comment}" if stmt.comment else ""

    if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
        dim_args = ", ".join(cpp_type.extents)
        if cpp_type.is_c_array:
            # Raw C array syntax: `T name[N]` (byte buffers).  The alignas
            # prefix (if any) sits before the type.  An init (e.g. "{}" for
            # zero-filled byte storage) is appended as ` = {init}`.
            #
            # The raw-C form carries no shape: Fortran storage is FLAT and
            # column-major, so the declared size is the PRODUCT of the
            # extents — the same ``" * ".join`` the file-scope raw-C-array
            # path writes (``_emit_global_var``).  Joining the extents for
            # C++'s own multi-dim declarator would be wrong twice over: that
            # declarator means ROW-major, and ``T name[0, 0]`` is a comma
            # expression the compiler rejects outright ("expected ']' before
            # ',' token" — a rank-2 PARAMETER array with a zero extent, e.g.
            # gfortran.dg/transpose_5.f90).  One rule, both scopes.
            elem_str = emit_type(cpp_type.element_type)
            size_expr = " * ".join(cpp_type.extents)
            init_suffix = ""
            if stmt.init_expr is not None:
                init_suffix = f" = {stmt.init_expr.render(emit_type)}"
            elif stmt.init is not None:
                init_suffix = f" = {stmt.init}"
            lines.append("    " * indent + f"{prefix}{elem_str} {stmt.name}[{size_expr}]{init_suffix};{comment}")
            return
        if cpp_type.owning_descriptor:
            # Local ALLOCATABLE/POINTER array: the declaration IS the native
            # descriptor object, value-initialized to the UNALLOCATED state
            # (data pointer null), exactly the object a module-scope one
            # defines.  No dimension arguments — the shape is runtime state
            # the ALLOCATE writes — and no ``set_lbound``: an unallocated
            # descriptor has no bounds to correct, so the lower bounds ride
            # with the ALLOCATE.  A module ALLOCATABLE array needs no
            # initializer at all (a static object is zero-initialized); a
            # BODY-LOCAL one does, or its data pointer is indeterminate.
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name} = {{}};{comment}")
            return
        if cpp_type.view_base:
            # Non-owning view over externally-owned storage (COMMON member):
            # `arr<T> name((T*)::base_, {e1, e2})` — the shape is declared but
            # nothing is allocated; the base symbol owns the storage and the
            # F2C_COMMON binding re-points the view at the member's offset.
            # The `::` qualification is required: a local symbol may legally
            # shadow the block base (COMMON /SYSTEM/ SYSTEM → system_).
            elem_str = emit_type(cpp_type.element_type)
            view_dims = "{" + dim_args + "}"
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name}(({elem_str}*)::{cpp_type.view_base}, {view_dims});{comment}")
        elif stmt.init_expr is not None:
            _ie = stmt.init_expr.render(emit_type)
            _iv = _ie.strip()
            if _is_poly_array_type(cpp_type) and _iv == "{}":
                lines.append("    " * indent
                             + f"{prefix}{cpp_type_str} {stmt.name} = {{}};{comment}")
                return
            if len(cpp_type.extents) > 1 and _iv.startswith('{') \
                    and _iv.endswith('}'):
                # A rank>=2 ``arr`` cannot take a flat element list: its
                # initializer-list constructor derives the shape from the
                # list LENGTH, so ``arr<T,2> b = {1..6}`` came out with
                # extents {6, 0} — every later section on it read garbage.
                # The flat list is the column-major element order of the
                # declared shape, so it initializes the dims-carrying
                # constructor instead — the same form the ``init`` path below
                # and the file-scope path emit.
                init = (f"(std::array<int, {len(cpp_type.extents)}>"
                        f"{{{dim_args}}}, {_iv})")
            elif _is_scalar_fill_init(_iv) or stmt.init_is_scalar_fill:
                # A SCALAR initializer on an array declaration fills every
                # element (F2018: equivalently ``(/ (v, i=1,n) /)``), which
                # is the container's ``(dims, value)`` constructor.  The
                # ``= value`` spelling below is for an ARRAY-VALUED
                # initializer; a scalar there was a conversion no container
                # has (``character(12) :: r(2,3,4) = '0123456789AB'``,
                # gap_dg_arrayio_6).  A bare NAME is decided by the
                # initializer's type, not its text — see
                # ``CppVarDecl.init_is_scalar_fill``.
                if len(cpp_type.extents) == 1:
                    init = f"({dim_args}, {_iv})"
                else:
                    init = (f"(std::array<int, {len(cpp_type.extents)}>"
                            f"{{{dim_args}}}, {_iv})")
            else:
                init = f" = {_ie}"
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name}{init};{comment}")
        elif stmt.init is not None:
            # An initialized array declaration, in the two forms the
            # file-scope path uses:
            #   element list  `arr<T> v = {304, 0, ...}`   (init already braced)
            #   scalar fill   `arr<T> v(12, 3)`            (dims, value)
            # A body-local static array needs it: its declaration is the
            # single initialization, so a DATA value cannot live in a
            # per-call assignment (gap_data_array_crosscall).
            _iv = stmt.init.strip()
            if _iv.startswith('{'):
                # Brace init.  A 1-D ``arr`` takes its initializer-list ctor
                # (dim derived from the list length); a rank>=2 ``arr`` needs
                # the dims+initializer-list ctor, because the flat element
                # list alone cannot carry the shape — the same form the
                # file-scope path emits (_emit_global_var).
                init = (f" = {_iv}" if len(cpp_type.extents) == 1
                        else f"(std::array<int, {len(cpp_type.extents)}>"
                             f"{{{dim_args}}}, {_iv})")
            elif _is_scalar_fill_init(_iv) or stmt.init_is_scalar_fill:
                # The SAVE hoist moves an array declaration's ``init_expr``
                # into the raw ``init`` field (so the emitter renders the
                # array form), and a bare NAME carries no shape cue at all —
                # the flag is what survives that move.
                if len(cpp_type.extents) == 1:
                    init = f"({dim_args}, {_iv})"
                else:
                    # The scalar-fill constructor takes the SHAPE as one
                    # ``std::array<int, N>``, never as N separate arguments:
                    # ``arr<T,2> a(2, 2, v)`` matches no constructor at all
                    # (the two-int form is the rank-1 ``(dims, value)``).
                    init = (f"(std::array<int, {len(cpp_type.extents)}>"
                            f"{{{dim_args}}}, {_iv})")
            else:
                # An ARRAY-VALUED initializer (``RESHAPE(...)``, a function
                # reference): it is a value, not a fill scalar, so it
                # initializes the object itself.  The ``(dims, value)`` form
                # tries to convert the value to an ELEMENT and matches no
                # constructor for an array operand.
                init = f" = {_iv}"
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name}{init};{comment}")
        elif local_array_is_farrs(cpp_type):
            # A body-local array whose shape is a compile-time fact AND
            # whose every reference is a scalar element subscript takes the
            # same inline-storage type a module explicit-shape array gets:
            # the extents become template arguments and the offset folds to
            # a constant.  What distinguishes it from the ``f2c::arr`` it
            # replaces is STORAGE — ``farrs``'s only member is ``T _buf[N]``,
            # so the declaration allocates nothing, where ``arr`` holds an
            # heap storage and malloc/frees on every
            # construction.  For the NASTRAN cdcomp/cloop idiom
            # (``cloop``/``cxloop`` called ~200K times per deck) that is
            # ~600K malloc/free pairs, ~11% of D07-02-2A's instructions
            # (tests/perf/perf_small_local_arr.f: 4.64ms -> 1.70ms per run,
            # against gfortran's 1.47ms).
            #
            # No dims argument is written: the extents ARE the type, so the
            # declaration reads as the Fortran ``DOUBLE PRECISION X1(2)``
            # does minus the repeated shape.  That also keeps ``farrs`` an
            # AGGREGATE — declaring any constructor here would silently kill
            # the braced initialization generated code uses for character
            # arrays (``= {"A0", ...}``), which cost 25 e2e cases when tried.
            elem_str = emit_type(cpp_type.element_type)
            _lbs = [str(b).strip() for b in (cpp_type.lower_bounds or [])]
            _spec = ", ".join(
                [str(e).strip() for e in cpp_type.extents]
                + (_lbs if len(_lbs) == len(cpp_type.extents)
                   else ["1"] * len(cpp_type.extents)))
            from src.abi.names import farrs_type_name
            lines.append("    " * indent
                         + f"{prefix}{farrs_type_name(elem_str, _spec)} "
                           f"{stmt.name};{comment}")
        elif _is_poly_array_type(cpp_type):
            # An UNLIMITED POLYMORPHIC array (``class(*), allocatable :: x(:)``)
            # is the tag-carrying DESCRIPTOR, not a container: it has no
            # dimensions constructor at all, and its value-initialized form IS
            # its disassociated state (null storage, no type) — the same
            # initializer the initialized spelling of the declaration emits.
            # ``(dims)`` here built a constructor call no such type declares
            # (measured: gap_dg_pr113363's ASSOCIATE temp, whose selector is a
            # polymorphic array function result:
            # "no matching function for call to
            # 'f2c::poly_array<1>::poly_array(int)'").
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name} = {{}};{comment}")
        else:
            # --finit-local-zero: declaration = assignment (fill ctor),
            # mirroring gfortran's opt-in flag.  Default (flag off):
            # uninitialized, exactly gfortran's default.
            if cpp_type.zero_init:
                elem_str = emit_type(cpp_type.element_type)
                init = f"({{{dim_args}}}, {elem_str}{{}})"
            else:
                init = f"({dim_args})"
            lines.append("    " * indent
                         + f"{prefix}{cpp_type_str} {stmt.name}{init};{comment}")
    else:
        _emit_scalar_var_decl(stmt, prefix, cpp_type_str, cpp_type, comment,
                              lines, indent)
        return
    # Non-standard lower bounds → emit set_lbound calls after declaration
    if isinstance(cpp_type, CppArrayType) and cpp_type.extents:
        lbs = cpp_type.lower_bounds
        if lbs and any(lb != "1" for lb in lbs):
            for dim_idx, lb in enumerate(lbs):
                if lb != "1":
                    lines.append("    " * indent + f"{stmt.name}.set_lbound({dim_idx}, {lb});")


def _is_poly_array_type(cpp_type: CppArrayType) -> bool:
    """Whether *cpp_type* renders as the polymorphic ARRAY DESCRIPTOR.

    The predicate is the same one ``abi.types.type_to_string`` reads to spell
    ``f2c::poly_array<N>`` — ``is_poly_array_element`` on the ELEMENT type —
    so the declaration form and the type name cannot disagree about which
    object is being declared.
    """
    from src.cpp_ir.cpp_types import is_poly_array_element
    return is_poly_array_element(cpp_type.element_type)


def _var_decl_prefix(stmt: CppVarDecl) -> str:
    """Compute the C++ declaration prefix (alignas/constexpr/static/const/extern).

    ``alignas`` is an attribute-specifier-seq and may only appear BEFORE the
    decl-specifier-seq or after the declarator-id (C++17 [dcl.spec.general]):
    ``static alignas(16) char b[16]`` is ill-formed, ``alignas(16) static
    char b[16]`` is not.  Storage-class specifiers then precede the other
    decl-specifiers (``static constexpr int x``; the reverse does not
    compile).
    """
    prefix = ""
    if stmt.alignas:
        prefix += f"alignas({stmt.alignas}) "
    if stmt.is_static:
        prefix += "static "
    if stmt.is_constexpr:
        prefix += "constexpr "
    if stmt.is_const and not stmt.is_constexpr:
        prefix += "const "
    if stmt.is_extern:
        prefix += "extern "
    return prefix


def _emit_scalar_var_decl(stmt: CppVarDecl, prefix: str, cpp_type_str: str,
                          cpp_type: CppType, comment: str,
                          lines: List[str], indent: int) -> None:
    """Emit a scalar (non-array) variable declaration."""
    # Structural check — the rendered type string is not a reliable
    # string-identification source: a common_ref<f2c::fstring<N>> also
    # contains 'fstring' but is not a CppStringType.
    is_string = isinstance(cpp_type, CppStringType)
    # USE-imported cross-file module variable: bind the Fortran-mangled
    # linker symbol once as a local reference alias
    # ``auto &local = F2C_ABI_MODULE(mod, orig);`` — the alias names the
    # exact storage the defining module provides, and every reference in
    # the body was rewritten to the alias by the lowering pass.
    if (is_auto_cpp_type(cpp_type)
            and isinstance(stmt.init_expr, CppVariableRef)
            and stmt.init_expr.module_name):
        lines.append("    " * indent
                     + f"auto &{stmt.name} = {stmt.init_expr.render(emit_type)};{comment}")
        return
    if (isinstance(cpp_type, CppReferenceType)
            and is_auto_cpp_type(cpp_type.pointee_type)
            and stmt.init_expr is not None):
        ref_op = "&&" if cpp_type.is_rvalue else "&"
        lines.append("    " * indent
                     + f"auto {ref_op}{stmt.name} = {stmt.init_expr.render(emit_type)};{comment}")
        return
    if stmt.init_expr is not None:
        from src.cpp_ir.expressions import CppFunctionCall
        # Structural 铁律 6: the ``{0}`` brace-zero form renders from a
        # CppLiteral whose value is ``"{0}"`` (raw ``init="{0}"`` strings
        # auto-convert to CppLiteral in __post_init__).  Test the value
        # directly, never the rendered text.
        if stmt.init_direct and isinstance(stmt.init_expr, CppTemplateInstantiation):
            init = "(" + ", ".join(arg.render(emit_type) for arg in stmt.init_expr.ctor_args) + ")"
        elif stmt.init_direct and isinstance(stmt.init_expr, CppFunctionCall):
            init = "(" + ", ".join(arg.render(emit_type) for arg in stmt.init_expr.args) + ")"
        elif is_string and isinstance(stmt.init_expr, CppLiteral) \
                and stmt.init_expr.value == "{0}":
            init = ""  # CppStringType cannot be zero-initialized with {0}
        else:
            init = f" = {stmt.init_expr.render(emit_type)}"
    elif is_string:
        lines.append("    " * indent + f"{prefix}{cpp_type_str} {stmt.name};{comment}")
        return
    elif stmt.init is not None:
        init = f" = {stmt.init}"
    else:
        init = ""
    lines.append("    " * indent + f"{prefix}{cpp_type_str} {stmt.name}{init};{comment}")


def _emit_for(stmt: CppFor, lines: List[str], indent: int) -> None:
    """Emit a for loop."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"for ({stmt.init}; {cond}; {stmt.incr})" + " {")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_while(stmt: CppWhile, lines: List[str], indent: int) -> None:
    """Emit a while loop."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"while ({cond})" + " {")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_if(stmt: CppIf, lines: List[str], indent: int) -> None:
    """Emit an if statement."""
    cond = stmt.cond_obj.render(emit_type) if stmt.cond_obj else ""
    lines.append("    " * indent + f"if ({cond})" + " {")
    for s in stmt.then_body:
        _emit_statement(s, lines, indent + 1)
    if stmt.else_body:
        # Single CppIf in else_body → emit as `} else if (cond) {` for readability
        if len(stmt.else_body) == 1 and isinstance(stmt.else_body[0], CppIf):
            eif = stmt.else_body[0]
            econd = eif.cond_obj.render(emit_type) if eif.cond_obj else ""
            lines.append("    " * indent + f"}} else if ({econd})" + " {")
            for s in eif.then_body:
                _emit_statement(s, lines, indent + 1)
            # Flatten remaining else chain
            _emit_else_chain(eif.else_body, lines, indent)
        else:
            lines.append("    " * indent + "} else {")
            for s in stmt.else_body:
                _emit_statement(s, lines, indent + 1)
            lines.append("    " * indent + "}")
    else:
        lines.append("    " * indent + "}")


def _emit_else_chain(else_body: List, lines: List[str], indent: int) -> None:
    """Emit the tail of an else-if chain (else / else if ...)."""
    if not else_body:
        lines.append("    " * indent + "}")
        return
    if len(else_body) == 1 and isinstance(else_body[0], CppIf):
        eif = else_body[0]
        econd = eif.cond_obj.render(emit_type) if eif.cond_obj else ""
        lines.append("    " * indent + f"}} else if ({econd})" + " {")
        for s in eif.then_body:
            _emit_statement(s, lines, indent + 1)
        _emit_else_chain(eif.else_body, lines, indent)
    else:
        lines.append("    " * indent + "} else {")
        for s in else_body:
            _emit_statement(s, lines, indent + 1)
        lines.append("    " * indent + "}")


def _case_body_declares(body: List[CppStatement]) -> bool:
    """Does this case body declare a variable at its own top level?

    A C++ *case label* does not introduce a scope, so every label of one
    ``switch`` shares one block: a declaration emitted under one label is
    "jumped over" by the implicit fall-through from the label before it and
    by the dispatch itself — ``error: jump to case label`` / ``note: crosses
    initialization of 'X'``.  Fortran's CASE construct is *not* a scoping unit
    either (F2018 11.1.3), so nothing in the source forbids this; the
    translator has to introduce the brace block on the C++ side.

    Fortran statements whose lowering materializes a temporary (a hidden
    CHARACTER result buffer, a ``_do_end_<n>`` bound, a ``_f2c_sw_val_<n>``
    from a nested if-chain SELECT, an array-result or descriptor temp) put
    that declaration at the top of the statement list that becomes the CASE
    body, so this is where the error surfaces.  Only the *top level* is
    inspected: every construct that nests a body (if / for / while / WHERE /
    FORALL / compound) already emits its own braces, so a declaration inside
    one is in a scope of its own.

    EVERY declaration counts, not only the ones with an explicit
    initializer: jumping a non-trivially-destructible/constructible variable
    is equally ill-formed, and the transpiler cannot know whether a runtime
    type's default constructor is trivial.
    """
    return any(isinstance(s, CppVarDecl) for s in body)


def _emit_switch(stmt: CppSwitch, lines: List[str], indent: int) -> None:
    """Emit a switch statement.

    A branch may carry several labels that share one body (a Fortran
    ``CASE (1, 2)``), emitted as consecutive ``case`` labels ahead of the
    body — see ``CppCase.extra_labels``.

    A case body that declares a variable is emitted inside its own brace
    block — see ``_case_body_declares`` for why.  Bodies without a
    declaration are emitted bare, so the common ``case 1: ... break;`` keeps
    the shape it has always had.
    """
    expr = stmt.expr_obj.render(emit_type) if stmt.expr_obj else ""
    lines.append("    " * indent + f"switch ({expr})" + " {")
    for c in stmt.cases:
        if c.is_default:
            lines.append("    " * (indent + 1) + "default:")
        else:
            lines.append("    " * (indent + 1) + f"case {c.value}:")
            for label in c.extra_labels:
                lines.append("    " * (indent + 1) + f"case {label}:")
        if not c.body:
            lines.append("    " * (indent + 2) + "break;")
            continue
        if _case_body_declares(c.body):
            lines[-1] += " {"
            for s in c.body:
                _emit_statement(s, lines, indent + 2)
            lines.append("    " * (indent + 1) + "}")
            continue
        for s in c.body:
            _emit_statement(s, lines, indent + 2)
    lines.append("    " * indent + "}")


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
            from src.abi.names import hollerith_format_text_fn_name as _hft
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
    from src.type_mapping import (fstring_type_name,
                                  fortran_descriptor_type_name)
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
    body.append(f"{itype} _f2c_dtio_unit = {unit_init};")
    from src.type_mapping import fortran_descriptor_type_name as _fdt
    body.append(f"{_fdt(itype, 1)} _f2c_dtio_vlist = {{}};")
    if stmt.iostat_var is not None:
        iostat_arg = "&(" + _render_iostat_arg(stmt.iostat_var) + ")"
    else:
        body.append(f"{itype} _f2c_dtio_iostat = 0;")
        iostat_arg = "&_f2c_dtio_iostat"
    from src.type_mapping import fstring_type_name as _fst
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
        parts = [f"{_RN('open')}().newunit({stmt.newunit_var})"]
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
    if stmt.status_expr:
        lines.append(ind + f'{_RN('close')}({stmt.unit}).status({stmt.status_expr.render()});')
    elif stmt.status:
        lines.append(ind + f'{_RN('close')}({stmt.unit}).status("{stmt.status}");')
    else:
        lines.append(ind + f"{_RN('close')}({stmt.unit});")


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


def _emit_where(stmt: CppWhereStmt, lines: List[str], indent: int) -> None:
    """Emit a WHERE construct as a for-loop with element-wise masking.

    Outer WHERE (``loop_bound`` non-empty)::
        { f2c_integer const _f2c_where_n = <loop_bound>;
          for (f2c_integer _f2c_wi = 1; _f2c_wi <= _f2c_where_n; _f2c_wi++) {
              if (<mask_var>) {
                  <body>
              } else if (<elsewhere_mask>) {
                  <elsewhere_body>
              } else {
                  <elsewhere_body>
              }
          }
        }

    Nested WHERE (``loop_bound`` empty — inside another WHERE):
        just the if-else chain without the for-loop wrapper.
    """
    ind = "    " * indent
    iv = stmt.loop_var

    if stmt.loop_bound:
        # ── Outer WHERE: one masked pass PER BRANCH ──
        # F2018 10.2.3 defines WHERE and each ELSEWHERE as a MASKED ASSIGNMENT
        # over the whole array, executed one after the other — not as a
        # per-element if/else.  The order is observable whenever the branches
        # write different sections of the same array: the corpus case
        # ``WHERE(LDA) UDA1L(1:5) = UDA1R(2:6) ELSEWHERE UDA1L(2:6) =
        # UDA1R(6:2:-1)`` leaves positions 3 and 5 holding the ELSEWHERE
        # values, because that pass runs last and rewrites them — which is
        # what gfortran and ifx print [2,0,5,0,3,0].  An interleaved if/else
        # wrote the first branch's value last and printed [2,0,4,0,6,0]
        # (measured: gap_dg_where_1).
        #
        # An element is selected by a branch when its mask holds AND no
        # EARLIER branch selected it (``!m0 && !m1 && ... && mN``), which is
        # the same selection the if/else chain expressed, now stated per
        # branch so each pass is a full sweep.
        lines.append(ind + "{")
        _it = default_int_type_name(stmt.int_width)
        if stmt.mask_init:
            lines.append(ind + "    " + stmt.mask_init)
        for _pre in stmt.prelude:
            _emit_statement(_pre, lines, indent + 1)
        lines.append(ind + f"    {_it} const _f2c_where_n = {stmt.loop_bound};")
        _earlier: List[str] = []
        _branches: List[tuple] = [(stmt.mask_var, stmt.body, True)]
        for ew in stmt.elsewhere:
            _branches.append((ew.mask, ew.body, False))
        # Every mask is evaluated ONCE, BEFORE any branch assigns (F2018
        # 10.2.3: the construct's masks are evaluated before its assignments).
        # The masks routinely name the array the branches write --
        # ``WHERE(la) la = .false. ELSEWHERE la = .true.`` -- so reading one
        # inside its own pass saw the rows the earlier branch had already
        # rewritten, and an element the first branch had cleared then matched
        # the ELSEWHERE mask too (measured: gap_dg_where_1).  One boolean
        # array per branch states the mask as the value it had on entry; the
        # per-branch sweep below then only reads those.
        from src.abi.names import default_logical_type_name as _dlt
        _mask_arrays: List[str] = []
        for _i, (_mask, _body, _is_where) in enumerate(_branches):
            if not _mask:
                _mask_arrays.append("")
                continue
            _mn = f"_f2c_wmask_{_i}"
            _mask_arrays.append(_mn)
            lines.append(ind + f"    f2c::array<{_dlt(stmt.int_width)}> "
                               f"{_mn}(_f2c_where_n);")
            lines.append(ind + f"    for ({_it} {iv} = 1; {iv} <= _f2c_where_n; {iv}++) {{")
            lines.append(ind + f"        {_mn}({iv}) = {_mask};")
            lines.append(ind + "    }")
        for _i, (_mask, _body, _is_where) in enumerate(_branches):
            _cond = list(_earlier)
            _mn = _mask_arrays[_i]
            if _mn:
                _cond.append(f"{_mn}({iv})")
            lines.append(ind + f"    for ({_it} {iv} = 1; {iv} <= _f2c_where_n; {iv}++) {{")
            if _is_where and not _mask:
                # A WHERE with no mask is not a WHERE at all; emit the body
                # unchanged rather than inventing a selection.
                for s in _body:
                    _emit_statement(s, lines, indent + 2)
            elif _cond:
                lines.append(ind + f"        if ({' && '.join(_cond)}) {{")
                for s in _body:
                    _emit_statement(s, lines, indent + 3)
                lines.append(ind + "        }")
            else:
                for s in _body:
                    _emit_statement(s, lines, indent + 2)
            lines.append(ind + "    }")
            if _mn:
                _earlier.append(f"!{_mn}({iv})")
        lines.append(ind + "}")
    else:
        # ── Nested WHERE: if-else chain only (no loop) ──
        _emit_where_chain(stmt, lines, ind, indent + 1, indent,
                          indent + 1, "")


def _emit_where_chain(stmt: CppWhereStmt, lines: List[str], ind: str,
                      body_indent: int, body_indent_nomask: int,
                      else_indent: int, pad: str) -> None:
    """Emit the WHERE if-else chain (mask + ELSEWHERE branches).

    A nested WHERE's PRELUDE — the temporaries that hold its array-valued
    masks and right-hand sides — belongs to this chain: the values are
    evaluated once per enclosing position, before any branch assigns, and the
    chain's own statements read them by element.  Dropping it emitted reads of
    names nothing declared (measured: where_construct's nested
    ``where (a > 1) ... elsewhere ...``).
    """
    for _pre in stmt.prelude:
        _emit_statement(_pre, lines, body_indent)
    if stmt.mask_var:
        lines.append(ind + f"{pad}if ({stmt.mask_var}) {{")
        for s in stmt.body:
            _emit_statement(s, lines, body_indent)
    else:
        for s in stmt.body:
            _emit_statement(s, lines, body_indent_nomask)
    for ew in stmt.elsewhere:
        if ew.mask:
            lines.append(ind + f"{pad}}} else if ({ew.mask}) {{")
        else:
            lines.append(ind + f"{pad}}} else {{")
        for s in ew.body:
            _emit_statement(s, lines, else_indent)
    if stmt.mask_var:
        lines.append(ind + f"{pad}}}")


def _emit_forall(stmt: CppForallStmt, lines: List[str], indent: int) -> None:
    """Emit a FORALL construct as nested for-loops."""
    ind = "    " * indent
    lines.append(ind + "{")
    for idx in stmt.indices:
        _it = default_int_type_name(stmt.int_width)
        lines.append(ind + f"    for ({_it} {idx.var} = {idx.start}; {idx.var} <= {idx.end}; {idx.var} += {idx.step}) {{")
    if stmt.mask_var:
        lines.append(ind + f"        if ({stmt.mask_var}) {{")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 3 if stmt.mask_var else indent + 2)
    if stmt.mask_var:
        lines.append(ind + "        }")
    for _ in stmt.indices:
        lines.append(ind + "    }")
    lines.append(ind + "}")


def _emit_statement(stmt: CppStatement, lines: List[str], indent: int) -> None:
    """Dispatch to the right emitter based on type."""
    _emit_source_line_directive(stmt, lines)
    # Type → emitter registry (H10): replaces the 23-branch isinstance chain.
    handler = _EMIT_STMT_DISPATCH.get(type(stmt))
    if handler is not None:
        handler(stmt, lines, indent)
        return
    # Unknown statement node: fail loudly instead of silently dropping
    # it from the output (audit finding 20 — a silently skipped
    # statement yields compiling-but-wrong C++).
    raise PipelineError(
        f"emitter: no emission rule for statement type "
        f"{type(stmt).__name__}")


def _emit_preprocessor_choice(stmt: CppPreprocessorChoice, lines: List[str], indent: int) -> None:
    for arm in stmt.arms:
        lines.append(arm.directive)
        for child in arm.body:
            _emit_statement(child, lines, indent)
    lines.append(stmt.end_directive)


def _emit_compound(stmt: CppCompound, lines: List[str], indent: int) -> None:
    lines.append("    " * indent + "{")
    for s in stmt.stmts:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")


def _emit_expr_stmt(stmt: CppExprStmt, lines: List[str], indent: int) -> None:
    lines.append("    " * indent + f"{stmt.expr_obj.render(emit_type)};")


def _emit_using_stmt(stmt: CppUsingStmt, lines: List[str], indent: int) -> None:
    """Emit a block-scoped C++ ``using`` directive or declaration."""
    pad = "    " * indent
    if stmt.names:
        targets = ", ".join(f"{stmt.namespace}::{n}" for n in stmt.names)
        lines.append(f"{pad}using {targets};")
    else:
        lines.append(f"{pad}using namespace {stmt.namespace};")


def _emit_preproc_directive(stmt: CppPreprocDirective, lines: List[str],
                            indent: int) -> None:
    """Emit a C preprocessor directive verbatim (column 0, no semicolon).

    ``#ifdef``/``#else``/``#endif`` are emitted flush left so the C++
    compiler sees exactly ``#ifdef FOO`` — a leading indent would become part
    of the directive line and is harmless, but column 0 matches the source.
    """
    lines.append(stmt.text)


def _emit_omp_directive(stmt: CppOmpDirective, lines: List[str],
                        indent: int) -> None:
    """Emit an OpenMP pragma at column 0.

    Column 0 for the same reason a cpp directive is emitted there: the pragma
    is not part of the C++ statement sequence, and the source spelling is what
    the compiler is expected to see.  ``payload`` already carries the C
    spelling (the Fortran->C translation happens once, in lowering), so this
    adds only the keyword — a second translation here would be a second
    answer.
    """
    lines.append(f"#pragma omp {stmt.payload}")


def _emit_return(stmt: CppReturn, lines: List[str], indent: int) -> None:
    if stmt.value_expr is not None:
        lines.append("    " * indent + f"return {stmt.value_expr.render(emit_type)};")
    else:
        lines.append("    " * indent + "return;")


def _emit_goto(stmt: CppGoto, lines: List[str], indent: int) -> None:
    if stmt.name:
        lines.append("    " * indent + f"goto {stmt.name};")
    else:
        lines.append("    " * indent + f"goto label_{stmt.label};")


def _emit_continue(stmt: CppContinue, lines: List[str], indent: int) -> None:
    lines.append("    " * indent + "continue;")


def _emit_break(stmt: CppBreak, lines: List[str], indent: int) -> None:
    lines.append("    " * indent + "break;")


def _emit_label(stmt: CppLabel, lines: List[str], indent: int) -> None:
    if stmt.name:
        lines.append("    " * (indent - 1) + f"{stmt.name}:;")
    else:
        lines.append("    " * (indent - 1) + f"label_{stmt.label}:;")


def _guard_param_is_partial(param: CppParam) -> bool:
    return any(arm.param is None or (arm.param.guard_arms and _guard_param_is_partial(arm.param))
               for arm in param.guard_arms)


def _render_guarded_param_choice(
    param: CppParam,
    base_used: Set[str],
    render: Callable[[CppParam, Set[str]], str],
    *,
    comma: bool,
    trailing_comma: bool = False,
) -> tuple[str, Set[str]]:
    lines: list[str] = []
    branch_names: set[str] = set()
    for arm in param.guard_arms:
        lines.append(arm.directive)
        if arm.param is None:
            continue
        branch_used = set(base_used)
        if arm.param.guard_arms:
            nested, branch_used = _render_guarded_param_choice(
                arm.param, branch_used, render, comma=comma, trailing_comma=trailing_comma)
            lines.append(nested.strip("\n"))
        else:
            lines.append(
                (", " if comma else "")
                + render(arm.param, branch_used)
                + (", " if trailing_comma else "")
            )
        branch_names.update(branch_used)
    lines.append(param.guard_end_directive)
    return "\n" + "\n".join(lines) + "\n", branch_names


def _render_guarded_params(params: List[CppParam], render: Callable[[CppParam, Set[str]], str]) -> str:
    """Render independent guarded parameters without multiplying their arms."""
    result = ""
    used: Set[str] = set()
    has_previous = False
    partial = _guard_param_is_partial

    for idx, param in enumerate(params):
        if not param.guard_arms:
            if has_previous:
                result += ", "
            result += render(param, used)
            has_previous = True
            continue
        optional = partial(param)
        if optional and not has_previous:
            has_following = idx + 1 < len(params)
            rendered, arm_names = _render_guarded_param_choice(
                param, used, render, comma=False, trailing_comma=has_following
            )
            result += rendered
            used.update(arm_names)
            continue
        if not optional and has_previous:
            result += ", "
        rendered, arm_names = _render_guarded_param_choice(param, used, render, comma=optional)
        result += rendered
        used.update(arm_names)
        has_previous = True
    return result


def _lambda_params_text(stmt: CppLambda) -> str:
    """Render a lambda's parameter list (the ``(a, b)`` of its signature).

    Shared by the lambda form and the recursive form, so the two spellings
    of one procedure's signature cannot drift.
    """
    return _render_guarded_params(stmt.params, lambda p, _used:
        f"void* {param_void_ptr_name(p)}" if p.is_void_ptr else f"{emit_type(p.type)} {p.name}")


def _recursive_lambda_type(stmt: CppLambda) -> str:
    """Rendered C++ type of a recursive internal procedure.

    One spelling, read by both emission forms of the same procedure (its
    forward declaration and its assignment) so the two cannot disagree.
    """
    from src.abi.names import recursive_proc_type_name
    return recursive_proc_type_name(
        emit_type(stmt.return_type) if stmt.return_type else "void",
        _lambda_params_text(stmt))


def _emit_lambda(stmt: CppLambda, lines: List[str], indent: int) -> None:
    ret = ""
    if stmt.return_type:
        ret = f" -> {emit_type(stmt.return_type)}"
    params = _lambda_params_text(stmt)
    # A procedure that reaches itself cannot be an `auto` lambda: the
    # self-reference inside the body needs the type `auto` would still be
    # deducing from that very body (g++: "use of 'f' before deduction of
    # 'auto'").  A named callable object's type is known before its body is
    # read, so the same body compiles unchanged — only the declaration
    # changes.  The FORTRAN property that forces this is that the child is a
    # member of a call cycle; the lowering decides it and this layer spells
    # it.  ``declare_only`` is the forward declaration: siblings inside one
    # cycle reference each other by name, and no ordering can put every
    # name before its user, so the loop-invariant half (the name and its
    # type) is bound first for all of them and only then is each body read
    # (see ``_lower_contains_lambdas``).
    if stmt.is_recursive:
        ty = _recursive_lambda_type(stmt)
        if stmt.declare_only:
            lines.append("    " * indent + f"{ty} {stmt.name};")
            return
        # The type was bound by the forward declaration that precedes this
        # body, so this statement only assigns it (repeating the type would
        # be a redeclaration).
        decl = stmt.name
    else:
        decl = f"auto {stmt.name}"
    lines.append("    " * indent
                 + f"{decl} = [{stmt.capture}]({params}){ret}" + " {")
    # Void* dereference block (same as CppFunction)
    deref_lines, _ = expand_void_params(stmt.params)
    if deref_lines:
        for dl in deref_lines:
            lines.append("    " * (indent + 1) + dl)
        lines.append("")
    for s in stmt.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "};")


_EMIT_STMT_DISPATCH: Dict[type, Callable[[Any, List[str], int], None]] = {
    CppPreprocessorChoice: _emit_preprocessor_choice,
    CppCompound: _emit_compound,
    CppVarDecl: _emit_var_decl,
    CppExprStmt: _emit_expr_stmt,
    CppUsingStmt: _emit_using_stmt,
    CppPreprocDirective: _emit_preproc_directive,
    CppOmpDirective: _emit_omp_directive,
    CppReturn: _emit_return,
    CppFor: _emit_for,
    CppWhile: _emit_while,
    CppIf: _emit_if,
    CppGoto: _emit_goto,
    CppContinue: _emit_continue,
    CppBreak: _emit_break,
    CppLabel: _emit_label,
    CppSwitch: _emit_switch,
    CppLambda: _emit_lambda,
    CppWriteStmt: _emit_write,
    CppDefinedIoWriteStmt: _emit_defined_io_write,
    CppIolengthStmt: _emit_iolength,
    CppReadStmt: _emit_read,
    CppOpenStmt: _emit_open,
    CppCloseStmt: _emit_close,
    CppInquireStmt: _emit_inquire,
    CppRewindStmt: _emit_rewind,
    CppBackspaceStmt: _emit_backspace,
    CppEndfileStmt: _emit_endfile,
    CppWhereStmt: _emit_where,
    CppForallStmt: _emit_forall,
}


# ── Function emission ───────────────────────────────────────────

def _render_function_return_type(func: CppFunction) -> str:
    """Render a guarded return type without hiding preprocessor directives."""
    if func.guarded_return_type is None:
        return "void" if is_void_cpp_type(func.return_type) else emit_type(func.return_type)

    def render(param: CppParam) -> str:
        if not param.guard_arms:
            return emit_type(param.type)
        parts: list[str] = []
        for arm in param.guard_arms:
            if arm.param is None:
                raise ValueError("function return type is missing under a source guard")
            parts.extend((arm.directive, render(arm.param)))
        parts.append(param.guard_end_directive)
        return "\n".join(parts) + "\n"

    return render(func.guarded_return_type)


def _emit_function(func: CppFunction, lines: List[str], indent: int) -> None:
    """Emit a function definition."""
    if func.guard_arms:
        for arm in func.guard_arms:
            lines.append(arm.directive)
            if arm.function is not None:
                _emit_function(arm.function, lines, indent)
        lines.append(func.guard_end_directive)
        return
    if func.comment:
        lines.append("    " * indent + f"// {func.comment}")
    if _emit_constructor_body(func, lines, indent):
        return

    ret = _render_function_return_type(func)
    params_str = _emit_function_params(func)
    fn = _emit_function_name(func)
    prefix = "" if func.guarded_return_type is not None else "    " * indent
    static_kw = "static " if func.is_static_helper else ""
    lines.append(prefix + f"{static_kw}{ret} {fn}({params_str})" + " {")
    i = indent + 1

    # Early decls (PARAMETER constants + COMMON bindings) before the void*
    # dereference block: array-parameter views may reference COMMON variables
    # in their extents, so the COMMON bindings must already be in scope.
    if func.early_decls:
        _emit_stmt_seq(func.early_decls, lines, i)
        lines.append("")

    # Void* dereference block — the ABI entry: restore typed references
    # from the raw void* parameters after the early declarations.
    if not func.skip_void_deref:
        deref_lines, _ = expand_void_params(func.params)
        if deref_lines:
            for dl in deref_lines:
                lines.append("    " * i + dl)
            lines.append("")

    # Body
    body_stmts = func.body
    if (
        len(body_stmts) >= 2
        and isinstance(body_stmts[-1], CppReturn)
        and body_stmts[-1].value_expr is None
        and isinstance(body_stmts[-2], CppReturn)
        and body_stmts[-2].value_expr is None
    ):
        body_stmts = body_stmts[:-1]
    _emit_stmt_seq(body_stmts, lines, i)

    _emit_trailing_return(func, lines, i)

    lines.append("    " * indent + "}")


def _emit_stmt_seq(stmts: List[CppStatement], lines: List[str], indent: int) -> None:
    """Emit a statement list, grouping consecutive plain ``common_ref<T>`` declarations."""
    idx = 0
    pad = "    " * indent
    while idx < len(stmts):
        s = stmts[idx]
        cref_type = _groupable_common_ref_type(s)
        if cref_type is None:
            _emit_statement(s, lines, indent)
            idx += 1
            continue
        run_end = idx + 1
        while (
            run_end < len(stmts)
            and run_end - idx < 8
            and _groupable_common_ref_type(stmts[run_end]) == cref_type
        ):
            run_end += 1
        if run_end - idx == 1:
            _emit_statement(s, lines, indent)
        else:
            names = [
                d.name
                for k in range(idx, run_end)
                for d in (stmts[k],)
                if isinstance(d, CppVarDecl)
            ]
            lines.append(f"{pad}{cref_type} {', '.join(names)};")
        idx = run_end


def _groupable_common_ref_type(stmt: CppStatement) -> Optional[str]:
    """Return rendered ``f2c::common_ref<T>`` type when *stmt* is a plain decl."""
    if (
        isinstance(stmt, CppVarDecl)
        and isinstance(stmt.type, CppTemplateType)
        and stmt.type.kind == KIND_COMMON_REF
        and stmt.init_expr is None
        and not stmt.is_static
        and not stmt.is_const
        and not stmt.alignas
        and not stmt.comment
        and not stmt.lead_comment
    ):
        return stmt.type.name
    return None


def _emit_constructor_body(func: CppFunction, lines: List[str],
                           indent: int) -> bool:
    """Emit a BLOCK DATA constructor body; True when handled."""
    if not func.is_constructor:
        return False
    # BLOCK DATA initializers: per-unit unique name, static (internal linkage)
    # so multiple converted BLOCK DATA units never collide at link time.
    # `static` inside `extern "C"` keeps internal linkage — the name is not
    # part of the Fortran ABI surface.
    lines.append("    " * indent +
                 f"__attribute__((constructor)) static void {func.name}() {{")
    for s in func.body:
        _emit_statement(s, lines, indent + 1)
    lines.append("    " * indent + "}")
    return True


def _emit_trailing_return(func: CppFunction, lines: List[str],
                          indent: int) -> None:
    """Ensure a function definition ends with a return statement."""
    has_return = any(isinstance(s, CppReturn) for s in func.body)
    is_void = is_void_cpp_type(func.return_type)
    if is_void and not has_return:
        lines.append("    " * indent + "return;")
    elif not is_void and not has_return:
        # Fortran ABI: the function name IS the return variable name.
        lines.append("    " * indent + f"return {func.name};")


def _bind_c_boundary_type(p: CppParam) -> CppType:
    """The type a BIND(C) by-address parameter's ``*`` is appended to.

    ``CppParam.bind_c_abi_type`` is the C type at the boundary (the ABI layer
    fills it from ``type_mapping.bind_c_interop_element_type``): an array
    dummy is a pointer to its ELEMENT, never ``f2c::array<T, N>*``, and a
    ``character(kind=c_char)`` is ``char``.  ``None`` keeps ``p.type`` — the
    Fortran view type — which is the boundary type for a non-interoperable
    shape.
    """
    return p.bind_c_abi_type if p.bind_c_abi_type is not None else p.type


def _emit_function_params(func: CppFunction) -> str:
    """Build the parameter list string for a function definition."""
    if func.is_program:
        # The PROGRAM ABI entry takes no arguments: native Fortran
        # runtimes call MAIN__() with no parameters.  Command-line
        # arguments are staged by the weak `main` via
        # f2c::init_command_args before forwarding.
        return ""

    def _param_str(p: CppParam, used: Set[str]) -> str:
        if func.is_bind_c:
            # BIND(C): VALUE params by value, everything else a typed pointer
            # (by address).  The pointer keeps its `_p_` name so the in-body
            # deref alias can use the plain Fortran name without collision.
            if p.is_value or p.is_void_ptr is False:
                pname = p.name
                while pname in used:
                    pname = pname + "_"
                used.add(pname)
                return f"{emit_type(p.type)} {pname}"
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            return f"{emit_type(_bind_c_boundary_type(p))}* {pname}"
        if p.is_void_ptr:
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            return f"void* {pname}"
        # The default value (e.g. a padded trailing hidden CHARACTER length
        # slot's ``= -1``) lives in the .h forward declaration
        # (_fmt_fwd_param) — the caller side sees only that declaration.
        # Repeating it on the definition here would trip C++'s
        # "default argument given for parameter" once the .h declares it.
        return f"{emit_type(p.type)} {p.name}"

    return _render_guarded_params(func.params, _param_str)


def _emit_function_name(func: CppFunction) -> str:
    """Compute the C++ symbol name for a function definition.

    Delegates the choice to ``AbiTarget.declared_symbol`` — the single
    authority shared with the forward-declaration path (``emit_fwd_decl``)
    and the lowering-side resolution, so the definition and its declaration
    can never disagree on the spelling.
    """
    if func.is_static_helper:
        return func.name
    return DEFAULT_TARGET.declared_symbol(
        func.name, func.module_name, func.is_bind_c, func.is_program)


# ── Header emission ─────────────────────────────────────────────

def emit_header(tu: CppTranslationUnit) -> str:
    """Emit the ``.h`` file."""
    lines: List[str] = []
    guard = _emit_header_guard(tu, lines)
    # Struct forward declarations first: the extern "C" block below NAMES
    # derived-type structs (a function returning ``json_core``), and C++ lets
    # a declaration use an incomplete return type — so the names must be
    # visible before it, while the complete definitions come after.
    #
    # That order is what lets a struct member's DEFAULT INITIALIZER name a
    # procedure (``void* p = reinterpret_cast<void*>(&F2C_ABI_MODULE(..))``):
    # the initializer is part of the struct definition, so the procedure must
    # be declared before it — a name declared later in the file is not
    # visible there.  Emitting the definitions after the declarations is
    # therefore required, not cosmetic.
    if tu.forward_decls and tu.struct_defs:
        for sd in tu.struct_defs:
            lines.append(f"struct {sd.name};")
        lines.append("")
    # Forward declarations (wrapped in extern "C" for ABI linkage)
    if tu.forward_decls:
        lines.append('extern "C" {')
        for fd in tu.forward_decls:
            if fd.lstrip().startswith('#'):
                lines.append(fd)
                continue
            fds = fd if fd.endswith(';') else fd + ';'
            lines.append(f"    {fds}")
        lines.append("} // extern \"C\"")
        lines.append("")
    struct_names = {sd.name for sd in tu.struct_defs}

    def _type_names_struct(tp: Optional[CppType]) -> bool:
        if tp is None or not struct_names:
            return False
        if isinstance(tp, CppNamedType):
            return tp.name in struct_names
        if isinstance(tp, (CppPointerType, CppReferenceType)):
            return _type_names_struct(tp.pointee_type)
        if isinstance(tp, CppArrayType):
            return _type_names_struct(tp.element_type)
        if isinstance(tp, CppTemplateType):
            import re

            return _type_names_struct(tp.element_type) or any(
                re.search(rf"\b{re.escape(sn)}\b", tp.name) is not None
                for sn in struct_names
            )
        return False

    has_preproc_gvs = any(gv.preproc_directive for gv in tu.global_vars)
    pre_struct_gvs: list[CppGlobalVar] = []
    post_struct_gvs: list[CppGlobalVar] = list(tu.global_vars)
    if tu.struct_defs and tu.global_vars and not has_preproc_gvs:
        pre_struct_gvs = [gv for gv in tu.global_vars if not _type_names_struct(gv.type)]
        post_struct_gvs = [gv for gv in tu.global_vars if _type_names_struct(gv.type)]

    if pre_struct_gvs:
        _emit_header_global_vars(tu, lines, global_vars=pre_struct_gvs)
    _emit_struct_defs(tu, lines)
    # Global vars (in header, as extern)
    if post_struct_gvs:
        _emit_header_global_vars(tu, lines, global_vars=post_struct_gvs)
    _emit_header_module_namespaces(tu, lines)
    lines.append(f"#endif // {guard}")
    return "\n".join(lines)


def _emit_header_guard(tu: CppTranslationUnit, lines: List[str]) -> str:
    """Emit the include guard and runtime includes; returns the guard name."""
    guard_src = tu.header_guard_path or tu.header_name
    guard = re.sub(r"[^A-Za-z0-9_]", "_", guard_src.upper()) \
        if guard_src else "HEADER_H"
    if guard and guard[0].isdigit():
        guard = "F2C_" + guard
    lines.append(f"// Header for: {tu.source_path}")
    lines.append("#pragma once")
    lines.append(f"#ifndef {guard}")
    lines.append(f"#define {guard}")
    lines.append("")
    lines.append('#include "runtime/common.h"')
    lines.append('#include "runtime/abi_mangle.h"')
    for inc in sorted(tu.includes):
        if inc.startswith('"') or inc.startswith("<"):
            lines.append(f"#include {inc}")
        else:
            lines.append(f'#include "{inc}"')
    lines.append("")
    return guard


def _member_shape_is_compile_time(cpp_arr: "CppArrayType") -> bool:
    """True when a struct member array's shape is a compile-time fact.

    The same question ``type_mapping._array_shape_is_compile_time`` answers,
    asked here because the emitter must choose the DECLARATION and the
    authority lives in the type layer.  A member whose shape qualifies is
    inline storage (``farrs``); one whose extent is unknown (an ALLOCATABLE
    member's deferred shape, recorded as the ``"0"`` marker) keeps the
    runtime-extent container.
    """
    if getattr(cpp_arr, 'is_assumed_shape', False):
        return False
    for e in cpp_arr.extents:
        t = str(e).strip()
        if not t.isdigit() or int(t) <= 0:
            return False
    for b in (getattr(cpp_arr, 'lower_bounds', []) or []):
        s = str(b).strip()
        if not (s.lstrip("-").isdigit() and s.lstrip("-") != ""):
            return False
    return True


def _member_init_fits_inline_storage(m: Any) -> bool:
    """Can this member's default initializer fill inline (``farrs``) storage?

    ``farrs`` is an AGGREGATE whose only member is the element buffer, so the
    one initializer it accepts is an element list (``= {2, 4, 6}``) — a
    braced list initializes the buffer's elements, which is exactly the DATA
    initialization Fortran wrote.  Anything else the initializer could be is
    an ARRAY VALUE, and an aggregate has no constructor to take one:
    ``character :: c(3) = transfer('abc','z',3)`` produced "could not convert
    'f2c::arr<f2c::fstring<1>, 1>' to 'f2c::farrs<f2c::fstring<1>, 3, 1>'"
    (measured: gap_dg_pr83864).

    ``farrs`` deliberately has no constructor — a user-declared one would
    make it a non-aggregate and the element-list form would stop working,
    which is why this is answered at the DECLARATION instead: such a member
    keeps the runtime-extent container, whose ``to_arr`` constructor takes
    the value (``arr``'s, stated for exactly this assignment).

    The test is on the SPELLED initializer because that is what C++ sees: a
    braced list either arrives pre-rendered (``= {2, 4, 6}``) or as a literal
    node holding it.  Anything else — a call, a name — is an array value.
    """
    if m.init_expr is not None:
        v = getattr(m.init_expr, 'value', None)
        return isinstance(v, str) and v.lstrip().startswith("{")
    text = m.init or ""
    return (not text) or text.lstrip().startswith("{")


def _member_init_text(m: Any, emit_type: Any) -> str:
    """The ``= <init>`` suffix of one struct member, or ``""``.

    A member's default initializer arrives in one of two forms (the same
    split ``CppVarDecl`` uses): a pre-rendered string (a literal — ``= 2``,
    ``= true``) or a typed expression whose spelling the emitter owns.  The
    expression form is what a procedure-pointer component's default needs —
    the code address of the procedure it names, spelled by the ABI symbol
    authority (``reinterpret_cast<void*>(&F2C_ABI_MODULE(mod, proc))``) —
    and it is the reason this is not just ``m.init``.
    """
    if m.init_expr is not None:
        return f" = {m.init_expr.render(emit_type)}"
    if m.init:
        return f" = {m.init}"
    return ""


def _owning_value_type(t: CppArrayType) -> CppType:
    """The C++ type a component's VALUE has, when it differs from ``t``.

    Same element and rank, without the native-ABI marker that made the member
    a descriptor.  Built as a node, not by editing rendered text.
    """
    return CppArrayType(element_type=t.element_type, extents=list(t.extents))


def _structure_ctor_members(sd: CppStructDef,
                            ) -> Optional[List[Tuple[CppStructMember, CppType]]]:
    """(member, defaulted-parameter type) pairs for a struct's constructor.

    ``None`` when this struct must stay an AGGREGATE — i.e. whenever a braced
    list of its components already initializes it, which is the case unless a
    member cannot be initialized from its component's VALUE.

    A Fortran structure constructor (``a((/1,2,3,4/))``) is emitted as a
    braced list of its component values (``x(1) = {{1,2,3,4}}``), and in a
    conversion context a braced list initializes the target's members — no
    other spelling exists: ``S{...}`` and ``S({...})`` are the same
    initialization, and a parenthesized one is C++20, not C++17.  One member
    kind cannot be initialized at all: an ALLOCATABLE array component's C++
    member is the native-Fortran DESCRIPTOR mirror (``owning_descriptor`` →
    ``f2c::array<T,N,f2c::abi>``).  A descriptor IS the array's allocation
    state, a POD whose first field is the data pointer, and it takes a VALUE
    only through its ``operator=`` overloads — never through a constructor.
    So ``{1,2,3,4}`` was read as descriptor FIELD values ("invalid conversion
    from 'int' to 'void*'") and, with no constructor to fall back on, the
    struct-level list was rejected outright.

    A user-declared constructor is what makes a conversion context work, and
    its parameter is the component's VALUE type — the OWNING container for a
    descriptor member (``f2c::array<T>``), the declared type for every other.
    The owning form is the right default, not the descriptor's: a component
    value that is an array CONSTRUCTOR or a whole-array expression
    (``a((/1,2,3,4/))``) is that container.  A component value that IS an
    ALLOCATABLE array (``t(ia)``) is a descriptor instead — and it needs no
    declaration of its own: the parameter is a template argument, so that
    value deduces its OWN type and the component's assignment takes it.
    Declaring a second overload for it would cost a non-aggregate struct where
    none is needed (``gap_dg_alloc_comp_constructor_7``: the type's only
    assignment uses a keyword actual, leaving the list at ``{1}``).

    Emitted only where a member needs it: a user-declared constructor makes a
    class a NON-aggregate (C++17 [dcl.init.aggr]/1), so declaring one on the
    structs whose all-scalar components already brace-initialize would take
    away the initialization they are built with today.  A member that is a
    STRUCT which has itself become non-aggregate costs nothing either way —
    the enclosing type is no longer an aggregate in that case regardless.

    ``None`` too when any member is a raw C array (``array_extents``): such a
    member cannot be a parameter (it decays to a pointer) and cannot be
    assigned to, so there is no constructor to write — the struct keeps
    today's spelling.
    """
    if not sd.members:
        return None
    params: List[Tuple[CppStructMember, CppType]] = []
    array_member = False
    for m in sd.members:
        if m.guarded_arms is not None:
            return None
        if m.array_extents:
            return None
        t = m.type
        if isinstance(t, CppArrayType) and t.owning_descriptor:
            array_member = True
            params.append((m, _owning_value_type(t)))
        else:
            # A CONTAINER array member (inline ``farrs`` storage included)
            # needs the constructor for the same reason a descriptor does: a
            # component VALUE that is an array — a whole-array name, an
            # expression — cannot initialize the member in a braced list,
            # whose elements would instead become the container's own
            # elements (measured: gap_dg_subref_array_pointer_2's
            # ``t2(a1, 2, 'abc')`` read as ``float``-from-``array<float,2>``).
            # Only intrinsic assignment takes such a value (F2018 10.2.1.3),
            # which is what the constructor's body performs.  A constructor
            # costs nothing for a component written as an ELEMENT list: a
            # braced-init-list is a non-deduced context, so the template is
            # not a candidate there and aggregate initialization still runs.
            if isinstance(t, CppArrayType) and t.extents:
                array_member = True
            # A deferred-length ALLOCATABLE CHARACTER component
            # (``f2c::fortran_char``) is the SCALAR descriptor and has the
            # same property: it takes a value only through ``operator=``,
            # never through a constructor.  A struct containing one cannot
            # stay an aggregate either — ``stuff{"Xe"}`` aggregate-initialized
            # the descriptor OBJECT itself, and there is no constructor from
            # a string ("could not convert 'const char [3]' to
            # 'f2c::fortran_char'"; measured: gap_dg_pr82774's ``stuff('Xe')``
            # and gap_dg_array_reference_2's ``foo('12')``).
            # ``is_scalar_descriptor_type`` is the ONE predicate for that form.
            if isinstance(t, CppStringType) and t.deferred and t.allocatable:
                array_member = True
            if m.is_allocatable and isinstance(t, CppTemplateType) and t.kind in (KIND_CLASS_DESC, KIND_POLY):
                array_member = True
            params.append((m, t))
    return params if array_member else None


def _structure_ctor_needs(sd: CppStructDef) -> bool:
    """Whether a struct needs a structure constructor at all."""
    return _structure_ctor_members(sd) is not None


# The tag a constructor's UNSUPPLIED parameters default to, so the body can
# tell "this component was omitted from the braced list" from "this component
# was given an empty value".  The distinction is semantic in Fortran: an
# ALLOCATABLE component the constructor omitted is UNALLOCATED, while one given
# an empty value is allocated with size 0 — so assigning an empty value to an
# omitted component would turn ``allocated(c)`` from .FALSE. into .TRUE.
# (measured: ``type(A) :: Me = A(X=1)`` — gfortran.dg/alloc_comp_constructor_7 —
# started reporting ``Me%z`` allocated).  The name is spelled once, in the
# generated header, behind a guard: several generated headers can meet in one
# translation unit, and a repeated identical class definition would otherwise
# be a redefinition.
_OMITTED_TAG = "_f2c_struct_ctor_omitted_t"
_OMITTED_GUARD = "F2C_STRUCT_CTOR_OMITTED_T"


def _emit_omitted_tag(lines: List[str]) -> None:
    """Declare the omitted-parameter tag, once per header."""
    lines.append(f"#ifndef {_OMITTED_GUARD}")
    lines.append(f"#define {_OMITTED_GUARD}")
    lines.append(f"struct {_OMITTED_TAG} {{}};")
    lines.append("#endif")
    lines.append("")


def _qualify_self_named_type(type_text: str, member: str,
                             other_members: Tuple[str, ...] = ()) -> str:
    """Qualify a type name that a MEMBER of the same class would hide.

    ``ptr_array<t> t`` is rejected by C++ ([basic.scope.class]: a declaration
    must not change the meaning of a name it used), while ``ptr_array<::t>
    t`` is the same type found in the enclosing scope and is accepted.  Only
    a WHOLE-TYPE-NAME occurrence is rewritten, so an unrelated substring of a
    longer identifier is untouched.

    *member* is the member being declared; *other_members* are the names the
    class has ALREADY declared (or injects) before it.  A member name hides
    any enclosing-scope name for the rest of the class body
    ([basic.scope.class]/2), so every one of them can capture a type spelled
    in a later member's declaration — not just the member's own name.  The
    case that is not hypothetical is the EXTENDS parent component: the
    injected member carries the PARENT TYPE's name, so the very next
    ``scalar_ptr<parent>`` component would find the member instead of the
    type (measured: gap_dg_allocate_with_source_25's ``bar_t``, "invalid use
    of non-static data member 'bar_t::foo_t'").  ``::`` names the enclosing
    namespace's type, which is where every generated struct is defined.
    """
    for name in ((member,) + other_members):
        if not name or name not in type_text:
            continue
        type_text = re.sub(r"(?<![\w:])" + re.escape(name) + r"(?![\w:])",
                           "::" + name, type_text)
    return type_text


def _emit_struct_defs(tu: CppTranslationUnit, lines: List[str]) -> None:
    """Emit struct definitions into the header lines."""
    if not tu.struct_defs:
        return
    if any(_structure_ctor_needs(sd) for sd in tu.struct_defs):
        _emit_omitted_tag(lines)
    # A derived type's components may name a type this file DEFINES LATER:
    # a POINTER / ALLOCATABLE component is a ``scalar_ptr<T>``, whose
    # template argument only has to be declared, and Fortran's own rule
    # (F2018 7.5.1 — a type may be referenced by a component of another type
    # through a pointer or allocatable) puts no order on the two
    # declarations.  Emitting the definitions in declaration order left the
    # earlier struct naming an undeclared type ("'decay_t' was not declared
    # in this scope", measured: gap_dg_proc_ptr_comp_45, whose
    # ``decay_term_t`` holds ``scalar_ptr<decay_t>`` four structs before
    # ``decay_t`` is defined).  Declaring every type first is what C++ needs
    # and costs one line each; the definitions below are unchanged.
    for sd in tu.struct_defs:
        lines.append(f"struct {sd.name};")
    for sd in tu.struct_defs:
        lines.append(f"struct {sd.name}" + " {")
        # Every name the class has declared so far — the injected EXTENDS
        # parent component included — hides an enclosing-scope name of the
        # same spelling for the rest of the body ([basic.scope.class]/2).
        # The member declarations below consult this set so a type they name
        # is qualified to the global scope instead of resolving to a member.
        _declared_members: List[str] = []
        if sd.extends:
            # EXTENDS(parent) (F2018 7.5.1): a child object CONTAINS the
            # parent component, and the component's name in Fortran IS the
            # parent type's name.  The elaborated type specifier
            # (``struct X X;``) is what lets a C++ member carry its own
            # type's name — without it the declaration "changes the meaning"
            # of the injected class name and is rejected.
            _p = safe_ident(sd.extends)
            lines.append(f"    struct {_p} {_p};")
            # Intrinsic assignment to a NONPOLYMORPHIC variable copies the
            # DECLARED type's part of the value (F2018 10.2.1.3): assigning a
            # ``class(t)`` that holds a ``v`` to a ``type(t)`` copies the
            # parent component, and the same per-element conversion is what an
            # array assignment between the two element types performs.  The
            # containment encoding makes that conversion the parent member, so
            # it is stated once, here, as the type's own conversion — every
            # consumer (scalar descriptor, array element, whole-array
            # assignment) then uses the ordinary C++ conversion instead of
            # each needing to know the encoding (measured:
            # gap_dg_class_to_type_4's ``x = func3()`` with func3 returning
            # an allocated ``class(t)`` holding a ``v``, plus ``y = func4()``
            # between the array forms).
            #
            # ``::`` is required: inside the class scope the member carries
            # the parent type's name, so a bare spelling would find the
            # member.  Both the mutable and the const form are emitted — a
            # value read from a const object must convert too.
            lines.append(f"    operator ::{_p}&() {{ return {_p}; }}")
            lines.append(f"    operator const ::{_p}&() const {{ return {_p}; }}")
            _declared_members.append(_p)
        def _emit_one_member(m: CppStructMember) -> None:
            if m.guarded_arms is not None:
                for idx_arm, (directive, arm_members) in enumerate(m.guarded_arms):
                    lines.append(directive if directive.lstrip().startswith("#") else f"#if {directive}")
                    for am in arm_members:
                        _emit_one_member(am)
                lines.append("#endif")
                return
            mname = safe_ident(m.name)
            cpp_arr = m.type if isinstance(m.type, CppArrayType) else None
            if (cpp_arr is not None and cpp_arr.extents
                    and not m.array_extents
                    and _member_shape_is_compile_time(cpp_arr)
                    and _member_init_fits_inline_storage(m)):
                _lbs = [str(b).strip() for b in (cpp_arr.lower_bounds or [])]
                _spec = ", ".join(
                    [str(e).strip() for e in cpp_arr.extents]
                    + (_lbs if len(_lbs) == len(cpp_arr.extents)
                       else ["1"] * len(cpp_arr.extents)))
                from src.abi.names import farrs_type_name
                init = _member_init_text(m, emit_type)
                _ftype = _qualify_self_named_type(
                    farrs_type_name(emit_type(cpp_arr.element_type), _spec),
                    mname, tuple(_declared_members))
                lines.append(f"    {_ftype} {mname}{init};")
                _declared_members.append(mname)
                return
            mtype = emit_type(m.type)
            mtype = _qualify_self_named_type(mtype, mname,
                                             tuple(_declared_members))
            init = _member_init_text(m, emit_type)
            if m.array_extents:
                lines.append(
                    f"    {mtype} {mname}[{']['.join(m.array_extents)}]{init};")
            else:
                lines.append(f"    {mtype} {mname}{init};")
            _declared_members.append(mname)

        for m in sd.members:
            _emit_one_member(m)
        _emit_component_copy_assign(sd, lines)
        _emit_structure_ctor(sd, lines)
        lines.append("};")
        lines.append("")
    _emit_poly_parents(tu, lines)


def _emit_poly_parents(tu: CppTranslationUnit, lines: List[str]) -> None:
    """Declare each derived type's EXTENDS parent to the polymorphic runtime.

    The runtime's dynamic-type token carries its EXTENDS chain as the type
    DECLARATION's own trait — ``poly_parent<T>``, defaulted to ``void`` — so
    ``CLASS IS (parent)`` matches an object whose dynamic type is a child
    (F2018 11.1.3.3).  The chain is a fact about the declaration, which is
    why it is emitted here beside the struct and not spelled at any call
    site.  A root type needs no specialization: the default already says it
    extends nothing.

    The same trait carries the type's BINDING TABLE, which is what a
    reference through a ``DEFERRED`` binding dispatches on (F2018 R446 with
    15.5.2.4).  A binding is NOT a C++ field, so the table states a name and
    an address, and both come from this declaration: the binding's own name
    and the target procedure's ABI symbol.  A DEFERRED binding is skipped —
    it names an interface, not a procedure of this code, and its implementor
    is exactly what the dispatch looks up in the object's own type.
    """
    by_name: Dict[str, CppStructDef] = {
        _sd.name.lower(): _sd for _sd in tu.struct_defs}
    for sd in tu.struct_defs:
        flat: List[str] = []
        for b in sd.bindings:
            if not b.name or not b.target or getattr(b, 'deferred', False):
                continue
            # The mangled ABI symbol of the procedure the binding names, and
            # its FORTRAN module — the two facts ``procedure_address`` reads
            # for every other code address this build emits.
            addr = None
            try:
                from src.abi.call_lowering import named_procedure_address
                # The module the binding's TARGET lives at, decided in the
                # pass that built the struct (``module_proc_owner`` there) —
                # NOT ``sd.module``, the module that declares the TYPE.  F2018
                # C774 lets a binding name an external procedure with an
                # explicit interface, and for that one the declaring module
                # owns no symbol: mangling it with ``sd.module`` referenced a
                # module procedure the module never defines.
                addr = named_procedure_address(
                    b.target, getattr(b, 'target_module', '') or '')
            except Exception:
                addr = None
            if addr is None:
                continue
            flat.append('{"%s", %s}' % (b.name.lower(),
                                        addr.render(emit_type)))
        entries = ""
        arms = "        " if flat else ""
        if flat:
            entries = (
                "        static const f2c::poly_binding _t[] = {\n"
                + "".join(f"            {e},\n" for e in flat)
                + "        };\n")
            body = "n = sizeof(_t) / sizeof(_t[0]); return _t;"
        else:
            body = "n = 0; return nullptr;"
        # The type's name is spelled ``::``-qualified because both
        # specializations live INSIDE ``namespace f2c``, where an unqualified
        # name resolves to the namespace's own members first.  A Fortran type
        # named ``ext`` is the ordinary case of that collision: ``f2c::ext``
        # is the inline-storage shape marker, so ``poly_bindings<ext>`` was a
        # type/value mismatch ("expected a type, got 'ext'"; measured:
        # gap_dg_typebound_operator_15).  ``::name`` is the same spelling the
        # member-declaration site uses for the identical reason (see
        # ``_qualify_self_named_type``).
        lines.append(
            f"namespace f2c {{ template<> struct poly_bindings<::{sd.name}> {{ "
            f"static const poly_binding* table(size_t& n) {{\n"
            f"{entries}{arms}{body} }} }}; }}")
        # The type's SCALAR final subroutine, for a finalization whose
        # sequence the DYNAMIC type decides (F2018 7.5.6.2(1)).  Emitted
        # beside the struct like every other declaration fact, so no call site
        # guesses which final a type has.
        #
        # Only a SCALAR (or elemental — the same thing per element, F2018
        # 7.5.3.2) final is recorded: the runtime walks a dynamic array
        # ELEMENT BY ELEMENT, and a rank-N final wants a whole-array
        # descriptor a per-element walk cannot build.  A type whose only
        # finals are rank-N states ``has = false``, and its call sites keep
        # the declared-type sequence they have always emitted.
        lines.append(
            f"namespace f2c {{ template<> struct poly_final<::{sd.name}> {{ "
            f"static void scalar(void* p) "
            f"{{ {_poly_final_body(sd, by_name)} }} "
            f"static constexpr bool has = "
            f"{'true' if _poly_final_has(sd, by_name) else 'false'}; "
            f"{_poly_final_array_member(sd, by_name)} }}; }}")
        if not sd.extends:
            continue
        lines.append(
            f"namespace f2c {{ template<> struct poly_parent<::{sd.name}> "
            f"{{ using type = ::{sd.extends}; }}; }}")
    lines.append("")


def _poly_final_body(sd: CppStructDef, by_name: Dict[str, "CppStructDef"]
                     ) -> str:
    """The body of the type's ``poly_final<T>::scalar`` hook."""
    from src.abi.target import DEFAULT_TARGET
    calls: List[str] = []
    if sd.scalar_final:
        calls.append(DEFAULT_TARGET.call_symbol(
            sd.scalar_final, sd.scalar_final_module or "") + "(p);")
    for m in sd.members:
        if m.is_allocatable or m.is_proc_component or m.array_extents:
            continue
        if isinstance(m.type, CppNamedType):
            comp_sd = by_name.get(m.type.name.lower())
            if comp_sd is not None and _poly_final_has(comp_sd, by_name):
                mname = safe_ident(m.name)
                calls.append(
                    f"::f2c::poly_final<::{comp_sd.name}>::scalar("
                    f"static_cast<void*>(&static_cast<::{sd.name}*>(p)->{mname}));"
                )
    parent = by_name.get((sd.extends or "").lower())
    if parent is not None:
        calls.append(f"::f2c::poly_final<::{parent.name}>::scalar("
                     f"static_cast<void*>(static_cast<::{parent.name}*>(p)));")
    return " ".join(calls) if calls else "(void)p;"


def _poly_final_array_member(sd: CppStructDef,
                             by_name: Dict[str, "CppStructDef"]) -> str:
    """The ``array`` half of the type's ``poly_final`` specialization.

    F2018 7.5.6.2(1)(1) selects a final subroutine by RANK FIRST: an array
    entity takes the rank-matching one when its type declares one, and only
    falls back to an elemental/scalar final otherwise.  A type may declare ONE
    FINAL PER RANK, so the hook takes the entity's rank and dispatches — the
    rank is the entity's own, a run-time fact this static table cannot know.

    Returns "ran something" so the runtime knows whether to fall back.

    ``has_array = false`` and no dispatch when neither this type nor any
    ancestor declares an array-shaped final, which is every type whose finals
    are all scalar or elemental.
    """
    if not _poly_final_array_has(sd, by_name):
        return ("static bool array(void*, const ptrdiff_t*, const ptrdiff_t*, "
                "int) { return false; } "
                "static constexpr bool has_array = false;")
    from src.abi.target import DEFAULT_TARGET
    # The final subroutine takes ONE dummy (F2018 R454), and that dummy is
    # the rank-``r`` entity — so the array-shaped actual is described by the
    # (data, rank, extents, lbs) the hook was handed.  Spelled through the
    # runtime's descriptor builder, the same one a declared-type call site
    # emits, so the dynamic path cannot pass a differently-shaped object.
    # A rank-N final takes the entity as ONE dummy of rank N, and the ABI for
    # an assumed-shape array dummy is a DESCRIPTOR — so each arm builds the
    # descriptor for that rank from the (data, extents, lbs) it was handed,
    # exactly as a declared-type call site builds it (``from_span``, which
    # also states the polymorphic element's byte step).
    #
    # The arm does NOT return: F2018 7.5.6.2(2)(3) runs the entity's own
    # final and THEN the parent component's, so the two are SEQUENTIAL, not
    # alternatives.  Returning from the rank arm skipped the parent's final
    # (measured: gap_dg_finalize_38's ``deallocate (MyClassArray)`` over
    # ``complicated`` elements ran destructor4 and never destructor2 —
    # final_count 1 where the case expects 2).
    arms = " ".join(
        f"if (r == {rank}) {{ "
        f"auto _d = f2c::array<::{sd.name}, {rank}, f2c::abi>::from_span("
        f"static_cast<::{sd.name}*>(p), "
        f"*reinterpret_cast<const ptrdiff_t(*)[{rank}]>(e), "
        f"*reinterpret_cast<const ptrdiff_t(*)[{rank}]>(l), "
        f"static_cast<ptrdiff_t>(span)); "
        f"{DEFAULT_TARGET.call_symbol(proc, sd.array_finals_module or '')}"
        f"(&_d); _ran = true; }}"
        for proc, rank in (sd.array_finals or []) if rank > 0)
    parent = by_name.get((sd.extends or '').lower())
    parent_arm = ""
    if parent is not None and _poly_final_array_has(parent, by_name):
        parent_arm = (
            f"if (::f2c::poly_final<::{parent.name}>::array("
            f"static_cast<void*>(static_cast<::{parent.name}*>(p)), e, l, r, "
            f"span)) {{ _ran = true; }} ")
    return (f"static bool array(void* p, const ptrdiff_t* e, "
            f"const ptrdiff_t* l, int r, size_t span) "
            f"{{ bool _ran = false; {arms}"
            f" {parent_arm} return _ran; }} "
            f"static constexpr bool has_array = true;")


def _poly_final_array_has(sd: CppStructDef,
                          by_name: Dict[str, "CppStructDef"]) -> bool:
    """Whether the array-final chain through *sd* runs anything at all."""
    if sd.array_finals:
        return True
    seen: set = set()
    cur: Optional[CppStructDef] = sd
    while cur is not None and cur.name.lower() not in seen:
        seen.add(cur.name.lower())
        cur = by_name.get((cur.extends or '').lower())
        if cur is not None and cur.array_finals:
            return True
    return False


def _poly_final_has(sd: CppStructDef, by_name: Dict[str, "CppStructDef"],
                    _seen: Optional[Set[str]] = None) -> bool:
    """Whether ``sd`` or any ancestor or by-value component declares a scalar final."""
    seen: set = set(_seen or ())
    cur: Optional[CppStructDef] = sd
    while cur is not None and cur.name.lower() not in seen:
        seen.add(cur.name.lower())
        if cur.scalar_final:
            return True
        for m in cur.members:
            if m.is_allocatable or m.is_proc_component or m.array_extents:
                continue
            if isinstance(m.type, CppNamedType):
                comp_sd = by_name.get(m.type.name.lower())
                if comp_sd is not None and comp_sd.name.lower() not in seen:
                    if _poly_final_has(comp_sd, by_name, seen):
                        return True
        cur = by_name.get((cur.extends or "").lower())
    return False


def _emit_component_copy_assign(sd: CppStructDef, lines: List[str]) -> None:
    """Emit the type's copy assignment when an ALLOCATABLE ARRAY component
    makes the compiler-generated one state the wrong rule.

    F2018 10.2.1.3 p2: in an intrinsic assignment to a derived type, each
    ALLOCATABLE component is DEALLOCATED unconditionally and re-allocated
    "with the same bounds" as the corresponding component of expr — unlike a
    whole allocatable VARIABLE, which is reallocated only when its shape
    differs and otherwise keeps its own bounds (p3).  The member's own
    ``operator=`` states the VARIABLE rule, so a memberwise copy leaves the
    component at its old bounds whenever the extents happen to conform:
    ``x = struct_(ia(:))`` with ``x%ib`` allocated ``-1:2`` kept ``-1:2``
    where the value's bounds are ``1:4`` (measured:
    gap_dg_alloc_comp_bounds_1's STOP 5).

    Stated once, here, because this is the type's definition — the one place
    that knows which of ITS members are such components.  ``assign_component``
    is the descriptor's component entry point; every other member keeps the
    ordinary assignment the compiler would have generated.
    """
    def _iter_members(members: List[CppStructMember]) -> List[CppStructMember]:
        flat: List[CppStructMember] = []
        for mem in members:
            if mem.guarded_arms is not None:
                for _d, arm_mems in mem.guarded_arms:
                    flat.extend(_iter_members(arm_mems))
            else:
                flat.append(mem)
        return flat

    all_members = _iter_members(sd.members)
    desc_members = [m for m in all_members
                    if isinstance(m.type, CppArrayType)
                    and m.type.owning_descriptor and not m.array_extents]
    ptr_members = [m for m in all_members
                   if not m.is_allocatable
                   and isinstance(m.type, CppTemplateType)
                   and m.type.kind == KIND_SCALAR_PTR
                   and not m.array_extents]
    if not desc_members and not ptr_members:
        return
    parent = safe_ident(sd.extends) if sd.extends else ""
    lines.append(f"    {sd.name}& operator=(const {sd.name}& _f2c_rhs) {{")
    lines.append("        if (this == &_f2c_rhs) return *this;")
    if parent:
        lines.append(f"        {parent} = _f2c_rhs.{parent};")
    desc_names = {m.name for m in desc_members}
    ptr_names = {m.name for m in ptr_members}

    def _emit_assign_member(m: CppStructMember) -> None:
        if m.guarded_arms is not None:
            for directive, arm_mems in m.guarded_arms:
                lines.append(directive if directive.lstrip().startswith("#") else f"#if {directive}")
                for am in arm_mems:
                    _emit_assign_member(am)
            lines.append("#endif")
            return
        mname = safe_ident(m.name)
        if m.name in desc_names:
            lines.append(
                f"        {mname}.assign_component(_f2c_rhs.{mname});")
        elif m.name in ptr_names:
            lines.append(f"        {mname}.bind_ptr(_f2c_rhs.{mname});")
        elif m.array_extents:
            # An explicit-shape member array is a C array: no assignment
            # operator exists for it, and a Fortran type with one cannot be
            # assigned as a whole either — reached only if a program does,
            # which the compiler-generated copy would have refused too.
            return
        else:
            lines.append(f"        {mname} = _f2c_rhs.{mname};")

    for m in sd.members:
        _emit_assign_member(m)
    lines.append("        return *this;")
    lines.append("    }")


def _emit_structure_ctor(sd: CppStructDef, lines: List[str]) -> None:
    """Emit the struct's structure-constructor, when it needs one.

    See ``_structure_ctor_members`` for why one is needed and which members
    decide it.

    TWO properties of the emitted constructor are not cosmetic; both were
    measured against the real generated headers, and the third follows from
    the descriptors' API:

    * It is a TEMPLATE with a defaulted parameter per member.  A template
      constructor is never a copy constructor (C++17 [class.copy.ctor]/2), so
      a copy stays a copy.  More importantly, a braced-init-list argument is a
      NON-DEDUCED context: ``{expr}`` deduces (either array spelling, so the
      component's own assignment picks the right one) while ``{0}`` does NOT
      deduce and the constructor is simply not a candidate — which is what a
      list that cannot be a component value must do.  Admitting it would turn
      a compile error into a silent scatter-assignment into a descriptor.
    * Every parameter's default is the OMITTED TAG, and the body ASSIGNS only
      the components whose parameter is not that tag.  A braced list may stop
      EARLY by design — ``struct_ctor.ordered_component_values`` stops the
      trailing run so those components keep the values they declare — and the
      difference between "omitted" and "given an empty value" is semantic for
      an ALLOCATABLE component: omitted means UNALLOCATED (F2018 7.4.4.1),
      while an empty value would mean allocated with size 0.  Giving the
      parameter the member's own default text instead gets the compile right
      and the state wrong (measured: ``type(A) :: Me = A(X=1)`` started
      reporting ``Me%z`` allocated).  A character-coded sentinel cannot stand
      in for the tag: it would collide with a real component value.
    * The body INSTALLS each component, rather than a member-initializer list.
      A member-initializer list CONSTRUCTS, and the descriptor mirror has no
      constructor from a value — ``operator=`` is its only path in, and it is
      also exactly the intrinsic assignment F2018 10.2.1.3 gives a structure
      constructor's component.  The in-class initializers have already run by
      then; for a descriptor that is a zeroing (``= {}``, the unallocated
      state), so the assignment that follows frees nothing and allocates what
      the value holds.

    The parameters carry a ``_f2c_v`` prefix: they are in the member scope, so
    a parameter named like its own component would shadow it.
    """
    params = _structure_ctor_members(sd)
    if params is None:
        return
    # Declared alongside the template: a user-declared constructor suppresses
    # the implicit default one, and the struct is default-constructed in as
    # many places as it is constructed from a list.  It does not compete with
    # the template for ``T v = {}`` — a braced-init-list argument is a
    # non-deduced context, so the template is not a candidate there and the
    # default constructor is chosen even though the template's parameters all
    # have defaults.
    lines.append(f"    {sd.name}() = default;")
    lines.append("    template <"
                 + ", ".join(f"typename _T{i} = {_OMITTED_TAG}"
                             for i in range(len(params)))
                 + ">")
    args = [f"_T{i} _f2c_v{i} = {{}}" for i in range(len(params))]
    parent = bool(sd.extends)
    if parent:
        # The parent parameter's type is FIXED, not a template parameter: a
        # braced-init-list argument is a non-deduced context (C++17
        # [temp.deduct.call]/1), so a template parameter there would make the
        # constructor a non-candidate for ``v{{99}, rr}`` — the exact failing
        # spelling.  It is spelled with the elaborated specifier because the
        # parent MEMBER carries the parent type's name inside this class scope
        # (``struct t t;``), so a bare ``t`` as a type would find the member.
        args.insert(0, f"struct {safe_ident(sd.extends)} _f2c_parent")
    lines.append(f"    explicit {sd.name}(" + ", ".join(args) + ") {")
    if parent:
        lines.append(f"        {safe_ident(sd.extends)} = _f2c_parent;")
    for i, (m, _mval_i) in enumerate(params):
        # Assign ONLY a component the braced list actually supplied: an
        # omitted one is not "empty", it is not-to-be-touched — the
        # in-class initializer already gave it whatever the type declares, and
        # for an ALLOCATABLE component that is the UNALLOCATED state
        # (F2018 7.4.4.1).  See ``_OMITTED_TAG``.
        #
        # A native-descriptor ARRAY component takes `assign_component`, not
        # `operator=`: the structure constructor IS the component rule of
        # F2018 10.2.1.3 p2 (always deallocate, re-allocate with expr's
        # BOUNDS), while a whole allocatable variable only reallocates when
        # its extents differ and otherwise keeps its own bounds (p3).  The two
        # differ exactly when the extents conform and the bounds do not —
        # `x = struct_(ia(:))` with `x%ib` allocated -1:2 (measured:
        # gap_dg_alloc_comp_bounds_1's STOP 5) — and `operator=` states the
        # variable's rule.
        _assign = (f"{safe_ident(m.name)}.assign_component(_f2c_v{i})"
                   if (isinstance(m.type, CppArrayType)
                       and m.type.owning_descriptor)
                   else f"{safe_ident(m.name)} = _f2c_v{i}")
        lines.append(f"        if constexpr (!std::is_same_v<_T{i}, "
                     + _OMITTED_TAG + ">) {")
        lines.append(f"            {_assign};")
        lines.append("        }")
    lines.append("    }")


def _global_var_name(gv: CppGlobalVar) -> str:
    """C++ identifier for a global variable — module-mangled when parent set."""
    return DEFAULT_TARGET.global_var_symbol(gv.name, gv.module_name)


def _descriptor_element_name(arr_type: CppType) -> str:
    """The ELEMENT spelling of a native-descriptor array declaration.

    Delegates to ``abi.types.descriptor_element_name`` — the ONE authority
    the declaration renderer and the ABI's dummy binding also read — so the
    module symbol's ``extern``, its definition and the callee's parameter
    cannot name different element types.
    """
    from src.abi.types import descriptor_element_name
    return descriptor_element_name(arr_type)


def _module_var_type_text(t: CppType) -> str:
    """C++ spelling of a module-scope variable's type (the ABI authority's).

    A storage-association REFERENCE to a module variable must name the same
    type the variable is declared with, in the defining translation unit and
    in every using one — see ``abi.types.module_var_type_to_string``.
    """
    from src.abi.types import module_var_type_to_string
    return module_var_type_to_string(t)


def _reference_type_text(t: CppReferenceType) -> str:
    """``<module variable type>&`` — the type of a storage-association view."""
    ref_op = "&&" if t.is_rvalue else "&"
    return f"{_module_var_type_text(t.pointee_type)}{ref_op}"


def _preproc_depth_delta(directive: str) -> int:
    """Return net ``#if*``/``#endif`` nesting depth change for a directive string."""
    delta = 0
    for raw_line in directive.splitlines():
        line = raw_line.strip()
        if line.startswith(("#if ", "#if(", "#ifdef ", "#ifndef ")):
            delta += 1
        elif line.startswith("#endif"):
            delta -= 1
    return delta


def _common_scalar_layout(t: CppType) -> Optional[tuple[int, int]]:
    """Return ``(byte_size, natural_align)`` for a scalar C++ type, or None."""
    if isinstance(t, CppFundamentalType):
        return common_scalar_layout(t.name)
    if isinstance(t, CppStringType) and not t.deferred:
        s_len = str(t.length).strip()
        if s_len.isdigit() and int(s_len) > 0:
            return (int(s_len), 1)
    return None


def _emit_struct_common_block(
    sym: str,
    entries: List[tuple[str, str, int, CppType]],
    lines: List[str],
) -> bool:
    """Emit a ``struct _f2c_common_<sym>`` + anonymous-ns structured binding if contiguous."""
    if len(entries) < 2:
        return False
    ordered = sorted(entries, key=lambda item: item[2])
    cur_off = 0
    fields: List[tuple[str, str]] = []
    seen_names: set[str] = set()
    for alias, _rhs, off, pt in ordered:
        if off < 0 or alias in seen_names:
            return False
        layout = _common_scalar_layout(pt)
        if layout is None:
            return False
        sz, align = layout
        if off != cur_off or (off % align) != 0:
            return False
        seen_names.add(alias)
        fields.append((emit_type(pt), alias))
        cur_off += sz

    struct_name = f"_f2c_common_{sym}"
    lines.append(f"struct {struct_name} {{")
    # Group consecutive same-type fields (up to 8 per line) for readability.
    idx = 0
    while idx < len(fields):
        t_str = fields[idx][0]
        group: List[str] = []
        while idx < len(fields) and fields[idx][0] == t_str and len(group) < 8:
            group.append(fields[idx][1])
            idx += 1
        lines.append(f"    {t_str} {', '.join(group)};")
    lines.append("};")
    lines.append("namespace {")
    names = [alias for _t, alias in fields]
    if len(names) <= 8:
        lines.append(f"auto& [{', '.join(names)}] = *reinterpret_cast<{struct_name}*>(::{sym});")
    else:
        lines.append("auto& [")
        for start in range(0, len(names), 8):
            chunk = ", ".join(names[start:start + 8])
            sep = "," if start + 8 < len(names) else ""
            lines.append(f"    {chunk}{sep}")
        lines.append(f"] = *reinterpret_cast<{struct_name}*>(::{sym});")
    lines.append("}")
    return True


def _emit_header_module_namespaces(
    tu: CppTranslationUnit,
    lines: List[str],
) -> None:
    """Emit ``namespace f2c_mod::<mod>`` inline-reference aliases for module globals."""
    static_gv_names = {g.name for g in tu.global_vars if g.is_static and g.name}
    grouped: Dict[str, List[tuple[str, str, str, bool]]] = {}
    common_grouped: Dict[str, Dict[str, List[tuple[str, str, int, CppType]]]] = {}
    seen_per_ns: Dict[str, set[str]] = {}
    pp_depth = 0
    for gv in tu.global_vars:
        if gv.preproc_directive:
            pp_depth = max(0, pp_depth + _preproc_depth_delta(gv.preproc_directive))
            continue
        if pp_depth > 0 or not gv.module_name:
            continue
        if gv.is_static or gv.is_constexpr or gv.is_constexpr_def:
            continue
        if isinstance(gv.type, CppReferenceType) and gv.ref_init is None:
            continue
        if isinstance(gv.type, CppArrayType) and getattr(gv.type, "is_cray_pointee", False):
            continue
        if not gv.name:
            continue
        if isinstance(gv.type, CppReferenceType):
            assert gv.ref_init is not None
            rhs = gv.ref_init.render()
            if static_gv_names and any(
                re.search(rf"\b{re.escape(sname)}\b", rhs) for sname in static_gv_names
            ):
                continue
        else:
            rhs = _global_var_name(gv)
        safe_mod = safe_ident(gv.module_name.lower())
        ns = module_namespace_name(safe_mod)
        alias = safe_ident(gv.name.lower())
        seen = seen_per_ns.setdefault(ns, set())
        if alias in seen:
            continue
        seen.add(alias)
        if gv.is_common_view_only and isinstance(gv.type, CppReferenceType) and gv.common_block_sym:
            common_grouped.setdefault(ns, {}).setdefault(gv.common_block_sym, []).append(
                (alias, rhs, gv.common_byte_offset, gv.type.pointee_type)
            )
            grouped.setdefault(ns, [])
            continue
        grouped.setdefault(ns, []).append((safe_mod, alias, rhs, gv.is_ext_module_stub))

    for ns, entries in grouped.items():
        lines.append("")
        lines.append(f"namespace {ns} {{")
        for sym, cb_entries in common_grouped.get(ns, {}).items():
            if not _emit_struct_common_block(sym, cb_entries, lines):
                for alias, rhs, _off, _pt in cb_entries:
                    lines.append(f"inline auto& {alias} = {rhs};")
        for safe_mod, alias, rhs, is_ext_stub in entries:
            if is_ext_stub:
                guard = f"F2C_MOD_ALIAS_{safe_mod}_{alias}"
                lines.append(f"#ifndef {guard}")
                lines.append(f"#define {guard}")
                lines.append(f"inline auto& {alias} = {rhs};")
                lines.append("#endif")
            else:
                lines.append(f"inline auto& {alias} = {rhs};")
        lines.append(f"}} // namespace {ns}")


def _emit_header_global_vars(
    tu: CppTranslationUnit,
    lines: List[str],
    *,
    global_vars: Optional[List[CppGlobalVar]] = None,
) -> None:
    """Emit file-scope global variable declarations into the header."""
    for gv in (tu.global_vars if global_vars is None else global_vars):
        if gv.is_static and not gv.is_constexpr:
            continue
        if gv.preproc_directive:
            lines.append(gv.preproc_directive)
            continue
        if gv.is_constexpr_def:
            # A PARAMETER is DEFINED in the .cpp as a `constexpr` with internal
            # linkage; declaring it `extern` here would both conflict with that
            # definition and expose a name the linker cannot resolve.  The
            # definition is the single declaration.
            continue
        if gv.is_common_view_only:
            continue
        # A REFERENCE global is the module's storage-association VIEW (a
        # COMMON member or an EQUIVALENCE member): the storage lives in the
        # block/component object and this name is a reference bound to it.
        # Every using translation unit must declare it as a reference too —
        # a plain object declaration here would make the consumer read the
        # reference's own bytes as the variable's value.
        if isinstance(gv.type, CppReferenceType):
            lines.append(
                f"extern {_reference_type_text(gv.type)} "
                f"{_global_var_name(gv)};")
            continue
        if gv.is_constexpr:
            prefix = "constexpr "
        elif gv.is_extern:
            prefix = "extern "
        else:
            prefix = ""
        gv_type = gv.type
        # Module ALLOCATABLE (deferred-shape) array (module_name set → the
        # defining module provides the symbol): the linker symbol is a
        # compiler array descriptor — the Fortran ABI for ALLOCATABLE module
        # variables, whether the module is converted or stays native.  Declare
        # it as the descriptor view type so the mangled F2C_ABI_MODULE symbol
        # aliases the exact object the defining module provides.  This is the
        # single view for a module ALLOCATABLE array; the module's own header
        # and every using unit's extern declaration must match it
        # (gap_module_arr_decl_conflict).  Checked before the generic
        # extern+init branch: the module's own declaration carries a
        # definition-side init marker but must still render as a plain
        # descriptor extern (the definition lives in the module's .cpp).
        if (isinstance(gv_type, CppArrayType)
                and gv_type.is_assumed_shape
                and gv.module_name):
            from src.type_mapping import fortran_descriptor_type_name
            elem = _descriptor_element_name(gv_type)
            rank = len(gv_type.extents)
            lines.append(
                f"{prefix}{fortran_descriptor_type_name(elem, rank)} "
                f"{_global_var_name(gv)};")
            continue
        # Module deferred-length ALLOCATABLE CHARACTER (module_name set → the
        # defining module provides the symbol): the linker symbol is a
        # compiler-specific scalar descriptor — NOT a std::string — exactly
        # as a deferred-shape array's symbol is an array descriptor.  Declare
        # it as the descriptor view type so the mangled F2C_ABI_MODULE symbol
        # aliases the exact object the defining module provides, converted or
        # native (gap_module_char_mixed_dealloc).  Single view, mirroring the
        # array rule above.
        if (isinstance(gv_type, CppStringType) and gv_type.deferred
                and gv.module_name):
            from src.type_mapping import fortran_char_type_name
            lines.append(
                f"{prefix}{fortran_char_type_name()} "
                f"{DEFAULT_TARGET.char_len_module_symbol(gv.module_name, gv.name)};")
            continue
        # Module explicit-shape array (module_name set → the defining module
        # provides the symbol): its linker symbol is flat column-major data,
        # not an f2c::arr object — the Fortran ABI for an explicit-shape
        # module variable, whether the module is converted or stays native.
        # Declare it as a raw C array of the element type so the mangled
        # F2C_ABI_MODULE symbol resolves against the Fortran object byte-
        # identically.  This is the single view for a module explicit-shape
        # array; the module's own header and every using unit's extern
        # declaration must match it (gap_module_explicit_shape_arr_decl_conflict).
        # Checked before the generic extern+init branch: the module's own
        # declaration carries a definition-side init marker but must still
        # render as a plain flat-array extern (the definition lives in the
        # module's .cpp).  When every extent is an integer literal the flat
        # size is written statically; otherwise an extent is a symbol
        # (e.g. a PARAMETER in the native module), whose value this translation
        # unit does not know, so declare an array of unknown bound — the body
        # already references it through a flat `[]` subscript, which pointer
        # decay on the incomplete array type still satisfies.
        if isinstance(gv_type, CppArrayType) and gv_type.extents and gv.module_name:
            elem = emit_type(gv_type.element_type)
            _lbs = [str(b).strip() for b in (gv_type.lower_bounds or [])]
            # A CRAY POINTEE is an alias, not storage: the object must stay the
            # runtime container the ``set_ptr`` fixup binds to the pointer's
            # address, so neither the inline-storage form nor a raw C array
            # can carry it (measured: gap_dg_cray_pointers_5 — the Cray
            # pointer lives in a module, and the raw form left ``set_ptr`` no
            # member to call).
            if getattr(gv_type, 'is_cray_pointee', False):
                lines.append(f"{prefix}{emit_type(gv_type)} "
                             f"{_global_var_name(gv)};")
                continue
            # A DEFERRED-shape ALLOCATABLE/POINTER module array is the native
            # descriptor object (``owning_descriptor`` — the same declaration
            # a local one gets, set by DeclResolutionPass for both).  It has
            # no compile-time extent, so neither the ``farrs`` form (template
            # arguments must fold) nor the raw C array (``T name[0]``) can
            # carry it — and the raw form has no ``resize``/``deallocate``,
            # so the ALLOCATE statement in the module's own body did not even
            # compile.  ``emit_type`` already names the descriptor.
            if getattr(gv_type, 'owning_descriptor', False):
                lines.append(f"{prefix}{emit_type(gv_type)} "
                             f"{_global_var_name(gv)};")
                continue
            # A module explicit-shape array whose extents AND lower bounds are
            # all compile-time integers becomes an inline-storage
            # ``f2c::farrs``.  Its ONLY member is ``T _buf[N]``, so the
            # mangled symbol is still the flat column-major data a native
            # Fortran object defines (verified: a converted unit writing
            # through the declaration and a native gfortran unit reading it
            # agree element for element) — the ABI is untouched, and the body
            # gains the Fortran spelling ``stress({1,9})`` / ``stress(i)``
            # instead of ``f2c::raw_array_slice(stress, 1, 9, 1, 1)`` over a
            # bare pointer.  Every other shape keeps the raw C array: a
            # non-literal extent has no template argument to hold it, and the
            # unknown-bound form (``T x[]``) is not a compile-time shape at
            # all.
            if module_array_is_farrs(gv_type):
                from src.abi.names import farrs_type_name
                _spec = ", ".join(
                    [str(e).strip() for e in gv_type.extents]
                    + (_lbs if len(_lbs) == len(gv_type.extents)
                       else ["1"] * len(gv_type.extents)))
                lines.append(
                    f"{prefix}{farrs_type_name(elem, _spec)} "
                    f"{_global_var_name(gv)};")
            elif all(str(e).strip().isdigit() for e in gv_type.extents):
                size_expr = " * ".join(gv_type.extents)
                lines.append(
                    f"{prefix}{elem} {_global_var_name(gv)}[{size_expr}];")
            else:
                lines.append(f"{prefix}{elem} {_global_var_name(gv)}[];")
            continue
        # Extern+init → extern declaration only (definition lives in .cpp).
        if gv.is_extern and gv.init:
            lines.append(f"{prefix}{emit_type(gv.type)} {_global_var_name(gv)};")
            continue
        if isinstance(gv_type, CppArrayType) and gv_type.extents:
            dim_args = ", ".join(gv_type.extents)
            if gv.init and gv.init != "{0}":
                if gv.init.startswith('{'):
                    # Same syntax as _emit_global_var: 1-D arr uses its
                    # initializer-list ctor, multi-dim arr the
                    # dims+initializer-list ctor.
                    if len(gv_type.extents) == 1:
                        init = f" = {gv.init}"
                    else:
                        init = (
                            f"(std::array<int, {len(gv_type.extents)}>"
                            f"{{{dim_args}}}, {gv.init})")
                elif len(gv_type.extents) == 1:
                    init = f"({dim_args}, {gv.init})"
                elif _is_scalar_fill_init(gv.init):
                    # Scalar fill on a rank>=2 array: the dims+value
                    # constructor (see ``_emit_var_decl``).
                    init = (
                        f"(std::array<int, {len(gv_type.extents)}>"
                        f"{{{dim_args}}}, {gv.init})")
                else:
                    init = f" = {gv.init}"
            else:
                init = f"({dim_args})"
        else:
            init = f" = {gv.init}" if gv.init else ""
        lines.append(f"{prefix}{emit_type(gv.type)} {_global_var_name(gv)}{init};")


def emit_common_blocks_header(common_blocks: list) -> str:
    """Emit common_blocks.h.

    Provides the COMMON block storage as common symbols
    (``__attribute__((common))``) — the ELF equivalent of Fortran's
    ``.comm``: the linker merges the storage contributed by every
    translation unit that declares the block into a single allocation
    (largest size wins), so .bss does NOT accumulate per converted unit
    (weak definitions, by contrast, are kept one-per-TU by GNU ld and
    eventually overflow the 2^31 PC32 range).  Each generated .cpp
    includes this header and therefore stays self-linkable, matching
    Fortran, where any unit declaring a COMMON block provides its
    storage.  Strong definitions (common_blocks.cpp) and Fortran BLOCK
    DATA symbols take precedence over common symbols.
    """
    shim = (
        "// Compiler-attribute shims: alforce targets GCC/Clang (ELF); "
        "non-GNU compilers degrade to plain definitions.\n"
        "#if defined(__GNUC__) || defined(__clang__)\n"
        "#define F2C_ATTR_COMMON __attribute__((common))\n"
        "#define F2C_ATTR_WEAK __attribute__((weak))\n"
        "#else\n"
        "#define F2C_ATTR_COMMON\n"
        "#define F2C_ATTR_WEAK\n"
        "#endif\n"
    )
    lines = ["// Generated by alforce -- COMMON block common-symbol storage",
             "#pragma once",
             '#include <cstdint>',
             shim,
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        # A block whose storage symbol is also a PROCEDURE symbol in this
        # project cannot be declared in a TU that defines that procedure: one
        # translation unit cannot hold two entities with one linker name, and
        # the C++ declaration alone already conflicts ("redeclared as
        # different kind of entity").  NASTRAN-95 has `SUBROUTINE DRWAXS`
        # (mds/nastplot.f) and `COMMON /DRWAXS/` (bd/plotbd.f and others) —
        # legal Fortran, which keeps the two namespaces apart, and never a
        # problem for gfortran because it never puts both in one TU.
        #
        # The guard lets such a TU opt out (see CppUnit.common_skip) while
        # every other TU keeps the declaration.  Fortran's `SUBROUTINE DRWAXS`
        # does not declare that COMMON, so opting out costs it nothing.
        lines.append(f"#ifndef F2C_SKIP_COMMON_{sym}")
        lines.append(f"    // COMMON /{cb.name}/ ({sz} bytes)")
        lines.append(f"    F2C_ATTR_COMMON char {sym}[{sz}];")
        lines.append("#endif")
    lines.append("} // extern \"C\"")
    return "\n".join(lines)


def emit_common_blocks_source(common_blocks: List[CppCommonBlock],
                              bd_blocks: Optional[Set[str]] = None,
                              constructors: Optional[List[CppFunction]] = None) -> str:
    """Emit common_blocks.cpp.

    common_blocks.cpp provides the primary (strong) definition for each COMMON
    block so it takes precedence over both Fortran common symbols and the
    common-symbol definitions in common_blocks.h.  BD-initialized blocks use
    weak so Fortran BLOCK DATA can override.

    Does not include common_blocks.h: that header now contains the
    common-symbol storage definitions, and re-defining the same symbols
    strongly in this translation unit would be a redefinition error.

    *constructors* (CppFunction with ``is_constructor=True``) hold the BLOCK
    DATA initializers — they live here, not in every per-file .cpp.
    """
    if bd_blocks is None:
        bd_blocks = set()
    shim = (
        "// Compiler-attribute shims: alforce targets GCC/Clang (ELF); "
        "non-GNU compilers degrade to plain definitions.\n"
        "#if defined(__GNUC__) || defined(__clang__)\n"
        "#define F2C_ATTR_COMMON __attribute__((common))\n"
        "#define F2C_ATTR_WEAK __attribute__((weak))\n"
        "#else\n"
        "#define F2C_ATTR_COMMON\n"
        "#define F2C_ATTR_WEAK\n"
        "#endif\n"
    )
    lines = ['// Generated by alforce -- COMMON block definitions',
             shim,
             "",
             'extern "C" {']
    for cb in common_blocks:
        sym = cb.cpp_name
        sz = cb.size or 8
        lines.append(f"    // COMMON /{cb.name}/ ({sz} bytes)")
        weak = " F2C_ATTR_WEAK" if cb.name in bd_blocks else ""
        # alignas(32) matches/exceeds the alignment Fortran compilers request
        # for a COMMON symbol (gfortran 16, ifort 32).  Without it, the strong
        # C++ definition's lower alignment makes ld warn ("alignment ... smaller
        # than ...") when the same block is also defined by Fortran objects in
        # a mixed build.  Over-aligning the base never changes member offsets.
        lines.append(f"    alignas(32) char {sym}[{sz}]{weak};")
    lines.append("} // extern \"C\"")
    for cf in constructors or []:
        lines.append("")
        lines.append('extern "C" {')
        _emit_function(cf, lines, 0)
        lines.append("} // extern \"C\"")
    return "\n".join(lines)


# ── Translation unit emission ───────────────────────────────────

def _emit_translation_header(tu: CppTranslationUnit, compiler: str, int_width: int,
                             real_width: int, lines: List[str],
                             session_has_program: bool = False) -> None:
    """Emit the generated-file banner, compiler macros, and includes."""
    lines.append(f"// Generated by alforce from: {tu.source_path}")
    lines.append(f"// Platform: linux, Compiler: {compiler}")
    lines.append("")
    for macro in compiler_header_macros(compiler, int_width, real_width):
        lines.append(macro)
    # F2C_MIXED_BUILD marks a unit that links into an executable which also
    # contains native-Fortran-compiled units, so the link command carries the
    # Fortran runtime (libgfortran/libifcore) and the runtime may take strong
    # references to Fortran-runtime symbols (a weak reference does not pull a
    # member out of a statically-linked libifcore.a).
    #
    # Whether the executable is mixed is an executable-level property, so the
    # decision is taken at conversion-session granularity, not per unit:
    #   - session contains a PROGRAM unit → the PROGRAM itself is converted
    #     (MAIN__ + weak main), the executable is pure C++ and is linked with
    #     a plain C++ linker that carries no Fortran runtime.  No unit defines
    #     F2C_MIXED_BUILD; runtime bridges (flushqq_ etc.) stay weak and are
    #     skipped at runtime via NULL checks.
    #   - session contains no PROGRAM → the PROGRAM stays native Fortran, the
    #     executable is mixed and linked by the Fortran compiler (Fortran
    #     runtime present).  Library units (SUBROUTINE/FUNCTION/BLOCK_DATA)
    #     define F2C_MIXED_BUILD so the strong flushqq_ reference pulls
    #     for_portlib.o out of libifcore.a.
    if not session_has_program and not any(
        f.is_program
        for blk in tu.extern_c_blocks
        for f in blk.functions
    ):
        lines.append('#define F2C_MIXED_BUILD')
    lines.append('#include "runtime/common.h"')
    lines.append('#include "runtime/abi_mangle.h"')
    for inc in sorted(tu.cpp_includes):
        if inc.startswith('!'):
            # '!' marks a preprocessor line, not a header: the opt-out for a
            # COMMON block whose storage symbol is also a procedure symbol in
            # this file (see emit_common_blocks_header).  Sorting puts it
            # before the `"..."` includes, which is where it must be.
            lines.append(f"#define {inc[1:]}")
        elif inc.startswith('"') or inc.startswith("<"):
            lines.append(f"#include {inc}")
        else:
            lines.append(f'#include "{inc}"')
    inc_name = tu.header_name or os.path.splitext(os.path.basename(tu.source_path))[0] + ".h"
    lines.append(f'#include "{inc_name}"')
    lines.append("")


def _emit_global_var(gv: CppGlobalVar, lines: List[str]) -> None:
    """Emit one file-scope global variable definition."""
    if gv.preproc_directive:
        lines.append(gv.preproc_directive)
        return
    if gv.is_constexpr:
        return  # constexpr goes in header only
    if gv.is_common_view_only:
        return  # module COMMON scalar is exposed solely via f2c_mod::<mod>
    # ── REFERENCE global (module storage association) ──
    # A COMMON member or EQUIVALENCE member declared at MODULE scope is not
    # independent storage: it is a view of the block / shared component.  The
    # definition binds the Fortran name to that storage; ``ref_init`` is the
    # address expression (typed by lowering).  Written before every other
    # branch because those branches answer "how does this object store its
    # bytes", and a reference has no bytes of its own (its extern declaration
    # in the header must be a reference too — see _emit_header_global_vars).
    if isinstance(gv.type, CppReferenceType):
        if gv.is_extern and gv.ref_init is None:
            return  # declaration only — the header carries the extern
        prefix = "static " if gv.is_static else ""
        init = gv.ref_init.render() if gv.ref_init is not None else "{}"
        lines.append(
            f"{prefix}{_reference_type_text(gv.type)} "
            f"{_global_var_name(gv)} = {init};")
        return
    if gv.is_constexpr_def:
        # A PARAMETER: a named compile-time constant.  Namespace-scope
        # constexpr is implicitly const and internally linked, so it needs
        # neither `static` nor `extern`.
        _cprefix = "constexpr "
    elif gv.is_extern and not gv.init:
        return  # pure extern → header only
    elif not gv.is_static and not gv.init:
        return  # extern with no init → header only
    else:
        _cprefix = "static " if gv.is_static else ""
    prefix = _cprefix
    if gv.alignas:
        prefix = f"alignas({gv.alignas}) " + prefix
    # Array types use (extent) constructor syntax (arr's initializer-list
    # ctor is explicit); raw C arrays use `T name[N]` — the name IS storage.
    gv_type = gv.type
    # Module ALLOCATABLE (deferred-shape) array: the symbol is a compiler
    # array descriptor — the Fortran ABI for ALLOCATABLE module variables,
    # whether the defining module is converted or stays native.  A zero-
    # initialized descriptor is the unallocated state (data pointer null);
    # ALLOCATE/DEALLOCATE mutate it through .resize()/.deallocate().  This
    # definition must match the descriptor extern declaration every using
    # unit emits (gap_module_arr_decl_conflict).
    if (isinstance(gv_type, CppArrayType) and gv_type.is_assumed_shape
            and gv.module_name):
        from src.type_mapping import fortran_descriptor_type_name
        elem = _descriptor_element_name(gv_type)
        rank = len(gv_type.extents)
        lines.append(
            f"{prefix}{fortran_descriptor_type_name(elem, rank)} "
            f"{_global_var_name(gv)} = {{}};")
        return
    # Module deferred-length ALLOCATABLE CHARACTER: the symbol is a compiler
    # scalar descriptor — the Fortran ABI for module ALLOCATABLE characters,
    # whether the defining module is converted or stays native.  A zero-
    # initialized descriptor is the unallocated state (data pointer null);
    # ALLOCATE/DEALLOCATE mutate it through .resize()/.deallocate().  This
    # definition must match the descriptor extern declaration every using
    # unit emits (gap_module_char_mixed_dealloc).
    if (isinstance(gv_type, CppStringType) and gv_type.deferred
            and gv.module_name):
        from src.type_mapping import fortran_char_type_name
        # A POINTER's descriptor carries its default ASSOCIATION (F2018
        # R742: the initializer names the target), which the declaration
        # rendered as the association expression — the type's
        # ``pointer_view`` is what says the object is a pointer.  An
        # ALLOCATABLE has no initializer: its zero (unallocated) state is
        # the descriptor's own default, whatever fallback text the
        # declaration emitter recorded.
        _init = " = {}"
        if getattr(gv_type, 'pointer_view', False) and gv.init:
            _init = f" = {gv.init}"
        lines.append(
            f"{prefix}{fortran_char_type_name()} "
            f"{DEFAULT_TARGET.char_len_module_symbol(gv.module_name, gv.name)}{_init};")
        return
    # Module explicit-shape array: the symbol is flat column-major data — the
    # Fortran ABI for explicit-shape module variables, whether the defining
    # module is converted or stays native.  A raw C array definition keeps the
    # layout byte-identical with the native Fortran object (and with the
    # flat-array extern declaration every using unit emits,
    # gap_module_explicit_shape_arr_decl_conflict).  No init → zero-initialized
    # static storage, matching Fortran's default.
    if (isinstance(gv_type, CppArrayType) and gv_type.extents
            and gv.module_name and not gv_type.is_assumed_shape):
        _lbs_d = [str(b).strip() for b in (gv_type.lower_bounds or [])]
        # A CRAY POINTEE aliases an address held in the pointer variable, so
        # the symbol is the runtime container the ``set_ptr`` fixup rebinds —
        # never inline storage and never a bare flat array.  Same rule as the
        # header's extern declaration above (measured: gap_dg_cray_pointers_5).
        if getattr(gv_type, 'is_cray_pointee', False):
            lines.append(f"{prefix}{emit_type(gv_type)} {_global_var_name(gv)};")
            return
        # A DEFERRED-shape ALLOCATABLE/POINTER module array is the native
        # descriptor object, exactly as the header's extern declaration above
        # states it (``owning_descriptor``).  Static storage zero-initializes
        # it, which IS the unallocated state — the same reason a body-local
        # one is written ``= {}``.
        if getattr(gv_type, 'owning_descriptor', False):
            lines.append(f"{prefix}{emit_type(gv_type)} {_global_var_name(gv)}{{}};")
            return
        # Same choice as the declaration side, and it MUST be the same type
        # or the two translation units disagree about the symbol's type.
        # ``farrs`` keeps the layout byte-identical (its only member is
        # ``T _buf[N]``), so this is still the flat column-major data the
        # native Fortran object defines.
        if module_array_is_farrs(gv_type):
            from src.abi.names import farrs_type_name
            _spec_d = ", ".join(
                [str(e).strip() for e in gv_type.extents]
                + (_lbs_d if len(_lbs_d) == len(gv_type.extents)
                   else ["1"] * len(gv_type.extents)))
            init_suffix = ""
            if gv.init and gv.init != "{0}":
                _iv = gv.init.strip()
                if _iv.startswith("{"):
                    init_suffix = f" = {gv.init}"
                else:
                    # A SCALAR initializer in a declaration sets EVERY element
                    # (``INTEGER :: W(0:9) = 0``); the list form is a
                    # per-element run.  ``farrs`` has inline storage
                    # (``T _buf[N]{}``) and no scalar constructor, so the two
                    # cannot be spelled the same way.  Zero is exactly what
                    # value-initialization already gives, so it needs no
                    # suffix; any other scalar is repeated over the shape.
                    # The extents are literal digits here — every producer
                    # folds a constant expression before the type reaches
                    # CppIR, and ``module_array_is_farrs`` only takes this
                    # path when they all fold to a positive integer — so this
                    # needs no folding of its own (``cpp_ir`` may not import
                    # ``hir``, where the folding authority lives).
                    if _iv in ("0", "0.0", "0D0", "0d0", ".FALSE.", "false"):
                        init_suffix = ""
                    else:
                        _n = 1
                        for _e in gv_type.extents:
                            _n *= int(str(_e).strip())
                        init_suffix = " = {" + ", ".join([_iv] * _n) + "}"
            lines.append(
                f"{prefix}{farrs_type_name(emit_type(gv_type.element_type), _spec_d)} "
                f"{_global_var_name(gv)}{init_suffix};")
            return
        size_expr = " * ".join(gv_type.extents)
        init_suffix = ""
        if gv.init and gv.init != "{0}":
            init_suffix = f" = {gv.init}"
        lines.append(
            f"{prefix}{emit_type(gv_type.element_type)} "
            f"{_global_var_name(gv)}[{size_expr}]{init_suffix};")
        return
    if isinstance(gv_type, CppArrayType) and gv_type.extents:
        # ── Inline-storage fixed_arr for rank-1 owning static SAVE arrays ──
        # A file-scope static f2c::arr stores its data in heap
        # Matrix; for a static object g++ cannot keep the data pointer in a
        # register (a store could modify the object), so every element access
        # reloads the object's members (measured 3.8x penalty on the NASTRAN
        # scattered-access pattern).  f2c::fixed_arr<T, N> stores elements
        # inline (std::array member) so the base is compile-time known →
        # plain-C speed.  Convert a static owning rank-1 array whose single
        # extent is a compile-time literal and whose lower bound is standard
        # (1): the access sites use 1-D operator()(int), which fixed_arr
        # mirrors exactly.  Rank-2+ arrays and non-1 lower bounds stay on the
        # f2c::arr path below (they need arr's variadic 2-D operator() and
        # lb-carrying constructors).
        dim_args = ", ".join(gv_type.extents)
        lbs = gv_type.lower_bounds or []
        has_non_std_lb = any(lb != "1" for lb in lbs)
        # fixed_arr (inline-storage SAVE-local arrays) is OPT-IN via
        # F2C_FIXED_ARR=1.  It delivers a large instruction-count win on
        # NASTRAN, but blanket conversion of arrays used as I/O format specs
        # or in output modules regresses 8 NASTRAN tests (bulk-card read
        # path, SYSTEM FATAL IMHERE=205).  The all-arr emission is the
        # validated-safe default; F2C_FIXED_ARR enables the experimental
        # conversion for A/B performance work.
        import os as _os
        _f2c_fixed = _os.environ.get("F2C_FIXED_ARR")
        if (_f2c_fixed is not None
                and gv.is_static
                and not gv_type.is_c_array
                and len(gv_type.extents) == 1
                and str(gv_type.extents[0]).strip().isdigit()
                and not has_non_std_lb):
            elem = emit_type(gv_type.element_type)
            total_n = str(gv_type.extents[0]).strip()
            if gv.init and gv.init != "{0}":
                lines.append(
                    f"{prefix}f2c::fixed_arr<{elem}, {total_n}> "
                    f"{_global_var_name(gv)} = {gv.init};")
            else:
                lines.append(
                    f"{prefix}f2c::fixed_arr<{elem}, {total_n}> "
                    f"{_global_var_name(gv)};")
            return
        # Non-standard lower bounds (e.g. ``REAL :: B(0:5)``) must be
        # carried into the arr constructor: a file-scope static has no place
        # to emit ``set_lbound()`` (the local-decl path's normalisation),
        # and the default lb=1 would map Fortran subscript 0 to storage
        # slot -1 (gap_fno_automatic_zero_lbound_array).  Use the runtime's
        # lb-carrying constructors — the same (dims, lb) form the
        # array-result view init uses.  A raw C array (is_c_array) has no
        # lb machinery — lowering has already baked the lb into flat
        # indexing — so lb only applies to the f2c::arr forms below.
        lb_args = ", ".join(lbs) if has_non_std_lb else ""
        if gv_type.is_c_array:
            init_suffix = ""
            if gv.init and gv.init != "{0}":
                # Raw C array with a string-literal DATA initializer (e.g.
                # an EQUIVALENCE char buffer carrying a member's DATA value).
                init_suffix = f" = {gv.init}"
            lines.append(
                f"{prefix}{emit_type(gv_type.element_type)} "
                f"{_global_var_name(gv)}[{dim_args}]{init_suffix};")
            return
        if gv.init and gv.init != "{0}":
            if gv.init.startswith('{'):
                # Brace init: 1-D arr uses its initializer-list ctor (dims
                # derived from list length); multi-dim arr uses the
                # dims+initializer-list ctor (column-major fill).  (A SAVE
                # array with both a brace DATA init AND a non-1 lower bound
                # is not produced by lowering: array DATA extents keep their
                # symbolic form, so build_array_static_init_list returns
                # None and the DATA is lowered to body assignments instead.)
                if has_non_std_lb:
                    # A file-scope static cannot carry ``set_lbound``, so the
                    # declared lower bound must arrive through the
                    # constructor beside the initializer list — otherwise
                    # the object is 1-based and every subscript is off by
                    # the declared bound.
                    init_str = (
                        f"(std::array<int, {len(gv_type.extents)}>"
                        f"{{{dim_args}}}, "
                        f"std::array<int, {len(gv_type.extents)}>"
                        f"{{{lb_args}}}, {gv.init})")
                elif len(gv_type.extents) == 1:
                    init_str = f" = {gv.init}"
                else:
                    init_str = (
                        f"(std::array<int, {len(gv_type.extents)}>"
                        f"{{{dim_args}}}, {gv.init})")
            elif len(gv_type.extents) == 1:
                init_str = f"({dim_args}, {gv.init})"
            elif _is_scalar_fill_init(gv.init):
                # Scalar initializer on a rank>=2 array: fills every element
                # (F2018), which is the dims+value constructor — ``= value``
                # asks for a conversion no container has (measured on a
                # CHARACTER array, gap_dg_arrayio_6).
                init_str = (
                    f"(std::array<int, {len(gv_type.extents)}>"
                    f"{{{dim_args}}}, {gv.init})")
            else:
                init_str = f" = {gv.init}"
        else:
            if has_non_std_lb:
                init_str = (
                    f"(std::array<int, {len(gv_type.extents)}>"
                    f"{{{dim_args}}}, "
                    f"std::array<int, {len(gv_type.extents)}>"
                    f"{{{lb_args}}})")
            else:
                init_str = f"({dim_args})"
    else:
        init_str = f" = {gv.init}" if gv.init and gv.init != "{0}" else " = {}"
    lines.append(f"{prefix}{emit_type(gv.type)} {_global_var_name(gv)}{init_str};")


def _split_program_funcs(tu: CppTranslationUnit) -> Tuple[List[CppFunction], List[CppFunction]]:
    """Split functions into main (program) and extern-C blocks."""
    main_funcs = []
    cblock_funcs = []
    for block in tu.extern_c_blocks:
        for func in block.functions:
            if func.is_program:
                main_funcs.append(func)
            else:
                cblock_funcs.append(func)
    return main_funcs, cblock_funcs


def _emit_fwd_decls_for_funcs(cblock_funcs: List[CppFunction],
                              fwd_seen: Set[str]) -> List[str]:
    """Derive forward declarations from non-program function definitions."""
    from src.abi.calling import param_void_ptr_name as _pvn
    lines: List[str] = []
    for func in cblock_funcs:
        if func.is_static_helper:
            continue
        fwd_text = emit_fwd_decl(func, _pvn)
        if fwd_text not in fwd_seen:
            lines.append(fwd_text)
            fwd_seen.add(fwd_text)
    return lines


def emit_translation_unit(tu: CppTranslationUnit, compiler: str = "gfortran",
                          int_width: int = 4, real_width: int = 4,
                          source_map: bool = False,
                          session_has_program: bool = False) -> str:
    """Emit the full ``.cpp`` file.

    ``source_map`` enables ``#line`` source-mapping directives (opt-in);
    they are off by default so generated output stays clean unless
    debugging support is requested.

    ``session_has_program`` records whether the conversion session that
    produced this unit also converted a PROGRAM unit; it drives the
    F2C_MIXED_BUILD decision (see _emit_translation_header).  Defaults to
    False (single-unit emission) preserving the historical behavior.
    """
    lines: _LineBuffer = _LineBuffer()
    lines.source_map = source_map
    _emit_translation_header(tu, compiler, int_width, real_width, lines,
                             session_has_program)

    # Global vars: definitions in .cpp (extern+init or static)
    for gv in tu.global_vars:
        _emit_global_var(gv, lines)
    if any(gv.is_static or (gv.init and not gv.is_constexpr)
           for gv in tu.global_vars):
        lines.append("")

    # Split: the PROGRAM entry stays inside extern "C" (MAIN__ is part of
    # the Fortran ABI surface); a weak C++ main forwards to it.
    main_funcs, cblock_funcs = _split_program_funcs(tu)

    # Collect all extern "C" content: forward decls + function definitions
    fwd_seen: Set[str] = set(tu.forward_decls) if tu.forward_decls else set()
    extern_c_lines = []
    for decl in tu.cpp_forward_decls:
        if decl not in fwd_seen:
            extern_c_lines.append(decl)
            fwd_seen.add(decl)
    extern_c_lines.extend(_emit_fwd_decls_for_funcs(cblock_funcs, fwd_seen))

    static_helpers = [f for f in cblock_funcs if f.is_static_helper]
    extern_funcs = [f for f in cblock_funcs if not f.is_static_helper]

    if not static_helpers:
        if extern_c_lines or extern_funcs:
            lines.append('extern "C" {')
            for ecl in extern_c_lines:
                lines.append(ecl)
            if extern_c_lines and extern_funcs:
                lines.append("")
            for func in extern_funcs:
                _emit_function(func, lines, 0)
            lines.append("} // extern \"C\"")
    else:
        if extern_c_lines:
            lines.append('extern "C" {')
            for ecl in extern_c_lines:
                lines.append(ecl)
            lines.append("} // extern \"C\"")
            lines.append("")
        for func in static_helpers:
            _emit_function(func, lines, 0)
            lines.append("")
        if extern_funcs:
            lines.append('extern "C" {')
            for func in extern_funcs:
                _emit_function(func, lines, 0)
            lines.append("} // extern \"C\"")

    # The PROGRAM entry is defined as `extern "C" void MAIN__()` — MAIN__ is
    # the Fortran ABI entry symbol (native runtimes call it from their
    # injected `main`: ifort's for_main.o, gfortran's libgfortranbegin).
    # A weak C++ `main` keeps the unit independently linkable (pure-C++
    # harness / g++ linker) while yielding to the strong `main` a native
    # Fortran runtime injects; weak linkage lets the two sources of `main`
    # coexist and the Fortran runtime's version wins when present.
    if main_funcs:
        lines.append('extern "C" {')
        for func in main_funcs:
            lines.append("")
            _emit_function(func, lines, 0)
        lines.append("} // extern \"C\"")
        for func in main_funcs:
            lines.append("")
            # The PROGRAM ABI entry (MAIN__) takes no arguments; stage
            # command-line arguments before forwarding so IARGC/GETARG
            # intrinsics observe them.
            lines.append("__attribute__((weak)) int main(int argc, char** argv) {")
            lines.append(f"    {_RN('_INIT_COMMAND_ARGS')}(argc, argv);")
            lines.append(f"    {_emit_function_name(func)}();")
            lines.append("    return 0;")
            lines.append("}")

    if tu.constructor_functions:
        lines.append('extern "C" {')
        for cf in tu.constructor_functions:
            _emit_function(cf, lines, 0)
        lines.append("} // extern \"C\"")

    return "\n".join(lines)


# ── Backward-compatible class wrapper ───────────────────────────

def emit_abi_func_name(name: str) -> str:
    """Return the ABI-mangled C function name for a Fortran subroutine.

    Delegates to ``AbiTarget.mangle()`` (architecture audit M-5).
    """
    from src.abi.target import DEFAULT_TARGET
    return DEFAULT_TARGET.mangle(name)


def emit_abi_fwd_decl(ret: str, name: str, n_args: int,
                      mod_name: str = "", is_bind_c: bool = False) -> str:
    """Emit an ABI forward declaration string.

    Produces ``ret F2C_ABI_PROC(name)(void*, void*, ...);`` for a plain
    procedure, or ``ret F2C_ABI_MODULE(mod, name)(void*, ...);`` for a
    module-contained procedure — its linker symbol is the module-mangled one
    (``abi_mangle.h``), and a native-Fortran defining module defines only that
    spelling, never the bare ``name_`` (gap_char_dummy_shadow_module_array:
    a converted caller forwarding to a native module's CONTAINS procedure).

    ``is_bind_c`` keeps the bare C name: a BIND(C) procedure's linker symbol
    is the C symbol, never the Fortran-mangled one.  Symbol choice goes
    through ``AbiTarget.declared_symbol`` so it matches the DEFINITION
    spelling exactly (``emitter._emit_function_name``).
    """
    args = ", ".join(["void*"] * n_args)
    sym = DEFAULT_TARGET.declared_symbol(name, mod_name, is_bind_c)
    return f"{ret} {sym}({args});"


def _fmt_fwd_param(p: CppParam, used_names: Set[str],
                   param_void_ptr_name: Callable[..., str], is_bind_c: bool) -> str:
    """Format one forward-declaration parameter, deduplicating names."""
    if is_bind_c:
        # BIND(C): mirror the definition signature — VALUE by value,
        # everything else a typed pointer (`T* _p_x`).
        if p.is_value or p.is_void_ptr is False:
            pname = p.name
            if pname in used_names:
                i = 1
                while f"{pname}_{i}" in used_names:
                    i += 1
                pname = f"{pname}_{i}"
            used_names.add(pname)
            return f"{emit_type(p.type)} {pname}"
        pname = param_void_ptr_name(p, used_names)
        used_names.add(pname)
        return f"{emit_type(_bind_c_boundary_type(p))}* {pname}"
    if p.is_void_ptr:
        pname = param_void_ptr_name(p, used_names)
        used_names.add(pname)
        return f"void* {pname}"
    pname = p.name
    if pname in used_names:
        i = 1
        while f"{pname}_{i}" in used_names:
            i += 1
        pname = f"{pname}_{i}"
    used_names.add(pname)
    base = f"{emit_type(p.type)} {pname}"
    if p.default_value is not None:
        base += f" = {p.default_value}"
    return base


def _abi_fwd_decl_name(func: CppFunction) -> str:
    """Compute the C++ symbol name for a forward declaration."""
    from src.abi.mangle import abi_fwd_decl_name as _abi_fwd_name
    return _abi_fwd_name(func.name, func.module_name, func.is_bind_c)


def emit_fwd_decl(func: CppFunction,
                  param_void_ptr_name: Callable[..., str]) -> str:
    """Build a C++ forward declaration string from a CppFunction.

    Generates a properly-typed declaration like::

        void sub_(void* a, f2c_integer b);

    Pure function — no shared mutable state.
    """
    if func.guard_arms:
        parts: list[str] = []
        for arm in func.guard_arms:
            parts.append(arm.directive)
            if arm.function is not None:
                parts.append(emit_fwd_decl(arm.function, param_void_ptr_name))
        parts.append(func.guard_end_directive)
        return "\n".join(parts)
    ret = _render_function_return_type(func)
    params = _render_guarded_params(
        func.params, lambda p, used: _fmt_fwd_param(p, used, param_void_ptr_name, func.is_bind_c))
    fname = _abi_fwd_decl_name(func)
    return f"{ret} {fname}({params});"


class CppEmitter:
    """Stateless emitter — each method is a pure function.

    Kept as a class for backward compatibility.  New code should
    call the module-level functions directly.
    """

    def emit_translation_unit(self, tu: CppTranslationUnit, compiler: str = "gfortran",
                              int_width: int = 4, real_width: int = 4,
                              source_map: bool = False,
                              session_has_program: bool = False) -> str:
        return emit_translation_unit(tu, compiler, int_width, real_width, source_map,
                                     session_has_program)

    def emit_header(self, tu: CppTranslationUnit) -> str:
        return emit_header(tu)

    def emit_common_blocks_header(self, common_blocks: List[CppCommonBlock]) -> str:
        return emit_common_blocks_header(common_blocks)

    def emit_common_blocks_source(self, common_blocks: List[CppCommonBlock],
                                  bd_blocks: Optional[Set[str]] = None,
                                  constructors: Optional[List[CppFunction]] = None) -> str:
        return emit_common_blocks_source(common_blocks, bd_blocks, constructors)

    def emit_type(self, t: CppType) -> str:
        return emit_type(t)
