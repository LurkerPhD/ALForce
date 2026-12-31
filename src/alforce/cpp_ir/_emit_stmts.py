"""Statement, control-flow, lambda, and function emission helpers for CppEmitter."""

from __future__ import annotations
from typing import Any, Callable, Dict, List, Optional, Set

from alforce.cpp_ir.cpp_types import (
    CppType, CppArrayType,
    CppTemplateType, KIND_COMMON_REF, CppStringType, is_void_cpp_type,
    is_auto_cpp_type,
    CppReferenceType,
)
from alforce.cpp_ir.nodes import (
    CppFunction,
    CppStatement, CppCompound, CppPreprocessorChoice, CppVarDecl, CppExprStmt, CppUsingStmt, CppReturn, CppParam,
    CppPreprocDirective,
    CppOmpClauseSet,
    CppOmpDirective,
    CppFor, CppIf, CppWhile, CppGoto, CppContinue, CppBreak, CppLabel, CppSwitch,
    CppLambda,
    CppWriteStmt, CppReadStmt, CppDefinedIoWriteStmt, CppIolengthStmt,
    CppOpenStmt, CppCloseStmt, CppInquireStmt,
    CppRewindStmt, CppBackspaceStmt, CppEndfileStmt,
    CppWhereStmt, CppForallStmt,
)
from alforce.cpp_ir.expressions import (CppLiteral, CppVariableRef, CppTemplateInstantiation)
from alforce.abi.names import (
    alloc_char_dummy_params_macro_name,
    alloc_char_res_params_macro_name,
    default_int_type_name,
)
from alforce.abi.target import DEFAULT_TARGET
from alforce.abi.calling import param_void_ptr_name, expand_void_params
from alforce.pipeline_utils import PipelineError


from alforce.cpp_ir._emit_base import (
    _emit_source_line_directive,
    _is_scalar_fill_init,
    emit_type,
    local_array_is_farrs,
)
from alforce.cpp_ir._emit_io import (
    _emit_backspace,
    _emit_close,
    _emit_defined_io_write,
    _emit_endfile,
    _emit_inquire,
    _emit_iolength,
    _emit_open,
    _emit_read,
    _emit_rewind,
    _emit_write,
)

def _emit_var_decl(stmt: CppVarDecl, lines: List[str], indent: int) -> None:
    """Emit a variable declaration.  Uses ``init_expr`` exclusively.

    Legacy ``init`` strings are auto-converted to ``CppLiteral`` by
    ``CppVarDecl.__post_init__`` (architecture audit M-1b).
    """
    if stmt.lead_comment:
        lines.append("    " * indent + f"// {stmt.lead_comment}")
    prefix = _var_decl_prefix(stmt)
    cpp_type = stmt.type
    cpp_type_str = emit_type(cpp_type, is_const=(
        stmt.is_const and not stmt.is_constexpr and not isinstance(cpp_type, CppArrayType)))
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
            from alforce.abi.names import farrs_type_name
            # A static aggregate farrs (sole member ``T _buf[N]``) is already
            # statically zero-initialized in .bss per C++17 [basic.start.static];
            # only automatic (stack) farrs needs an explicit ``= {}`` initializer.
            _zinit = " = {}" if (cpp_type.zero_init and not stmt.is_static) else ""
            lines.append("    " * indent
                         + f"{prefix}{farrs_type_name(elem_str, _spec)} "
                           f"{stmt.name}{_zinit};{comment}")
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
    from alforce.cpp_ir.cpp_types import is_poly_array_element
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
    # Array declarations can replace the type with an element or view.
    if stmt.is_const and not stmt.is_constexpr and isinstance(stmt.type, CppArrayType):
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
        from alforce.cpp_ir.expressions import CppFunctionCall
        # Structural Invariant 6: the ``{0}`` brace-zero form renders from a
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
        from alforce.abi.names import default_logical_type_name as _dlt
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
        s_str = idx.start_expr.render() if idx.start_expr is not None else idx.start
        e_str = idx.end_expr.render() if idx.end_expr is not None else idx.end
        st_str = idx.step_expr.render() if idx.step_expr is not None else idx.step
        lines.append(ind + f"    for ({_it} {idx.var} = {s_str}; {idx.var} <= {e_str}; {idx.var} += {st_str}) {{")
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


def _format_omp_clause_slot(
    clauses: CppOmpClauseSet,
    slot: str,
    idx: int,
) -> Optional[str]:
    if slot == "default":
        return f"default({clauses.default})" if clauses.default else None
    if slot == "shared":
        return f"shared({', '.join(clauses.shared)})" if clauses.shared else None
    if slot == "private":
        return f"private({', '.join(clauses.private)})" if clauses.private else None
    if slot == "firstprivate":
        return f"firstprivate({', '.join(clauses.firstprivate)})" if clauses.firstprivate else None
    if slot == "lastprivate":
        return f"lastprivate({', '.join(clauses.lastprivate)})" if clauses.lastprivate else None
    if slot == "reduction":
        if 0 <= idx < len(clauses.reductions):
            red = clauses.reductions[idx]
            if not red.items:
                return None
            mod = f"{red.modifier}, " if red.modifier else ""
            return f"{red.kind}({mod}{red.operator}:{', '.join(red.items)})"
        return None
    if slot == "extra":
        if 0 <= idx < len(clauses.extra_clauses):
            return clauses.extra_clauses[idx]
        return None
    return None


def render_omp_clauses(clauses: CppOmpClauseSet) -> str:
    """Render a structured ``CppOmpClauseSet`` into C/C++ pragma text."""
    parts: List[str] = []
    if clauses.construct:
        parts.append(clauses.construct)
    emitted: Set[tuple[str, int]] = set()
    for slot, idx in clauses.order:
        key = (slot, idx)
        if key in emitted:
            continue
        rendered = _format_omp_clause_slot(clauses, slot, idx)
        if rendered is not None:
            parts.append(rendered)
            emitted.add(key)
    canonical_slots: List[tuple[str, int]] = [
        ("default", 0),
        ("shared", 0),
        ("private", 0),
        ("firstprivate", 0),
        ("lastprivate", 0),
        *[("reduction", i) for i in range(len(clauses.reductions))],
        *[("extra", i) for i in range(len(clauses.extra_clauses))],
    ]
    for key in canonical_slots:
        if key in emitted:
            continue
        rendered = _format_omp_clause_slot(clauses, key[0], key[1])
        if rendered is not None:
            parts.append(rendered)
            emitted.add(key)
    return " ".join(parts)


def _emit_omp_directive(stmt: CppOmpDirective, lines: List[str],
                        indent: int) -> None:
    """Emit an OpenMP pragma at column 0.

    Column 0 for the same reason a cpp directive is emitted there: the pragma
    is not part of the C++ statement sequence, and the source spelling is what
    the compiler is expected to see.  Structured ``clauses`` are authoritative
    when present; ``payload`` is the fallback for directly constructed nodes.
    """
    text = render_omp_clauses(stmt.clauses) if stmt.clauses is not None else stmt.payload
    lines.append(f"#pragma omp {text}")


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
    def _lambda_param_str(p: CppParam, used: Set[str]) -> str:
        if p.alloc_char_len_name:
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            used.add(p.alloc_char_len_name)
            return f"{alloc_char_res_params_macro_name()}({pname}, {p.alloc_char_len_name})"
        if p.alloc_char_dummy_len_name:
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            used.add(p.alloc_char_dummy_len_name)
            return f"{alloc_char_dummy_params_macro_name()}({pname}, {p.alloc_char_dummy_len_name})"
        if p.is_void_ptr:
            return f"void* {param_void_ptr_name(p)}"
        return f"{emit_type(p.type, is_const=p.is_const)} {p.name}"

    return _render_guarded_params(stmt.params, _lambda_param_str)


def _render_guarded_return_type(param: CppParam, prefix: str = "") -> str:
    """Render a preprocessor-guarded return type tree (each directive on its own line)."""
    if not param.guard_arms:
        return f"{prefix}{emit_type(param.type)}"
    parts: list[str] = []
    for arm in param.guard_arms:
        if arm.param is None:
            raise ValueError("function return type is missing under a source guard")
        rendered = _render_guarded_return_type(arm.param, prefix=prefix)
        parts.extend((arm.directive, rendered.rstrip("\n")))
    parts.append(param.guard_end_directive)
    return "\n".join(parts) + "\n"


def _recursive_lambda_type(stmt: CppLambda) -> str:
    """Rendered C++ type of a recursive internal procedure.

    One spelling, read by both emission forms of the same procedure (its
    forward declaration and its assignment) so the two cannot disagree.
    """
    from alforce.abi.names import recursive_proc_type_name
    if stmt.guarded_return_type is not None:
        ret = _render_guarded_return_type(stmt.guarded_return_type)
        if stmt.guarded_return_type.guard_arms:
            ret = "\n" + ret
    else:
        ret = emit_type(stmt.return_type) if stmt.return_type else "void"
    return recursive_proc_type_name(ret, _lambda_params_text(stmt))


def _emit_lambda(stmt: CppLambda, lines: List[str], indent: int) -> None:
    ret = ""
    if stmt.guarded_return_type is not None:
        ret_text = _render_guarded_return_type(stmt.guarded_return_type)
        ret = f" ->\n{ret_text}" if stmt.guarded_return_type.guard_arms else f" -> {ret_text}"
    elif stmt.return_type:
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

def _render_function_return_type(func: CppFunction, prefix: str = "") -> str:
    """Render a guarded return type without hiding preprocessor directives."""
    if func.guarded_return_type is None:
        base = "void" if is_void_cpp_type(func.return_type) else emit_type(func.return_type)
        return f"{prefix}{base}"
    return _render_guarded_return_type(func.guarded_return_type, prefix=prefix)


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

    static_kw = "static " if (func.is_static_helper or func.is_internal_linkage) else ""
    ret = _render_function_return_type(func, prefix=static_kw)
    params_str = _emit_function_params(func)
    fn = _emit_function_name(func)
    prefix = "" if func.guarded_return_type is not None else "    " * indent
    for omp_dir in func.omp_directives:
        _emit_omp_directive(omp_dir, lines, 0)
    lines.append(prefix + f"{ret} {fn}({params_str})" + " {")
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


def _bind_c_pointer_type(p: CppParam) -> str:
    """Qualify the object itself, including when it is a pointer."""
    return f"{emit_type(_bind_c_boundary_type(p), is_const=p.is_const)}*"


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
            return f"{_bind_c_pointer_type(p)} {pname}"
        if p.alloc_char_len_name:
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            used.add(p.alloc_char_len_name)
            return f"{alloc_char_res_params_macro_name()}({pname}, {p.alloc_char_len_name})"
        if p.alloc_char_dummy_len_name:
            pname = param_void_ptr_name(p, used)
            used.add(pname)
            used.add(p.alloc_char_dummy_len_name)
            return f"{alloc_char_dummy_params_macro_name()}({pname}, {p.alloc_char_dummy_len_name})"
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

