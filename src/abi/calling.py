"""
ABI calling conventions for Fortran → C++.

Fortran uses void* ABI: all parameters are passed as void* pointers.
This module provides parameter name mangling and the void* dereference
block expansion used in every generated function body.
"""

from typing import Any, Iterable, List, Optional, Set, Tuple

from src.abi.mangle import DEFAULT_TARGET
from src.cpp_ir.nodes import CppParam


def needs_hidden_char_len(is_assumed_char: bool, cpp_type: Any) -> bool:
    """True when a dummy parameter reserves a hidden CHARACTER length slot.

    The Fortran ABI passes a string length after every CHARACTER argument
    — fixed-length (CHARACTER(n)) and assumed-length (CHARACTER*(*))
    alike, CHARACTER ARRAYS included (verified against gfortran
    dump-tree: ``callee(toktyp, errtok, thru, 8, 20, 3)`` passes the
    element length for the ``CHARACTER(8) TOKTYP(3)`` dummy; ifort
    disassembly matches) — so callee signatures reserve the
    ``_f2c_len_<name>`` slot (unit_hir.build_unit_params / entry_hir /
    CONTAINS lambdas) and call sites append the length argument.  This is
    the SINGLE authority for that ABI rule: every side (declaration,
    ENTRY, CONTAINS, forward-decl param counters) must call this helper
    instead of re-implementing the predicate, or the sides drift
    (NASTRAN-95 mis/bug.o: a42k8_ declared with an f2c_len slot but
    called with 3 args).
    """
    if is_assumed_char:
        return True
    from src.cpp_ir.cpp_types import CppStringType, CppArrayType
    if isinstance(cpp_type, CppArrayType):
        # CHARACTER array dummy (CHARACTER(n) :: A(m)): the ABI length
        # slot carries the ELEMENT length — the same value the call site
        # passes for a CHARACTER scalar — and the callee's f2c::arr view
        # carries the element length in its fstring<N> element type.
        elem = cpp_type.element_type
        return isinstance(elem, CppStringType) and elem.length > 0
    if isinstance(cpp_type, CppStringType):
        # Deferred-length ALLOCATABLE/POINTER: the declared length is 0 (it
        # is set at ALLOCATE time), but the slot is still passed — gfortran
        # emits ``a4(char** e, size_t* _e)`` for
        # ``character(:), allocatable :: e`` and the caller fills ``_e``
        # from LEN().  Reserving it here is what keeps the call site's
        # appended length aligned with the signature; the callee reads its
        # LEN() from the descriptor, not from this slot.
        return cpp_type.length > 0 or cpp_type.allocatable
    return False


def is_runtime_len_char_array(cpp_type: Any) -> bool:
    """True when *cpp_type* is a CHARACTER array of RUNTIME element length.

    ``CHARACTER*(*) :: JCARD(10)`` and ``CHARACTER(LEN=MWLEN) :: WORDS(N)``
    take their element length from the caller or from a dummy argument, so it
    is not a compile-time fact: the declaration records the length marker
    ``0`` (``CHARACTER*(*)``, ``type_mapping._map_character_type``) or ``-1``
    (``CHARACTER(LEN=dummy)``, degraded by CharLenResolutionPass).  Such an
    array crosses the ABI as a flat character buffer plus a hidden ELEMENT
    length, and the callee binds it as ``f2c::fstrs_view``.

    Deferred-length elements (ALLOCATABLE/POINTER CHARACTER, ``fstring_dyn``)
    are NOT this shape: those arrays are native descriptors addressed through
    the 1-based ``operator()``.

    The single authority for the predicate — the callee's binding
    (``_emit_assumed_char_derefs``), the caller's hidden-length value
    (``abi.call_lowering``) and the subscript form the body may write
    (``lowering.expr_hir``) all ask this one question.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    if not isinstance(cpp_type, CppArrayType):
        return False
    elem = cpp_type.element_type
    return (isinstance(elem, CppStringType)
            and not elem.deferred
            and elem.length <= 0)


def char_array_elem_len(cpp_type: Any) -> int:
    """The compile-time ELEMENT length of a CHARACTER array, or -1.

    The value the ABI's hidden string-length slot carries for a whole
    CHARACTER array actual (see ``call_lowering.char_array_hidden_len``).
    Read off the type's own element, which is where Fortran keeps a
    literal-length element (``CHARACTER(3) :: a(4)`` → 3) and where a
    runtime-length one is marked by a non-positive length (``CHARACTER*(*)``
    and ``CHARACTER(LEN=dummy)`` → -1, "not a compile-time fact").  Anything
    that is not a CHARACTER array has no such length and answers -1.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    if not isinstance(cpp_type, CppArrayType):
        return -1
    elem = cpp_type.element_type
    if not isinstance(elem, CppStringType):
        return -1
    return elem.length if elem.length > 0 else -1


def is_deferred_char_array(cpp_type: Any) -> bool:
    """True when *cpp_type* is a CHARACTER array of DEFERRED element length.

    ``character(len=:), allocatable :: v(:)`` — the element length is set by
    ALLOCATE and lives in the array's own descriptor (``f2c::fortran_array``
    over ``fstring_dyn`` elements), not in a type parameter.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    if not isinstance(cpp_type, CppArrayType):
        return False
    elem = cpp_type.element_type
    return isinstance(elem, CppStringType) and bool(elem.deferred)


def char_array_runtime_elem_len(cpp_type: Any) -> bool:
    """True when a CHARACTER array's element LENGTH is a runtime value that
    only its own binding can report.

    Two shapes answer yes: the character buffer of an assumed-length /
    dummy-length element (bound as ``f2c::fstrs_view``), and the descriptor
    of a deferred-length (ALLOCATABLE/POINTER) element (bound as
    ``f2c::fortran_array`` over ``fstring_dyn``).  Both carry the length at
    run time, and both expose it to ``f2c::char_array_elem_len`` — which is
    what lets the ABI's hidden string-length slot be filled for a whole
    CHARACTER array actual whose length is not a compile-time fact.
    """
    return is_runtime_len_char_array(cpp_type) or is_deferred_char_array(cpp_type)


def is_assumed_shape_char_array(cpp_type: Any) -> bool:
    """True when *cpp_type* is an ASSUMED-SHAPE array DUMMY of CHARACTERs.

    ``character(len=*), dimension(:)`` and ``character(len=4), dimension(:)``
    are the shape that crosses the ABI as the compiler's array DESCRIPTOR
    while its elements stay CHARACTERs (verified against gfortran
    -fdump-tree-original: ``void f (struct array01_character(kind=1) &
    restrict s, integer(kind=8) _s)`` for both).  The scalars in that
    descriptor are CHARACTERs whose length is a RUNTIME value — the hidden
    ABI argument — so the descriptor's element type can only say "CHARACTER"
    (the zero-length marker), never the length.

    Both halves of that pairing are stated once, here, so the caller building
    the descriptor (``call_lowering.descriptor_arg_parts``), the callee
    binding it (``_emit_assumed_char_derefs``) and the runtime helper they
    meet at (``f2c::as_char_array``) cannot drift apart on which shapes take
    the descriptor route.

    A DEFERRED-length element (``character(len=:), allocatable :: s(:)``,
    element type ``fstring_dyn``) is NOT this shape: its element length lives
    IN the descriptor (the elements update in place), so it crosses as the
    descriptor OBJECT alone — no hidden length argument — exactly like a
    numeric allocatable array.
    """
    from src.cpp_ir.cpp_types import CppArrayType, CppStringType
    return (isinstance(cpp_type, CppArrayType)
            and bool(getattr(cpp_type, 'is_assumed_shape', False))
            and isinstance(cpp_type.element_type, CppStringType)
            and not getattr(cpp_type.element_type, 'deferred', False))


def is_hidden_len_param(p: CppParam) -> bool:
    """True when a param is the hidden CHARACTER length slot.

    The generated slot is named ``_f2c_len_<name>`` (this module owns the
    convention — see the module docstring).  Consumers must call this
    helper instead of prefix-matching the name (铁律 6d): the spelling is a
    single authority here, not re-encoded at every ENTRY/unit-hir site.
    """
    return bool(getattr(p, "name", "").startswith("_f2c_len_"))


def hidden_len_param_name(visible_safe_name: str) -> str:
    """Name of the hidden CHARACTER-length ABI slot for a dummy whose
    C++-safe (escaped/renamed) identifier is *visible_safe_name*.

    ``_f2c_len_<visible_safe_name>`` — the callee-signature slot, the
    void*-deref block, and the expression-form call site must ALL derive
    the slot name from the SAME C++-safe dummy identifier, or an escaped
    dummy name (e.g. ``access`` → ``access_``, a POSIX <unistd.h>
    function) makes the deref block reference a slot the signature never
    declared.  This is the SINGLE authority for the slot spelling (铁律 6d
    — consumers must not re-concatenate the ``_f2c_len_`` prefix).
    """
    return f"_f2c_len_{visible_safe_name}"


def hidden_len_safe_name(visible_safe_name: str) -> str:
    """Name of the resolved hidden-CHARACTER-length slot for a dummy whose
    C++-safe (escaped/renamed) identifier is *visible_safe_name*.

    ``_f2c_len_<name>_safe`` — the safe (per-call) resolved length slot
    the runtime fills for an unknown/assumed CHARACTER callee.  Derived
    from ``hidden_len_param_name`` so the base slot name and the
    resolved-local name always agree.  The spelling is owned here;
    consumers must not re-concatenate it (铁律 6d).
    """
    return f"{hidden_len_param_name(visible_safe_name)}_safe"


def param_void_ptr_name(p: CppParam,
                        used_names: Optional[Set[str]] = None) -> str:
    """Return the void* parameter name (with _p_ prefix)."""
    if p.name:
        base = f"_p_{p.name}"
    else:
        # Unnamed parameter (alternate return *) → generate a unique name
        if used_names is not None:
            i = 1
            while f"_p_{i}" in used_names:
                i += 1
            return f"_p_{i}"
        return "_p_"
    if used_names and base in used_names:
        i = 1
        while f"{base}{i}" in used_names:
            i += 1
        return f"{base}{i}"
    return base


def _safe_param_name(p: CppParam) -> str:
    """Return the C++-safe name for a parameter, using cpp_name if available."""
    if p.cpp_name:
        return p.cpp_name
    return DEFAULT_TARGET.safe_ident(p.name)


def _boundary_cast(p: CppParam, target: str, vname: str) -> str:
    """Cast a raw parameter to ``target*`` for the deref block.

    ``static_cast`` from the Fortran ``void*`` slot is the ordinary case.  A
    BIND(C) by-address parameter is NOT ``void*`` — its boundary type is the
    C declaration's (a pointer to the mapped ELEMENT type, ``char`` for
    ``character(kind=c_char)``), and the body re-binds the Fortran view over
    it.  Those two spellings are different types at the same address, which
    is exactly what ``reinterpret_cast`` states; ``static_cast`` between
    them does not compile.
    """
    op = "reinterpret_cast" if p.is_bind_c_byaddr else "static_cast"
    return f"{op}<{target}*>({vname})"


def expand_void_params(params: Iterable[CppParam]) -> Tuple[List[str], List[str]]:
    """Produce the void* dereference block lines and param declarations.

    Returns (deref_lines, decl_lines) where:
      - deref_lines: C++ statements restoring typed references from void*
      - decl_lines: parameter declarations (e.g. "void* _p_a")
    """
    # Lazy import to avoid circular dependency: caller loads cpp_ir → emitter → calling
    from src.abi.types import type_to_string as _emit_type_str

    void_params = [p for p in params if p.is_void_ptr and not p.is_assumed_char]
    assumed_char_params = [p for p in params if p.is_assumed_char]

    decl_lines = []
    for p in params:
        if p.is_void_ptr:
            decl_lines.append(f"void* {param_void_ptr_name(p)}")
        else:
            safe_name = _safe_param_name(p)
            decl_lines.append(f"{_emit_type_str(p.type)} {safe_name}")

    # If no void params and no assumed char, no deref block needed
    if not void_params and not assumed_char_params:
        return [], decl_lines

    deref_lines = ["// Restore typed references from void*"]
    used_void_names: Set[str] = set()
    _emit_scalar_derefs(void_params, used_void_names, deref_lines)
    _emit_array_derefs(void_params, used_void_names, deref_lines)
    _emit_assumed_char_derefs(assumed_char_params, used_void_names, deref_lines)

    return deref_lines, decl_lines


def _emit_scalar_derefs(void_params: Iterable[CppParam],
                        used_void_names: Set[str],
                        deref_lines: List[str]) -> None:
    """Phase 1: scalar derefs first (other params may depend on them)."""
    from src.cpp_ir.cpp_types import (
        CppArrayType, is_scalar_descriptor_type, is_void_cpp_type,
    )
    from src.abi.types import type_to_string as _emit_type_str
    for p in void_params:
        if is_void_cpp_type(p.type):
            continue
        if not p.name:
            continue  # unnamed param (alternate return) — no deref
        if isinstance(p.type, CppArrayType):
            continue  # ALL arrays deferred to phase 2
        cpp_type_name = _emit_type_str(p.type)
        # Skip unconditional deref for OPTIONAL scalar params — they may be
        # nullptr.  The deref happens inline where needed.
        #
        # EXCEPT a SCALAR DESCRIPTOR dummy — ``f2c::scalar_ptr<T>`` for a
        # POINTER/ALLOCATABLE object, ``f2c::fortran_char`` for a
        # deferred-length CHARACTER one, i.e. exactly what
        # ``is_scalar_descriptor_type`` answers.  "The deref happens inline"
        # is a claim about a VALUE read; a descriptor's value IS the ABI
        # object, so the body names the OBJECT and the inline form is not the
        # only spelling of it.  The descriptor's own operations are lowered
        # against the prologue's binding and cannot be rewritten to the
        # inline deref: the pointer assignment and the ALLOCATE/DEALLOCATE
        # targets spell the bare identifier on purpose
        # (``stmt_hir._own_module_ref_or_ident``,
        # ``stmt_hir._alloc_target_ref``).  Skipping the binding therefore
        # left the identifier undeclared — measured on all four shapes
        # (016-json-fortran json_value_module.F90 json_create_by_path:
        # ``p.bind_ptr(tmp)``; and, in the same family,
        # ``d.resize()`` / ``d.deallocate()`` for an optional ALLOCATABLE,
        # ``e = &str`` for an optional deferred-length CHARACTER POINTER).
        #
        # Binding it is not a dereference OF THE DUMMY: it names the caller's
        # descriptor, and every use stays guarded by ``present_(_p_x)`` —
        # the same unconditional binding the OPTIONAL ARRAY and CHARACTER
        # branches below already emit for a descriptor-shaped dummy.
        if p.is_optional and not is_scalar_descriptor_type(p.type):
            continue
        if p.is_bind_c_byaddr:
            # BIND(C) by-address: `T* _p_x` → typed ref under the Fortran
            # name.  The boundary type may spell the same bytes differently
            # (`char` for `f2c::fstring<1>`), so the cast is a reinterpret.
            vname = param_void_ptr_name(p, used_void_names)
            used_void_names.add(vname)
            safe_pname = _safe_param_name(p)
            deref_lines.append(
                f"{cpp_type_name}& {safe_pname} = "
                f"*{_boundary_cast(p, cpp_type_name, vname)};")
            continue
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        # INTENT(IN) params get a const alias to enforce read-only contract.
        #
        # BY VALUE, not a reference, and the standard is what makes it safe
        # rather than any scan of the body: Fortran forbids passing an
        # INTENT(IN) actual to a definable dummy (F2018 15.5.2.4), so no
        # callee — not this body, and not anything it forwards to — can write
        # it.  A copy is therefore indistinguishable from the reference.
        #
        # It is a large win, not a micro-optimisation: as a reference into
        # caller memory that a store through another dummy might alias (the
        # project builds with -fno-strict-aliasing) the compiler must reload
        # it at every statement.  Measured on
        # tests/perf/perf_elem_dummy_update.f, mitc_add_to_b_ is 81
        # instructions with 7 such reloads as a reference and 43 with 2 by
        # value: 0.22s -> 0.11s, the 6.70x repro down to 1.10x.
        #
        # An earlier attempt gated this on a body scan for writes/address-
        # takes and broke all 485 MYSTRAN decks; the scan was the wrong
        # instrument.  INTENT is the declared contract and needs no scan.
        #
        # A SCALAR DESCRIPTOR is the exception, and it stays a REFERENCE
        # (``const`` when INTENT(IN) says so): the copy above is justified by
        # "the callee cannot write the pointee", which says nothing about
        # what the OBJECT is.  A descriptor's value IS the ABI object, so a
        # copy is a different object — and materializing it is a real READ of
        # the caller's memory, which the slot of an absent OPTIONAL argument
        # (nullptr) does not have.  Measured: the by-value copy SEGV'd the
        # prologue of gap_generic_arity_optional_variant's absent arm, where
        # the reference binding (no load) had always been safe.  One
        # predicate — ``is_scalar_descriptor_type`` — decides both this and
        # the OPTIONAL skip above, so the two cannot disagree about which
        # dummies are descriptors.
        if p.is_const and not is_scalar_descriptor_type(p.type):
            deref_lines.append(
                f"const {cpp_type_name} {safe_pname} "
                f"= *static_cast<{cpp_type_name}*>({vname});")
        else:
            const_q = "const " if p.is_const else ""
            deref_lines.append(
                f"{const_q}{cpp_type_name}& {safe_pname} "
                f"= *static_cast<{cpp_type_name}*>({vname});")


def farrs_view_spec(cpp_type: Any) -> Optional[str]:
    """Template argument list for an array dummy's inline view, or None.

    THE authority for "this dummy is bound as a ``f2c::farrs_view``":
    ``_arr_view_deref`` builds the declaration from it and
    ``lowering.expr_hir._lower_cstyle_ref`` asks it whether the declaration
    can carry a readable ``A(i, j)``.  One predicate, so the two sides cannot
    disagree about which shapes take that subscript — and they are exactly
    the shapes where the readable form is free.

    A shape qualifies only as a COMPILE-TIME FACT: every extent and every
    lower bound a literal.  Then the extents become template arguments and
    the offset folds to a constant, measured equal to a hand-written flat
    index.  Every other shape keeps the ``f2c::arr`` reference, whose
    extents live in runtime members and which g++ cannot fold under the
    build's ``-fno-strict-aliasing`` (2.8x on
    tests/perf/perf_gauss2_complex.f) — writing ``A(i, j)`` there would buy
    readability by re-importing that cost.

    Two exclusions are load-bearing rather than stylistic:

    * an ASSUMED-SIZE dummy (``A(LDA,*)``) — its last extent is the
      binder's placeholder ``1``, not the array's size, so a view built
      from it is one element long and every ``A(i)`` past that reads out of
      bounds;
    * a non-literal extent or lower bound — nothing to put in a template
      argument.

    A third shape is refused because its DECLARATION is not this type at
    all: an array whose elements carry a dynamic CHARACTER length
    (``CHARACTER(LEN=*) :: STR(10)``) is bound as a single ``f2c::fstring_view``
    over the flat char buffer — ``_emit_assumed_char_derefs``, driven by
    ``CppParam.is_assumed_char`` — and indexes with the **0-based
    ``operator[]``** that yields the i-th element view. Asking for a spec
    here would tell the lowering side it may write ``STR(i)``, and
    ``fstring_view::operator()`` yields a bare ``char&``: ``STR(i) = "AbCd"``
    and ``getarg(i, STR(i))`` both fail to compile.
    """
    from src.cpp_ir.cpp_types import CppArrayType
    if not isinstance(cpp_type, CppArrayType):
        return None
    if getattr(cpp_type, 'is_assumed_size', False):
        return None
    # The dynamic-CHARACTER-element shape: the same condition
    # ``expr_hir._is_assumed_char_elem_array`` and
    # ``CppParam.is_assumed_char`` answer, and ``is_runtime_len_char_array``
    # states once (this module — the ABI layer that owns the binding).
    if is_runtime_len_char_array(cpp_type):
        return None
    n = len(cpp_type.extents)
    if n < 1:
        return None

    def _lits(parts: List[str]) -> bool:
        return len(parts) == n and all(
            t.lstrip('-').isdigit() for t in parts)

    exts = [str(e).strip() for e in cpp_type.extents]
    if not _lits(exts):
        return None
    lbs = [str(lb).strip() for lb in (getattr(cpp_type, 'lower_bounds', []) or [])]
    if lbs and not _lits(lbs):
        return None
    return ", ".join(exts + (lbs if len(lbs) == n else ["1"] * n))


def _arr_view_deref(p: CppParam, safe_pname: str, vname: str,
                    elem_type: str, n: int, extent_args: str) -> str:
    """Build the array-view deref line for a ``void*`` array dummy.

    Two forms, chosen by whether the SHAPE is a compile-time fact:
    :func:`farrs_view_spec` decides, and it is the same predicate
    ``lowering.expr_hir`` uses to decide which dummies may be subscripted
    the way Fortran writes them:

    * it answers → bind a LOCAL ``f2c::farrs_view`` (inline
      ``operator()`` folding the offset to a constant).  Measured equal to
      a hand-written flat index, whereas the ``f2c::arr&`` form below costs
      2.2-6.3x on the same loop: with the build's ``-fno-strict-aliasing``,
      member metadata in the object stops g++ folding the offset (see
      tests/perf/perf_gauss2_complex.f — 2.8x, 7%->16% of the SOL9 deck).
    * it declines → the existing ``f2c::arr`` reference; a runtime extent has
      no template argument to hold it.

    BOTH are non-owning views over the caller's storage, so the ABI is
    untouched (the slot stays ``void*``, #4 unchanged).
    """
    from src.type_mapping import arr_type_name
    lbs = getattr(p.type, 'lower_bounds', []) or []
    has_non_std_lb = any(lb != "1" for lb in lbs)

    spec = farrs_view_spec(p.type)
    if spec is not None:
        from src.abi.names import farrs_view_type_name
        # A LOCAL object, NOT a reference: `b._p` through a reference is an
        # indirect load the compiler cannot prove loop-invariant (measured
        # 0.92 ms vs 0.42 ms for the local form).
        return (f"{farrs_view_type_name(elem_type, spec)} {safe_pname}"
                f"{{{_boundary_cast(p, elem_type, vname)}}};")

    if has_non_std_lb and len(lbs) == n:
        lb_exprs = ", ".join(lbs)
        return (f"{arr_type_name(elem_type, n)} {safe_pname}"
                f"({_boundary_cast(p, elem_type, vname)}, "
                f"std::array<int, {n}>{{{extent_args}}}, "
                f"std::array<int, {n}>{{{lb_exprs}}});")
    return (f"{arr_type_name(elem_type, n)} {safe_pname}"
            f"({_boundary_cast(p, elem_type, vname)}, "
            f"std::array<int, {n}>{{{extent_args}}});")


def _emit_array_derefs(void_params: Iterable[CppParam],
                       used_void_names: Set[str],
                       deref_lines: List[str]) -> None:
    """Phase 2: array derefs (scalar deps already available)."""
    from src.cpp_ir.cpp_types import (
        CppArrayType, is_void_cpp_type,
    )
    from src.abi.types import type_to_string as _emit_type_str
    for p in void_params:
        if is_void_cpp_type(p.type):
            continue
        if not p.name:
            continue
        if not isinstance(p.type, CppArrayType):
            continue  # already handled in phase 1
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        elem_type = _emit_type_str(p.type.element_type)

        # Assumed-size arrays (``REAL A(LDA,*)``, ``INTEGER IWORK(*)``).
        #
        # They bind as a NON-OWNING ``f2c::arr`` view, exactly like every other
        # array dummy — not as a raw pointer.  The last dimension's extent is
        # unknown, and that is harmless: nothing that addresses a section reads
        # it.  ``arr::operator()`` computes ``sum_d (idx_d - lb_d) * prod_{k<d}
        # dim_k``, so ``_dims[N-1]`` is multiplied into a stride that no later
        # dimension consumes; ``slice(range)`` reads only the section's own
        # bounds; ``_slice_variadic_impl`` fills ``stride_src[d]`` before
        # multiplying by ``_dims[d]``, so the last one is again unread.  The
        # one place it IS read is ``capacity()`` (``prod_d dims``), i.e. the
        # whole-array contexts — and those are ILLEGAL Fortran for an
        # assumed-size dummy.  gfortran rejects them outright:
        #
        #     A = 0    -> "The upper bound in the last dimension must appear in
        #                 the reference to the assumed size array"
        #     B = A    -> same
        #     A(1:N)=0 -> accepted
        #
        # So the extent is emitted as 1 (a legal, non-zero value that keeps
        # ``capacity()`` meaningful for anything that still asks) and the
        # trailing '*' becomes 1 in the extents list.
        #
        # This replaces a raw-pointer cast that made EVERY section operation a
        # special case: a pointer has no ``.slice()`` and no ``operator()``, so
        # reads, row/column sections and whole-section writes each needed their
        # own raw-storage path, and each fix covered only the path it was
        # written for.  Binding the view once lets all of them use the same
        # member as an ordinary array dummy.
        if getattr(p.type, 'is_assumed_size', False):
            n = len(p.type.extents)
            _ext = [str(e) for e in p.type.extents]
            if _ext:
                _ext[-1] = "1"
            dim_exprs = ", ".join(_ext)
            deref_lines.append(
                _arr_view_deref(p, safe_pname, vname, elem_type, n, dim_exprs))
            continue

        n = len(p.type.extents)
        # Assumed-shape arrays → bind the native-Fortran descriptor view.
        # The unified assumed-shape ABI: the slot is a pointer to a
        # ``f2c::fortran_array<T, N>`` (byte-exact mirror of the gfortran/
        # ifx descriptor).  Binding the reference keeps the whole body on
        # the descriptor's own stride/lbound indexing (native Fortran may
        # pass a non-contiguous section — no copy-in) and matches a native
        # caller, which passes its descriptor by address.  The hidden
        # dimension-int parameters are gone: the descriptor carries the
        # shape.
        if getattr(p.type, 'is_assumed_shape', False):
            from src.type_mapping import fortran_descriptor_type_name
            desc_type = fortran_descriptor_type_name(elem_type, n)
            deref_lines.append(
                f"{desc_type}& {safe_pname} "
                f"= *{_boundary_cast(p, desc_type, vname)};")
            continue

        dim_exprs = ", ".join(p.type.extents)
        deref_lines.append(
            _arr_view_deref(p, safe_pname, vname, elem_type, n, dim_exprs))


def _emit_assumed_char_derefs(assumed_char_params: Iterable[CppParam],
                              used_void_names: Set[str],
                              deref_lines: List[str]) -> None:
    """Deref assumed-CHARACTER params with a hidden-length fixup."""
    from src.cpp_ir.cpp_types import CppArrayType
    from src.cpp_ir.cpp_types import CppStringType as _CppStrT
    from src.type_mapping import (
        fstring_view_type_name, fstrs_view_type_name, f2c_len_type_name,
        fortran_descriptor_type_name,
    )
    for p in assumed_char_params:
        vname = param_void_ptr_name(p, used_void_names)
        used_void_names.add(vname)
        safe_pname = _safe_param_name(p)
        # The slot name is the single-authority derivation
        # (hidden_len_param_name); the resolved-length local is its
        # ``_safe`` sibling.  Both must key on the SAME C++-safe dummy name
        # so the signature declaration, this deref block, and the
        # expression-form call site (hidden_len_safe_name) agree even when
        # the dummy name needs escaping (e.g. ``access`` → ``access_``).
        len_var = hidden_len_param_name(safe_pname)
        # The hidden length IS the length: pass the ABI slot straight through.
        # The old `resolve_len(ptr, slot)` also handled slot == -1 (unspecified)
        # by calling strlen on the buffer — dead in every corpus (measured: 847
        # call sites, all passing a variable, none passing -1), and an assumed
        # CHARACTER has no NUL terminator to measure anyway.  Runtime names come
        # from type_mapping helpers (no hardcoded f2c:: strings).
        deref_lines.append(
            f"{f2c_len_type_name()} {hidden_len_safe_name(safe_pname)}"
            f" = {len_var};")
        # An ARRAY whose elements carry an assumed length is bound as the
        # element-typed view, NOT as one flat fstring_view.  The hidden
        # length argument carries the ELEMENT length (verified against
        # gfortran dump-tree: ``callee(toktyp, errtok, thru, 8, 20, 3)`` for
        # CHARACTER(8) TOKTYP(3)), which is exactly this view's stride, so
        # ``JCARD(I)`` is the subscript the Fortran source wrote.  The old
        # binding reached elements through fstring_view's 0-based
        # ``operator[]`` and emitted ``jcard[(i) - 1]`` — index arithmetic in
        # the transpiler and a subscript Fortran never writes.  A scalar
        # dummy has no element to subscript and keeps the flat view.
        #
        # The SHAPE decides how the caller hands the array over, and the two
        # shapes are NOT the same pairing (verified against gfortran
        # -fdump-tree-original; see ``f2c::as_char_array``):
        #
        #   len=* :: s(4)   flat char buffer + hidden ELEMENT length
        #   len=* :: s(:)   array DESCRIPTOR  + hidden ELEMENT length
        #
        # A DERIVED-shape CHARACTER array crosses as the compiler's
        # descriptor, exactly like every other derived-shape array — the
        # scalars stay CHARACTERs, so the descriptor's element type is the
        # zero-length marker ``f2c::fstring<0>`` while the real element
        # length travels in the hidden ABI slot.  ``f2c::as_char_array``
        # rebuilds the (buffer, element-length, SHAPE) triple the view needs,
        # so a descriptor-shaped dummy reads ``s(i)`` for its element and
        # ``SIZE(s[, dim])`` off the very dim entries the descriptor carried,
        # with no special case in the body.  The flat shapes keep binding the
        # buffer directly, with the shape from the callee's own declaration.
        _elem_type = getattr(p.type, 'element_type', None)
        if isinstance(p.type, CppArrayType) and _elem_type is not None:
            if is_assumed_shape_char_array(p.type):
                from src.type_mapping import fstring_type_name
                from src.abi.names import (as_char_array_fn_name,
                                           as_alloc_char_array_fn_name)
                _rank = len(p.type.extents)
                # ALLOCATABLE: the dummy is a MUTABLE object of the CALLER —
                # F2018 15.5.2.4 makes the actual argument allocatable, and
                # the callee's ALLOCATE/DEALLOCATE/ALLOCATED act on that
                # actual (there is no copy-back).  The slot IS the caller's
                # array descriptor, so the view bound over it must keep the
                # descriptor and carry the mutating face; without it the
                # callee's ``v.resize(n)`` / ``v.deallocate()`` /
                # ``ALLOCATED(v)`` have no member to reach (016-json-fortran
                # json_get_string_vec: 'class f2c::fstrs_view' has no member
                # named 'resize').  Read-only dummies keep the plain view.
                _binder = (as_alloc_char_array_fn_name() if p.is_allocatable
                           else as_char_array_fn_name())
                deref_lines.append(
                    f"{fstrs_view_type_name()} {safe_pname}"
                    f" = {_binder}("
                    f"*static_cast<{fortran_descriptor_type_name(fstring_type_name(0), _rank)}*>"
                    f"({vname}), "
                    f"static_cast<size_t>({hidden_len_safe_name(safe_pname)}));")
                continue
            _ty = fstrs_view_type_name()
            # The SHAPE is the dummy's own declared extents, one per
            # dimension.  A flat CHARACTER array dummy (``CHARACTER(LEN=*) ::
            # S(2,4)``) is handed the caller's buffer, so the shape is not in
            # the ABI at all — it is in the CALLEE's declaration, which is
            # exactly where ``SIZE`` reads it from.  Omitting it let the view's
            # count default to 1 while ``SIZE`` fell back to ``capacity()``
            # (the element LENGTH), so ``character(len=3) :: v(4)`` reported 3
            # where gfortran reports 4.  Emitting one number for a rank>1
            # dummy is not enough either: ``SIZE(s)`` is the PRODUCT of the
            # extents (F2018 16.9.168) while ``SIZE(s, dim)`` is the dim-th
            # one, so the view is given the extents themselves and derives the
            # product.  An assumed-size dummy's placeholder extent is never
            # read: ``SIZE(s)`` is illegal on it (gfortran: "The upper bound in
            # the last dimension must appear in the reference to the assumed
            # size array") and ``SIZE(s, dim)`` only ever asks a dimension
            # that was declared.
            _extents = [str(e) for e in (getattr(p.type, 'extents', None) or ["1"])]
            # Each extent is cast at the emission site: the runtime view stores
            # extents as ``ptrdiff_t`` (the element count must not narrow, and
            # an extent expression is a Fortran INTEGER of ANY kind), so a
            # narrow braced-init element would otherwise be a list-
            # initialization narrowing conversion.
            _dims = ("{" + ", ".join(
                f"static_cast<ptrdiff_t>({e})" for e in _extents) + "}")
            deref_lines.append(
                f"{_ty} {safe_pname}"
                f"(static_cast<char*>({vname}), "
                f"{hidden_len_safe_name(safe_pname)}, "
                f"{_dims});")
            continue
        # A deferred-length ALLOCATABLE/POINTER CHARACTER scalar dummy is the
        # DESCRIPTOR object itself, not a view over a caller buffer: the
        # native side's ``a4`` symbol is that descriptor (confirmed against
        # gfortran's dump — the dummy is declared with the module symbol's
        # type), which is why the hidden length still travels (``a4_3_``) but
        # the pointer is the descriptor.  Binding it as an fstring_view over
        # the first characters instead is how ``LEN(T)``/``T = 'changed'``
        # inside such a subroutine answered 0 and wrote through a null
        # buffer.  The same type the CALLER declared it with
        # (``allocatable``), so declaration and body agree.
        if isinstance(p.type, _CppStrT) and p.type.deferred \
                and p.type.allocatable:
            from src.type_mapping import fortran_char_type_name
            deref_lines.append(
                f"{fortran_char_type_name()}& {safe_pname} "
                f"= *static_cast<{fortran_char_type_name()}*>({vname});")
            continue
        _ty = fstring_view_type_name()
        deref_lines.append(
            f"{_ty} {safe_pname}"
            f"(static_cast<char*>({vname}), {hidden_len_safe_name(safe_pname)});")
