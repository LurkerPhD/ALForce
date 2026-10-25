"""The Fortran TYPE of an HIR expression, for generic / defined-operator
resolution — single source of truth.

Resolving a generic interface or a defined operator (``INTERFACE
OPERATOR(//)``) is a question of TYPE: pick the specific procedure whose
dummy arguments' types match the actual arguments'.  That question has two
halves, and both are answered here so no matcher answers them differently:

* **What type does an expression have?**  For a declared name it is the
  symbol's ``cpp_type``; for a LITERAL it is ``literal_cpp_type`` — the ONE
  rule for "which C++ type will this literal be emitted as", shared with
  ``ExprTypeResolutionPass`` (which writes the same answer onto
  ``HirExpr.cpp_type``).  There used to be two implementations of the rule —
  this one and ``hir.implicit.literal_type_name``, which the matchers called;
  the second is deleted with this move precisely because the two had
  drifted.  A CHARACTER literal came out ``f2c_i4`` there (that function's
  final fallback, which had no CHARACTER branch at all), so a specific
  procedure declared ``CHARACTER(LEN=*)`` could never be matched by a
  character actual.

* **When are two of those types the same type?**  ``cpp_type_identity``.
  ``CppType`` is a sum of node classes and only some of them carry a
  ``name``, so the flat ``cpp_type.name`` view that the matchers used
  answered ``None`` for every CHARACTER — and a dummy answered ``None`` can
  never match anything (``_match_procedure`` treats a typeless dummy as
  unmatched).  A generic/defined operator whose specifics differ in
  CHARACTER vs derived type was therefore left UNRESOLVED, and the
  erroneous intrinsic path ran instead: ``C // 'abc'`` emitted
  ``c + std::string("abc")``.

* **What type does an array CONSTRUCTOR have?**  ``array_value_cpp_type``.
  ``[1,2,3]`` and ``(/ (i, i=1,3) /)`` are ARRAY expressions (F2018 R769 /
  R771), so their type is an ARRAY of their elements' type — the one rule
  ``ExprTypeResolutionPass`` records on the node, shared so a consumer that
  must ask the same question asks it once.  Answering the ELEMENT type
  instead (the historical bug) typed a rank-1 actual as a scalar, so a
  generic binding's rank-distinguished specifics silently stopped matching
  and the reference stayed untyped -> H008 (``gap_generic_array_constructor_actual``).

These helpers are pure functions over an HIR/type node plus the build's flag
widths; they live in ``src/hir/`` (the ``params.py`` / ``array_use.py``
precedent) so the passes that ask these questions import one answer instead
of each re-deriving it.
"""

from __future__ import annotations
from typing import Any, Callable, List, Optional

from src.cpp_ir.cpp_types import (CppType, CppArrayType, CppFundamentalType,
                                  CppPointerType, CppStringType,
                                  CppTemplateType, KIND_SCALAR_PTR)
from src.abi.names import (F2C_INTEGER_CTOR, F2C_REAL_CTOR,
                           F2C_DOUBLE_CTOR, F2C_LOGICAL_CTOR,
                           complex_ctor_name)
from src.type_mapping import int_type_name, double_precision_size
from src.kind_defaults import KIND_CHARACTER
from src.cpp_ir.cpp_types import is_scalar_descriptor_type
from src.hir.owning import descriptor_element_type
from src.hir.nodes import HirExpr, HirLiteral, HirArrayConstructor, HirImpliedDo


def literal_cpp_type(expr: HirLiteral, int_width: int = 4,
                     real_width: int = 4) -> Optional[CppType]:
    """The C++ type a Fortran literal constant is emitted as.

    THE rule for a literal's type — ``ExprTypeResolutionPass`` writes exactly
    this onto ``HirLiteral.cpp_type`` and the generic/defined-operator
    matchers ask it here, so the type a specific procedure is matched
    against cannot disagree with the type the literal is emitted as.

    ``expr.kind`` is the byte width a KIND suffix pinned — a digit
    (``2_8``) or the name of a PARAMETER, resolved by KindResolutionPass,
    the ONE authority for a kind-selector name (it owns the unit's own and
    USE-imported parameter tables).  0 means no suffix, so the build's
    default width applies (``-i4``/``-i8``, ``-r4``/``-r8``).

    A CHARACTER literal answers ``CppStringType`` — its CHARACTER-ness, with
    the length carried as well.  ``None`` for a literal whose type this
    function does not model (never a guess).
    """
    lt = (getattr(expr, 'lit_type', '') or 'INTEGER').upper()
    kw = int(getattr(expr, 'kind', 0) or 0)
    if lt == "INTEGER":
        # A KIND-suffixed literal (``2_8``) fixes the byte width regardless
        # of the -i4/-i8 build flag (F2018 7.1.5.1): 2_8 is an INTEGER(8)
        # constant even under -i4, so 2_8**40 must not overflow a 4-byte int.
        # gfortran KIND values are byte counts (INTEGER(KIND=8) = 8 bytes),
        # so the C++ type is ``f2c_i<kind>``.
        if kw:
            return CppFundamentalType(int_type_name(kw), kw)
        return CppFundamentalType(F2C_INTEGER_CTOR, int_width)
    if lt == "REAL":
        # A kind wider than single names the DOUBLE type, whose NAME and
        # SIZE must agree; a single-precision ``_sp`` literal stays
        # ``f2c_r4`` whatever the build's default real width is.
        if kw:
            if kw <= 4:
                return CppFundamentalType(F2C_REAL_CTOR, kw)
            return CppFundamentalType(F2C_DOUBLE_CTOR,
                                      double_precision_size())
        return CppFundamentalType(F2C_REAL_CTOR, real_width)
    if lt == "DOUBLE":
        return CppFundamentalType(F2C_DOUBLE_CTOR, double_precision_size())
    if lt == "LOGICAL":
        return CppFundamentalType(F2C_LOGICAL_CTOR, int_width)
    if lt == "CHARACTER":
        return CppStringType(length=len(_character_literal_payload(expr)))
    if lt == "COMPLEX":
        _cw = complex_component_width(getattr(expr, 'value', None), real_width)
        return CppFundamentalType(complex_ctor_name(_cw), _cw * 2)
    if lt == "DOUBLE_COMPLEX":
        return CppFundamentalType(complex_ctor_name(8), 16)
    if lt == "HOLLERITH":
        # Hollerith is a typeless integer constant in Fortran: default
        # integer kind.  The target type (REAL*8 etc.) is written by
        # char_to_hollerith / hollerith_resolve_pass AFTER this pass.
        return CppFundamentalType(F2C_INTEGER_CTOR, int_width)
    return None


def complex_component_width(parts: Any, real_width: int) -> int:
    """The COMPONENT width of a COMPLEX literal's parts, in bytes.

    A COMPLEX value is two REALs of one kind (F2018 7.4.4.2), so its type
    parameter is that REAL kind.  The kind is stated by the WRITTEN
    component — ``(1.0_4, 2.0_4)`` is COMPLEX(4) whatever the build's default
    — and otherwise by the build default, which is the same rule
    ``literal_cpp_type`` already applies to a bare REAL literal.  Reading
    the components is what makes ``complex(4), parameter :: z1(2) =
    transfer (i1, (/((1.0_4,2.0_4),k=1,2)/))`` stay 8 bytes per element under
    a ``-r8`` build (measured: gap_dg_transfer_simplify_2, whose declared
    ``complex(4)`` array could not be initialised from a COMPLEX*16
    temporary).

    ``parts`` is the literal's real/imag sequence.  ``real_width`` is used
    when the components state no kind at all — the historical answer, and
    the right one for a bare ``(1.0, 2.0)``.
    """
    for part in (parts[:2] if isinstance(parts, (list, tuple)) else ()):
        kw = int(getattr(part, 'kind', 0) or 0)
        if kw > 0:
            return kw
        _sz = int(getattr(getattr(part, 'cpp_type', None), 'size', 0) or 0)
        if _sz > 0:
            return _sz
    return int(real_width or 4)


def _character_literal_payload(expr: HirLiteral) -> str:
    """The characters a CHARACTER literal denotes, without its delimiters."""
    from src.type_mapping import character_literal_payload
    payload = character_literal_payload(getattr(expr, 'value', None))
    # Not a quoted literal — the value is already the text (a
    # caller-rendered payload), the historical behavior.
    return str(getattr(expr, 'value', '') or '') if payload is None else payload


def array_value_cpp_type(expr: HirExpr,
                         resolve: Callable[..., Optional[CppType]],
                         ) -> Optional[CppType]:
    """The C++ type of an ARRAY-VALUED expression: a constructor or implied-DO.

    ``[1,2,3]`` (F2018 R769) and ``(/ (i, i=1,3) /)`` (R771) denote ARRAYS,
    so their type is an ARRAY whose element type is the type of their
    ac-values — never the element type itself.  An array and its element are
    different Fortran types (F2018 15.5.2.4 p2 excludes only the
    POINTER/ALLOCATABLE attributes, not the RANK), so a rank-1 actual spelled
    as a constructor must carry the same identity as a rank-1 dummy
    (``integer, dimension(:)``), or the generic binding whose specifics differ
    by rank stops matching and the reference stays untyped -> H008
    (``gap_generic_array_constructor_actual``).

    The RANK is one, whatever the ac-values are.  F2018 7.8: "An array
    constructor constructs a rank-one array value from a sequence of scalar
    values, array values, and implied DO loops" — an array ac-value is
    FLATTENED into that sequence, it does not nest.  So ``[m]`` for a rank-2
    ``m`` is a rank-1 array of ``size(m)`` elements, not a rank-2 array.
    (Measured against gfortran: ``rank([m])`` is 1 and ``shape([m])`` is
    ``size(m)``; ``transpose([[1,2],[3,4]])`` is rejected because its argument
    "must be of rank 2".  C7110, which an earlier version of this function
    cited for a rank rule, is a DECLARED-TYPE constraint — "each ac-value
    expression ... shall have the same declared type and kind type
    parameters" — and says nothing about rank.  Ranking the constructor
    ``1 + the ac-value's rank`` made ``[x%c(1:1)]`` rank 2 and the ASSOCIATE
    name over it a zero-capacity rank-2 container that printed nothing:
    gap_dg_char_length_23.)

    ``resolve`` answers the type of one ac-value expression — the caller's own
    expression-type accessor.  An ac-value may itself be ARRAY-VALUED (a
    section, a nested constructor, an implied-DO); all of them contribute
    their ELEMENTS, which is what the recursion through this same function
    measures.  Only the ELEMENT type is read from it.

    ``None`` when no ac-value's type can be named — "cannot resolve", which a
    caller must never read as "matches" (an empty constructor is the H008
    gate's own documented exemption, not this function's business).

    The rank-1 shape is stated WITHOUT ``is_assumed_shape``: that flag says a
    declaration is an assumed-shape DUMMY, whose C++ object is the native
    descriptor (``f2c::array<T,N,f2c::abi>``), and a constructor is a VALUE
    (a ``f2c::array<T>``, or the ``f2c::ac_values`` result) — never a
    descriptor.  Marking it set the value's identity to the descriptor's, and
    every reader of the flag acted on that: ``is_packed_char_array`` called an
    owning ``arr<fstring_dyn>`` "packed", so the CHARACTER copy-in temporary
    that a runtime-width element array needs was skipped and the owning
    strings crossed the flat ABI as their own object bytes (measured:
    gap_dg_array_constructor_17's ``gee((/g(3)/))``, where the callee read a
    heap pointer as text — probe: ``f2c_arg`` on such an array yields
    ``60 a0 6b e3 …``).  ``extents=["0"]`` already says the extent is not a
    compile-time fact; the rank is what the type identity uses
    (``cpp_type_identity``), so nothing is lost by dropping the flag.
    """
    if isinstance(expr, HirArrayConstructor):
        items: List[Optional[HirExpr]] = list(expr.elements or [])
    elif isinstance(expr, HirImpliedDo):
        items = list(expr.body or [])
    else:
        return None
    # A stated ``type-spec`` (F2018 R770) names the ELEMENT type the values
    # are converted to, and it outranks them: ``[real :: (3.0+4.0)]`` is a
    # REAL array whatever the values' own types are.  It is also the ONLY
    # element type an EMPTY constructor can have — which is why it is read
    # before the values are, not as a fallback after them.
    stated = getattr(expr, 'type_spec', None)
    if isinstance(expr, HirArrayConstructor) and stated is not None:
        return CppArrayType(element_type=stated, extents=["0"])
    for item in items:
        elem = _ac_value_element_type(item, resolve)
        if elem is None:
            continue
        return CppArrayType(element_type=_value_element_type(elem),
                            extents=["0"])
    return None


def _value_element_type(t: CppType) -> CppType:
    """The type an array VALUE's ELEMENT has, given an ac-value's declared type.

    Identical to *t* except for the one CHARACTER spelling that is a
    STATEMENT ABOUT the length rather than a length: the ASSUMED-LENGTH
    marker (``CppStringType(length=0)``, the type of a ``character(len=*)``
    dummy, and what ``type_mapping`` maps a bare ``CHARACTER*(*)`` to).

    A constructor's type parameters ARE its first ac-value's (F2018 7.4.4.2:
    "the declared type and type parameters of the array constructor are those
    of the ac-value expressions" — which is also what decides, for an
    assumed-length ac-value, that the length is the ACTUAL's, a run-time
    value).  So the elements of that array are CHARACTERs whose length is a
    run-time value fixed at procedure entry, and the runtime's representation
    of exactly that is the owning dynamic-width string — the same type
    ``char_len_resolution`` gives a ``CHARACTER(LEN=expr)`` local for the
    same reason.  The marker's ``fstring<0>`` spelling is a ZERO-WIDTH
    element: it cannot hold a value at all (measured:
    ``f2c::array<f2c::fstring<0>, 1>({a, b, "goddag"})`` has no candidate,
    gfortran.dg's actual_array_constructor_1).

    A ``character(len=0)`` is NOT this case: ``type_mapping`` normalizes a
    genuine zero length to 1, so a zero length here is only ever the marker.

    An ALLOCATABLE/POINTER DEFERRED-length ac-value is the same fact in its
    other spelling.  ``type_mapping`` renders that shape as
    ``f2c::fortran_char`` — the native descriptor mirror, which is the object
    a variable or component of that declaration IS — but a constructor's
    elements are VALUES: they are read, compared and assigned, and no
    constructor accepts a descriptor.  So the element type is the owning
    runtime-length string there too (the third row of the same table
    ``type_to_string`` keeps: ``allocatable``/``deferred`` →
    ``fortran_char``, ``deferred`` alone → ``fstring_dyn``).

    Measured: gap_dg_associate_47's ``associate (y => [x%c(:)])`` over
    ``character(:), allocatable :: c`` named the container
    ``f2c::array<f2c::fortran_char>`` and initialized it with
    ``f2c::char_value(...)`` — a ``std::string`` — which no brace list can
    convert ("could not convert ... to 'f2c::array<f2c::fortran_char>'").
    """
    if isinstance(t, CppStringType) and t.deferred and t.allocatable:
        return CppStringType(length=0, deferred=True,
                             allocatable=False, char_kind=t.char_kind)
    if isinstance(t, CppStringType) and not t.deferred and t.length <= 0:
        return CppStringType(length=0, deferred=True,
                             allocatable=False, char_kind=t.char_kind)
    return t


def _ac_value_element_type(expr: Optional[HirExpr],
                           resolve: Callable[..., Optional[CppType]],
                           ) -> Optional[CppType]:
    """The ELEMENT type ONE array-constructor ac-value contributes.

    An ac-value contributes its ELEMENTS to the constructor's rank-one
    sequence (F2018 7.8), so an ARRAY ac-value answers its element type and
    contributes no rank of its own — the constructor's rank is one either way.

    * a scalar value answers its own type;
    * a nested CONSTRUCTOR (``[[1,2],[3,4]]``) answers its own element type;
    * an ac-IMPLIED-DO (``(/ (i*i, i=1,3) /)``, R771) is not a value at all —
      it stands for the SEQUENCE its body produces, so one body value's type
      is the answer.

    ``None`` for an ac-value whose type this build cannot name — the caller
    reads that as "this one does not answer", never as an element type, which
    ``cpp_type_identity`` also refuses to compare.
    """
    if expr is None:
        return None
    if isinstance(expr, HirImpliedDo):
        for item in expr.body or []:
            t = _ac_value_element_type(item, resolve)
            if t is not None:
                return t
        return None
    if isinstance(expr, HirArrayConstructor):
        t = array_value_cpp_type(expr, resolve)
        if isinstance(t, CppArrayType):
            return t.element_type
        return None
    t = resolve(expr)
    if t is None or cpp_type_identity(t) is None:
        return None
    if is_scalar_descriptor_type(t):
        # A POINTER / ALLOCATABLE element is not a different TYPE for this
        # question (F2018 15.5.2.4) — the same unwrap ``_ident`` applies to
        # the two sides of the association.
        t = descriptor_element_type(t)
    if isinstance(t, CppArrayType):
        # An ARRAY ac-value (``[a, b]``, or a whole array variable) is
        # flattened into the sequence (F2018 7.8), so its ELEMENTS are what
        # it contributes.
        return t.element_type
    # A POINTER/ALLOCATABLE array is a RANK-ERASED CONTAINER
    # (``f2c::ptr_array<T>``), not a ``CppArrayType``: its rank lives in the
    # object, not the type.  It is still an ARRAY ac-value, so it is
    # flattened like any other (F2018 7.8) and contributes its ELEMENT type.
    # Without this arm it read as a SCALAR and the container itself became
    # the constructor's element type —
    # ``ac_values<f2c::ptr_array<f2c_r4>>`` around ``(/ (gen(i), i=1,n) /)``
    # where ``gen`` returns a rank-2 REAL pointer array, so the flattened
    # value was a 1-D array OF pointer arrays and the descriptor built from
    # it got ``ptr_array<float>*`` where a ``float*`` belongs
    # (measured: gap_dg_array_constructor_9, "no matching function for call
    # to fortran_array<float,1>::from_contiguous(ptr_array<float>*, ...)").
    from src.cpp_ir.cpp_types import is_ptr_array_descriptor_type as _is_pa
    if _is_pa(t):
        return getattr(t, 'element_type', None)
    return t


# The identity of every CHARACTER type of the PROCESSOR'S DEFAULT kind.  A
# Fortran CHARACTER dummy accepts a CHARACTER actual of ANY length: an
# assumed-length dummy takes the actual's length (F2018 15.5.2.4), and an
# explicit-length one is padded or truncated on association.  The LEN type
# parameter is therefore not part of the type this comparison is about —
# which is also why the standard (F2018 15.5.2.4 p2) forbids two specifics of
# one generic from differing merely in an assumed or deferred LEN.  One
# class, one identity, whatever the length.
#
# The KIND type parameter is a DIFFERENT matter: it selects the character
# SET (F2018 7.4.4.2), so ``character(kind=ISO_10646)`` and the default-kind
# ``character`` are different Fortran types and may be the two specifics of
# one generic (json-fortran's mixed-kind ``//`` is exactly that).  It is
# therefore part of the identity — spelled with the kind value so an
# undeclared (0) kind and a declared one differ.
_CHARACTER_IDENTITY = "CHARACTER"


def _character_identity(char_kind: int) -> str:
    """The comparable identity of a CHARACTER type of kind *char_kind*.

    Kind 0 is the parser's "no kind stated" sentinel and denotes the DEFAULT
    kind (``kind_defaults.KIND_CHARACTER``), so the two spellings of the
    default — ``character`` and ``character(kind=1)`` — are one Fortran type
    and must compare equal.  Any other kind is its own character set.
    """
    if char_kind in (0, KIND_CHARACTER):
        return _CHARACTER_IDENTITY
    return f"CHARACTER(KIND={char_kind})"


# The identity of a PROCEDURE.  A procedure is not data: its value is an
# entry point, so the Fortran type two sides of an association have to agree
# on is "a procedure" — the same reasoning as the CHARACTER class above, and
# for the same reason the interface's own name is NOT part of it.  The ABI
# carries that code address two ways, and both must answer this identity or a
# procedure could never be compared with itself:
#
#   * ``type_mapping.procedure_designator_cpp_type()``'s opaque ``void*`` —
#     a DESIGNATOR reference (a procedure name used as an actual, a
#     procedure-pointer component);
#   * the bare ``void`` placeholder ``ParamTypeResolutionPass`` records for a
#     procedure DUMMY's parameter (``procedure(iface) :: f``), which means
#     exactly "no Fortran value type — a code address".
#
# Without it both answered ``None``-or-``"void"``, so a generic dispatch whose
# discriminating actual was a procedure matched no specific and the whole
# reference stayed untyped (``gap_generic_dispatch_nonvalue_actual``).
_PROCEDURE_IDENTITY = "PROCEDURE"


def cpp_type_identity(cpp_type: Optional[CppType]) -> Optional[str]:
    """Comparable identity of a type, for generic / operator specific matching.

    Answers "is this the same Fortran type as that?" — the question
    ``_match_procedure`` asks of a dummy and an actual.  Three classes of
    answer, and only three:

    * a **CHARACTER** is identified by its CLASS and its KIND type
      parameter (``CppStringType``, whatever its length / deferred /
      allocatable flags, plus ``char_kind``).  This is the class whose
      identity is NOT its name: its C++ form spells the length
      (``f2c::fstring<8>``), and two CHARACTER types of different length ARE
      the same type for this question — an assumed-length dummy takes the
      actual's length (F2018 15.5.2.4 p1), which is also why the standard
      forbids two specifics of one generic from differing merely in LEN.  The
      KIND, on the other hand, selects the character SET, so it IS part of
      the type and is what tells a mixed-kind generic's specifics apart.
    * a **PROCEDURE** (``_PROCEDURE_IDENTITY``) is identified as the
      procedure itself, in either of the ABI's two spellings of a code
      address (see that constant).  It has no ``name``, so the declared-name
      branch below answered ``None`` for a designator — a generic dispatch
      discriminating on a procedure then matched no specific and the whole
      reference stayed untyped (``gap_generic_dispatch_nonvalue_actual``).
    * every **other** type is identified by its declared name — the
      ``name`` its node carries (a fundamental kind, a derived type, a
      runtime template).

    ``None`` for a type that has neither (an array of an unmodelled element,
    a pointer that is not a code address, an unmodelled node), which a caller
    must read as "cannot compare" — never as "matches".

    Reading the name of the classes that have one is what the matchers did
    directly before; what they could not do that way is the first case, and
    the cost was total: a ``CHARACTER(LEN=*)`` dummy has NO ``name``, so it
    compared equal to nothing and any generic/defined operator with such a
    specific was left unresolved — ``c // 'abc'`` then took the intrinsic
    character path and emitted ``c + std::string("abc")``.

    The identity is the declared TYPE, not the declaring ATTRIBUTES:
    ALLOCATABLE / POINTER / INTENT are not modelled here, exactly as they
    were not before.  That is sound because two specifics of one generic may
    not be distinguishable by type alone (F2018 15.5.2.4) — a program in
    which two candidates match is invalid, so the first match is the only
    match.
    """
    if isinstance(cpp_type, CppStringType):
        return _character_identity(getattr(cpp_type, 'char_kind', 0) or 0)
    if isinstance(cpp_type, CppPointerType) and cpp_type.is_proc_designator:
        # A procedure designator — the ONE spelling of "this name's value is
        # an entry point" (``procedure_designator_cpp_type``).  The marker is
        # read, not the shape: the ISO_C_BINDING ``C_PTR`` renders the same
        # ``void*`` and is a different type.
        return _PROCEDURE_IDENTITY
    if isinstance(cpp_type, CppFundamentalType) and cpp_type.name == "void":
        # The ABI's other spelling: the placeholder a procedure dummy's
        # parameter is recorded with.  Sound for THIS function alone — it is
        # asked only about the type an expression or a dummy has IN AN
        # ASSOCIATION (every caller is a generic / defined-operator matcher
        # or ``hir.call_args``), and an EXPRESSION never carries the
        # placeholder there: ``ExprTypeResolutionPass`` answers ``None`` for
        # a void result rather than the placeholder, so a bare ``void`` on
        # either side of a comparison means exactly one thing — a procedure.
        return _PROCEDURE_IDENTITY
    # A scalar POINTER/ALLOCATABLE object's identity is its POINTEE's: the
    # descriptor is this build's model of the ATTRIBUTE (``f2c::scalar_ptr``),
    # and the paragraph above excludes POINTER/ALLOCATABLE from type
    # compatibility (F2018 15.5.2.4 p2) — ``type(t), allocatable`` and
    # ``type(t)`` ARE the same type for this question.  Comparing the
    # container's rendered name instead made an ALLOCATABLE function result
    # match no specific of a defined operator/unary whose dummy is
    # ``type(t)`` (measured: gap_dg_pr114012's ``i = - neg(i)``, where
    # ``neg`` returns ``class(custom_int), allocatable``).
    if isinstance(cpp_type, CppTemplateType) and cpp_type.kind == KIND_SCALAR_PTR:
        return cpp_type_identity(cpp_type.element_type)
    if isinstance(cpp_type, CppArrayType):
        # An ARRAY is a different type from its element (F2018 15.5.2.4 p2
        # excludes only the POINTER/ALLOCATABLE attributes, not the RANK), so
        # its identity is the element's identity plus the rank.  The ARRAY
        # has no ``name`` — reading the declared name (the branch below)
        # answered None for every array, which made an array dummy compare
        # equal to nothing INCLUDING another array of its own type: two
        # specifics of one generic that differ by rank (``integer`` vs
        # ``integer, dimension(:)``) could never be told apart, and the
        # reference stayed unresolved (gap_array_dummy_generic).  Extents and
        # lower bounds are NOT part of it: a dummy's shape is rewritten to
        # the actual's on association, and the LEN-like ambiguity the
        # standard forbids is exactly about the parameters that survive it.
        element_ident = cpp_type_identity(cpp_type.element_type)
        if element_ident is None:
            return None
        return f"{element_ident}[{len(cpp_type.extents)}]"
    # The declared name, for every node that carries one.  ``getattr`` rather
    # than a class list: a test fixture's stand-in for a fundamental type
    # carries the same ``name`` field, and this question is about the
    # declared name, not about which dataclass spelled it.
    name = getattr(cpp_type, 'name', None)
    return name or None


def is_procedure_cpp_type(cpp_type: Optional[CppType]) -> bool:
    """Whether *cpp_type* is one of the ABI's spellings of a PROCEDURE.

    The code address, not data: a named procedure used as a value, a
    ``procedure(iface)`` DUMMY, or a procedure-pointer COMPONENT.  A consumer
    that must tell "this value is an entry point" from "this value is data"
    — the pointer-assignment lowering does, since the two kinds have
    different C++ representations — asks this rather than importing
    ``_PROCEDURE_IDENTITY`` and comparing by hand, so the answer has one
    spelling.  The identity itself, and why it is not the rendered type, is
    documented on ``cpp_type_identity`` above.
    """
    return cpp_type_identity(cpp_type) == _PROCEDURE_IDENTITY


def association_identity(cpp_type: Optional[CppType]) -> Optional[str]:
    """Identity of a type as an ARGUMENT ASSOCIATION compares it.

    A scalar ALLOCATABLE/POINTER object is represented by a descriptor
    (``f2c::scalar_ptr<T>``) while its declared TYPE is ``T``: the attributes
    are not part of the type (F2018 15.5.2.4 p2; ``cpp_type_identity``
    documents the same exclusion), so the descriptor is unwrapped on BOTH
    sides before the comparison.  An ARRAY container is deliberately NOT
    unwrapped — its element type does not carry the rank the identity needs.

    Measured: ``sub_t_val(z)`` with ``z`` a scalar ALLOCATABLE ``type(sub_t)``
    against a plain ``type(sub_t)`` dummy matched no specific, and the
    generic reference stayed untyped -> H008 (gap_dg_pr102190).
    """
    from src.cpp_ir.cpp_types import is_scalar_descriptor_type
    if is_scalar_descriptor_type(cpp_type):
        return cpp_type_identity(descriptor_element_type(cpp_type))
    return cpp_type_identity(cpp_type)


def elemental_actual_identity(ident: Optional[str]) -> Optional[str]:
    """The actual's identity an ELEMENTAL dummy is compared against.

    An ELEMENTAL procedure's dummy is SCALAR, but F2018 12.5.2.2 lets an
    actual of ANY rank associate with it (the procedure is applied
    element-wise).  ``cpp_type_identity`` spells an ARRAY as
    ``<element>[<rank>]``, so for an elemental candidate the actual's ELEMENT
    identity is the comparable one; a scalar identity is returned unchanged.

    This reads the identity VOCABULARY defined by ``cpp_type_identity`` in
    this module — callers hold the identity, not the CppType — so the rank
    suffix has exactly one producer and one reader.

    Measured: ``elemental function first(i, j)`` called as
    ``foo(j, [3, 7])`` — dummy ``j`` is scalar INTEGER, the actual is a rank-1
    INTEGER constructor — matched no specific, and the generic reference
    stayed untyped -> H008 (gap_dg_generic_31).  The same rule is what lets
    an element-wise defined operator take an array operand
    (gap_dg_dependency_25's ``realData(1,:) * centimeter``).
    """
    if not ident:
        return ident
    open_at = ident.rfind('[')
    if open_at > 0 and ident.endswith(']') \
            and ident[open_at + 1:-1].isdigit():
        return ident[:open_at]
    return ident
