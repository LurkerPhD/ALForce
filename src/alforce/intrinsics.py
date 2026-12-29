"""
Fortran intrinsic function table — mapping from Fortran intrinsic names
to their C++ runtime implementations.

Extracted from ``src/ast_nodes.py`` to separate data from AST node definitions
(architecture audit N-6).
"""

from typing import Any, Dict, Optional, Tuple

# ── Fortran array-valued intrinsics ───────────────────────────────
# Fortran intrinsics whose result is an ARRAY (not a scalar) — the
# semantic fact the whole-array-assignment lowering consults to decide
# whether an intrinsic-call RHS must be copied element-wise into the
# target instead of broadcast per-element.  Keys are UPPER CASE Fortran
# intrinsic names (Invariant 6c: key on the Fortran name, never on the resolved
# C++ runtime name).  These are the runtime f2c::arr-returning intrinsics
# of FORTRAN_INTRINSIC_TO_C; a scalar-returning intrinsic (DOT_PRODUCT,
# SUM, ...) must never be listed here.
ARRAY_VALUED_INTRINSICS = frozenset({
    "MATMUL",    # arr<T,2> / arr<T,1>
    "TRANSPOSE", # arr<T,2>
    "RESHAPE",   # arr<T,R>
    "CSHIFT",    # arr<T,N>
    "EOSHIFT",   # arr<T,N>
    "PACK",      # arr<T,1>
    "UNPACK",    # arr<T,N>
    "SPREAD",    # arr<T,N+1>
    "SHAPE",     # arr<int,1> (rank-1 integer)
})

# ── Result types of the ARRAY intrinsic families ───────────────────
# The array families whose result type the standard fixes from the CALL
# alone — the fact ``ExprTypeResolutionPass`` needs to type the CALL node,
# for the reason recorded on ``CHARACTER_RESULT_INTRINSICS`` below: an
# intrinsic's result type is a semantic fact, and a call whose result is
# DISCARDED is still an ACTUAL argument, where a GENERIC type-bound
# reference is resolved by its actuals' types (F2018 15.5.2.4).  An untyped
# actual can never be proven to match a dummy (``_params_match`` reads
# ``None`` as "cannot prove equal"), so the reference found no candidate and
# the whole unit stayed untyped -> H008
# (``gap_intrinsic_array_actual``: ``call json%add(meta_array, 'data',
# reshape(raw_array, [size(raw_array)]))`` — the third actual is exactly the
# argument that tells ``json_value_add_array`` from the scalar specifics).
#
# Two families, and each is a statement of the standard rather than a list
# of names that happen to agree with today's tests:
#
#   * the array INQUIRIES whose result is a DEFAULT INTEGER SCALAR — the
#     array inquiries whose result is not itself an array:
#     ``SIZE(ARRAY[,DIM][,KIND])`` and ``COUNT(MASK[,DIM][,KIND])``.  The
#     array inquiries that return an ARRAY (SHAPE, MAXLOC, MINLOC, and
#     LBOUND/UBOUND without DIM) are NOT here — their rank is an array
#     answer this table does not state.
#
#   * the array TRANSFORMS whose result is an ARRAY of their FIRST
#     argument's type and type parameters — SOURCE for RESHAPE, ARRAY for
#     PACK/CSHIFT/EOSHIFT, MATRIX for TRANSPOSE, VECTOR (which the standard
#     constrains to FIELD's type and type parameters) for UNPACK — with the
#     RANK the standard fixes per intrinsic.  ``MATMUL`` and ``SHAPE`` are
#     members of ``ARRAY_VALUED_INTRINSICS`` but NOT of this table: MATMUL's
#     rank is a function of BOTH operands' ranks, and SHAPE's element type is
#     INTEGER rather than its argument's.  A name absent here stays untyped,
#     which is what H008's exemption for an intrinsic call is for — never a
#     guessed rank, whose identity is what a generic matcher compares.
#
# Keys are UPPER CASE Fortran names (Invariant 6c) — never the resolved C++
# runtime name.
ARRAY_SCALAR_INQUIRY_INTRINSICS = frozenset({
    "SIZE",    # SIZE(ARRAY[,DIM][,KIND])  -> INTEGER scalar (default kind)
})

# ── Reductions whose DIM changes the result's RANK ──────────────────
#
# F2018 16.9.45 COUNT / 16.9.23 ALL / 16.9.21 ANY / 16.9.86 IALL /
# 16.9.90 IANY / 16.9.143 IPARITY / 16.9.129 NORM2: each reduces its ARRAY
# argument, so DIM ABSENT gives a SCALAR and DIM PRESENT gives rank
# RANK(ARRAY)-1 — the same rule ``MINVAL``'s entry states.  They are NOT
# ``ARRAY_SCALAR_INQUIRY_INTRINSICS``, which says the result is a scalar
# whatever the arguments (true of SIZE, whose result is the SHAPE's length
# and never the shape itself).
#
# COUNT used to be listed there, and that single wrong entry is what
# repeated a whole reduction once per element of the declared shape: with
# ``integer, parameter :: ze(3) = count(d, dim=2)`` the initializer was
# typed scalar, so ``_param_array_init_text`` read it as Fortran's SCALAR
# expansion and emitted ``{count(d,2), count(d,2), count(d,2)}`` — three
# copies of the call the standard does not make (measured:
# gap_dg_zero_sized_9).
#
# The dummy names are UPPER CASE, the spelling ``ARRAY_TRANSFORM_DUMMY_NAMES``
# uses and the one a keyword is compared in.
#
# The SECOND value is the result's ELEMENT rule, because a reduction does not
# always keep its operand's type: ALL/ANY answer LOGICAL while their MASK is
# LOGICAL too, COUNT answers INTEGER from a LOGICAL mask, and NORM2 answers
# REAL from a COMPLEX array (16.9.129).  ``"source"`` is "the ARRAY
# argument's own element type", which is what IALL/IANY/IPARITY keep.
ARRAY_REDUCTION_INTRINSICS = {
    "ALL":     ("logical", ("MASK", "DIM")),
    "ANY":     ("logical", ("MASK", "DIM")),
    "COUNT":   ("integer", ("MASK", "DIM", "KIND")),
    "IALL":    ("source", ("ARRAY", "DIM", "MASK")),
    "IANY":    ("source", ("ARRAY", "DIM", "MASK")),
    "IPARITY": ("source", ("ARRAY", "DIM", "MASK")),
    "NORM2":   ("real", ("ARRAY", "DIM")),
    # The VALUE reductions: SUM/PRODUCT/MINVAL/MAXVAL answer the ARRAY's own
    # element type (F2018 16.9.200 / 16.9.159 / 16.9.130 / 16.9.146).  MINVAL
    # and MAXVAL were stated in ``ARRAY_TRANSFORM_INTRINSICS`` — where the
    # same rank rule lives twice — and are stated here, with their siblings,
    # so ONE table answers "what does a reduction over ARRAY produce".
    "SUM":     ("source", ("ARRAY", "DIM", "MASK", "KIND")),
    "PRODUCT": ("source", ("ARRAY", "DIM", "MASK", "KIND")),
    "MINVAL":  ("source", ("ARRAY", "DIM", "MASK", "KIND")),
    "MAXVAL":  ("source", ("ARRAY", "DIM", "MASK", "KIND")),
}

# ── Inquiries whose result IS a property of the OPERAND ITSELF ─────
# SHAPE(ARRAY) is ARRAY's extents and LBOUND/UBOUND(ARRAY[,DIM]) are its
# bounds — the operand's RANK and EXTENTS are the answer (F2018 16.9.109 /
# 16.9.168 / 16.9.196), not a reduction of its values.  IS_CONTIGUOUS(ARRAY)
# asks about the operand's own STRIDES (16.9.96), which is the same kind of
# fact.  The distinction is what makes the ARRAY SECTION form answer
# differently from every other intrinsic: the lowering materializes an array
# expression operand through its own ``to_arr()`` hook (a flat rank-1
# temporary) because a value-reading intrinsic wants the elements, and that
# materialization is exactly what DESTROYS the facts these report — a
# temporary's elements are always adjacent, whatever the section's strides
# were.  Measured: ``SHAPE(a(1:1, i:j:1))`` emitted
# ``f2c::shape(<section>.to_arr())`` and answered ``(0)`` where gfortran
# answers ``(1, 0)``; ``IS_CONTIGUOUS(a(::2))`` answered true for a strided
# section (tests/e2e_single/gap_dg_is_contiguous_1.f90).
#
# So these are the names whose operand must be handed over AS WRITTEN.  The
# set states the rule; it is not a list of cases that happened to agree with
# today's tests (MAXLOC/MINLOC are absent on purpose: their result is the
# POSITIONS of the operand's values, so they read the elements and keep the
# materialization).
#
# Keys are UPPER CASE Fortran names (Invariant 6c) — never the resolved C++
# runtime name.
OPERAND_AS_WRITTEN_INTRINSICS = frozenset({
    "SHAPE",          # SHAPE(ARRAY[,KIND])       -> ARRAY's extents
    "LBOUND",         # LBOUND(ARRAY[,DIM][,KIND])-> ARRAY's lower bounds
    "UBOUND",         # UBOUND(ARRAY[,DIM][,KIND])-> ARRAY's upper bounds
    "IS_CONTIGUOUS",  # IS_CONTIGUOUS(ARRAY)       -> ARRAY's strides
})

# Inquiries whose result is a property of the operand's IDENTITY — the storage
# the designator denotes — rather than of the values it holds.  A SECTION must
# therefore be handed over AS WRITTEN: materializing it (the ``to_arr()`` hook
# every value-reading intrinsic takes) builds a fresh temporary with a
# different address, and the question becomes about the copy.
#
# Distinct from ``OPERAND_AS_WRITTEN_INTRINSICS`` above, which is about SHAPE:
# that rule keeps the section so its extents/rank survive, and it is applied at
# spelling sites (a parenthesized actual is rewritten to a whole-array section
# for those inquiries) that must NOT apply here — parentheses change what a
# designator denotes, which is the very thing this set is about (F2018 9.4.2:
# ``(x)`` is an expression, not a variable).
OPERAND_IDENTITY_INTRINSICS = frozenset({
    "ASSOCIATED",     # ASSOCIATED(POINTER[, TARGET]) -> does P designate TARGET
})

# Inquiries whose result is the OPERAND's RANK, a compile-time fact of the
# operand's declaration (F2018 16.9.157).  There is no runtime helper: the
# value is folded where it is used, so the name has to be a member here for
# the two consumers that must recognize it by MEANING — the type resolver,
# which types it as a default-kind INTEGER, and lowering, which folds it.
RANK_INQUIRY_INTRINSICS = frozenset({"RANK"})

# name -> the DUMMY NAMES of an intrinsic in the standard's own ORDER, for the
# intrinsics whose runtime helper declares its parameters in that order and
# whose callers may write the arguments as keywords in any order.
#
# Lowering permutes a keyword-written call into this order (an omitted
# optional is dropped or filled with its documented default, per the entry).
# The order is a fact about the STANDARD, so it is stated once here — a second
# spelling in lowering would let the two drift.
#
# An entry is ``(names, fillers)``: *names* is the dummy list in order, and
# *fillers* maps a slot index to the C++ spelling of the value its absence
# means when a later slot IS written (``None`` means "drop the argument").
KEYWORD_DUMMY_ORDER: Dict[str, Tuple[Tuple[str, ...],
                                  Dict[int, Optional[str]]]] = {
    "BIT_SIZE": (("i",), {}),
    "BTEST": (("i", "pos"), {}),
    "IBCLR": (("i", "pos"), {}),
    "IBITS": (("i", "pos", "len"), {}),
    "IBSET": (("i", "pos"), {}),
    "ISHFT": (("i", "shift"), {}),
    "ISHFTC": (("i", "shift", "size"), {}),
    "LEADZ": (("i",), {}),
    "POPCNT": (("i",), {}),
    "SHIFTL": (("i", "shift"), {}),
    "SHIFTR": (("i", "shift"), {}),
    "TRAILZ": (("i",), {}),
    # F2018 16.9.123 / 16.9.135 — the runtime declares all five positions.
    "MAXLOC":  (("array", "dim", "mask", "kind", "back"),
                {1: None, 2: "f2c_l4{true}", 3: None, 4: "f2c_l4{false}"}),
    "MINLOC":  (("array", "dim", "mask", "kind", "back"),
                {1: None, 2: "f2c_l4{true}", 3: None, 4: "f2c_l4{false}"}),
    # F2018 16.9.76 — FINDLOC(ARRAY, VALUE [, DIM [, MASK [, KIND]]] [, BACK]).
    # Same shape as MAXLOC's list plus VALUE, which is never omitted.
    "FINDLOC": (("array", "value", "dim", "mask", "kind", "back"),
                {2: None, 3: "f2c_l4{true}", 4: None, 5: "f2c_l4{false}"}),
    # F2018 16.9.50 / 16.9.71 — CSHIFT(A, SHIFT [, DIM]) and
    # EOSHIFT(A, SHIFT [, BOUNDARY] [, DIM]).  An omitted BOUNDARY is the
    # element type's default and the runtime's own no-boundary overload states
    # it, so the slot is DROPPED rather than guessed here; an omitted DIM is
    # the standard's 1.
    "CSHIFT":  (("array", "shift", "dim"), {2: "1"}),
    # EOSHIFT's BOUNDARY slot is FILLED, not dropped, even though the
    # runtime's own no-boundary overloads state the default: the emitted call
    # is POSITIONAL, so a DIM sitting where BOUNDARY would be is the same
    # spelling as an INTEGER boundary (F2018 16.9.71 lists BOUNDARY first).
    # ``f2c::default_boundary`` is that default as a VALUE — it converts to
    # the callee's boundary parameter of whatever element type ARRAY has.
    # Measured: ``eoshift(r, shift=s1, dim=d1)`` shifted along dimension 0
    # (gap_dg_shift-kind_2, gap_dg_optional_dim_3).
    "EOSHIFT": (("array", "shift", "boundary", "dim"),
                {2: "f2c::default_boundary", 3: "1"}),
    # F2018 16.9.170 — SELECTED_REAL_KIND([P, R, RADIX]).  Every dummy has a
    # VALUE default (0, 0 and 2), and a positional C++ call cannot skip a
    # leading one: without the fill, ``selected_real_kind(radix=2)`` bound
    # the written actual to P and answered the query for a 2-digit precision
    # (measured: gap_dg_selected_real_kind_2).
    "SELECTED_REAL_KIND": (("p", "r", "radix"), {0: "0", 1: "0", 2: "2"}),
    # F2018 16.9.86/16.9.90/16.9.143 — IALL/IANY/IPARITY(ARRAY [, DIM
    # [, MASK]]).  The runtime declares (ARRAY, DIM, MASK), and both optional
    # slots are DROPPED when absent: DIM is the selector that decides whether
    # the result is a scalar or an array, and MASK is a value optional whose
    # two-argument form the runtime spells separately from the DIM one.
    # Without this entry a keyword call passed its actuals in WRITTEN order,
    # so ``iparity(dim=1, mask=m, array=a)`` emitted ``iparity(1, m, a)`` —
    # a call the runtime does not declare (measured: gap_dg_iall_iany_iparity_1,
    # ``no matching function for call to 'iparity(int, arr, arr)'``).
    "IALL":    (("array", "dim", "mask"), {1: None, 2: None}),
    "IANY":    (("array", "dim", "mask"), {1: None, 2: None}),
    "IPARITY": (("array", "dim", "mask"), {1: None, 2: None}),
    # F2018 16.9.121/124/160/172 — the VALUE reductions
    # (SUM/PRODUCT/MAXVAL/MINVAL [, DIM] [, MASK]) and the transform
    # reductions (ANY/ALL/COUNT/MASK [, DIM]).  Their MASK slot is the
    # SECOND dummy when DIM is absent and the THIRD when it is written, which
    # is why it is stated here rather than guessed at the call site: an
    # absent OPTIONAL MASK actual means "all elements selected" (16.9.123 p3),
    # not the LOGICAL zero value.  The filler is the same ``f2c_l4{true}``
    # MAXLOC's entry states, so the keyword and the absent-dummy spellings of
    # "no mask supplied" cannot disagree.
    "SUM":     (("array", "dim", "mask"), {1: None, 2: "f2c_l4{true}"}),
    "PRODUCT": (("array", "dim", "mask"), {1: None, 2: "f2c_l4{true}"}),
    "MAXVAL":  (("array", "dim", "mask"), {1: None, 2: "f2c_l4{true}"}),
    "MINVAL":  (("array", "dim", "mask"), {1: None, 2: "f2c_l4{true}"}),
    # F2018 16.9.161 — REDUCE(ARRAY, OPERATION [, DIM [, MASK [, IDENTITY
    # [, ORDERED]]]]).  The dummy order is the STANDARD's, which is NOT the
    # order a keyword call writes them in: ``reduce(a, add, mask=m,
    # identity=i)`` names MASK before DIM is ever mentioned, so passing the
    # actuals in written order put the mask where DIM belongs.  The runtime
    # declares the DIM form as ``(array, op, dim)`` and the DIM+MASK form as
    # ``(array, op, dim, mask)``, so a MASK written without DIM is dropped
    # here rather than guessed into the DIM slot — which keeps the call loud
    # (no candidate) instead of silently reducing along a dimension the
    # program never named.
    "REDUCE": (("array", "operation", "dim", "mask", "identity", "ordered"),
               {2: None, 3: None, 4: None, 5: None}),
    "ANY":     (("mask", "dim"), {1: None}),
    "ALL":     (("mask", "dim"), {1: None}),
    "COUNT":   (("mask", "dim", "kind"), {1: None, 2: None}),
    # F2018 16.9.157 — RANDOM_SEED([SIZE, PUT, GET]).  Standard positional
    # dummy order for keyword-to-slot binding in CALL lowering; omitted slots
    # lower to nullptr so the runtime distinguishes SIZE, PUT, and GET even
    # when optional dummy actuals are forwarded at runtime.
    "RANDOM_SEED": (("size", "put", "get"), {0: "nullptr", 1: "nullptr", 2: "nullptr"}),
}

# name -> (dummy name, the C++ wrapper that tags the actual bound to it).
#
# A positional C++ call cannot say WHICH dummy an argument belongs to when
# two dummies are spelled with the same type, and Fortran's own argument list
# is then the only authority.  EOSHIFT is the case: ``BOUNDARY`` has the
# array's ELEMENT type and ``DIM`` is INTEGER (F2018 16.9.71), so for an
# INTEGER array the two are indistinguishable and the runtime's
# "BOUNDARY is not INTEGER" overload rule cannot see the difference — it
# read every integer boundary as a dimension (measured: eoshift(a, 4,
# boundary=42) returned its argument unchanged; eoshift(c, 1, 33, 1) read
# DIM=33).  The lowering wraps the actual in ``f2c::eoshift_boundary(...)``,
# whose type is neither INTEGER nor an array, so overload resolution states
# "this is the boundary" by TYPE and no candidate can confuse the two.
#
# The wrapper is emitted for EVERY written boundary, not only the ambiguous
# ones: a value's C++ type is a property of its DECLARATION (an INTEGER
# boundary may arrive as a literal, a PARAMETER, or an expression), so
# deciding per call site would be deciding from the spelling.
TAGGED_INTRINSIC_ARGS: Dict[str, Tuple[str, str]] = {
    "EOSHIFT": ("boundary", "f2c::eoshift_boundary"),
}

# name -> result RANK rule, for the result of an ARRAY TRANSFORM (the
# element type is the FIRST argument's, unwrapped).  The rule is one of:
#   ``int``          the standard fixes the result rank: PACK's result is
#                    rank one, TRANSPOSE's is rank two
#   ``("arg", i)``   the result has argument *i*'s rank
#   ``("len", i)``   the result's rank is the LENGTH of argument *i* —
#                    RESHAPE, whose rank is SIZE(SHAPE), i.e. the number of
#                    dimensions the SHAPE selector names
#   ``("rank+1", i)`` the result has argument *i*'s rank PLUS one — SPREAD,
#                    which inserts a dimension (F2018 16.9.180).  A SCALAR
#                    SOURCE (rank 0) still spreads to rank one, which is why
#                    ``ARRAY_TRANSFORM_SCALAR_SOURCE`` below also admits a
#                    scalar first argument for this family.
ARRAY_TRANSFORM_INTRINSICS = {
    "RESHAPE":   ("len", 1),
    "PACK":      1,
    "CSHIFT":    ("arg", 0),
    "EOSHIFT":   ("arg", 0),
    "UNPACK":    ("arg", 1),   # the result has the MASK's shape
    "TRANSPOSE": 2,
    # MATMUL's rank is a rule of its two ARGUMENTS' ranks (F2018 16.9.127):
    # MATRIX x MATRIX is rank two, one VECTOR operand is rank one, and
    # VECTOR x VECTOR is a SCALAR.  The rule kind is named rather than
    # encoded as an argument index because no single argument decides it.
    "MATMUL":   ("matmul", 0),
    "SPREAD":   ("rank+1", 0),
    # MINVAL/MAXVAL are REDUCTIONS over the whole array, so their result is a
    # SCALAR — unless DIM selects one dimension, which F2018 16.9.130 /
    # 16.9.146 removes: ``MINVAL(A, DIM=d)`` has rank RANK(A)-1 (a scalar
    # again for a rank-one A).  The rule is named rather than spelled as two
    # entries because the DIM's presence, not the argument's value, is what
    # changes the rank.
    # REDUCE(ARRAY, OPERATION [, DIM ...]) — F2018 16.9.161.  The result is
    # the reduction's scalar, or the ARRAY with dimension DIM removed when
    # DIM is present; the rule is the same one MINVAL's entry states, so the
    # rank comes from the DIM's presence and never from a second table.
    "REDUCE":   ("dim_reduce", 0),
}

# The transforms whose first argument may be a SCALAR (RANK 0).  Their
# result's element type is then the SOURCE's own type rather than the element
# type of an array — F2018 16.9.180: SPREAD's result "has the same type and
# type parameters as SOURCE".  Stated beside the rank table so both facts
# about a transform live in one place.
ARRAY_TRANSFORM_SCALAR_SOURCE = frozenset({"SPREAD"})

# name -> the position of the MOLD argument, for the transforms whose result
# type comes from MOLD rather than from SOURCE.  A separate table because the
# element rule is different, not merely another rank rule: TRANSFER's result
# has MOLD's type and type parameters (F2018 16.9.209), and it is a rank-one
# ARRAY exactly when the optional SIZE is written (SIZE elements), a SCALAR
# otherwise.  Both facts are stated by the call alone.
MOLD_TYPED_TRANSFORM_INTRINSICS = {
    "TRANSFER": 1,
}

# name -> the DUMMY names of the array transforms, in the standard's order.
# A reference may spell its actuals by KEYWORD (``eoshift(a, shift, dim=d)``),
# and those actuals bind by NAME (F2018 15.5.2.4) while the rule tables above
# identify an argument by POSITION.  This is the association the type
# resolver needs to read the tables correctly: without it a keyword call
# stays untyped, and an untyped array actual made a section assignment fall
# back to a per-ELEMENT loop that then called the transform on one element
# (measured: gap_dg_eoshift_3, ``eoshift(float&, i4&, i4&)``).
ARRAY_TRANSFORM_DUMMY_NAMES = {
    "RESHAPE":   ("SOURCE", "SHAPE", "PAD", "ORDER"),
    "PACK":      ("ARRAY", "MASK", "VECTOR"),
    "CSHIFT":    ("ARRAY", "SHIFT", "DIM"),
    "EOSHIFT":   ("ARRAY", "SHIFT", "BOUNDARY", "DIM"),
    "UNPACK":    ("VECTOR", "MASK", "FIELD"),
    "TRANSPOSE": ("MATRIX",),
    "MATMUL":    ("MATRIX_A", "MATRIX_B"),
    "TRANSFER":  ("SOURCE", "MOLD", "SIZE"),
    # The two reductions.  Their DIM is what changes the RESULT RANK, so a
    # keyword call has to be placed by name like every other entry here —
    # without it ``minval(a, dim=1)`` stayed untyped purely because its DIM
    # was written as a keyword (F2018 16.9.130).
}


# A second family of array-valued inquiries: their element type is DEFAULT
# INTEGER (a KIND selector fixes another width, which is part of the identity
# a matcher compares, so such a call stays untyped), and their RANK is a rule
# of the standard (F2018 16.9.109 / 16.9.168 / 16.9.196 / 16.9.123):
#
#   ``("always", 1)``      the result is rank one whatever the arguments —
#                          SHAPE(SOURCE), whose extent is RANK(SOURCE).
#   ``("dim", 1)``         DIM present -> the result is a SCALAR; DIM absent
#                          -> rank one over the operand's dimensions —
#                          LBOUND/UBOUND.
#   ``("dim_reduce", 1)``  DIM present -> the DIM reduction (rank
#                          RANK(ARRAY)-1, a SCALAR for a rank-one operand);
#                          DIM absent -> rank one, the SUBSCRIPT vector —
#                          MAXLOC/MINLOC.
#
# RANK(ARRAY) itself is the operand's, which the typed HIR answers; a scalar
# operand (LBOUND of a scalar is an extension) is not modelled and stays
# untyped rather than guessed.
ARRAY_INQUIRY_ARRAY_INTRINSICS = {
    "SHAPE":   ("always", 1),
    "LBOUND":  ("dim", 1),
    "UBOUND":  ("dim", 1),
    "MAXLOC":  ("dim_reduce", 1),
    "MINLOC":  ("dim_reduce", 1),
    "FINDLOC": ("dim_reduce", 1),
}

# WHICH BOUND of a dimension each bound inquiry answers (F2018 16.9.109 /
# 16.9.196) — the fact a caller needs when it substitutes the operand's own
# declaration for the inquiry, and the ONE place the two names are told
# apart.  Spelled here rather than compared at the consumer, because the
# consumer is a pass/lowering site where branching on an intrinsic's NAME is
# Invariant 1 (enforced by tests/unit/test_arch_guards.py).
BOUND_INQUIRY_SIDE = {
    "LBOUND": "lower",
    "UBOUND": "upper",
}

# The LENGTH of such an inquiry's result, for the ones the standard states as
# a function of the ARGUMENT — needed by a caller that asks a result's EXTENT
# rather than its rank (RESHAPE's result rank is SIZE(SHAPE), so
# ``RESHAPE(SOURCE, SHAPE(ARRAY))`` has result rank RANK(ARRAY): F2018
# 16.9.163 / 16.9.193).  Rule: ``("arg_rank", i)`` — RANK(argument i).
ARRAY_INQUIRY_RESULT_LENGTH = {
    "SHAPE": ("arg_rank", 0),
}

# ── Intrinsics whose LAST optional positional argument is KIND ────
# name -> the number of VALUE operands it takes; anything after that in the
# written call is the KIND selector (F2018 16.9's argument lists: AINT(A[,
# KIND]), ANINT, NINT, FLOOR, CEILING, ICHAR/IACHAR/CHAR/ACHAR(I[, KIND]),
# LEN(C[, KIND]), LOGICAL(L[, KIND]), MASKL/MASKR(I[, KIND]), POPCNT/
# POPPAR/LEADZ/TRAILZ(I[, KIND]), CMPLX(X[, Y[, KIND]])).
#
# The selector is an OPERAND TO DROP, never a value: the helper's result type
# already carries that width.  Passing it through emitted calls that do not
# compile at all — ``f2c::anint(double&, f2c_i4&)`` against the one-argument
# scalar helper (gap_dg_anint_1) — and, since a selector is usually a
# PARAMETER, named a constant with no storage.  Lowering reads this table;
# the conversions (INT/REAL/DBLE) keep their own width-resolving path.
KIND_SELECTOR_VALUE_ARITY = {
    "AINT": 1, "ANINT": 1, "NINT": 1, "FLOOR": 1, "CEILING": 1,
    "ICHAR": 1, "IACHAR": 1, "CHAR": 1, "ACHAR": 1,
    "LEN": 1, "LEN_TRIM": 1, "LOGICAL": 1,
    "MASKL": 1, "MASKR": 1,
    "POPCNT": 1, "POPPAR": 1, "LEADZ": 1, "TRAILZ": 1,
    "CMPLX": 2,
    # SHAPE(SOURCE[, KIND]) / LBOUND(ARRAY[, DIM[, KIND]]) /
    # UBOUND(ARRAY[, DIM[, KIND]]) — the selector is the argument after the
    # VALUE operands, and the result's width follows it.
    "SHAPE": 1, "LBOUND": 2, "UBOUND": 2, "STORAGE_SIZE": 1,
    # INDEX(STRING, SUBSTRING [, BACK [, KIND]]) — F2018 16.9.118.  BACK is
    # an elemental VALUE operand, not a selector, so it is counted; only the
    # fourth argument is the KIND.  Without the entry a ``kind=`` call
    # passed the selector through as an operand (measured: gap_dg_index_5,
    # ``index<f2c_i4>(s, sub, back, 4)``).
    "INDEX": 3,
    # The same shape for the rest of the CHARACTER/array inquiries whose
    # argument list ends in an optional KIND (F2018 16.9.53 COUNT,
    # 16.9.167 SCAN, 16.9.189 SIZE, 16.9.196 VERIFY):
    #   SCAN(STRING, SET [, BACK [, KIND]])      3 value operands
    #   VERIFY(STRING, SET [, BACK [, KIND]])    3
    #   COUNT(MASK [, DIM [, KIND]])             2
    #   SIZE(ARRAY [, DIM [, KIND]])             2
    # Without the entries a POSITIONAL selector crossed as an operand and the
    # runtime helper got an extra argument it does not declare (measured:
    # gap_dg_intrinsics_kind_argument_1's ``scan(t, s, .true., k)`` →
    # ``f2c::scan(t, s, true, k)``; gap_dg_scan_3 / gap_dg_verify_3 pass an
    # array set the SCAN template cannot take while the selector is present).
    "SCAN": 3, "VERIFY": 3, "COUNT": 2, "SIZE": 2,
}

# These runtime helpers deduce the bit domain from operand I. Lowering fixes
# I's bound kind before calling them, including when BTEST returns LOGICAL.
VALUE_KIND_INTRINSICS = frozenset({
    "BIT_SIZE", "BTEST", "IBCLR", "IBITS", "IBSET",
    "ISHFT", "ISHFTC", "LEADZ", "POPCNT", "SHIFTL", "SHIFTR", "TRAILZ",
})

# MASKL(I [, KIND]) / MASKR(I [, KIND]) — F2018 16.9.122-123: the result kind
# is KIND if present else default integer, independent of I's kind. The runtime
# helper deduces the mask width from its single value parameter, so lowering
# casts I to the bound RESULT integer kind.
MASK_KIND_INTRINSICS = frozenset({"MASKL", "MASKR"})

# ── Conversions whose BOZ actual is the RESULT's bit pattern ─────────
# A BOZ literal constant has no type (F2018 7.4.6): it is a bit string, and
# the construct that consumes it says what the bits mean.  As the actual of
# one of these conversions the standard defines the result as "the value of
# the bit string interpreted as a value of the result type" (F2018 16.9.45
# CMPLX, 16.9.72 DBLE, 16.9.163 REAL) — the bit pattern itself, never the
# integer's arithmetic value.
#
# The value is the number of dummies that precede the optional KIND selector,
# so the result's width is read from the same position the selector occupies.
BOZ_CONVERSION_VALUE_ARITY = {
    "REAL": 1, "FLOAT": 1, "SNGL": 1, "DBLE": 1, "CMPLX": 2,
}

#: Conversions whose result width is FIXED by the intrinsic rather than by a
#: KIND selector (F2018 16.9.72: DBLE's result is DOUBLE PRECISION, 8 bytes in
#: every configuration).  A name absent here takes its width from the selector
#: or, when none is written, from the file's default REAL width.
BOZ_FIXED_RESULT_WIDTH = {"DBLE": 8}

# ── Conversions whose KIND selector names the CAST TARGET ────────────
# ``INT(x, KIND)`` / ``REAL(x, KIND)``: the selector is a TYPE, not a second
# operand — ``static_cast<f2c_i4>(x, 4)`` is a C++ comma expression that
# yields 4.  Every consumer that renders one of these calls must therefore
# drop the selector and retype the cast, and they read this set so one list
# covers the lowering, the constant fold and any later reader.
CAST_KIND_INTRINSICS = frozenset({"INT", "IFIX", "IDINT", "REAL", "FLOAT"})

# ── Inquiry intrinsics whose KIND selector picks the INTEGER width ─────
# F2018 fixes each result as "of type integer ... of the kind KIND": the
# width is a RESULT fact, not an argument's, so the runtime helper must be
# spelled at that width.  The table entries of these names carry the
# ``{w}`` placeholder the file's default width otherwise fills; a resolved
# KIND selector overrides it.  The kind's VALUE is the byte width (the
# convention ``int_cast_type_name`` already uses for INT/REAL), and only the
# widths this transpiler has a type for are accepted — anything else keeps
# the default spelling rather than naming a type that does not exist.
#
# The names are NOT ``AINT``/``ANINT`` (their result is REAL of a REAL kind)
# nor ``CHAR``/``ACHAR`` (a one-character CHARACTER).
INTEGER_KIND_RESULT_INTRINSICS = frozenset({
    "ICHAR", "IACHAR", "LEN", "LEN_TRIM", "LNBLNK",
    "INDEX", "SCAN", "VERIFY",
    "MASKL", "MASKR", "POPCNT", "POPPAR", "LEADZ", "TRAILZ",
    "NINT", "FLOOR", "CEILING", "EXPONENT",
    # The INQUIRIES whose result is an INTEGER (SIZE/COUNT scalar;
    # SHAPE/LBOUND/UBOUND array).  Their KIND selector fixes the result's
    # width exactly as the conversions' does (F2018 16.9.109/189/196).
    "SIZE", "COUNT", "SHAPE", "LBOUND", "UBOUND",
})

# ── Elemental intrinsics: array-argument semantics ───────────────
# Fortran elemental intrinsics apply element-wise to array arguments.
# The runtime answers them in one of two ways:
#   - DIRECT group: an f2c::arr<T,N> array overload exists
#     (f2c::abs in array_intrinsics_v2.h) plus its fortran_array mirror
#     (fortran_descriptor.h, audit 3.14/3.14a "mirror every operation on
#     BOTH array types") — array args keep the direct array call.
#   - IMPLIED_DO group: scalar overloads only (mapped to std:: on purpose),
#     so lowering expands array args element-wise through the f2c::ido
#     implied-DO construct (Invariant 0: elemental semantics are the authority,
#     not a per-intrinsic array overload; INDEX is the existing precedent).
# Keys are UPPER CASE Fortran intrinsic names (Invariant 6c), never the resolved
# C++ runtime name.
ELEMENTAL_ARRAY_DIRECT = frozenset({
    "ABS",   # f2c::abs
    "IABS",  # f2c::abs
    "CABS",  # f2c::abs
    "CDABS", # f2c::abs
    # AIMAG/DIMAG are elemental (F2018 16.9.13) and their array form lives in
    # the runtime beside CONJG's, so an array argument keeps the direct call
    # and yields an ``arr`` the whole-array operators accept.  The IMPLIED_DO
    # group could not serve: their scalar helper takes only a complex value,
    # and this test compares the result against a scalar
    # (``any(aimag(c4) /= 0._4)``, gap_dg_internal_pack_1).
    "AIMAG", # f2c::aimag
    "DIMAG", # f2c::dimag
    "IMAG",  # f2c::aimag — the vendor spelling of the same operation
})

# ── Inquiries that read the TYPE of their argument, never its VALUE ──
# HUGE / TINY / EPSILON and the numeric MODEL inquiries (F2018 16.9.98,
# 16.9.132, 16.9.166...) are defined on the argument's TYPE: the standard
# says the value is not used, and each runtime helper is
# ``template<typename T> T f(T)`` reading ``std::numeric_limits<T>``.
# BIT_SIZE is the same shape (16.9.31, "the value of the argument is not
# used") over the integer model.
#
# An ARRAY argument is therefore legal Fortran — ``abs(x) > epsilon(cs)``
# with ``real :: cs(:)`` — and its TYPE is the element's (15.5.2.4 p2: rank
# is part of the type).  Handing the container to the scalar helper deduces
# ``T = arr<...>`` and the inquiry answers nonsense (measured:
# gap_dg_array_2's ``epsilon(cs)``).  The lowering supplies a value of the
# ELEMENT type instead, which keeps the answer with the one helper that
# defines it.
#
# Keys are UPPER CASE Fortran names (Invariant 6c).
TYPE_ONLY_INQUIRY_INTRINSICS = frozenset({
    "HUGE", "TINY", "EPSILON",
    "RADIX", "DIGITS", "PRECISION", "RANGE",
    "MINEXPONENT", "MAXEXPONENT", "BIT_SIZE",
})

# ── Inquiries whose result is O(1) metadata of the argument's descriptor ──
# The standard defines an inquiry function as one whose "result depends on the
# properties of one or more of its arguments, other than their values"
# (F2018 15.5.2.3), and these are the scalar descriptor-metadata members: the
# extents/bounds (SIZE/LBOUND/UBOUND), the rank (RANK), the declared length
# (LEN) and the shape (SHAPE). Their runtime helpers read the descriptor or
# type, never the element values, so evaluating them once or on every loop
# iteration yields the same answer as long as the argument's descriptor cannot
# be redefined by the loop body. Consumers that reason about loop invariance
# use this set rather than the C++ runtime name: a call whose result is a
# reduction (SUM, COUNT, ...) reads values and is NOT here.
#
# Keys are UPPER CASE Fortran names (Invariant 6c).
METADATA_INQUIRY_INTRINSICS = frozenset({
    "SIZE", "SHAPE", "LBOUND", "UBOUND", "RANK", "LEN",
})

# Inquiry intrinsics whose result is a DEFAULT INTEGER.  Fortran decides
# `x**n` by the exponent's type, so rendering an unfoldable constant
# expression needs to know whether a call is an integer: the alternative is
# to let overload resolution pick `pow(r8, r8)` and evaluate a REAL power
# (LAPACK's `2.0**max(minexponent(0)-1, ...)` then overflowed to 0/inf
# instead of 1.17e-38/1.70e+38).  Names are the FORTRAN spelling (Invariant 6c).
INTEGER_RETURNING_INTRINSICS = frozenset({
    "RADIX", "DIGITS", "PRECISION", "RANGE",
    "MINEXPONENT", "MAXEXPONENT",
    "LEN", "LEN_TRIM", "ICHAR", "IACHAR", "INDEX", "SCAN", "VERIFY",
    "KIND", "SIZE", "COUNT", "LBOUND", "UBOUND", "SHAPE", "STORAGE_SIZE",
    "RANK",
    "INT", "NINT", "FLOOR", "CEILING", "AINT", "ANINT",
    "BIT_SIZE", "EXPONENT", "SELECTED_INT_KIND", "SELECTED_REAL_KIND",
    "SELECTED_CHAR_KIND",
})

# ── Intrinsics whose result is a CHARACTER string object ──────────
# The CHARACTER-valued generics, mapped to the LEN the standard fixes for
# their result.  This is the fact ``ExprTypeResolutionPass`` needs to type the
# CALL node.  It has to: an intrinsic's result type is a semantic fact, and a
# call whose result is DISCARDED is still an ACTUAL argument — where a GENERIC
# type-bound reference is resolved by its actuals' types (F2018 15.5.2.4).  An
# untyped actual can never be proven to match a dummy (``_params_match`` reads
# None as "cannot prove equal"), so the generic found no candidate and the
# whole reference stayed untyped -> H008
# (gap_char_actual_intrinsic: ``call json%add(inp, 'bspace',
# achar(8,kind=json_CK))``, where the ACHAR actual is what tells
# ``json_value_add_string`` from ``_add_real``).
#
# Keys are UPPER CASE Fortran names (Invariant 6c) — never the resolved C++
# runtime name, which this table is the authority FOR and which may change.
#
# The value is the LEN, and the CLASS is the table itself: everything named
# here is CHARACTER.  That is all a matcher needs — a CHARACTER dummy accepts
# an actual of ANY length (the rule in ``src/hir/type_identity.py``, which is
# also why the standard forbids two specifics of one generic from differing
# merely in LEN) — while the LENGTH is what the call path needs, because the
# ABI passes it as a hidden slot after every CHARACTER argument:
# ``call_abi_classifier._get_char_len`` reads this type, and the 0 a
# length-less type answers is not "unknown" to that reader — 0 is what it
# hands the callee, which then builds a ZERO-LENGTH view (measured: every
# ACHAR actual arrived empty, gap_char_actual_intrinsic).
#
# ``None`` is a LEN the standard states as an EXPRESSION over the arguments
# (REPEAT's ``NCOPIES*LEN(STRING)``, TRIM's ``LEN_TRIM(STRING)``): the CLASS
# is still answered — it is not in question — and the LEN is left to the
# emitted call, which computes it and, where the width has to be a
# compile-time constant, to the consumer that reads it from the runtime value
# (``_wrap_char_star_temp``'s unknown-length branch).  Reading such an entry
# as 0 would claim a statically known EMPTY result.
#
#   TRIM STRING              (16.9.196)          -> CHARACTER(k)
#   ADJUSTL/ADJUSTR STRING   (16.9.12/16.9.14)   -> CHARACTER(k,LEN=n)
#   CHAR/ACHAR I             (16.9.42/16.9.8)    -> CHARACTER(k,LEN=1)
#   REPEAT STRING, NCOPIES   (16.9.163)          -> CHARACTER(k,LEN=n*NCOPIES)
#
# CHAR/ACHAR belong here even though ``FORTRAN_INTRINSIC_TO_C`` emits them as
# a scalar ``static_cast<char>``: LEN=1 is a fact about the VALUE, and the
# call path needs it for exactly the reason above — the emitted char is a
# one-character CHARACTER, and the wrapper turns it into the ``fstring<1>``
# the callee's hidden length then describes (``_wrap_char_star_temp``'s
# ``char_len > 0`` branch).  Leaving them out is what made the ACHAR actual
# arrive with length 0.  REPEAT is here for the same reason and one more: it
# used to be a name in ``INTRINSIC_NAMES`` with NO runtime mapping at all,
# marked intrinsic to the H008 gate while lowering emitted the bare,
# non-existent ``repeat(...)`` — it now maps to ``f2c::repeat``.
#
# NOT ``INTEGER_RETURNING_INTRINSICS``, and this is worth recording because
# the name invites the reuse: that set exists to answer a DIFFERENT question
# ("does ``x**n`` take an integer exponent?", per its own docstring) and its
# membership is chosen for that, not for the result's class — it carries
# AINT/ANINT, which return REAL.  Adopting it as the integer half of this
# rule would type AINT as an integer at the default width: a wrong answer
# rather than an absent one.  An INTEGER-valued family needs its own
# authority (one that owns the KIND selector, since the width is part of the
# identity the generic matcher compares).
#
# A generic intrinsic whose result kind follows its ARGUMENTS (SQRT, ABS,
# NINT, ...) is NOT modelled: its answer needs the arguments' kinds — the
# work ``ExprTypeResolutionPass._reduction_intrinsic_type`` does for MAX/MIN
# — and a flat entry that merely agreed with today's tests would be a proxy
# for that rule rather than the rule.  A name absent here leaves the node
# untyped, which is what H008 exempts an intrinsic call for.
CHARACTER_RESULT_INTRINSICS: dict = {
    "TRIM":             None,  # f2c::trim             — LEN_TRIM(STRING)
    "ADJUSTL":          None,  # f2c::adjustl          — LEN(STRING)
    "ADJUSTR":          None,  # f2c::adjstr           — LEN(STRING)
    "CHAR":             1,     # static_cast<char>     — LEN=1
    "ACHAR":            1,     # static_cast<char>     — LEN=1
    "NEW_LINE":         1,     # f2c::new_line         — LEN=1
    "REPEAT":           None,  # f2c::repeat           — NCOPIES*LEN(STRING)
    "COMPILER_VERSION": None,  # f2c::compiler_version — processor-dependent LEN (F2018 16.10.2.7)
    "COMPILER_OPTIONS": None,  # f2c::compiler_options — processor-dependent LEN (F2018 16.10.2.6)
}

ELEMENTAL_ARRAY_IMPLIED_DO = frozenset({
    "DABS", "SQRT", "DSQRT",
    "SIN", "DSIN", "COS", "DCOS", "TAN", "DTAN",
    "COTAN", "DCOTAN", "CCOTAN", "ZCOTAN",
    "ASIN", "ACOS", "ATAN", "DATAN",
    # ATAN2/DATAN2 are elemental (F2018 16.9.22), and their runtime helpers
    # (``f2c::atan2`` / ``atan2_double``) take two REAL scalars only, so an
    # ARRAY operand must elementize through the generator — the same rule the
    # one-argument ATAN/DATAN above already follow (measured:
    # gap_dg_array_constructor_24's ``atan2(f2c::arr<float,1>&, arr&)``).
    "ATAN2", "DATAN2",
    "EXP", "DEXP", "LOG", "ALOG", "DLOG",
    "LOG10", "ALOG10", "DLOG10",
    # The kind-less conversions have scalar overloads only — but REAL must NOT
    # go through its own: `f2c::real(f2c_r8)` returns `f2c_r8` (the identity),
    # so it keeps the WIDTH while dropping the literal type.  Fortran's default
    # real kind comes from the file's -r4/-r8, so `REAL(dp_array)` is a
    # NARROWING and the element written must be the default-width one.  The
    # lowering supplies that width explicitly (conversion_cast_width below);
    # DBLE/SNGL need no such help, their result kind is fixed.
    "REAL", "DBLE", "SNGL",
    # The bit/real elemental intrinsics whose runtime helper takes SCALARS only
    # (common.h / intrinsics.h), so an ARRAY argument applies the scalar
    # overload per element via lower_array_or_elemental_call, which
    # materializes a full f2c::arr<ret_cpp_s, rank> and lets MASKL/MASKR
    # project operand I to the bound result KIND.
    "ISHFTC", "MASKL", "MASKR", "RRSPACING", "SPACING",
    # The Bessel functions are ELEMENTAL per the standard (F2008 16.9.24),
    # and their runtime helpers take scalars only, so an ARRAY argument
    # elementizes through the generator — the same shape ISHFTC/RRSPACING
    # above carry.  ``ra = BESSEL_J0(ra)`` is the call that needs it
    # (gap_dg_besxy).  BESSEL_JN/YN take the ORDER first and the value
    # second, which is the arrangement ISHFTC already demonstrates.
    "BESSEL_J0", "BESSEL_J1", "BESSEL_JN",
    "BESSEL_Y0", "BESSEL_Y1", "BESSEL_YN",
    # Their F77 vendor spellings (see the table entry) are the same elementals.
    "BESJ0", "BESJ1", "BESJN", "BESY0", "BESY1", "BESYN",
    # The rounding / error-function elementals (F2018 16.9.17 INT-family,
    # 16.9.71 ERF): each is elemental by the standard and each maps to a
    # SCALAR helper (``std::trunc`` / ``std::erf`` / ``f2c::anint``), so an
    # ARRAY argument must apply that helper per element through the generator
    # — the same rule ISHFTC/BESSEL_* above already state.  Measured:
    # ``AINT(b)`` over a rank-2 array emitted ``std::trunc(f2c::array&)`` and
    # ``ERF(ra)``/``ERFC(ra)`` emitted ``std::erf(f2c::array&)``, none of
    # which has a candidate (gap_dg_PR19754_2, gap_dg_anint_1, gap_dg_erf).
    #
    # INT is the same family and the same shape: its table entry is a
    # ``static_cast``, which has no array form at all, so ``INT(array)``
    # emitted ``static_cast<f2c_i4>(arr&)`` (measured on
    # gap_dg_host_assoc_function_7's ``S_REAL_SUM_2(INT(RDA))``).
    "INT", "AINT", "ANINT", "NINT", "FLOOR", "CEILING", "ERF", "ERFC",
    # The bit-wise logical intrinsics are ELEMENTAL too (F2018 16.9.94 /
    # 16.9.96 / 16.9.103), and their ``bit_iand``/``bit_ior``/``bit_ieor``
    # helpers take scalars only — an ARRAY operand therefore expands through
    # the generator like the group above (measured:
    # gap_dg_array_constructor_24's ``ieor([...], arr)``).
    "IAND", "IOR", "IEOR",
    # LEN_TRIM / ADJUSTL / ADJUSTR are ELEMENTAL CHARACTER functions
    # (F2018 16.9.108): over an ARRAY argument each element is answered on its
    # own, which the runtime's scalar overloads already do.  Without the
    # element-wise expansion the names went to the flat table and emitted
    # ``len_trim<f2c_i4>(f2c::array<fstring<N>>&)`` / ``adjustl(arr)`` — no
    # candidate for either (measured: gap_dg_len_trim,
    # gap_dg_deferred_character_23, gap_dg_adjustl_1).
    "LEN_TRIM", "ADJUSTL", "ADJUSTR",
    # ICHAR/IACHAR (F2018 16.9.87) and CHAR/ACHAR (16.9.47) are ELEMENTAL,
    # and their runtime helpers take one CHARACTER scalar — ``ichar`` has no
    # ARRAY overload at all, and CHAR maps to a bare ``static_cast<char>``
    # which has no array form.  So an ARRAY argument applies the scalar
    # helper per element through the generator, the same rule LEN_TRIM above
    # states (measured: gap_dg_achar_4's ``iachar(transfer(string,...))``
    # emitted ``f2c::ichar<f2c_i4>(f2c::arr<char,1>&)``).
    "ICHAR", "IACHAR", "CHAR", "ACHAR",
    # AIMAG is elemental (F2018 16.9.15) and its runtime helper takes a
    # COMPLEX scalar only, so an ARRAY argument elementizes through the
    # generator (measured: gap_dg_intrinsic_pack_1,
    # ``aimag(f2c::array<f2c_c8>&)`` had no candidate).
    "AIMAG",
    # CMPLX/DCMPLX are ELEMENTAL (F2018 16.9.45) and their runtime
    # constructors take scalars only, so an array argument elementizes
    # through the generator (measured: gap_dg_inline_matmul_19's
    # ``CMPLX(a, b)`` over two rank-2 arrays had no candidate).
    "CMPLX", "DCMPLX", "COMPLEX",
    # INDEX's BACK argument is elemental in the same way: F2018 16.9.118
    # makes INDEX elemental on BACK, so ``index(s, sub, back=mask_array)`` is
    # legal and yields an integer ARRAY.  Its runtime overload set names
    # scalars only, so the array form elementizes (measured: gap_dg_index's
    # ``INDEX('DEFDEF','DEF',GDA1)`` and gap_dg_index_3).
    "INDEX",
    # SCAN / VERIFY are elemental CHARACTER functions with the same argument
    # shape INDEX has (STRING, SET [, BACK]) and the same defect: their
    # runtime overload set names SCALAR operands only, so an ARRAY STRING
    # emitted ``f2c::scan(f2c::array<fstring<10>>&, ...)`` — no candidate
    # (measured: gap_dg_scan_3, gap_dg_verify_3).  Elementizing is the
    # standard's own answer (F2018 16.9.167 / 16.9.189).
    "SCAN", "VERIFY",
    # MOD is elemental (F2018 16.9.135) and the runtime's helpers are the
    # SCALAR ``mod_int`` / ``mod_real`` / ``mod_double`` — there is no array
    # overload — so a whole-array operand must elementize through the
    # generator.  Without the entry ``MOD(scalar, array-op)`` emitted one call
    # with an ``f2c::arr`` operand: "cannot convert 'f2c::arr<float,1>' to
    # 'f2c_r4'" (measured: gfortran.dg/pr35944-1.f90's
    # ``MOD(1.1*(rda(1)-5.0), P=(rda-2.5))``).  AMOD/DMOD are the F77
    # REAL/DOUBLE spellings of the same elemental.
    #
    # MODULO is the same elemental with the same overload set (F2018 16.9.130:
    # the result has the sign of P rather than of A), and its helpers
    # ``modulo_int`` / ``modulo_real`` are likewise scalar only — checked now
    # that a case exercises it (measured: gap_dg_intrinsic_modulo_1's
    # ``modulo(ar, br)`` over two rank-1 arrays).
    "MOD", "AMOD", "DMOD", "MODULO",
})

# Union of both groups: the element-wise scalarization recursion inside the
# implied-DO expansion must handle nested calls from EITHER group
# (SQRT(ABS(d)) elementizes the inner ABS(d) to f2c::abs(d(_i))).
ELEMENTAL_INTRINSICS = ELEMENTAL_ARRAY_DIRECT | ELEMENTAL_ARRAY_IMPLIED_DO

#: The intrinsics whose argument IS the DESCRIPTOR, never the object it
#: designates.  ``ALLOCATED``/``ASSOCIATED`` ask whether the descriptor is
#: bound at all and ``PRESENT`` asks an OPTIONAL's presence; ``LOC`` yields
#: the address and ``MOVE_ALLOC`` moves the descriptor itself.  A caller that
#: rewrites a scalar descriptor actual to its POINTEE — which it must for a
#: value-taking intrinsic (F2018 16.9: the result's type comes from the
#: operand's) — has to skip these, where the descriptor is the operand.
DESCRIPTOR_ARG_INTRINSICS = frozenset({
    "ALLOCATED", "ASSOCIATED", "PRESENT", "LOC",
    "MOVE_ALLOC", "SAME_TYPE_AS", "EXTENDS_TYPE_OF",
})


# ── Fortran intrinsic → C++ runtime function mapping ──────────────
# Keys are UPPER CASE Fortran intrinsic names.
# Values are the C++ runtime function (or expression) to call.

FORTRAN_INTRINSIC_TO_C = {
    # The arithmetic IF's wrapped-difference tests (runtime/common.h).  Not a
    # Fortran intrinsic name — it is the mapping for the construct's two
    # comparisons, kept here because this table is the single place a
    # Fortran-level construct names its C++ runtime spelling.
    "ARITH_IF_NEG":  "f2c::arith_if_neg",
    "ARITH_IF_ZERO": "f2c::arith_if_zero",
    "ABS":    "f2c::abs",
    "IABS":   "f2c::abs",
    "DABS":   "std::fabs",
    "SQRT":   "std::sqrt",
    "DSQRT":  "std::sqrt",
    "CSQRT":  "f2c::csqrt",
    "CEXP":   "f2c::cexp",
    "CCOS":   "f2c::ccos",
    "CLOG":   "f2c::clog",
    "CSIN":   "f2c::csin",
    "CABS":   "f2c::abs",
    "CDABS":  "f2c::abs",
    "SIN":    "std::sin",
    "DSIN":   "std::sin",
    "COS":    "std::cos",
    "DCOS":   "std::cos",
    "TAN":    "std::tan",
    "DTAN":   "std::tan",
    "COTAN":  "f2c::cotan",
    "DCOTAN": "f2c::cotan",
    "CCOTAN": "f2c::cotan",
    "ZCOTAN": "f2c::cotan",
    "ACOS":   "std::acos",
    "ASIN":   "std::asin",
    "EXP":    "std::exp",
    "DEXP":   "std::exp",
    "LOG":    "std::log",
    "ALOG":   "std::log",
    "DLOG":   "std::log",
    "LOG10":  "std::log10",
    "ALOG10": "std::log10",
    "DLOG10": "std::log10",
    "SIGN":   "f2c::sign",
    "DSIGN":  "f2c::sign_double",
    "ISIGN":  "f2c::sign_int",
    "DIM":    "f2c::dim_real",
    "IDIM":   "f2c::dim_int",
    "DDIM":   "f2c::dim_double",
    # MERGE(tsource, fsource, mask) is elemental and generic over the SOURCE
    # arguments — its result type is theirs, not a fixed one — so one runtime
    # template serves every type, CHARACTER included.  Omitting it left MERGE
    # as an ordinary procedure call: the two CallABIClassifier passes then
    # synthesised a forward declaration per call shape and the first shape to
    # be seen won the name — the corpus's `merge("T","F",mask)` declared
    # `merge_(void*,void*,void*,void*,void*)` (three actuals plus two hidden
    # CHARACTER lengths), and the integer `merge(a, b, mask)` three lines away
    # no longer type-checked against it.
    "MERGE":  "f2c::merge",
    "MAX":    "f2c::max_double",
    "MAX0":   "f2c::max0",
    "MAX1":   "f2c::max1",
    "AMAX0":  "f2c::amax0",
    "AMAX1":  "f2c::amax1",
    "DMAX1":  "f2c::dmax1",
    "MIN":    "f2c::min_double",
    "MIN0":   "f2c::min0",
    "MIN1":   "f2c::min1",
    "AMIN0":  "f2c::amin0",
    "AMIN1":  "f2c::amin1",
    "DMIN1":  "f2c::dmin1",
    "MOD":    "f2c::mod_int",
    "MODULO": "f2c::modulo_int",
    "AMOD":   "std::fmod",
    "DMOD":   "std::fmod",
    # {w} = the file's INTEGER width, resolved by the consumer.
    "INT":    "static_cast<f2c_i{w}>",
    # LOGICAL(L [, KIND]) — F2018 16.9.121: conversion between logical
    # kinds; the result keeps L's truth value at the selected kind (default
    # LOGICAL, i.e. the INTEGER width, with no selector).  It names the
    # target LOGICAL type, which lowering constructs from L's truth value so
    # the result carries the target kind's canonical .TRUE. pattern.
    "LOGICAL": "static_cast<f2c_l{w}>",
    "IFIX":   "static_cast<f2c_i{w}>",
    "IDINT":  "static_cast<f2c_i{w}>",
    # The WIDTH-SPECIFIC conversion spellings gfortran accepts as extensions
    # (``-std=gnu``: INT2/INT4/INT8; gcc-15's gfortran.dg/int_conv_1.f90 uses
    # them).  Each names ONE conversion with a FIXED result kind, exactly like
    # IFIX/IDINT above, so the target width is the entry's own and never the
    # file's default.  Absent here the reference was classified as an unknown
    # EXTERNAL procedure and emitted ``F2C_ABI_PROC(int8)(...)`` — a symbol no
    # translation unit defines.
    "INT1":   "static_cast<f2c_i1>",
    "INT2":   "static_cast<f2c_i2>",
    "INT4":   "static_cast<f2c_i4>",
    "INT8":   "static_cast<f2c_i8>",
    "REAL":   "f2c::real",
    "FLOAT":  "static_cast<f2c_r{w}>",
    "DBLE":   "f2c::dble",
    "DREAL":  "f2c::dreal",
    "DFLOAT": "static_cast<double>",
    "CMPLX":  "f2c::cmplx_float",
    "DCMPLX": "f2c::cmplx_double",
    # COMPLEX(X [, Y]) — F2018 16.9.52, the SAME intrinsic as CMPLX above
    # under the name F2008 gave it (CMPLX is the F77 spelling; the two are
    # one generic in the standard's own index).  One mapping therefore serves
    # both, and it is written once, here.  Absent from this table the call
    # was classified as an unknown EXTERNAL procedure and emitted
    # ``F2C_ABI_PROC(complex)(...)`` → ``complex_``, a symbol nothing defines
    # (gap_dg_complex_intrinsic_1).
    "COMPLEX": "f2c::cmplx_float",
    "CONJG":  "f2c::conjg",
    "DCONJG": "f2c::dconjg",
    "AIMAG":  "f2c::aimag",
    "IMAG":   "f2c::aimag",
    "DIMAG":  "f2c::dimag",
    "AINT":   "std::trunc",
    "DINT":   "std::trunc",
    "ANINT":  "f2c::anint",
    "DNINT":  "f2c::anint",
    # NEAREST(X, S) — the representable number adjacent to X, toward S.  A
    # CALL to a runtime function, unlike gfortran, which INLINES it: the
    # emitted code needs a definition, and this is it.
    "NEAREST": "f2c::nearest",
    # NINT returns the DEFAULT integer kind, like FLOOR/CEILING/LEN: the
    # result appears nowhere in the arguments, so the caller names the width.
    "NINT":   "f2c::nint<f2c_i{w}>",
    "IDNINT": "f2c::nint<f2c_i{w}>",
    # EXPONENT(X) returns the DEFAULT integer kind — like NINT/LEN, the
    # result kind appears nowhere in the argument, so the caller names the
    # width.  The runtime body is frexp's exponent (verified equal to
    # gfortran's EXPONENT for both signs and magnitudes).
    "EXPONENT": "f2c::exponent<f2c_i{w}>",
    # LEN returns the DEFAULT integer kind — 8 bytes under -i8 — and the
    # result appears nowhere in the argument list, so the caller (which knows
    # the file's width) names it explicitly.  A 4-byte result handed to a
    # `void*` ABI callee left its high half as stack garbage.
    "LEN":    "f2c::len<f2c_i{w}>",
    "LEN_TRIM": "f2c::len_trim<f2c_i{w}>",
    "TRIM": "f2c::trim",
    "INDEX": "f2c::index<f2c_i{w}>",
    "ICHAR": "f2c::ichar<f2c_i{w}>",
    "IACHAR": "f2c::ichar<f2c_i{w}>",
    "CHAR":   "static_cast<char>",
    "ACHAR":  "static_cast<char>",
    # NEW_LINE(C) — F2018 16.9.142: the record-ending character for the
    # argument's kind.  Its result is a one-character CHARACTER, so it is also
    # in ``CHARACTER_RESULT_INTRINSICS`` (LEN=1).
    "NEW_LINE": "f2c::new_line",
    "REPEAT": "f2c::repeat",
    "LNBLNK": "f2c::lnblnk<f2c_i{w}>",
    "DACOS":  "std::acos",
    "DASIN":  "std::asin",
    "DATAN":  "std::atan",
    "DATAN2": "f2c::atan2_double",
    # FLOOR/CEILING return the DEFAULT integer kind, so the result width is
    # the file's INTEGER width — resolved by the consumer (see
    # runtime_name), which knows it; the return type appears nowhere in the
    # arguments, so it cannot be deduced.
    "FLOOR":   "f2c::floor<f2c_i{w}>",
    "CEILING": "f2c::ceiling<f2c_i{w}>",
    "AND": "f2c::bit_and<f2c_i{w}>",
    "OR": "f2c::bit_or<f2c_i{w}>",
    "XOR": "f2c::bit_xor<f2c_i{w}>",
    "NOT": "f2c::bit_not<f2c_i{w}>",
    "IAND": "f2c::bit_iand<f2c_i{w}>",
    "IOR": "f2c::bit_ior<f2c_i{w}>",
    "IEOR": "f2c::bit_ieor<f2c_i{w}>",
    "TRANSFER":    "f2c::transfer",
    # BTEST/IBCLR/IBSET result kind is I's own kind (F2018 16.9.40 /
    # 16.9.79 / 16.9.81), the same rule ISHFTC below is emitted bare for.
    # Naming the FILE's default width here narrowed an explicitly kinded I:
    # ``IBSET(0_8, 63)`` under i4 became ``ibset<f2c_i4>(f2c_i8(0), 63)``,
    # i.e. a 32-bit shift by 63 that answers 0 where gfortran sets bit 63
    # (gap_dg_pr117820).  Bare, the runtime's overload set deduces the width
    # from the value operand; the mixed-width count overloads in common.h
    # keep ``IBSET(x, 1)`` working.
    "BTEST": "f2c::btest",
    "IBCLR": "f2c::ibclr",
    "IBSET": "f2c::ibset",
    # ISHFT's result has I's kind (F2018 16.9.96), so the width is deduced
    # from the VALUE operand — the same rule ISHFTC below states, and for the
    # same reason.  Naming the file's default width here forced a 1-byte I
    # into a 32-bit shift: ``ISHFT(96_1, 2)`` answered 384 where the type
    # says -128, and ``ISHFT(-1_1, -1)`` answered 2147483647 where it is 127
    # (gap_dg_ishft_1).
    "ISHFT":       "f2c::ishft",
    # ISHFTC(I, SHIFT [, SIZE]) engages the SAME kind rule as ISHFT — result
    # kind is I's — but the `{w}` spelling above is wrong for it: `{w}` is the
    # FILE's default integer width, and an explicitly kinded I would be
    # widened to it.  ``ISHFTC(1_4, 31)`` under -i8 becomes a 64-bit rotate and
    # answers 2**31 where the source — and gfortran — say -2**31
    # (gap_dg_ishft_2, whose comparison against ``-HUGE(1_4)`` then STOPs).
    # Emitted bare, the runtime overload set deduces the result kind from the
    # value operand, which is the authority for it.
    "ISHFTC":      "f2c::ishftc",
    # MASKL(I [, KIND]) / MASKR(I [, KIND]) — the leftmost / rightmost I bits
    # of an INTEGER(KIND) result set to one (F2018 16.9.126/16.9.127).  Bare
    # for the same reason as ISHFTC: the result kind follows I's kind, and the
    # runtime resolves the width from the operand.  Absent from this table the
    # call took the external path and emitted `maskl_`, a symbol nothing
    # defines (gap_dg_maskl_1 / gap_dg_maskr_1).
    "MASKL":       "f2c::maskl",
    "MASKR":       "f2c::maskr",
    # RRSPACING(X) — the reciprocal of the relative spacing, an exact power-of-
    # two rescaling of X (see the runtime body).  The result kind is the
    # argument's, so the runtime overloads on the two real widths.
    "RRSPACING":   "f2c::rrspacing",
    # SPACING(X) — absolute spacing of model numbers near X (F2018 16.9.180).
    # Result type and kind are X's own, so no ``{w}`` placeholder: runtime
    # overloads select f2c_r4 / f2c_r8 / f2c_r16 from the operand.
    "SPACING":     "f2c::spacing",
    "SUM":         "f2c::sum",
    "PRODUCT":     "f2c::product",
    "MAXVAL":      "f2c::maxval",
    "MINVAL":      "f2c::minval",
    # REDUCE(ARRAY, OPERATION [, DIM, MASK, IDENTITY, ORDERED]) — F2018
    # 16.9.161, a general reduction (a TRANSFORMATIONAL function, not an
    # elemental one).  Without an entry the name resolved to no intrinsic at
    # all and the call was emitted as an EXTERNAL procedure ``reduce_``,
    # which nothing defines (measured: gap_dg_reduce_1/3/4 — undefined
    # reference to `reduce_').
    "REDUCE":      "f2c::reduce",
    "MAXLOC": "f2c::maxloc<f2c_i{w}>",
    # FINDLOC (F2018 16.9.76) — the same result kind convention as MAXLOC's.
    "FINDLOC": "f2c::findloc<f2c_i{w}>",
    "MINLOC": "f2c::minloc<f2c_i{w}>",
    "EXIT":        "std::exit",
    "SIZE": "f2c::size<f2c_i{w}>",
    # LBOUND / UBOUND (F2018 16.9.109 / 16.9.196): the lower / upper bound of
    # the ARRAY in dimension DIM.  Result is a DEFAULT INTEGER scalar in the
    # DIM form mapped here; like SIZE beside them the width is named by the
    # caller via ``{w}``.  The NO-DIM form is the same runtime name with an
    # arity the runtime's overloads key on — its result is an ARRAY of every
    # dimension's bound, and only the runtime knows the rank (see the
    # LBOUND/UBOUND block in src/runtime/array_intrinsics_v2.h).
    #
    # Both names were missing, so ``integer :: b(-10:10)`` with
    # ``ubound(b(:n))`` emitted ``ubound_``/``lbound_`` — a symbol nothing
    # defines (gap_dg_PR90350, gap_dg_bound_1, gap_dg_intrinsic_size_3,
    # gap_dg_ipa-sra-1).  Note the answer is the array's OWN bound, not `1`:
    # the runtime entries read the object's own bound metadata, which is
    # exactly what a non-1 lower bound (``arr(-10:10)``) makes observable.
    "LBOUND": "f2c::lbound<f2c_i{w}>",
    "LBOUND_EXPR": "f2c::lbound_expr<f2c_i{w}>",
    "UBOUND": "f2c::ubound<f2c_i{w}>",
    "STR_REL_EQ": "f2c::str_rel_eq",
    "STR_REL_NE": "f2c::str_rel_ne",
    "STR_REL_LT": "f2c::str_rel_lt",
    "STR_REL_LE": "f2c::str_rel_le",
    "STR_REL_GT": "f2c::str_rel_gt",
    "STR_REL_GE": "f2c::str_rel_ge",
    # RANK(ARRAY) — F2018 16.9.163: the number of dimensions.  A compile-time
    # constant for every representation whose rank is part of its C++ type,
    # and a descriptor-header read for an assumed-rank dummy (``x(..)``),
    # whose rank is a property of the ACTUAL.  Unmapped, the call took the
    # external path and emitted ``rank_``, a symbol nothing defines
    # (gap_dg_assumed_rank_16/17).
    "RANK": "f2c::rank",
    # IS_CONTIGUOUS(ARRAY) — F2018 16.9.96: a LOGICAL inquiry on the ARRAY
    # itself, so the result carries no kind selector and the runtime reads
    # the object's own metadata (see the entry in array_intrinsics_v2.h).
    # Unmapped, the call took the external path and emitted
    # ``is_contiguous_``, a symbol nothing defines
    # (tests/e2e_single/gap_dg_select_contiguous.f90).
    "IS_CONTIGUOUS": "f2c::is_contiguous",
    # IBITS(I, POS, LEN) — F2018 16.9.90: the sequence of LEN bits of I
    # starting at position POS.  Result kind is I's (the standard's own
    # rule for a bit intrinsic), so — like ISHFTC/SHIFTL above — the runtime
    # deduces the width from the value operand and the entry carries no
    # ``{w}``.  Unmapped it emitted ``ibits_`` (gap_dg_ibits, gap_dg_ibits_2,
    # whose check ``k == iand(j, n)`` is the standard's definition of the
    # bit-field extract).
    "IBITS": "f2c::ibits",
    "DOT_PRODUCT": "f2c::dot_product",
    "MATMUL":      "f2c::matmul",
    "TRANSPOSE":   "f2c::transpose",
    # ANY/ALL give a LOGICAL whose kind is the FILE's default (F2018
    # 16.9.13/16.9.35: "of the same kind as LOGICAL"), i.e. f2c_l4 or
    # f2c_l8 exactly as a bare LOGICAL declaration is — the same reason
    # COUNT names its INTEGER width.  A fixed f2c_l4 result made the DIM
    # form's array unconvertible to the declared f2c_l8 object under --int8
    # (measured: gap_dg_zero_sized_9 at i8_gfortran).
    "ANY":         "f2c::any<f2c_l{w}>",
    "ALL":         "f2c::all<f2c_l{w}>",
    # PARITY(MASK[,DIM]) — F2018 16.9.148: the same logical reduction as
    # ANY/ALL (same operand, same DIM selector, same result kind — the
    # operand's), folding the elements' truth values with XOR instead of
    # OR/AND.  Absent, the name took the external path and emitted
    # ``parity_``, a symbol nothing defines, so the translated file did not
    # LINK (gap_dg_parity_1).
    "PARITY":      "f2c::parity<f2c_l{w}>",
    "COUNT": "f2c::count<f2c_i{w}>",
    "CSHIFT":      "f2c::cshift",
    "EOSHIFT":     "f2c::eoshift",
    "PACK":        "f2c::pack",
    "UNPACK":      "f2c::unpack",
    "RESHAPE":     "f2c::reshape",
    # SPREAD(SOURCE, DIM, NCOPIES) — F2018 16.9.180: an array-valued
    # transform whose result is SOURCE with a dimension of extent NCOPIES
    # inserted at position DIM (also registered in ARRAY_VALUED_INTRINSICS,
    # so a whole-array assignment into it is not lowered element-wise).
    # Absent from this table the call took the external path and emitted
    # `spread_`, a symbol nothing defines (015-wannier90
    # src/postw90/get_oper.F90: `spread(spread(phase2,1,num_wann),1,num_wann)`
    # in a whole-rank-4 expression).
    #
    # NOT in ARRAY_TRANSFORM_INTRINSICS: its result rank is RANK(SOURCE)+1,
    # which none of that table's rule kinds states, and inventing a rule that
    # agreed with today's tests is the proxy its own docstring warns about.
    # An unmodelled transform's result stays untyped, which H008 exempts an
    # intrinsic call for — the same choice MATMUL and SHAPE already carry.
    "SPREAD":      "f2c::spread",
    "ADJUSTL":     "f2c::adjustl",
    "ADJUSTR":     "f2c::adjstr",
    "ATAN":        "std::atan",
    "ATAN2":       "f2c::atan2",
    "ATAND":       "f2c::atand",
    "COSD":        "f2c::cosd",
    "SIND":        "f2c::sind",
    "TAND":        "f2c::tand",
    "ASSOCIATED":  "f2c::associated",
    "ALLOCATED":   "f2c::allocated",
    "SAME_TYPE_AS": "f2c::same_type_as",
    "EXTENDS_TYPE_OF": "f2c::extends_type_of",
    # ── ISO_C_BINDING C-pointer procedures (USE, INTRINSIC :: ISO_C_BINDING) ──
    # C_LOC/C_ASSOCIATED are PROCEDURE entities of an INTRINSIC module, so a
    # unit that USEs them has no definition in the conversion set and no
    # signature anywhere in Fortran source.  Left unmapped they fell through
    # to the "no visible definition" fallback, which synthesised an extern
    # declaration from the NAME's implicit type — C_LOC/C_ASSOCIATED start
    # with `c`, so both were declared ``f2c_r4`` with the call site's arity:
    # ``start = c_loc(cstr)`` did not compile (`cannot convert 'f2c_r4' to
    # 'void*'`) and the one-argument ``c_associated(endptr)`` hit
    # "too few arguments" (gap_c_binding_proc_implicit_type).  Registering
    # them here is what makes the call an INTRINSIC one, so it lowers to
    # this runtime call instead of to a synthesised ABI-wrapped extern.  The
    # procedures live beside ``f2c_arg`` (src/runtime/common.h) because the
    # question they answer — which object the value DESIGNATES — is a C++
    # object-model question.
    "C_LOC":        "f2c::c_loc",
    "C_ASSOCIATED": "f2c::c_associated<f2c_l{w}>",
    # C_SIZEOF(X) — F2018 16.9.49: the number of BYTES of storage the
    # argument occupies (the standard's own C_SIZE_T kind, i.e. what C's
    # `sizeof` yields, which is what the runtime entry returns).  Another
    # ISO_C_BINDING PROCEDURE entity, so the same reasoning as C_LOC above
    # applies — and without the entry the name fell through to the
    # external-procedure path and emitted ``c_sizeof_``, a symbol nothing
    # defines (tests/e2e_single/gap_dg_c_sizeof_6.f90).
    "C_SIZEOF":     "f2c::c_sizeof",
    # C_F_PROCPOINTER(CFUNPTR, FPROCPTR) — F2018 16.9.47, the procedure-
    # pointer half of C_F_POINTER: associate the Fortran procedure pointer
    # FPROCPTR with the C function address CFUNPTR.  Same ISO_C_BINDING
    # PROCEDURE entity as C_LOC/C_SIZEOF above, and the same consequence of
    # a missing entry — the call fell through to the external-procedure path
    # and emitted ``c_f_procpointer_``, which no module, header or runtime
    # defines (tests/e2e_single/gap_dg_c_f_pointer_tests_3.f90).  FPROCPTR
    # is the POINTER OBJECT, so the runtime takes it by reference; see
    # BUILTIN_ARG_STRATEGY below.
    "C_F_PROCPOINTER": "f2c::c_f_procpointer",
    # NULL() — F2018 16.9.141: a DISASSOCIATED POINTER.  The standard gives
    # the result no type of its own (its type is the pointer it is used
    # with), and the transpiler has no such context at the call site, so the
    # runtime entry is a TYPELESS sentinel whose single observable effect is
    # the pointer it crosses an argument list as — the null pointer.  That
    # is the whole of NULL()'s meaning as an actual argument, and it serves
    # both shapes the corpus writes it in: an OPTIONAL dummy reads it as
    # "argument absent" (f2c::present_ is `p != nullptr`) and a POINTER dummy
    # as "disassociated".  Absent from this table the call emitted ``null_``,
    # a symbol nothing defines (gap_dg_null_4, gap_dg_optional_absent_2/12).
    "NULL":         "f2c::null_ptr",
    # C_F_POINTER(CPTR, FPTR [, SHAPE]) — F2018 16.9.46: the inverse of
    # C_LOC, associating the Fortran POINTER FPTR with the C address CPTR.
    # It is an intrinsic SUBROUTINE (it arrives through CALL, so the
    # statement side routes it through BUILTIN_ARG_STRATEGY below with
    # FPTR by reference — the runtime has to associate the pointer OBJECT).
    "C_F_POINTER":  "f2c::c_f_pointer",
    "LOC":         "f2c::loc",
    "MALLOC":      "f2c::malloc",
    "FREE":        "f2c::free",
    "TANH":        "f2c::tanh",
    "DTANH":       "f2c::tanh",
    "SINH":        "f2c::sinh",
    "COSH":        "f2c::cosh",
    "ERF":         "std::erf",
    "ERFC":        "std::erfc",
    "GAMMA":       "std::tgamma",
    "LGAMMA":      "std::lgamma",
    "LOG_GAMMA":   "std::lgamma",
    # The F77 vendor spellings of the same two functions, which gfortran
    # accepts (GAMMA/ALGAMA beside DGAMMA/DLGAMA — the D-prefixed names are
    # the DOUBLE PRECISION forms, the same type-specific pair DABS/ABS and
    # DSQRT/SQRT already are).  ``INTRINSIC :: gamma, lgamma, log_gamma`` in
    # gamma_1.f90 names them explicitly, so a program that also calls the
    # vendor spelling linked against ``dgamma_``/``algama_``/``dlgama_``.
    "DGAMMA":      "std::tgamma",
    "ALGAMA":      "std::lgamma",
    "DLGAMA":      "std::lgamma",
    # ── The rest of the F77 type-specific (D / CD / Z) spellings ───────
    #
    # The standard's own index pairs each generic name with the specific
    # names a FORTRAN 77 program spells (COS beside DCOS, ACOSH beside
    # DACOSH, and the COMPLEX/CD-/Z- triple of each complex-specific one),
    # and gfortran keeps all of them as intrinsics.  Each maps to the SAME
    # C++ helper its generic maps to: the runtime members and the std::
    # functions are overloaded on the argument type, so the specific
    # spelling states nothing the generic does not — it only picks the
    # argument's kind at the call site.
    #
    # A name absent from here is an unknown EXTERNAL procedure to the call
    # classifier (see the note above), which emits ``F2C_ABI_PROC(dacosh)``
    # — a symbol nothing defines — and, when the name is used as an ACTUAL
    # argument, takes the address of an identifier no declaration creates
    # ("'dacosh' was not declared in this scope").  Both symptoms are this
    # table's question alone (AGENTS.md rule #2), so the fix is here.
    "DACOSH":      "std::acosh",
    "DASINH":      "std::asinh",
    "DATANH":      "std::atanh",
    "DCOSH":       "f2c::cosh",
    "DSINH":       "f2c::sinh",
    # COMPLEX-typed specifics.  The C- prefixed ones name the DEFAULT
    # complex, the CD- and Z- prefixed ones the DOUBLE COMPLEX; the runtime
    # helper overloads on both, so one entry serves each pair.
    "CDCOS":       "f2c::ccos",
    "CDEXP":       "f2c::cexp",
    "CDLOG":       "f2c::clog",
    "CDSIN":       "f2c::csin",
    "CDSQRT":      "f2c::csqrt",
    "ZCOS":        "f2c::ccos",
    "ZEXP":        "f2c::cexp",
    "ZLOG":        "f2c::clog",
    "ZSIN":        "f2c::csin",
    "ZSQRT":       "f2c::csqrt",
    # ABS of a COMPLEX value under its vendor spelling (the same pair
    # CABS/CDABS above are), and the double-precision product of two
    # default reals, which needs a runtime body of its own (intrinsics.h).
    "ZABS":        "f2c::abs",
    "DPROD":       "f2c::dprod",
    # ── The remaining F2008/F2018 numeric and bit intrinsics ───────────
    #
    # A name absent from this table is an unknown EXTERNAL procedure to the
    # call classifier: it synthesises a forward declaration per call shape
    # and emits ``F2C_ABI_PROC(name)(...)``, so the program LINKS against a
    # symbol nothing defines (``hypot_``, ``erfc_scaled_``, ``fraction_``,
    # ``set_exponent_``, ``norm2_``, ``bge_``), or fails to COMPILE where
    # the synthesised arity disagrees with the call (``iall_(void*,void*,
    # void*)`` for the one-argument form).  Which names are intrinsics and
    # what they map to is this table's question alone (AGENTS.md rule #2),
    # so the fix belongs here plus a runtime body where C++ has no ready
    # helper.
    #
    # Result kind.  HYPOT/ACOSH/ASINH/ATANH/LOG_GAMMA/ERFC_SCALED/SCALE/
    # FRACTION/SET_EXPONENT are the "result type and kind are those of the
    # value operand" family (F2018 16.9), and SHIFTL/SHIFTR take I's kind —
    # so the runtime overloads deduce the width from the VALUE OPERAND and
    # the entry carries no ``{w}`` (the same reasoning ISHFTC/MASKL/
    # RRSPACING above record: ``{w}`` is the FILE's default width and would
    # wrongly widen an explicitly kinded operand).  BIT_SIZE/LEADZ/TRAILZ/
    # POPCNT are the other half: their result is the DEFAULT integer kind,
    # which appears nowhere in the argument, so the caller names the width
    # via ``{w}`` exactly as NINT/LEN/EXPONENT do.
    "HYPOT":       "std::hypot",
    # ── BESSEL_J0/J1/JN/Y0/Y1/YN (F2008 16.9.24-16.9.29) ─────────────
    #
    # The Bessel functions of the first (J) and second (Y) kind of order 0,
    # 1, N.  They are ELEMENTAL (so an array argument elementizes through
    # the ELEMENTAL_ARRAY_IMPLIED_DO group registered above) and their result
    # type and kind are the value operand's — hence no ``{w}``, exactly as
    # HYPOT above.
    #
    # The ORDER argument arrives positionally in front of the value the way
    # the standard writes it (BESSEL_JN(N, X)), and C++ spells the same pair
    # as `std::cyl_bessel_j(n, x)` — so the wrappers in intrinsics.h exist
    # only to put Fortran's argument order on the C++ one.  Unmapped, the
    # call was classified as an unknown EXTERNAL procedure and emitted
    # ``bessel_j0_``/``bessel_yn_`` — symbols nothing defines
    # (gap_dg_bessel_1, gap_dg_besxy).
    "BESSEL_J0":   "f2c::bessel_j0",
    "BESSEL_J1":   "f2c::bessel_j1",
    "BESSEL_JN":   "f2c::bessel_jn",
    "BESSEL_Y0":   "f2c::bessel_y0",
    "BESSEL_Y1":   "f2c::bessel_y1",
    "BESSEL_YN":   "f2c::bessel_yn",
    # The F77 vendor spellings of the same six, which gfortran accepts as
    # intrinsics — the same thing DGAMMA/ALGAMA/DLGAMA above are for GAMMA.
    # Measured: a program using BESJ0/BESY0/BESJN/BESYN without defining
    # them links with NO `besj0_`-style undefined symbol, and prints the same
    # values as BESSEL_J0/... to every digit.  gap_dg_besxy writes BOTH
    # spellings in the same file, so leaving these out would keep that case
    # red on a name that is the same function under its legacy spelling.
    "BESJ0":       "f2c::bessel_j0",
    "BESJ1":       "f2c::bessel_j1",
    "BESJN":       "f2c::bessel_jn",
    "BESY0":       "f2c::bessel_y0",
    "BESY1":       "f2c::bessel_y1",
    "BESYN":       "f2c::bessel_yn",
    "ACOSH":       "std::acosh",
    "ASINH":       "std::asinh",
    "ATANH":       "std::atanh",
    # ERFC_SCALED(X) = EXP(X*X)*ERFC(X) (F2018 16.9.74).  C++ has no
    # ready-made helper, so the runtime owns it (intrinsics.h).
    "ERFC_SCALED": "f2c::erfc_scaled",
    # SCALE(X, I) = X * RADIX(X)**I; FRACTION(X) is the mantissa f of
    # X = f * 2**e with 0.5 <= |f| < 1; SET_EXPONENT(X, I) is that mantissa
    # re-scaled to exponent I.  All three are exactly the std::frexp/
    # ldexp/scalbn operations, wrapped so the result keeps X's kind.
    "SCALE":        "f2c::scale",
    "FRACTION":     "f2c::fraction",
    "SET_EXPONENT": "f2c::set_exponent",
    "BIT_SIZE":     "f2c::bit_size<f2c_i{w}>",
    "LEADZ":        "f2c::leadz<f2c_i{w}>",
    "TRAILZ":       "f2c::trailz<f2c_i{w}>",
    "POPCNT":       "f2c::popcnt<f2c_i{w}>",
    # SHIFTL/SHIFTR shift I by a COUNT of any integer kind and answer I's
    # kind, so — like ISHFTC above — the runtime keys the deduction on the
    # value operand rather than on the file's width.
    "SHIFTL":       "f2c::shiftl",
    "SHIFTR":       "f2c::shiftr",
    # BGE/BGT/BLE/BLT are the comparisons of I and J as BIT SEQUENCES
    # (F2018 16.9.29-32) — i.e. an unsigned comparison of the same width,
    # NOT a signed one, which is what a signal-processing corpus's
    # ``BGE(HUGE(1_1), 128_1)`` distinguishes.
    "BGE":          "f2c::bge",
    "BGT":          "f2c::bgt",
    "BLE":          "f2c::ble",
    "BLT":          "f2c::blt",
    # NORM2/IALL/IANY/IPARITY are ARRAY REDUCTIONS, not elementals, so
    # neither element-wise route can serve them: ELEMENTAL_ARRAY_DIRECT and
    # ELEMENTAL_ARRAY_IMPLIED_DO both answer ELEMENT BY ELEMENT, and a
    # generator where the standard requires a FOLD is a wrong answer rather
    # than an absent one.  SUM/PRODUCT/MAXVAL/VAL are the precedent here —
    # one runtime call whose body owns the reduction, with an optional DIM
    # reaching it positionally (the emitted ``f2c::sum(a, 1)``) — so these
    # follow it, and the runtime supplies the rank each form needs.
    "NORM2":        "f2c::norm2",
    "IALL":         "f2c::iall",
    "IANY":         "f2c::iany",
    "IPARITY":      "f2c::iparity",
    "LGE":    "f2c::lge",
    "LGT":    "f2c::lgt",
    "LLE":    "f2c::lle",
    "LLT":    "f2c::llt",
    "SNGL":   "f2c::sngl",
    "SIZEOF": "f2c::size_of",
    # STORAGE_SIZE(A[,KIND]) — F2018 16.9.191: the number of BITS of storage
    # used by ONE element of A.  It had no entry at all, so the call fell
    # through to an external reference and did not link (measured:
    # gap_dg_shape_6, ``undefined reference to storage_size_``).
    "STORAGE_SIZE": "f2c::storage_size",
    "HUGE":   "f2c::huge",
    "TINY":   "f2c::tiny",
    "EPSILON": "f2c::epsilon",
    # The numeric MODEL inquiry functions.  A PARAMETER is normally built
    # from these, and an initializer that does not resolve drops the whole
    # PARAMETER (LAPACK's safmin/safmax = real(radix(0._wp),wp)**max(...)).
    "RADIX":       "f2c::model_radix",
    "DIGITS":      "f2c::model_digits",
    "PRECISION":   "f2c::model_precision",
    "RANGE":       "f2c::model_range",
    "MINEXPONENT": "f2c::model_minexponent",
    "MAXEXPONENT": "f2c::model_maxexponent",
    # SHAPE(ARRAY[,KIND]): the result's element width follows the selector
    # (F2018 16.9.189), so the runtime's result TYPE is the caller's choice
    # exactly as LBOUND/UBOUND's is.
    "SHAPE":  "f2c::shape<f2c_i{w}>",
    "PRESENT": "present_",
    # ── IEEE_ARITHMETIC intrinsic-module procedures (USE, INTRINSIC :: ...) ──
    "IEEE_VALUE":  "f2c::ieee_value",
    "IEEE_IS_NAN": "f2c::ieee_is_nan",
    # IEEE_IS_FINITE(X) — F2018 16.11.8: true iff X is finite.  The exact
    # counterpart of IEEE_IS_NAN above (same module, same result type), and
    # missing from this table for the same reason it was: without an entry the
    # call fell through to the external-procedure path and emitted
    # `ieee_is_finite_`, a symbol that exists nowhere — visible IN THE SAME
    # SOURCE LINE as `ieee_is_nan`, which lowered correctly
    # (016-json-fortran SRC/json_string_utilities.cpp).
    "IEEE_IS_FINITE": "f2c::ieee_is_finite",
    # ISNAN(X) — the processor's own "X is not a number" inquiry, the same
    # test IEEE_IS_NAN above performs (same argument class, same default
    # LOGICAL result), so it names the same runtime entry rather than a
    # second implementation of one predicate.  gfortran recognizes it and
    # expands it inline (a probe object references no symbol at all for it,
    # unlike an external procedure), so it belongs to this table and not to
    # the external-call path — which is where a missing entry sent it, and
    # why the emitted `isnan_` had no definition anywhere
    # (gcc-15 gfortran.dg / isnan_1.f90, nan_3.f90, nearest_3.f90).
    "ISNAN": "f2c::ieee_is_nan",
    # ISO_FORTRAN_ENV I/O-status inquiries (F2018 16.9.98/99): true iff the
    # argument IS the processor's end-of-file / end-of-record IOSTAT value.
    # The two values are ISO_FORTRAN_ENV's IOSTAT_END / IOSTAT_EOR, whose
    # single source on the C++ side is the runtime (io.h).
    "IS_IOSTAT_END": "f2c::is_iostat_end",
    "IS_IOSTAT_EOR": "f2c::is_iostat_eor",
    # ISO_FORTRAN_ENV transformational functions (F2018 16.10.2.7 / 16.10.2.6):
    # zero-argument default CHARACTER scalars of processor-dependent length.
    "COMPILER_VERSION": "f2c::compiler_version",
    "COMPILER_OPTIONS": "f2c::compiler_options",
    # MOVE_ALLOC(FROM, TO) — F2018 16.9.137, the intrinsic SUBROUTINE that
    # transfers FROM's allocation (and its bounds/type) to TO, deallocating
    # TO first if it is allocated and leaving FROM unallocated.  A subroutine
    # arrives through CALL, so the statement side routes it through
    # BUILTIN_ARG_STRATEGY below ("passthrough" hands the runtime the two
    # allocatable OBJECTS by reference).  Without the entry the call took the
    # generic external path, which passed storage instead of the objects and
    # emitted `move_alloc_`, a symbol that exists nowhere.
    "MOVE_ALLOC": "f2c::move_alloc",
    # IEEE_SUPPORT_INF/NAN are INQUIRY procedures: they ask whether the
    # processor supports that class of value.  Every target alforce emits
    # for does, so the runtime answers TRUE — which is also what gfortran
    # folds them to (measured at -O0, so not an optimisation artefact).
    # They arrive via `USE, INTRINSIC :: IEEE_ARITHMETIC`, so a plain
    # spelling emitted `ieee_support_inf_`, a symbol that exists nowhere
    # (gfortran gives module procedures MODULE-mangled names) — the link
    # failure in SRC/ieeeck.cpp.
    "IEEE_SUPPORT_INF": "f2c::ieee_support_inf",
    "IEEE_SUPPORT_NAN": "f2c::ieee_support_nan",
    "SYSTEM":  "f2c::system",
    "IARGC": "f2c::iargc<f2c_i{w}>",
    # COMMAND_ARGUMENT_COUNT() — F2018 16.9.50: the number of command-line
    # arguments, excluding the program name.  The standard spelling of the
    # IARGC extension directly above, with the same result rule (a DEFAULT
    # INTEGER, hence the ``{w}`` placeholder) and the same answer, so the
    # runtime entry delegates to iargc.  Absent from this table the call fell
    # through to the external-procedure path and emitted
    # ``F2C_ABI_PROC(command_argument_count)()`` — a symbol nothing defines
    # (015-wannier90 src/{io,w90chk2chk,w90spn2spn}.F90).
    "COMMAND_ARGUMENT_COUNT": "f2c::command_argument_count<f2c_i{w}>",
    # MVBITS(FROM, FROMPOS, LEN, TO, TOPOS) — F2018 16.9.140, an ELEMENTAL
    # intrinsic SUBROUTINE: the LEN-bit field of FROM starting at FROMPOS
    # replaces the same-width field of TO starting at TOPOS, leaving TO's
    # other bits alone.  It arrives through CALL, so the statement side routes
    # it through BUILTIN_ARG_STRATEGY below.  Without the entry the call took
    # the external path and emitted `mvbits_`, a symbol that exists nowhere
    # (012-NASTRAN-95 source/mis/ifp1.f: `IF (BIT64) CALL MVBITS (BLANK,0,32,
    # IWORD,0)`).
    "MVBITS": "f2c::mvbits",
    # SYSTEM_CLOCK([COUNT, COUNT_RATE, COUNT_MAX]) — F2018 16.9.189, an
    # intrinsic SUBROUTINE with three OPTIONAL, INTENT(OUT) INTEGER arguments.
    # It arrives through CALL, so the statement side routes it through
    # BUILTIN_ARG_STRATEGY below (INTENT(OUT) scalars go by ADDRESS, exactly
    # as itime/idate's INTENT(OUT) array does).  Without the entry the call
    # took the external path and emitted `system_clock_`, a symbol that exists
    # nowhere (015-wannier90 src/io.F90: `call system_clock(c0, rate)`).
    "SYSTEM_CLOCK": "f2c::system_clock",
    # RANDOM_SEED([SIZE, PUT, GET]) — F2018 16.9.157, an intrinsic SUBROUTINE
    # whose three arguments are OPTIONAL and mutually exclusive.  Registered
    # here and in KEYWORD_DUMMY_ORDER["RANDOM_SEED"] so zero-argument calls
    # emit ``f2c::random_seed()`` and keyword/positional calls bind SIZE, PUT,
    # and GET into the 3-slot ``f2c::random_seed(size, put, get)`` form.
    "RANDOM_SEED": "f2c::random_seed",
    "RAND":    "f2c::rand",
    "RAN":     "f2c::rand",
    "KIND":    "f2c::kind",
    # SELECTED_INT_KIND / SELECTED_REAL_KIND / SELECTED_CHAR_KIND — F2018
    # 16.9.167 / 16.9.169 / 16.9.166.  Their result is the DEFAULT INTEGER,
    # like LEN / INDEX / FLOOR / NINT: the result kind appears nowhere in the
    # argument list, so it cannot be deduced and the caller names the width.
    # Left un-named, the runtime's ``f2c_i4`` default made the value 4 bytes
    # under -i8, so an inquiry on it (``kind(selected_char_kind(""))``)
    # answered 4 where the reference answers 8 — a wrong VALUE, not a width
    # formality (measured: gap_dg_selected_char_kind_1's 11th assertion).
    "SELECTED_INT_KIND": "f2c::selected_int_kind<f2c_i{w}>",
    # SELECTED_REAL_KIND([P,R,RADIX]) / SELECTED_CHAR_KIND(NAME).  Their KEYS
    # are named arguments, and the keyword→dummy order is the same
    # association authority every other intrinsic uses.  Absent from the
    # table the reference was an unknown EXTERNAL procedure and the call site
    # emitted ``F2C_ABI_PROC(selected_real_kind)`` — a symbol nothing defines.
    "SELECTED_REAL_KIND": "f2c::selected_real_kind<f2c_i{w}>",
    "SELECTED_CHAR_KIND": "f2c::selected_char_kind<f2c_i{w}>",
    # ── I/O runtime functions ──
    "OPEN":       "f2c::open",
    "CLOSE":      "f2c::close",
    "REWIND":     "f2c::rewind",
    "BACKSPACE":  "f2c::backspace",
    "ENDFILE":    "f2c::endfile",
    "WRITE":      "f2c::write",
    "READ":       "f2c::read",
    # ── Additional intrinsics (lowered by call_hir / expr_hir) ──
    # (FREE is already mapped above, next to MALLOC — its C-runtime partner.)
    "ETIME":       "f2c::etime",
    # LTIME / GMTIME — g77 extensions `CALL LTIME(TIME, VALUES)` /
    # `CALL GMTIME(TIME, VALUES)` (gfortran intrinsic.texi).  Subroutine-only,
    # like ETIME above, so the CALL statement routes through
    # BUILTIN_ARG_STRATEGY; without an entry the reference was an unknown
    # EXTERNAL procedure and the call emitted ``F2C_ABI_PROC(ltime)``, a
    # symbol nothing defines (measured: gap_dg_ltime_gmtime_1).
    "LTIME":       "f2c::ltime",
    "GMTIME":      "f2c::gmtime",
    "DATE":        "f2c::date",
    "TIME":        "f2c::time",
    "CPU_TIME":    "f2c::cpu_time",
    "GETENV":      "f2c::getenv",
    "GET_ENVIRONMENT_VARIABLE": "f2c::get_environment_variable",
    "GET_COMMAND_ARGUMENT": "f2c::get_command_argument",
    "EXECUTE_COMMAND_LINE": "f2c::execute_command_line",
    "RANDOM_NUMBER": "f2c::random_number",
    # RANDOM_INIT(REPEATABLE, IMAGE_DISTINCT) — F2018 16.9.156.  Both dummies
    # are default LOGICAL scalars, so the runtime takes them as values like
    # every other intrinsic SUBROUTINE entry point here.  Absent from this
    # table the reference was an unknown EXTERNAL procedure and the call site
    # emitted ``F2C_ABI_PROC(random_init)`` — a symbol nothing defines
    # (gap_dg_random_init_2).
    "RANDOM_INIT": "f2c::random_init",
    # C_FUNLOC(PROC) — F2018 18.2.3.5: the C address of a procedure.  A
    # procedure has no data storage, so ``C_LOC``'s data-object overloads
    # are not candidates for it; the runtime owns the entry point.
    "C_FUNLOC": "f2c::c_funloc",
    "DATE_AND_TIME": "f2c::date_and_time",
    "ITIME":       "f2c::itime",
    "IDATE":       "f2c::idate",
    "GETARG":      "f2c::getarg",
    # ── gfortran streaming-I/O / process extensions ──
    # These are gfortran builtins, not external procedures: a probe object
    # references `_gfortran_fgetc_i4_sub` / `_gfortran_fputc_i4_sub` /
    # `_gfortran_ftell_i8_sub` / `_gfortran_unlink_i4_sub` / `_gfortran_abort`
    # / `_gfortran_mclock` for them, so the compiler knows and serves each
    # one.  Without a table entry a CALL took the external-procedure path and
    # emitted `fgetc_` / `fputc_` / `ftell_` / `unlink_` / `abort_` /
    # `mclock_` — symbols no library defines (gcc-15 gfortran.dg /
    # fgetc_1.f90, fgetc_2.f90, ftell_1.f90, ftell_2.f90, list_read_9.f90,
    # open_new.f90, pr81509_1.f90, dollar_edit_descriptor_4.f90, mclock.f90).
    #
    # The three that also name a stdio function get the `fortran_` prefix:
    # this runtime CALLS the stdio `fgetc`/`fputc`/`ftell` unqualified
    # (unit_manager.h, write.h), and an unqualified call from inside
    # ``namespace f2c`` would find the new member first.  The prefix
    # disambiguates, exactly as ``f2c::fortran_pause`` does against the C
    # ``pause``; it is not the redundant kind rule 7 forbids.
    "FGETC":       "f2c::fortran_fgetc",
    "FPUTC":       "f2c::fortran_fputc",
    "FTELL":       "f2c::fortran_ftell",
    "FSTAT":       "f2c::fortran_fstat",
    "GETCWD":      "f2c::fortran_getcwd",
    "ISATTY":      "f2c::fortran_isatty",
    "UNLINK":      "f2c::unlink",
    "ABORT":       "f2c::abort",
    "MCLOCK":      "f2c::mclock",
    "MCLOCK8":     "f2c::mclock8",
    "POW":         "f2c::pow",
    "STOP":        "f2c::stop",
    "ERROR_STOP":  "f2c::fortran_error_stop",
    "FLUSH":       "f2c::flush",
    "FORTRAN_FLUSH": "f2c::flush",
    # SCAN / VERIFY return the DEFAULT INTEGER (F2018 16.9.163 / 16.9.187),
    # like LEN / INDEX / ICHAR: the result kind appears nowhere in the
    # argument list, so it cannot be deduced and the caller names the width.
    # Left un-named, the runtime's ``f2c_i4`` default filled a 4-byte slot
    # where the caller's default INTEGER is 8 under -i8, and the comparison
    # reading it saw the high half as garbage (measured:
    # gap_dg_intrinsics_kind_argument_1's ``check(scan(...), 7)``).
    "SCAN":        "f2c::scan<f2c_i{w}>",
    "VERIFY":      "f2c::verify<f2c_i{w}>",
    # MAX/MIN with an ABSENT OPTIONAL argument (F2018 16.9.135/.168: such an
    # argument is ignored).  A distinct entry, not a variant of the type-
    # directed MAX/MIN spellings: the operand list itself changes shape — each
    # operand crosses as a (present, value) pair.
    "MAX_OPTIONAL": "f2c::max_optional",
    "MIN_OPTIONAL": "f2c::min_optional",
    "IDO":         "f2c::ido",
    "IDO_REF":     "f2c::ido_ref",
    # An implied-DO used as an array VALUE (an array-valued actual argument,
    # F2018 15.5.5.2) has to become storage before it can cross the ABI; the
    # runtime helper that does so is the expression form of
    # ``arr::operator=(implied_do)``.  Registered here beside the ido
    # construct it consumes, so lowering never spells a runtime name.
    "TO_ARRAY":    "f2c::to_array",
    # An ac-value-LIST (F2018 R770) as an array value: the same
    # materialization as TO_ARRAY above, for a list that contains an
    # ac-implied-do and therefore has no common element type for a braced
    # list.  Registered beside the two entries above for the same reason —
    # lowering never spells a runtime name.
    "AC_VALUES":   "f2c::ac_values",
    # The same list with a STATED type-spec's run-time CHARACTER length
    # (``[character(len=ii) :: cten, ctwenty]``, F2018 R770 + 7.4.4.2): the
    # declared length is an INPUT — every ac-value is converted to it — not
    # the maximum the ac-values happen to have.  Registered beside AC_VALUES
    # for the same reason: lowering never spells a runtime name.
    "AC_VALUES_LEN": "f2c::ac_values_len",
    # A whole-array PART REFERENCE (``a%c`` where ``a`` is an array of
    # derived type, F2018 9.7.2) denotes an ARRAY of the component; the
    # runtime helper that view is built with.  Registered here beside the
    # ido construct for the same reason: lowering never spells a runtime
    # name (see part_ref.h for the two halves of the Fortran meaning it
    # carries — a value on the right, a section of the base on the left).
    "PART_REF":    "f2c::part_ref",
    # The ADDRESS a ``DEFERRED`` type-bound binding's reference reaches
    # (F2018 R446 with 15.5.2.4): the binding names an interface, so which
    # procedure implements it is a property of the OBJECT's dynamic type.
    # The runtime walks the type's own binding table (published beside the
    # struct by the emitter, and through its EXTENDS chain), so the call
    # site passes the object and the binding NAME the source wrote.
    "POLY_BINDING_ADDR": "f2c::poly_binding_addr",
    # A GROUP of part references over ONE array base, for a construct that
    # must visit a derived-type array's components ELEMENT-major (F2018
    # 12.6.4.8 — an I/O list item of derived-type array type contributes
    # each element's components, in element order).  One ``part_ref`` per
    # component walks the array once per component, which is
    # component-major; see ``part_ref_rows`` in part_ref.h.
    "PART_REF_ROWS": "f2c::part_ref_rows_of",
    # The default ASSOCIATION of a deferred-length CHARACTER POINTER, as a
    # value: a module variable's declaration is a static definition, where
    # the association statement (``bind_to``) cannot appear, so it
    # initializes from this helper (F2018 R742 — the initializer names the
    # target).  See char_assoc in fortran_string.h.
    "CHAR_ASSOC":  "f2c::char_assoc",
    # The VALUE of a parenthesized actual argument — ``call p((x))`` passes
    # x's value, not the variable (F2018 9.4.2).  See common.h's value_of.
    "VALUE_OF":    "f2c::value_of",
    # The runtime's non-owning POINTER-array wrappers (a POINTER dummy bound
    # to an array actual, and the section binder of a pointer assignment).
    "PTR_ARRAY_VIEW": "f2c::ptr_array_view",
    "PTR_ARRAY_BIND_SECTION": "f2c::ptr_array_bind_section",
    # A POINTER association handed to a dummy that binds its ELEMENTS (an
    # assumed-size or explicit-shape array): the elements in array element
    # order, through the association's own storage when it is contiguous and
    # a dense copy when it is not (F2018 15.5.5.2 — a non-simply-contiguous
    # actual is associated through a temporary, and a pointer's contiguous-
    # ness is a run-time fact).
    "PTR_ARRAY_ACTUAL_ELEMS": "f2c::pointer_actual_elems",
    # The same statement where the section is a DESIGNATOR rather than a
    # value: ``p => a(lo:hi:st)`` associates with the SECTION, not with the
    # dense temporary its value form materializes (F2018 9.7.1 R927).
    "PTR_ARRAY_BIND_SEC_DESIGNATOR": "f2c::ptr_array_bind_sec_designator",
    # A POLYMORPHIC array pointer bound to a SECTION (``class(t), pointer ::
    # cp(:); cp => ct(4::3)``): the association keeps the section's STEP, the
    # fact IS_CONTIGUOUS reads (F2018 9.7.1 R927).
    "POLY_BIND_PTR_SECTION": "f2c::poly_bind_ptr_section",
    "SEC_ELIDED": "f2c::sec_elided",
    # The same association where the target is the WHOLE array (``p => a``
    # spelled ``p => a(:,:)``): the section denotes every element, its
    # storage IS the array's, and a section's lower bounds are 1 (F2018
    # 9.7.1.1).
    "PTR_ARRAY_BIND_WHOLE": "f2c::ptr_array_bind_whole",
    # The same association where the TARGET is a section of another POINTER
    # (``tp => tt(4:ubound(tt,1):3)``).  A separate entry point because a
    # section of a pointer has no storage of its own to hand over: the
    # association must be stated as a designator (start + composed step), and
    # the value spelling the section accessor produces would be a
    # materialized temporary a pointer may not designate.
    "PTR_ARRAY_BIND_PTR_SECTION": "f2c::ptr_array_bind_ptr_section",
    "VECTOR_SUBSCRIPT": "f2c::vector_subscript",
    # A ``CLASS(*)`` POINTER association whose target is an ARRAY.  The
    # array descriptor's own free function, beside the scalar
    # ``poly::bind_ptr`` member: an array target's shape travels with the
    # association, so the operation cannot be a member of the scalar
    # descriptor.  Registered here so lowering never spells a runtime name.
    "POLY_BIND_PTR": "f2c::poly_bind_ptr",
    # A subscript TRIPLET used as one selector of a vector subscript
    # (``a([2,3], :)``): the mixed gather takes a list of POSITIONS per
    # dimension, and a range is a run of them.
    "INDEX_RANGE": "f2c::index_range",
    "VECTOR_SUBSCRIPT_REF": "f2c::vector_subscript_ref",
    "VECTOR_SUBSCRIPT_AT": "f2c::vector_subscript_at",
    "RAW_ARRAY_SLICE": "f2c::raw_array_slice",
    "RAW_ARRAY_SLICE_WRITE": "f2c::raw_array_slice_write",
    # A substring of a CHARACTER VALUE rather than of a designator
    # (``'abcdef'(i:i)``, ``(a//b)(1:3)``, ``f(x)(2:)`` — F2018 9.4.2).  The
    # result is a new CHARACTER value, so the lowering emits these helpers
    # beside the section machinery they mirror; registered here for the same
    # reason as the two above: lowering never spells a runtime name.
    # Space-padded CHARACTER comparison (F2018 10.1.5.2.1).  A substring and
    # an intrinsic result are both VALUES, and std::string's operators do not
    # pad the shorter one, so lowering emits these instead (measured:
    # gap_dg_associate_27's `c(1)(:n) .ne. trim(x%text(1))`).
    "STR_EQ": "f2c::str_eq",
    "STR_NE": "f2c::str_ne",
    "STR_LT": "f2c::str_lt",
    "STR_LE": "f2c::str_le",
    "STR_GT": "f2c::str_gt",
    "STR_GE": "f2c::str_ge",
    "SUBSTRING_VALUE": "f2c::substring_value",
    "SUBSTRING_FROM_VALUE": "f2c::substring_from_value",
    "CHAR_VALUE": "f2c::char_value",
    # A substring designator whose base is an ARRAY SECTION (F2018 R918 /
    # 9.4.2): the range applies to every selected element, so the result is
    # an array.  Registered here beside the value-substring helpers it
    # mirrors for the same reason: lowering never spells a runtime name.
    "ELEM_SUBSTR": "f2c::elem_substr",
    "ELEM_SUBSTR_FROM": "f2c::elem_substr_from",
    "ELEM_SUBSTR_RANKED": "f2c::elem_substr_ranked",
    "ELEM_SUBSTR_FROM_RANKED": "f2c::elem_substr_from_ranked",
    "ELEM_SUBSTR_WRITE": "f2c::elem_substr_write",
    "ELEM_SUBSTR_WRITE_FLAT": "f2c::elem_substr_write_flat",
    "ELEM_SUBSTR_VIEW": "f2c::elem_substr_view",
    # ── I/O helper names (used by emitter, not direct intrinsic mapping) ──
    "_WRITE_NAMELIST": "f2c::write_namelist",
    "_READ_NAMELIST":  "f2c::read_namelist",
    # A NAMELIST group transferred through an INTERNAL file (F2018 12.6.2.2):
    # the same group text the external form writes, but the RECORD(s) land in
    # a CHARACTER variable — one record for a scalar, one per element for a
    # CHARACTER array — so the builder needs the target, not a unit number.
    "_WRITE_NAMELIST_INTERNAL": "f2c::write_namelist_internal",
    "_READ_NAMELIST_INTERNAL":  "f2c::read_namelist_internal",
    # An ARRAY of a derived type as ONE namelist object: the array plus one
    # named accessor per leaf component, so the CONTAINER enumerates the
    # elements (its shape is its own fact) while the component names — the
    # declaration's fact — stay in the lowering.  See ``nml_derived_rows``
    # in runtime/namelist.h.
    "NML_ROWS":      "f2c::nml_rows",
    "NML_MEMBER_OF": "f2c::nml_member_of",
    # A defined-I/O transfer of an INTERNAL file (F2018 12.6.4.8): the
    # procedure's own writes go to the runtime's internal unit, and these
    # two calls install / retire the frame that receives them and stores
    # the result in the parent's CHARACTER object.
    # The object a NON-descriptor dummy associates with, for an actual that
    # IS a pointer/allocatable descriptor (F2018 15.5.2.4) — the same
    # adapter the call path uses.
    "_TARGET_OBJECT":    "f2c::target_object",
    # The unit number a defined-I/O procedure is handed for an INTERNAL
    # file (see runtime/unit_manager.h): the runtime's own convention, so
    # the call site states it by name.
    "_INTERNAL_UNIT_NUMBER": "f2c::internal_unit_number",
    # IOLENGTH= of an item whose extent is a run-time value (F2018 R1216):
    # the runtime walks the item's own shape (see runtime/write.h).
    "_IO_ITEM_LENGTH":   "f2c::io_item_length",
    # A defined-I/O call that CONTINUES a list-directed record: writes the
    # value separator and leaves the record open, so the next piece of the
    # same statement appends to it (F2018 12.6.4.8.2 applies each item's
    # transfer where it stands).
    "_LISTDIRECTED_CONTINUE": "f2c::listdirected_continue",
    # The companion: end a record a run of defined-I/O items left open.  Which
    # element is the last is a run-time fact, so the call sites cannot state
    # it and the loop closes the record itself.
    "_LISTDIRECTED_END": "f2c::listdirected_end",
    "_DEFINED_IO_BEGIN": "f2c::internal_io_begin",
    "_DEFINED_IO_END":   "f2c::internal_io_end",
    "_SPRINTF":        "f2c::sprintf",
    "_SSCANF":        "f2c::sscanf",
    # An internal file that is a CHARACTER ARRAY: its records are its
    # elements (F2018 12.6.2.2), so the formatted record stream is spread
    # across them instead of being written into one object.
    "_SPRINTF_ARRAY":  "f2c::sprintf_array",
    "_SSCANF_ARRAY":   "f2c::sscanf_array",
    "_INQUIRE_FILE":   "f2c::inquire_file",
    "_INQUIRE":        "f2c::inquire",
    # PROGRAM entry helper: the weak `main` forwarding to MAIN__ stages
    # command-line arguments via this runtime hook (IARGC/GETARG observe
    # them).  Not a Fortran intrinsic — emitted by the PROGRAM lowering.
    "_INIT_COMMAND_ARGS": "f2c::init_command_args",
}

# ── Type-directed intrinsics ──────────────────────────────────────
# A few intrinsics are GENERIC in Fortran: the result type follows the
# arguments, so a single name->name entry cannot be right for every call.
#
# ``MAX``/``MIN`` are the live case.  The flat table maps them to the r8
# helper, so an INTEGER ``MAX(i, j)`` became ``f2c::max_double(i, j)`` and
# list-directed output printed ``7.0000000000000000`` where gfortran prints
# ``7`` (round-25 audit, F2).  ``expr_hir`` already documented the intended
# rule — "resolve to the double-returning runtime functions when any argument
# is double" — but the flat table cannot express the qualifier.
#
# Keyed by (intrinsic name, the operand's element type CLASS), where the class
# is ``int`` / ``real`` / ``double`` / ``complex``.  The explicit-kind forms
# (MAX0/MAX1/AMAX0/AMAX1/DMAX1 and the MIN family) are NOT here: their Fortran
# definition already fixes the result type, so the flat table is correct for
# them and they must not be re-routed.
TYPE_DIRECTED_INTRINSICS = {
    "MAX": {"int": "f2c::max_int",
            "f2c_r4": "f2c::max_real", "f2c_r8": "f2c::max_double",
            "f2c_r16": "f2c::max_double",
            # CHARACTER: the operands' common length, chosen by the collating
            # sequence (F2018 10.1.5.2.1).  The numeric helpers take doubles
            # and a CHARACTER has no such conversion — measured before this
            # entry: ``MAX("a", "b")`` emitted ``f2c::max_double("a","b")``
            # (gap_dg_intrinsic_9).
            "char": "f2c::max_str"},
    "MIN": {"int": "f2c::min_int",
            "f2c_r4": "f2c::min_real", "f2c_r8": "f2c::min_double",
            "f2c_r16": "f2c::min_double",
            "char": "f2c::min_str"},
    # MOD and MODULO are generic too (F2018 16.9.117 / 16.9.130): the result
    # kind is the ARGUMENTS', and for a REAL pair it is a remainder over
    # ``fmod``, never an integer division.  The flat table names only the
    # integer helpers (its default for an untyped operand), so a REAL call
    # was emitted as ``f2c::mod_int(4.f, 2.f)`` and was AMBIGUOUS between the
    # two exact-width integer overloads (measured: gap_dg_mod_sign0_1,
    # gap_dg_mod_large_1, gap_dg_simplify_modulo).  The integer key maps to
    # the SAME helper the flat entry names, so an integer call is unchanged.
    "MOD": {"int": "f2c::mod_int",
            "f2c_r4": "f2c::mod_real", "f2c_r8": "f2c::mod_double",
            "f2c_r16": "f2c::mod_double"},
    "MODULO": {"int": "f2c::modulo_int",
               "f2c_r4": "f2c::modulo_real", "f2c_r8": "f2c::modulo_double",
               "f2c_r16": "f2c::modulo_double"},
    # SQRT is generic (F2018 16.9.185): the result kind is the ARGUMENT's,
    # and a COMPLEX argument takes the complex square root.  The flat table
    # maps SQRT to `std::sqrt`, which is only correct for a REAL — `f2c_c8`
    # is `struct { f2c_r4 r, i; }`, NOT `std::complex`, so `std::sqrt` of one
    # resolves to the arithmetic overload and takes the square root of each
    # COMPONENT: `std::sqrt((-1,1))` gave (nan, ...) instead of (0.786,1.272).
    # In `clahqr`'s Wilkinson shift (`U = SQRT(H(I-1,I))*SQRT(H(I,I-1))`,
    # clahqr.f:408) that made U NaN on the first iteration, so the complex
    # QR iteration never converged (`info=2`) and `ced`/`csep` hung.  The
    # complex helper already exists as `f2c::csqrt` and CSQRT already used it.
    "SQRT": {"f2c_r4": "std::sqrt", "f2c_r8": "std::sqrt",
             "f2c_r16": "std::sqrt",
             "f2c_c8": "f2c::csqrt", "f2c_c16": "f2c::csqrt",
             "f2c_c32": "f2c::csqrt"},
    # The inverse (hyperbolic) trigonometrics are generic in the same way as
    # SQRT, for the same reason and with the same trap: ``f2c_c8`` is
    # ``struct { f2c_r4 r, i; }`` and carries an implicit conversion to
    # ``f2c_r4`` (common.h ``operator f2c_r4()``), so a flat entry reaching
    # ``std::asin``/``std::acosh`` on a COMPLEX argument does not fail to
    # compile — it silently answers the REAL-part result through that
    # conversion.  ``asin((1,2))`` must be ``(0.427079,1.119770)`` and the
    # flat spelling gives ``asin(1) = 1.570796``.  A real operand has no key
    # here and keeps the flat ``std::`` entry, which is correct for it.
    "ASIN":  {"f2c_c8": "f2c::casin", "f2c_c16": "f2c::casin",
              "f2c_c32": "f2c::casin"},
    "ACOS":  {"f2c_c8": "f2c::cacos", "f2c_c16": "f2c::cacos",
              "f2c_c32": "f2c::cacos"},
    "ATAN":  {"f2c_c8": "f2c::catan", "f2c_c16": "f2c::catan",
              "f2c_c32": "f2c::catan"},
    "ASINH": {"f2c_c8": "f2c::casinh", "f2c_c16": "f2c::casinh",
              "f2c_c32": "f2c::casinh"},
    "ACOSH": {"f2c_c8": "f2c::cacosh", "f2c_c16": "f2c::cacosh",
              "f2c_c32": "f2c::cacosh"},
    "ATANH": {"f2c_c8": "f2c::catanh", "f2c_c16": "f2c::catanh",
              "f2c_c32": "f2c::catanh"},
    # The remaining element-wise math generics are generic in exactly the
    # same way (F2018 16.9.189 SIN, 16.9.37 COS, 16.9.193 TAN, 16.9.77 EXP,
    # 16.9.109 LOG), and for exactly the same reason: the flat table names the
    # C standard's REAL helper, and ``f2c_c8``'s implicit ``operator f2c_r4``
    # makes ``std::tan(complex)`` COMPILE and answer the real part.  Measured
    # on gap_dg_complex_intrinsic_3: ``tan((1,1))`` was emitted as
    # ``std::tan`` and returned tan(1) = 1.557408 instead of (0.271753,
    # 1.083923).  A real operand has no key here and keeps the flat entry,
    # which is correct for it.  ``LOG((-1,0))`` likewise gave ``log(-1) =
    # NaN`` where the complex logarithm is ``(0, pi)`` — gap_dg_associate_65's
    # selector.  The complex helpers are the same ``std::complex`` wrappers
    # ccos/cexp/csqrt use.  SINH/COSH/TANH need no entry: ``f2c::sinh``/
    # ``cosh``/``tanh`` already carry complex overloads.
    "EXP":   {"f2c_c8": "f2c::cexp", "f2c_c16": "f2c::cexp",
              "f2c_c32": "f2c::cexp"},
    "LOG":   {"f2c_c8": "f2c::clog", "f2c_c16": "f2c::clog",
              "f2c_c32": "f2c::clog"},
    "LOG10": {"f2c_c8": "f2c::clog10", "f2c_c16": "f2c::clog10"},
    "SIN":   {"f2c_c8": "f2c::csin", "f2c_c16": "f2c::csin",
              "f2c_c32": "f2c::csin"},
    "COS":   {"f2c_c8": "f2c::ccos", "f2c_c16": "f2c::ccos",
              "f2c_c32": "f2c::ccos"},
    "TAN":   {"f2c_c8": "f2c::ctan", "f2c_c16": "f2c::ctan",
              "f2c_c32": "f2c::ctan"},
    # MATMUL's element operations follow the operand's TYPE, and for LOGICAL
    # they are ``.AND.``/``.OR.`` rather than ``*``/``+`` (F2018 16.9.127) —
    # operations an INTEGER*1/2 array cannot express, because LOGICAL*1,
    # LOGICAL*2 and LOGICAL*16 ARE the corresponding INTEGER C++ types.  The
    # runtime kernel therefore takes the answer as a template argument, and
    # the FORTRAN declaration — which the lowering knows and the C++ type does
    # not — states it.  No numeric key here: those keep the flat entry.
    "MATMUL": {"logical": "f2c::matmul_logical"},
}

# The subset above whose result type is a pure function of its ARGUMENTS'
# types — the generic reductions, where Fortran says the result type and kind
# are those of the argument with the greatest type and kind (F2018 16.9.116).
# ``ExprTypeResolutionPass`` needs exactly this set to type the CALL node, so
# that a nested reduction's type is readable by its enclosing reduction.
#
# NOT derived from TYPE_DIRECTED_INTRINSICS as a whole: that table also carries
# element-wise generics like SQRT, whose result kind is its (single) argument's
# kind rather than a PROMOTION over the argument list.  Typing SQRT as a
# reduction would fold `_promote` over one argument — harmless today, but it
# would also let a multi-argument call type as a reduction, and the two rules
# are genuinely different statements about Fortran.  What IS asserted is the
# containment that actually matters — every reduction must be type-directed,
# or the pass would look up a name the dispatch table does not have; the
# element-wise generics may legally sit outside the reduction subset.  See
# tests/unit/test_nested_integer_reduction_keeps_kind.py.
REDUCTION_TYPE_INTRINSICS = frozenset({"MAX", "MIN"})

#: The intrinsics a CONSTANT fold may apply ELEMENT BY ELEMENT to array
#: operands (``param_expr``: a named constant's declaration IS its value,
#: F2018 19.3.1, so ``integer, parameter :: c(10) = ishftc(3, b, 5)`` with a
#: constant ``b`` has ten values).
#:
#: The two LOWERING groups (``ELEMENTAL_ARRAY_DIRECT`` /
#: ``ELEMENTAL_ARRAY_IMPLIED_DO``) plus MIN/MAX, which the lowering never
#: needed there because the runtime answers whole-array overloads
#: (``f2c::max_int(arr, arr)``).  A constant fold has no runtime object to
#: call — the constructor it renders is an element LIST — so an elemental
#: intrinsic over array operands is the element-wise application and nothing
#: else (F2018 16.9.134/16.9.156: MIN/MAX over an ARRAY argument).  They stay
#: out of the lowering groups on purpose: adding them there would replace
#: working whole-array runtime calls.
#:
#: MERGE belongs here for the same reason as MIN/MAX, and its absence was a
#: MEASURED build failure rather than a latent one: 16.9.129 makes MERGE
#: elemental, so ``integer, parameter :: a(3) = MERGE(array, 0, .TRUE.)`` is
#: three values.  Without this membership the call was not known to be
#: array-valued, the whole call stayed one brace-list entry, and the emitted
#: declaration was ``{f2c::merge({1,2,3}, 0, true)}`` — a braced-init-list is
#: not an expression, so no overload could match
#: (gap_dg_merge_init_expr).  Its runtime spelling resolves per element
#: through the ordinary table (``f2c::merge``), which is what the fold emits.
CONSTANT_ELEMENTAL_INTRINSICS = (ELEMENTAL_INTRINSICS | REDUCTION_TYPE_INTRINSICS
                                 | frozenset({"MERGE"}))

# The element-wise numeric generics whose result type and kind are those of
# their VALUE operand (F2018 16.9) — the same family the dispatch table's
# HYPOT entry records in prose.  Folding ``_promote`` over all arguments is
# the standard's rule for every member: each one's other arguments are an
# ORDER or a count of DEFAULT integer kind, which never dominates a REAL or
# COMPLEX value.  Kept apart from ``REDUCTION_TYPE_INTRINSICS`` for the
# reason stated there (the two rules are different statements), but the
# consumer is the same: a reference written as another call's ACTUAL needs a
# type before a generic interface can select a specific.
OPERAND_TYPE_INTRINSICS = frozenset({
    "HYPOT", "ACOSH", "ASINH", "ATANH", "LOG_GAMMA", "ERFC_SCALED",
    "SCALE", "FRACTION", "SET_EXPONENT", "SPACING",
    "BESSEL_J0", "BESSEL_J1", "BESSEL_JN", "BESSEL_Y0", "BESSEL_Y1",
    "BESSEL_YN",
    # The element-wise math generics (F2018 16.9): each result is the value
    # operand's type and kind.  ATAN2's two operands are required to have the
    # same type, so folding ``_promote`` over them is the standard's answer
    # rather than a choice between them.
    "SQRT", "SIN", "COS", "TAN", "COTAN", "ASIN", "ACOS", "ATAN", "ATAN2",
    "SINH", "COSH", "TANH", "EXP", "LOG", "LOG10",
    # MOD/MODULO: "the value of the result is ...; the type and kind type
    # parameter are those of the arguments" (F2018 16.9.117 / 16.9.130) — the
    # same rule as the math generics above, and their TYPE_DIRECTED_INTRINSICS
    # entry already dispatches on the ARGUMENTS' type.  Without the type a
    # call written as another call's argument — ``COS(2*PI*MOD(i*k,N)/N)``
    # inside an ac-implied-do — left the enclosing constructor untyped, so
    # the array it denotes could not be materialized (gap_dg_function_optimize_11).
    "MOD", "MODULO",
})

# Type-CONVERSION intrinsics whose result type is fixed by the call's KIND
# selector: ``INT(x[,kind])`` is an integer of that kind and ``REAL(x[,kind])``
# a real of that kind (F2018 16.9.100 / 16.9.161).  Unlike the reductions
# above, the result does NOT come from the argument — it is the selector's
# alone (the family is the intrinsic's identity), and without a selector the
# family's DEFAULT width applies.  The selector may be positional or the
# keyword form ``INT(x, KIND=8)``.
#
# ``ExprTypeResolutionPass`` needs the answer because a GENERIC type-bound
# reference is resolved by the ACTUALS' types (select_generic_target), and a
# conversion is the only source of that type for a reference written
# ``real(val, RK)`` — 016's ``json%update(p, to_unicode(path), real(val,RK),
# found)``.  The rest of an intrinsic's result type stays in the runtime
# domain; this table is only for the conversions whose type the standard
# fixes from a constant selector.
TYPE_CONVERSION_INTRINSICS = {
    "INT": "INTEGER",
    "REAL": "REAL",
    "DBLE": "REAL",
    # CMPLX(x[, y[, kind]]) — F2018 16.9.45: a COMPLEX result whose kind is
    # the selector's, or (with none written) the arguments'.
    "CMPLX": "COMPLEX",
}

# The C++ component widths the lowering's conversion cast needs to name.
# Keyed by the runtime complex type, whose NAME carries the complex size, not
# the component width (COMPLEX*16 = f2c_c16 = two 8-byte reals) — so the map
# is spelled out here rather than derived by halving the rendered name.
_COMPLEX_COMPONENT_WIDTH = {"f2c_c8": 4, "f2c_c16": 8, "f2c_c32": 16}

# The COMPLEX-PART designators (F2018 R917 ``%RE`` / ``%IM``) and the C++
# struct FIELDS the runtime COMPLEX types store those parts in
# (``runtime/common.h``: ``struct f2c_c8 { f2c_r4 r, i; }``).  A Fortran
# complex has no ``re``/``im`` member of its own — the designator is a
# LANGUAGE spelling of a component the runtime names differently, so the
# mapping is stated once here, where the complex type's layout is already
# described, rather than in each consumer.
COMPLEX_PART_FIELDS = {"re": "r", "im": "i"}


def complex_part_type(complex_name: str) -> Optional[tuple]:
    """``(cpp_type_name, width)`` of a COMPLEX-part designator's result.

    ``%RE`` / ``%IM`` of a COMPLEX are its components, so the result is a REAL
    of the COMPLEX's kind (F2018 6.2.6): the same width
    ``_COMPLEX_COMPONENT_WIDTH`` records, named as the runtime's REAL type.
    ``None`` for a type that is not a runtime COMPLEX.
    """
    w = _COMPLEX_COMPONENT_WIDTH.get(complex_name)
    return None if w is None else (f"f2c_r{w}", w)


def complex_type_name(component_width: int) -> str:
    """The runtime COMPLEX type whose COMPONENT is *component_width* bytes.

    The inverse of ``_COMPLEX_COMPONENT_WIDTH``, defined next to it so the two
    cannot drift.  Needed wherever a complex is CONSTRUCTED from a result kind
    rather than read off an operand — arithmetic promotion is the case that
    matters: ``complex ⊕ real`` yields a complex whose component takes the
    real operand's kind (gfortran: KIND(c4/r8)=8, KIND(c8/r4)=8), so the
    result must be rebuilt as a complex of that width rather than handed back
    as the real operand's type.

    Falls back to ``f2c_c8`` for an unknown width: a caller that has a numeric
    kind in hand always has one of the three, and a wrong-but-valid type is
    better than an unnameable one.
    """
    for _name, _w in _COMPLEX_COMPONENT_WIDTH.items():
        if _w == component_width:
            return _name
    return "f2c_c8"


def conversion_cast_width(fortran_name: str, operand_cpp_name: "Optional[str]",
                          real_width: int) -> "Optional[int]":
    """Target width of a kind-less conversion intrinsic, or None.

    ``REAL``/``FLOAT`` convert to the OPERAND's kind by default (F2018
    16.9.163): a COMPLEX takes its COMPONENT kind, every other numeric type the
    kind set by ``-r4``/``-r8`` (``real_width``).  The runtime overloads cannot
    express that — ``f2c::real(f2c_r8)`` returns ``f2c_r8``, so a caller whose
    dummy is declared ``REAL`` read 8 bytes where it wanted 4 and printed
    0.0000 where gfortran printed 1.5000 — so the lowering emits a
    width-explicit cast instead.

    None means "the runtime overload is already right": a same-width operand,
    a type this table does not model, and every conversion whose result kind
    is fixed regardless of the operand (``DBLE``/``SNGL``, whose overloads
    already select the width the standard requires).
    """
    name = (fortran_name or "").upper()
    if name not in ("REAL", "FLOAT"):
        return None
    key = (operand_cpp_name or "").lower()
    component = _COMPLEX_COMPONENT_WIDTH.get(key)
    if component is not None:
        return component
    if key == f"f2c_r{real_width}":
        return None
    if key.startswith("f2c_") or key == "int":
        return real_width
    return None


def type_directed_runtime_name(fortran_name: str,
                               type_key: str) -> str | None:
    """Runtime name for a GENERIC intrinsic given its operands' type key.

    *type_key* is the operand's C++ fundamental type name (``f2c_i4``,
    ``f2c_r4``, ...) for a numeric operand, or the literal ``"int"`` for the
    INTEGER class — its kinds (``f2c_i1/i2/i4/i8/i16``) all share one helper,
    so the table keys the class once instead of listing every width.

    Returns ``None`` when the intrinsic is not type-directed, or when the key
    is one this table does not cover — the caller then falls back to the flat
    table, so an unmodelled case keeps its existing behaviour rather than
    silently picking a wrong helper.

    COMPLEX keys are covered only where the table has a complex entry (SQRT
    → ``f2c::csqrt``).  The runtime deliberately has no complex MAX/MIN —
    gfortran rejects those on complex operands — so there is no correct
    answer to fall back to for them, and an absent key keeps the existing
    behaviour rather than guessing.
    """
    return TYPE_DIRECTED_INTRINSICS.get(fortran_name.upper(), {}).get(type_key)


def logical_operand_type_key(cpp_types: Any) -> str | None:
    """The ``"logical"`` key when EVERY typed operand is LOGICAL, else None.

    LOGICAL is not a NUMERIC class, so ``dominant_type_key`` deliberately does
    not rank it (it answers *which numeric class dominates*).  It is still a
    class the dispatch table needs, because one intrinsic's definition differs
    by it — MATMUL uses ``.AND.``/``.OR.`` for LOGICAL and ``*``/``+`` for
    everything else (F2018 16.9.127).

    The answer comes from the CppType's recorded NAME, never from the storage
    type: LOGICAL*1 IS ``int8_t`` (``f2c_l1`` is an alias of ``f2c_i1``), so
    the runtime cannot recover logical-ness from the value, and only the
    declaration — which the HIR carries as the name — knows it.

    ``None`` unless at least one operand carries a usable type AND all of them
    are LOGICAL: a call mixing LOGICAL with anything else is not conforming
    (F2018 16.9.127 requires both operands of the same type), so guessing is
    never better than keeping the flat entry.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType, is_logical_cpp_type

    saw = False
    for _t in cpp_types:
        if isinstance(_t, CppArrayType):
            _t = _t.element_type
        if _t is None:
            continue
        if not is_logical_cpp_type(_t):
            # A NUMERIC or CHARACTER operand makes this not a LOGICAL call;
            # an operand of no class at all (a FUNCTION result, a
            # constructor) carries no information either way and is skipped.
            if type_key_of_cpp_type(_t) is not None:
                return None
            continue
        saw = True
    return "logical" if saw else None


def type_key_of_cpp_type(cpp_type: Any) -> str | None:
    """The TYPE_DIRECTED_INTRINSICS key for a single C++ operand type, or None.

    The single place that maps ONE operand's declared type to that table's
    key, so every consumer agrees on the vocabulary.  Its consumer is
    ``dominant_type_key`` (the multi-operand chooser); a caller that already
    knows the operand is INTEGER — the dimension-bound renderer, where a
    Fortran dimension bound is integer by construction — asks
    ``type_directed_runtime_name(name, "int")`` directly rather than dressing
    that fact up as a type query.

    Integer widths share one helper, so they key as "int"; a real keys on its
    exact type name, which is what lets the TABLE decide which widths share a
    helper instead of every caller comparing type names (Invariant 1).  A complex
    keys on its own runtime name (``f2c_c8``/``f2c_c16``/``f2c_c32``), which is
    what lets SQRT pick the complex square root; the table decides which
    intrinsics actually have a complex entry.
    """
    from alforce.cpp_ir.cpp_types import (CppArrayType, CppFundamentalType,
                                      is_complex_cpp_type, is_integer_cpp_type,
                                      is_float_cpp_type)
    _t = cpp_type
    if isinstance(_t, CppArrayType):
        _t = _t.element_type
    from alforce.cpp_ir.cpp_types import CppStringType
    if isinstance(_t, CppStringType):
        # CHARACTER is generic too (F2018 16.9.135/16.9.168: MAX/MIN are
        # generic over their arguments' type), and it ranks above the numeric
        # classes for the same reason COMPLEX does — a call cannot mix them in
        # a conforming program, and a caller that reaches this key must get
        # the character helper rather than a numeric one.
        return "char"
    if not isinstance(_t, CppFundamentalType):
        return None
    if is_complex_cpp_type(_t):
        return _t.name or None
    if is_integer_cpp_type(_t):
        return "int"
    if is_float_cpp_type(_t):
        return _t.name or None
    return None


# A type-directed generic looks its helper up by ONE key, but a call may carry
# operands of several types (``MAX(A_real, B_integer)``).  That key must be the
# DOMINANT operand's, and which operand dominates is a fact about the TYPES —
# not about how their runtime names happen to be spelled.  Ranking here, next
# to the table it feeds, is what keeps every caller from comparing type names
# itself (Invariant 1); the callers did, and one of them ranked COMPLEX below REAL
# because it ordered the keys as strings.
#
# The order is the Fortran numeric-class order, and it is load-bearing for
# SQRT: a COMPLEX operand must outrank a REAL one, because for SQRT the two
# classes pick different helpers (`f2c::csqrt` vs `std::sqrt`).  Within one
# class the wider kind wins.  A class absent from this map is not a numeric
# operand and contributes no key.
_NUMERIC_CLASS_RANK = {"int": 1, "real": 2, "complex": 3, "char": 4}


def dominant_type_key(cpp_types: Any) -> str | None:
    """The ``TYPE_DIRECTED_INTRINSICS`` key of the dominant operand type.

    *cpp_types* is an iterable of operand ``CppType``s (``None`` and
    non-numeric entries are ignored, arrays key on their element type).  The
    winner is the widest numeric class present, then the widest kind within
    it — exactly the key ``type_key_of_cpp_type`` gives for that one operand.

    Returns ``None`` when no operand carries a usable numeric type; the caller
    reads that as "no type-directed answer, keep the flat table's".
    """
    from alforce.cpp_ir.cpp_types import (CppArrayType, CppFundamentalType,
                                      is_complex_cpp_type,
                                      is_float_cpp_type, is_integer_cpp_type)
    best_rank = None
    best_key = None
    for _t in cpp_types:
        if isinstance(_t, CppArrayType):
            _t = _t.element_type
        _key = type_key_of_cpp_type(_t)
        if _key is None:
            continue
        if is_complex_cpp_type(_t):
            _cls = "complex"
        elif is_float_cpp_type(_t):
            _cls = "real"
        elif is_integer_cpp_type(_t):
            _cls = "int"
        elif not isinstance(_t, CppFundamentalType):
            _cls = "char"      # CHARACTER: keyed by the table's "char"
        else:
            continue
        _rank = (_NUMERIC_CLASS_RANK[_cls], getattr(_t, "size", 0) or 0)
        if best_rank is None or _rank > best_rank:
            best_rank, best_key = _rank, _key
    return best_key


# ── Intrinsics whose ``{w}`` is the OPERAND's INTEGER kind ────────
#
# The ``{w}`` designator in FORTRAN_INTRINSIC_TO_C means two different
# things, and the difference is a fact about the intrinsic:
#
#   * for NINT/FLOOR/LEN/SIZE/MAXLOC/... it is the RESULT's default kind,
#     which appears nowhere in the arguments — the file's default is the
#     only answer;
#   * for the BIT family below it is the KIND OF THE OPERANDS.  F2018
#     16.9.94 (IAND), 16.9.102 (IOR) and 16.9.97 (IEOR) state that the
#     result's kind is the arguments' kind; BTEST/IBCLR/IBSET/ISHFT read I
#     at I's own kind.  Resolving ``{w}`` as the file default instead
#     instantiated a 4-byte helper for an 8-byte operand: measured,
#     ``kind(iand(k, b'1111'))`` with ``INTEGER(8) k`` answered 4 where
#     gfortran answers 8 (gap_dg_pr81509_1).
#
# The caller resolves the width from the operands' own ``cpp_type`` (the
# type-resolution authority) and falls back to the file default only when no
# operand carries a kind — which is what a bare literal means, since its
# type IS the file's default integer.
OPERAND_KIND_INTRINSICS = frozenset({
    "AND", "OR", "XOR", "NOT",
    "IAND", "IOR", "IEOR",
    "BTEST", "IBCLR", "IBSET", "ISHFT",
})


def widest_integer_operand_width(cpp_types: Any) -> int | None:
    """Width in BYTES of the widest INTEGER operand in *cpp_types*, or None.

    The companion of :data:`OPERAND_KIND_INTRINSICS`: it answers the width
    that intrinsic's ``{w}`` names.  ``None`` means no operand carried an
    integer type, and the caller then keeps the file default.  An array
    operand keys on its element type, exactly as ``dominant_type_key`` does.
    """
    from alforce.cpp_ir.cpp_types import CppArrayType, is_integer_cpp_type
    best = None
    for _t in cpp_types:
        if isinstance(_t, CppArrayType):
            _t = _t.element_type
        if not is_integer_cpp_type(_t):
            continue
        _w = getattr(_t, "size", 0) or 0
        if _w and (best is None or _w > best):
            best = _w
    return best


# ── Complete set of Fortran intrinsic names handled by alforce ────
# This is the union of:
#   - FORTRAN_INTRINSIC_TO_C keys (mapped to runtime C++ functions)
#   - Character intrinsics handled inline by the codegen expression layer
#   - Runtime-handled subroutines (IDATE, ITIME)
# All names in UPPER CASE.
#
# A name belongs in the inline list only while the expression layer handles it
# WITHOUT a runtime mapping.  REPEAT is not one any more: it has a runtime
# implementation (``f2c::repeat``) and so reaches this set through
# ``FORTRAN_INTRINSIC_TO_C`` like every other mapped intrinsic.  It used to be
# listed here with no mapping at all, which is what marked it ``is_intrinsic``
# to the H008 gate while lowering emitted the bare name ``repeat(...)`` — a
# call that does not exist.
INTRINSIC_NAMES: frozenset = frozenset().union(
    FORTRAN_INTRINSIC_TO_C.keys(),
    {"TRIM", "LEN_TRIM", "SCAN", "VERIFY", "IDATE", "ITIME", "ETIME",
     "DATE", "TIME", "CPU_TIME", "GETENV", "KIND", "SELECTED_INT_KIND",
     "SELECTED_REAL_KIND", "SELECTED_CHAR_KIND",
     "RANDOM_NUMBER", "DATE_AND_TIME", "GETARG", "FLUSH", "FORTRAN_FLUSH",
     # RANK(ARRAY) has no runtime helper: the rank is a compile-time fact of
     # the OPERAND, so lowering folds it to an integer literal.  It still
     # belongs here, or the name is treated as an external FUNCTION and the
     # reference is emitted as ``rank_(...)`` with no definition to link
     # (measured: gap_dg_rank_4).
     "RANK"},
)

# ── Callable intrinsic procedure authorities ─────────────────────
# Single source of truth for which Fortran names are recognized as callable
# intrinsic/extension FUNCTIONS vs SUBROUTINES during semantic resolution and
# operation planning.  Dual-form intrinsics (e.g. ETIME, TIME, SYSTEM, FGETC)
# appear in both sets.
INTRINSIC_FUNCTION_NAMES: frozenset[str] = frozenset({
    "KIND", "SELECTED_INT_KIND", "SELECTED_REAL_KIND", "SELECTED_CHAR_KIND",
    "LEN", "LEN_TRIM", "TRIM", "REPEAT", "CHAR", "ACHAR", "ICHAR", "IACHAR",
    "INDEX", "SCAN", "VERIFY", "ADJUSTL", "ADJUSTR",
    "INT", "REAL", "DBLE", "SNGL", "FLOAT", "IFIX", "IDINT", "CMPLX", "DCMPLX",
    "LOGICAL",
    "AIMAG", "DIMAG", "CONJG", "DCONJG",
    "ABS", "IABS", "DABS", "CABS", "CDABS", "MOD", "MODULO",
    "MIN", "MAX", "MIN0", "MAX0", "AMIN1", "AMAX1", "DMIN1", "DMAX1",
    "SIGN", "DIM", "DPROD", "FLOOR", "CEILING",
    "SAME_TYPE_AS", "EXTENDS_TYPE_OF",
    "NINT", "ANINT", "DNINT",
    "SQRT", "DSQRT", "CSQRT", "EXP", "DEXP", "CEXP",
    "LOG", "ALOG", "DLOG", "CLOG", "LOG10", "ALOG10", "DLOG10",
    "SIN", "DSIN", "CSIN", "COS", "DCOS", "CCOS", "TAN", "DTAN",
    "COTAN", "DCOTAN", "CCOTAN", "ZCOTAN",
    "ASIN", "ACOS", "ATAN", "ATAN2", "SINH", "COSH", "TANH",
    "IAND", "IOR", "IEOR", "ISHFT", "ISHFTC", "IBSET", "IBCLR", "BTEST",
    "IBITS", "NOT", "POPCNT", "POPPAR", "LEADZ", "TRAILZ",
    "SHIFTL", "SHIFTR", "SHIFTA", "MERGE",
    "HUGE", "TINY", "EPSILON", "DIGITS", "PRECISION", "RANGE", "RADIX",
    "MINEXPONENT", "MAXEXPONENT", "BIT_SIZE", "NEW_LINE",
    "SIZE", "SHAPE", "LBOUND", "UBOUND", "RANK",
    "SUM", "PRODUCT", "MINVAL", "MAXVAL", "ANY", "ALL", "COUNT",
    "DOT_PRODUCT", "MATMUL", "RESHAPE", "TRANSPOSE", "PACK", "UNPACK",
    "CSHIFT", "EOSHIFT", "SPREAD", "MAXLOC", "MINLOC", "PRESENT",
    "ETIME", "SECOND", "DSECND", "ISNAN", "HYPOT", "ERF", "ERFC", "ERFC_SCALED",
    "GAMMA", "LGAMMA", "LOG_GAMMA", "DGAMMA", "DLGAMA", "ALGAMA",
    "BESSEL_J0", "BESSEL_J1", "BESSEL_JN", "BESSEL_Y0", "BESSEL_Y1", "BESSEL_YN",
    "BESJ0", "BESJ1", "BESJN", "BESY0", "BESY1", "BESYN",
    "AND", "OR", "XOR", "BGE", "BGT", "BLE", "BLT", "LGE", "LGT", "LLE", "LLT",
    "IALL", "IANY", "IPARITY", "PARITY", "NORM2", "REDUCE", "FINDLOC",
    "EXPONENT", "FRACTION", "NEAREST", "RRSPACING", "SCALE", "SET_EXPONENT", "SPACING",
    "MASKL", "MASKR",
    "SIND", "COSD", "TAND", "ATAND", "ASINH", "ACOSH", "ATANH",
    "DACOS", "DACOSH", "DASIN", "DASINH", "DATAN", "DATAN2", "DATANH",
    "DCOSH", "DSINH", "DTANH", "DFLOAT", "DREAL", "DDIM", "DINT", "DMOD", "DSIGN",
    "AINT", "AMOD", "AMAX0", "AMIN0", "MAX1", "MIN1", "IDIM", "IDNINT", "ISIGN",
    "IMAG", "COMPLEX", "INT1", "INT2", "INT4", "INT8",
    "CDCOS", "CDEXP", "CDLOG", "CDSIN", "CDSQRT",
    "ZABS", "ZCOS", "ZEXP", "ZLOG", "ZSIN", "ZSQRT",
    "COMMAND_ARGUMENT_COUNT", "IARGC", "LNBLNK", "MCLOCK", "MCLOCK8", "TIME",
    "RAND", "RAN", "IRAND",
    "IS_CONTIGUOUS", "IS_IOSTAT_END", "IS_IOSTAT_EOR",
    "COMPILER_VERSION", "COMPILER_OPTIONS",
    "IEEE_IS_FINITE", "IEEE_IS_NAN", "IEEE_SUPPORT_INF", "IEEE_SUPPORT_NAN", "IEEE_VALUE",
    "C_LOC", "C_FUNLOC", "C_ASSOCIATED", "C_SIZEOF",
    "SIZEOF", "STORAGE_SIZE", "TRANSFER", "LOC", "MALLOC", "MVBITS",
    "ALLOCATED", "ASSOCIATED", "NULL",
    "FGETC", "FPUTC", "FTELL", "FSTAT", "GETCWD", "ISATTY", "UNLINK", "FSEEK", "SYSTEM",
})

INTRINSIC_SUBROUTINE_NAMES: frozenset[str] = frozenset({
    "ETIME", "SECOND", "CPU_TIME", "RANDOM_NUMBER", "RANDOM_SEED", "RANDOM_INIT",
    "SYSTEM_CLOCK", "DATE_AND_TIME", "LTIME", "GMTIME", "MVBITS",
    "ITIME", "IDATE", "DATE", "TIME",
    "FLUSH", "ABORT", "TRACEBACKQQ",
    "GETENV", "GET_ENVIRONMENT_VARIABLE", "GETARG", "GET_COMMAND", "GET_COMMAND_ARGUMENT",
    "EXECUTE_COMMAND_LINE", "EXIT", "MOVE_ALLOC", "FREE",
    "FGETC", "FPUTC", "FTELL", "FSTAT", "GETCWD", "UNLINK", "FSEEK", "SLEEP", "SYSTEM", "PERROR",
})

BUILTIN_ARG_STRATEGIES: frozenset[str] = frozenset({
    "passthrough",
    "passthrough_zero",
    "addr_for_scalar",
    "deref_array",
    "poly_move_alloc",
})


# ── Builtin runtime subroutine arg-wrapping strategy ──────────────
# Single source of truth for the lowering layer's ABI choice per builtin
# runtime subroutine (the strategy *semantics* live in lowering).  Kept in
# the intrinsic-name authority so a new builtin is registered here, not
# duplicated across layers.
BUILTIN_ARG_STRATEGY = {
    "free":           "passthrough",
    "flush":          "passthrough",
    "fortran_flush":  "passthrough",
    "etime":          "addr_for_scalar",
    "date":           "passthrough",
    "time":           "passthrough",
    "system":         "passthrough",
    "cpu_time":       "passthrough",
    "getenv":         "passthrough",
    "get_environment_variable": "passthrough",
    "exit":           "passthrough_zero",
    "random_number":  "passthrough",
    "random_init":    "passthrough",
    "date_and_time":  "deref_array",
    "itime":          "addr_for_scalar",
    # LTIME / GMTIME (g77 extensions) decode a TIME() value into a 9-element
    # INTEGER array; the runtime entry is templated on both kinds, so the
    # scalar crosses by address and the array by its data pointer.
    "ltime":          "addr_for_scalar",
    "gmtime":         "addr_for_scalar",
    "idate":          "addr_for_scalar",
    "second":         "passthrough",
    "getarg":         "passthrough",
    "get_command_argument": "passthrough",
    # MOVE_ALLOC(FROM, TO): the runtime helper takes the two ALLOCATABLE
    # objects themselves, by reference — it has to reassign TO and leave FROM
    # unallocated.  Every other strategy here (deref_array's ``.base()``)
    # passes STORAGE, which is what the generic external-call path did to
    # MOVE_ALLOC and why the emitted ``move_alloc_`` call could not even have
    # the right shape.
    # MOVE_ALLOC into a CLASS(*) target must record the value's DYNAMIC TYPE
    # (the source's declared type), which the runtime cannot derive from the
    # C++ type alone — the strategy hands the lowering the token's side.
    "move_alloc":     "poly_move_alloc",
    # ABORT / FGETC / FPUTC / FTELL / UNLINK — the gfortran streaming-I/O and
    # process extensions.  Each argument is read or written AS WRITTEN: the
    # UNIT is an expression the fixture passes as a literal (`fgetc(10,s,st)`),
    # so any `&`-taking strategy would take the address of a literal; the
    # STATUS/offset argument is an INTENT(OUT) variable the runtime binds by
    # non-const reference; and the CHARACTER argument is the fstring OBJECT,
    # because the runtime has to see its declared length to blank-pad it the
    # way the gfortran helper does (`cf_strcpy`).  The runtime signatures are
    # written to match that shape.
    "abort":          "passthrough",
    "fgetc":          "passthrough",
    "fputc":          "passthrough",
    "ftell":          "passthrough",
    "fstat":          "passthrough",
    "getcwd":         "passthrough",
    "unlink":         "passthrough",
    # MVBITS(FROM, FROMPOS, LEN, TO, TOPOS): only TO is INTENT(INOUT); FROM
    # and the three positions are INTENT(IN) and are read as VALUES, so the
    # runtime signature is `(F, P, L, T&, TP)` and every argument passes as
    # written.  A pointer strategy would take `&` of a literal position
    # (`CALL MVBITS (BLANK,0,32,IWORD,0)` — three literal arguments), which is
    # not an lvalue.  The corpus passes scalars.
    "mvbits":         "passthrough",
    # SYSTEM_CLOCK(COUNT, COUNT_RATE, COUNT_MAX): all three are INTENT(OUT)
    # INTEGER scalars, so the runtime takes them by ADDRESS and each optional
    # argument it was not given stays nullptr — the same reason ITIME/IDATE
    # take their INTENT(OUT) array by address.  An omitted argument is what
    # makes the runtime parameters defaulted rather than required.
    "system_clock":   "addr_for_scalar",
    # RANDOM_SEED([SIZE, PUT, GET]): CALL lowering binds arguments via
    # KEYWORD_DUMMY_ORDER["RANDOM_SEED"] into (size, put, get) slots; kept as
    # "passthrough" here for consistency with the builtin table.
    "random_seed":    "passthrough",
    # C_F_POINTER(CPTR, FPTR [, SHAPE]): FPTR is the POINTER object being
    # associated, so the runtime must receive the OBJECT, not a buffer of
    # storage — the same reason MOVE_ALLOC above is "passthrough".  Every
    # other strategy passes storage (deref_array's ``.base()``), which would
    # hand C_F_POINTER the data rather than the descriptor it must reassign.
    # CPTR and SHAPE are INTENT(IN) and are read as written.
    "c_f_pointer":    "passthrough",
    # C_F_PROCPOINTER(CFUNPTR, FPROCPTR): the same two-object shape as
    # C_F_POINTER — FPROCPTR is the procedure-pointer OBJECT the runtime
    # must reassign (it crosses as an opaque code address, the runtime's
    # ``void*``), and CFUNPTR is INTENT(IN).  Both are read as written.
    "c_f_procpointer": "passthrough",
}

# ── Intrinsics whose C++ runtime parameter is an ``std::initializer_list`` ──
# A Fortran array constructor (``[2, 3]``, F2018 R769) is lowered to the
# braced list it syntactically is, and a braced-init-list is not a C++
# expression: it is legal only where the surrounding C++ construct supplies
# the target type.  For a CALL argument that type is the PARAMETER's, so an
# argument position the runtime declares as ``std::initializer_list<int>`` —
# always a SHAPE / control list, never an array VALUE — must keep the brace
# list: naming the container instead (``f2c::array<f2c_i4, 1>({2, 3})``)
# names a type no overload takes, and the call stops resolving.
#
# Positions are 0-based over the intrinsic's ACTUAL argument list.  The table
# lives here, beside ``BUILTIN_ARG_STRATEGY`` (the same kind of per-intrinsic
# argument-ABI fact, registered in the intrinsic-name authority and read by
# lowering), so the runtime's parameter shapes are declared once and not
# guessed at each call site.
INTRINSIC_INIT_LIST_ARGS = {
    # C_F_POINTER(CPTR, FPTR [, SHAPE]) — ``common.h`` declares SHAPE as
    # ``std::initializer_list<int>`` (the dimensional extents to associate).
    "C_F_POINTER": frozenset({2}),
    # RESHAPE(SOURCE, SHAPE [, PAD [, ORDER]]) — SHAPE/PAD/ORDER are the
    # ``std::initializer_list<int>`` control lists (``array_intrinsics_v2.h``).
    # SOURCE is position 0 and is an array VALUE: it materialises like any
    # other constructor, and RESHAPE's own ``const A&`` overload takes it.
    "RESHAPE": frozenset({1, 2, 3}),
}

#: Intrinsics whose ACTUAL arguments must all be evaluated IN SOURCE ORDER
#: before the call, with the runtime entry point and the operand aggregate
#: they are routed through.
#:
#: F2018 16.9.129 (MERGE) evaluates every argument — the mask selects which
#: VALUE is returned, not which source is evaluated — so a source with an
#: observable side effect runs either way, and its position in the output is
#: observable.  C++ leaves a call's argument evaluation order unspecified
#: (gcc runs them right-to-left); aggregate initialization is sequenced in
#: declaration order, so the actuals cross through ``merge_operands`` and the
#: entry point receives values.  Fortran makes argument order
#: processor-dependent (F2018 15.5.2.4); the order implemented is the
#: reference compiler's, TSOURCE then FSOURCE then MASK.
#:
#: Read by ``expr_hir._lower_intrinsic_call`` — the table lives here for the
#: same reason every other Fortran→C++ name does (AGENTS.md rule 2).
ORDERED_ARGUMENT_INTRINSICS = {
    "MERGE": ("f2c::merge_ordered", "f2c::merge_operands"),
}

# ── An INTRINSIC used as a PROCEDURE ───────────────────────────────
#: The Fortran interface of an intrinsic written where a PROCEDURE is
#: expected (``call test_d(dacos, ...)``, ``procedure(f), pointer :: p =>
#: abs``).  A name that denotes an intrinsic procedure has an interface the
#: standard fixes (F2018 16.9, the specific name's own argument list), and
#: this ABI passes a procedure ACTUAL as a code address that the callee calls
#: with one ``void*`` per dummy (the actual's address) plus one per hidden
#: CHARACTER length.  The runtime helpers (``std::acos``, ``f2c::abs``, ...)
#: take VALUES, so the address handed over must be a thunk with the Fortran
#: signature — otherwise the emitted ``&dacos_`` named an identifier no
#: declaration creates (measured: gap_dg_specifics_1, gap_dg_whole_file_8,
#: gap_dg_intrinsic_actual_4).
#:
#: Values are ``(result kind, argument kinds)``.  Kinds name a FORTRAN type,
#: resolved against the file's flags by the consumer:
#:
#:   ``real``  default REAL (follows -r8)      ``dbl``   DOUBLE PRECISION
#:   ``int``   default INTEGER (follows -i8)   ``cplx``  default COMPLEX
#:   ``dcplx`` DOUBLE COMPLEX                  ``char``  CHARACTER(LEN=*)
#:
#: The SPECIFIC names are listed beside their generic twin because a
#: program may name either (F2018 16.9's index pairs DCOS with COS), and the
#: kind each fixes is the pair's whole point.  An intrinsic missing here has
#: no thunk; the caller keeps the historical (broken) address rather than a
#: guessed signature.
INTRINSIC_PROCEDURE_SIGNATURES: Dict[str, Tuple[str, Tuple[str, ...]]] = {
    # REAL(4) → REAL(4): the elementary functions and the rounding ones.
    **{n: ("real", ("real",)) for n in (
        "ABS", "AINT", "ANINT", "ACOS", "ACOSH", "ASIN", "ASINH", "ATAN",
        "ATANH", "COS", "SIN", "TAN", "COTAN", "COSH", "SINH", "TANH", "ALOG",
        "ALOG10", "EXP")},
    # DOUBLE PRECISION → DOUBLE PRECISION: the D-prefixed specifics.
    **{n: ("dbl", ("dbl",)) for n in (
        "DABS", "DINT", "DNINT", "DACOS", "DACOSH", "DASIN", "DASINH",
        "DATAN", "DATANH", "DCOS", "DSIN", "DTAN", "DCOTAN", "DCOSH", "DSINH",
        "DTANH", "DLOG", "DLOG10", "DEXP")},
    # Two REAL operands.
    **{n: ("real", ("real", "real")) for n in ("SIGN", "AMOD", "DIM")},
    **{n: ("dbl", ("dbl", "dbl")) for n in ("DSIGN", "DMOD", "DDIM")},
    # DPROD is the odd one: its RESULT is DOUBLE PRECISION but both operands
    # are default REAL (F2018 16.9.70), so the two kinds are not the same.
    "DPROD": ("dbl", ("real", "real")),
    # INTEGER results.
    "NINT": ("int", ("real",)),
    "IDNINT": ("int", ("dbl",)),
    "IABS": ("int", ("int",)),
    **{n: ("int", ("int", "int")) for n in ("ISIGN", "IDIM", "MOD")},
    "LEN": ("int", ("char",)),
    "INDEX": ("int", ("char", "char")),
    # COMPLEX → COMPLEX.
    **{n: ("cplx", ("cplx",))
       for n in ("CONJG", "CCOS", "CEXP", "CLOG", "CSIN", "CSQRT", "CCOTAN")},
    **{n: ("dcplx", ("dcplx",))
       for n in ("DCONJG", "CDCOS", "CDEXP", "CDLOG", "CDSIN", "CDSQRT",
                 "ZCOS", "ZEXP", "ZLOG", "ZSIN", "ZSQRT", "ZCOTAN")},
    # COMPLEX → REAL (the modulus and the imaginary part).
    **{n: ("real", ("cplx",)) for n in ("CABS", "AIMAG")},
    **{n: ("dbl", ("dcplx",)) for n in ("CDABS", "ZABS", "DIMAG")},
}

#: C++ names for the SUBROUTINE-form builtins whose Fortran name is not an
#: intrinsic in the EXPRESSION table (``FORTRAN_INTRINSIC_TO_C``).
#:
#: ``SECOND`` is gfortran's/g77's CPU-seconds extension, and gfortran accepts
#: it ONLY as a subroutine: `CALL SECOND(t)` is the builtin, while
#: `S = SECOND()` is an ordinary EXTERNAL function.  LAPACK spells it the
#: second way (LAPACK/TESTING uses `S1 = SECOND()`, served by the build's own
#: `INSTALL/second_INT_ETIME`), NASTRAN-95 the first (`mds/nastran.f90` has
#: `CALL SECOND (SYSTM(18))`, served by gfortran's builtin — measured: the
#: reference `nastran` binary holds `U _gfortran_second_sub`, not `second_`).
#: Keeping the name out of the expression table is what preserves that split.
BUILTIN_RUNTIME_NAME = {
    "second": "f2c::second",
}

# Runtime helpers returning ``f2c_i4`` (POSIX ``errno`` / IFPORT ``INTEGER(4)``)
# whose bare GNU intrinsic form widens to the build's default INTEGER under
# ``-fdefault-integer-8`` (measured on gfortran 15: bare ``FSTAT`` returns
# default INTEGER = kind 8 under ``-i8``, whereas bare ``GETCWD`` and Intel
# ``IFPORT`` ``FSTAT``/``GETCWD`` always return ``INTEGER(4)``).
DEFAULT_INT_WIDENED_INTRINSICS: frozenset[str] = frozenset({
    "FSTAT",
})


# ── Intrinsic-module entities (USE, INTRINSIC :: module) ─────────
# Standard intrinsic modules (IEEE_ARITHMETIC, ISO_FORTRAN_ENV, ...) have no
# Fortran source, so the transpiler must know their entities itself.  This is
# the single authority for what those modules export:
#   - procedure entities are plain intrinsics: they resolve through
#     FORTRAN_INTRINSIC_TO_C (registered above) like any other intrinsic;
#   - named constants whose C++ form is a RUNTIME OBJECT lower to that C++
#     reference (e.g. ``f2c::ieee_quiet_nan``, an enum value), emitted as-is
#     for a bare-name reference.  A constant whose C++ form IS its value does
#     not belong here — it goes in INTRINSIC_MODULE_CONSTANT_VALUES below;
#   - ISO_FORTRAN_ENV numeric kind parameters feed KIND resolution
#     (``REAL(REAL32)`` → 4-byte real).
# Module names are UPPER CASE, entity names UPPER CASE.
INTRINSIC_MODULE_CONSTANTS = {
    "IEEE_ARITHMETIC": {
        "IEEE_QUIET_NAN":     "f2c::ieee_quiet_nan",
        "IEEE_SIGNALING_NAN": "f2c::ieee_signaling_nan",
        "IEEE_POSITIVE_INF":  "f2c::ieee_positive_inf",
        "IEEE_NEGATIVE_INF":  "f2c::ieee_negative_inf",
    },
    "ISO_C_BINDING": {
        # C interop constants (F2018 18.2).  C_NULL_PTR is the C null
        # pointer — C++ nullptr; C_NULL_FUNPTR is the null PROCEDURE pointer
        # of type C_FUNPTR, which the same ``nullptr`` denotes (both are the
        # C++ null pointer value, and the runtime models a code address as an
        # opaque pointer).  The module's PROCEDURE entities are not
        # constants: C_LOC/C_ASSOCIATED are registered in
        # ``FORTRAN_INTRINSIC_TO_C`` above.
        "C_NULL_PTR":     "nullptr",
        "C_NULL_FUNPTR":  "nullptr",
    },
}

# Intrinsic-module named constants whose C++ form is a LITERAL VALUE rather
# than a runtime reference.  For the entries the standard fixes, the literal
# is the value itself — not a proxy that merely agrees with it; REAL16 below
# is the one processor-dependent entry and says why:
#   * IOSTAT_END / IOSTAT_EOR are the I/O status codes the standard requires
#     the processor to report for end-of-file / end-of-record (F2018
#     12.11.5), and the runtime's READ assigns exactly -1 / -2 (io.h
#     ``iostat_ptr.assign(-1)``; the same values gfortran and ifort use).
#   * ERROR_UNIT / OUTPUT_UNIT / INPUT_UNIT are the standard preconnected I/O
#     units (F2018 12.5.1, 13.8.2), whose values are 0 (stderr) / 6 / 5 — the
#     gfortran/ifort values alforce's runtime implements.  They are INTEGER
#     constants, and a Fortran constant HAS NO STORAGE of its own: a reference
#     reads its value, and passing it as an actual argument makes the
#     processor associate a copy (F2018 15.5.2.4).  Naming a runtime object
#     here instead was wrong on both counts — the object's address is what was
#     passed, and the type layer had to guess a Fortran type for a C++
#     reference (it guessed REAL, so ``/ 4`` divided in floating point).
#   * C_NULL_CHAR is the C null character (F2018 18.2), i.e. a CHARACTER of
#     length 1 whose only character has code 0.
#: Each entry is ``(fortran_type, cpp_literal)`` — the Fortran type the
#: standard gives the constant, and the C++ expression that IS its value.
#: Carrying the type beside the value keeps one authority for both: the type
#: resolution reads the first element, the lowering emits the second, and
#: neither re-derives the other from the NAME (which would be a second,
#: drift-prone statement of the same standard rule).
INTRINSIC_MODULE_CONSTANT_VALUES = {
    "ISO_FORTRAN_ENV": {
        "IOSTAT_END": ("INTEGER", "-1"),
        "IOSTAT_EOR": ("INTEGER", "-2"),
        # REAL16 is the kind of a REAL whose storage size is 16 BITS (F2023
        # 16.10.2.27 names it beside REAL32/REAL64/REAL128).  This processor's
        # REAL kinds are the 4/8/16 BYTE ones in
        # INTRINSIC_MODULE_KIND_ARRAYS["REAL_KINDS"], so no 16-bit REAL exists
        # here, and F2023 16.10.2.27 (the same −2 / −1 rule F2018 16.10.2.25
        # states for REAL32/64/128) makes the constant's value −2 when the
        # processor does have another REAL kind.  Measured: gfortran 15.2 on
        # x86-64 exports the name and prints ``real16 = -2``.  It is therefore
        # a VALUE, not a kind selector: an entry in INTRINSIC_MODULE_KINDS
        # would claim a 2-byte REAL storage the target cannot produce.  The
        # literal stays consistent with REAL_KINDS: if a 2-byte kind is ever
        # added there, this entry must become that kind number instead.  The
        # ifort reference this case was extracted against (2021.4) does not
        # provide REAL16 at all, so no reference configuration can depend on
        # the value there.
        "REAL16": ("INTEGER", "-2"),
        # Standard preconnected I/O units.  INTEGER, like the status codes
        # above — and, like them, a value the standard fixes rather than a
        # named object that could be referenced.
        "ERROR_UNIT":  ("INTEGER", "0"),
        "OUTPUT_UNIT": ("INTEGER", "6"),
        "INPUT_UNIT":  ("INTEGER", "5"),
    },
    "ISO_C_BINDING": {
        "C_NULL_CHAR": ("CHARACTER", "'\\0'"),
    },
}

INTRINSIC_MODULE_KINDS = {
    "ISO_FORTRAN_ENV": {
        "REAL32": 4, "REAL64": 8, "REAL128": 16,
        "INT8": 1, "INT16": 2, "INT32": 4, "INT64": 8,
        "CHARACTER_STORAGE_SIZE": 8, "NUMERIC_STORAGE_SIZE": 32,
    },
    # C interop kind selectors (F2018 18.2.1).  Values are the gfortran/ifort
    # Linux LP64 KIND numbers (bytes) — the same convention PENTIUM_II_KIND's
    # BYTE/LONG/DOUBLE use.  C_INT8_T .. C_INT64_T / C_SIZE_T / C_LONG follow
    # the 64-bit host ABI.
    "ISO_C_BINDING": {
        "C_SIGNED_CHAR": 1, "C_SHORT": 2, "C_INT": 4,
        "C_LONG": 8, "C_LONG_LONG": 8, "C_SIZE_T": 8,
        # intptr_t / ptrdiff_t are pointer-sized on every supported target;
        # like C_SIZE_T they are 8 bytes on LP64 (gfortran reports KIND=8).
        "C_INTPTR_T": 8, "C_PTRDIFF_T": 8,
        "C_INT8_T": 1, "C_INT16_T": 2, "C_INT32_T": 4, "C_INT64_T": 8,
        "C_BOOL": 1, "C_CHAR": 1,
        "C_FLOAT": 4, "C_DOUBLE": 8,
        "C_FLOAT_COMPLEX": 4, "C_DOUBLE_COMPLEX": 8,
        # C_LONG_DOUBLE is ``long double``.  Its KIND number is processor
        # dependent (gfortran reports 10, ifort 16) but both spell the SAME
        # x86-64 object: an 80-bit extended value held in 16 bytes, which is
        # what C's ``long double`` is on this target.  16 is therefore the
        # storage size the C++ side must use, and the one f2c_r16 names —
        # the same rule the runtime's f2c_r8/f2c_r16 aliases encode.
        "C_LONG_DOUBLE": 16,
    },
}

# The kind parameters above serve two questions, and for one entity the two
# answers differ.  As a KIND SELECTOR (``real(c_long_double)``) the table's
# value is the storage the C++ side must use — 16 bytes, which is what
# ``f2c_r16`` names.  As a named INTEGER constant READ AS A VALUE
# (``k = c_long_double``, F2018 16.10.2) the answer is the processor's KIND
# number, and there the two reference compilers disagree (gfortran 10, ifort
# 16) — so a static table cannot state it, and for gfortran the storage width
# would be silently wrong.  The value channel therefore answers only the
# entries where the two questions coincide (every other entity here); the
# divergent one keeps the loud failure it had rather than a wrong number.
INTRINSIC_MODULE_KIND_WIDTH_ONLY = frozenset({"C_LONG_DOUBLE"})

# Intrinsic-module named constants that are ARRAYS of kind values.  The
# standard defines these as "the kind values of the types the processor
# supports" (F2018 16.10.2), so their length AND their elements are the same
# fixed fact — this processor's kind set, which is exactly what
# src/type_mapping.py already maps (INTEGER 1/2/4/8, REAL 4/8/16,
# LOGICAL 4, CHARACTER 1).  json-fortran derives its default LOGICAL kind
# from one of them: ``logical_kinds(min(3, size(logical_kinds)))``.
INTRINSIC_MODULE_KIND_ARRAYS = {
    "ISO_FORTRAN_ENV": {
        "INTEGER_KINDS":   [1, 2, 4, 8],
        "REAL_KINDS":      [4, 8, 16],
        "LOGICAL_KINDS":   [1, 2, 4, 8],
        "CHARACTER_KINDS": [1],
    },
}

# Intrinsic-module derived types, typed pointer constants, and procedures.
# This is the single authority read by both HIR association closure
# (``alforce.hir.associations``) and ABI/stub layers (``alforce.abi.gfortran_mod``)
# without creating an ``abi -> hir`` dependency.
#
# Type descriptors use plain ``(category, kind_or_len)`` tuples:
#   ("INTEGER", None)   -> default INTEGER
#   ("INTEGER", 4)      -> INTEGER(4)
#   ("INTEGER", 8)      -> INTEGER(8)
#   ("REAL", None)      -> default REAL
#   ("REAL", 8)         -> REAL(8)
#   ("LOGICAL", None)   -> default LOGICAL
#   ("CHARACTER", "*")  -> CHARACTER(LEN=*)
INTRINSIC_MODULE_TYPE_SPECS: dict[str, dict[str, tuple[tuple[str, int | str | None], str]]] = {
    "ISO_C_BINDING": {
        "c_ptr":    (("INTEGER", 8), "void*"),
        "c_funptr": (("INTEGER", 8), "void*"),
    },
}

# Typed constants referencing a derived type from the same intrinsic module:
# ``entity_name -> (derived_type_name, cpp_runtime_ref)``.
INTRINSIC_MODULE_TYPED_CONSTANT_SPECS: dict[str, dict[str, tuple[str, str]]] = {
    "ISO_C_BINDING": {
        "c_null_ptr":    ("c_ptr", "nullptr"),
        "c_null_funptr": ("c_funptr", "nullptr"),
    },
}

# Procedures exported by intrinsic modules:
# ``entity_name -> ((category, kind_or_len), cpp_runtime_ref)``.
INTRINSIC_MODULE_PROCEDURE_SPECS: dict[str, dict[str, tuple[tuple[str, int | str | None], str]]] = {
    "ISO_C_BINDING": {
        "c_loc":           (("INTEGER", 8), "f2c::c_loc"),
        "c_funloc":        (("INTEGER", 8), "f2c::c_funloc"),
        "c_associated":    (("LOGICAL", None), "f2c::c_associated"),
        "c_sizeof":        (("INTEGER", 8), "f2c::c_sizeof"),
        "c_f_pointer":     (("INTEGER", None), "f2c::c_f_pointer"),
        "c_f_procpointer": (("INTEGER", None), "f2c::c_f_procpointer"),
    },
    "IEEE_ARITHMETIC": {
        "ieee_value":            (("REAL", None), "f2c::ieee_value"),
        "ieee_is_nan":           (("LOGICAL", None), "f2c::ieee_is_nan"),
        "ieee_is_finite":        (("LOGICAL", None), "f2c::ieee_is_finite"),
        "ieee_support_inf":      (("LOGICAL", None), "f2c::ieee_support_inf"),
        "ieee_support_nan":      (("LOGICAL", None), "f2c::ieee_support_nan"),
        "ieee_is_normal":        (("LOGICAL", None), "f2c::ieee_is_normal"),
        "ieee_support_datatype": (("LOGICAL", None), "f2c::ieee_support_datatype"),
        "ieee_copy_sign":        (("REAL", None), "f2c::ieee_copy_sign"),
    },
    "OMP_LIB": {
        "omp_get_num_threads": (("INTEGER", None), "omp_get_num_threads"),
        "omp_get_max_threads": (("INTEGER", None), "omp_get_max_threads"),
        "omp_get_thread_num":  (("INTEGER", None), "omp_get_thread_num"),
        "omp_get_num_procs":   (("INTEGER", None), "omp_get_num_procs"),
        "omp_in_parallel":     (("LOGICAL", None), "omp_in_parallel"),
        "omp_set_num_threads": (("INTEGER", None), "omp_set_num_threads"),
        "omp_get_wtime":       (("REAL", 8), "omp_get_wtime"),
        "omp_get_wtick":       (("REAL", 8), "omp_get_wtick"),
    },
    "ISO_FORTRAN_ENV": {
        "compiler_version": (("CHARACTER", "*"), FORTRAN_INTRINSIC_TO_C["COMPILER_VERSION"]),
        "compiler_options": (("CHARACTER", "*"), FORTRAN_INTRINSIC_TO_C["COMPILER_OPTIONS"]),
    },
    "IFPORT": {
        "isatty": (("LOGICAL", None), "f2c::fortran_isatty"),
        "fstat":  (("INTEGER", 4), "f2c::fortran_fstat"),
        "getcwd": (("INTEGER", 4), "f2c::fortran_getcwd"),
    },
}


def intrinsic_module_known_entities() -> dict[str, frozenset[str]]:
    """Return ``{module_name_lower: frozenset(entity_name_lower)}`` across all intrinsic modules."""
    acc: dict[str, set[str]] = {}
    for mapping in (
        INTRINSIC_MODULE_CONSTANTS,
        INTRINSIC_MODULE_CONSTANT_VALUES,
        INTRINSIC_MODULE_KINDS,
        INTRINSIC_MODULE_KIND_ARRAYS,
        INTRINSIC_MODULE_TYPE_SPECS,
        INTRINSIC_MODULE_TYPED_CONSTANT_SPECS,
        INTRINSIC_MODULE_PROCEDURE_SPECS,
    ):
        for mod_name, entries in mapping.items():
            bucket = acc.setdefault(mod_name.lower(), set())
            for ent_name in entries:
                bucket.add(ent_name.lower())
    return {mod_name: frozenset(names) for mod_name, names in acc.items()}


def intrinsic_module_kind_array(fortran_name: str) -> Optional[list]:
    """The kind values of an ISO_FORTRAN_ENV kind ARRAY, or ``None``."""
    for arrays in INTRINSIC_MODULE_KIND_ARRAYS.values():
        vals = arrays.get(fortran_name.upper())
        if vals is not None:
            return vals
    return None


INTRINSIC_MODULE_NAMES: frozenset[str] = frozenset().union(
    INTRINSIC_MODULE_CONSTANTS.keys(),
    INTRINSIC_MODULE_CONSTANT_VALUES.keys(),
    INTRINSIC_MODULE_KINDS.keys(),
    INTRINSIC_MODULE_KIND_ARRAYS.keys(),
    INTRINSIC_MODULE_TYPE_SPECS.keys(),
    INTRINSIC_MODULE_TYPED_CONSTANT_SPECS.keys(),
    INTRINSIC_MODULE_PROCEDURE_SPECS.keys(),
    {"IEEE_EXCEPTIONS", "IEEE_FEATURES", "OMP_LIB_KINDS"},
)

STANDARD_INTRINSIC_MODULES: frozenset[str] = frozenset(
    m.lower() for m in INTRINSIC_MODULE_NAMES
)


def intrinsic_module_constant_ref(fortran_name: str) -> Optional[str]:
    """C++ runtime reference for a USE-imported intrinsic-module named constant.

    Returns e.g. ``"f2c::ieee_quiet_nan"`` for ``IEEE_QUIET_NAN``, or ``None``
    when *fortran_name* is not an intrinsic-module constant.
    """
    for entities in INTRINSIC_MODULE_CONSTANTS.values():
        ref = entities.get(fortran_name.upper())
        if ref is not None:
            return ref
    return None


def intrinsic_module_constant_value(
        fortran_name: str) -> Optional[tuple]:
    """``(fortran_type, cpp_literal)`` for an intrinsic-module constant.

    The counterpart of :func:`intrinsic_module_constant_ref` for the
    constants whose C++ form is a value rather than a runtime reference
    (``IOSTAT_END`` / ``C_NULL_CHAR`` — see
    :data:`INTRINSIC_MODULE_CONSTANT_VALUES`).  The literal is returned as
    written: it is a complete C++ expression (``-1``, ``'\\0'``), so a
    caller emits it verbatim and must not run it through a mangler.
    """
    for entities in INTRINSIC_MODULE_CONSTANT_VALUES.values():
        entry = entities.get(fortran_name.upper())
        if entry is not None:
            return entry
    return None


def intrinsic_module_kind(fortran_name: str) -> Optional[int]:
    """Numeric kind value of an ISO_FORTRAN_ENV kind parameter.

    ``REAL32`` → 4, ``INT64`` → 8, ... — used by KIND-resolution when the
    name is not in the symbol table (it never is: intrinsic-module entities
    are not declared in Fortran source).
    """
    for kinds in INTRINSIC_MODULE_KINDS.values():
        val = kinds.get(fortran_name.upper())
        if val is not None:
            return val
    return None


def intrinsic_module_kind_value(fortran_name: str) -> Optional[tuple]:
    """``(fortran_type, cpp_literal)`` for an intrinsic-module KIND parameter.

    A kind parameter IS a named INTEGER constant whose value is the
    processor's kind number (F2018 16.10.2), so a reference to one reads a
    value exactly like ``IOSTAT_END`` does — and it is answered in the same
    ``(type, literal)`` shape, from the same kind table the selector side
    reads, so a selector cannot mean one thing in a declaration and another
    in an expression.

    ``None`` for the entities whose KIND NUMBER is not the storage width the
    table states (``INTRINSIC_MODULE_KIND_WIDTH_ONLY``): a static table
    cannot state a processor-dependent number, and the caller's loud
    fallback is better than a silently wrong one.

    Without this the value channel had no answer at all for these entities —
    they are declared in no Fortran source — so a PARAMETER defined by one
    was emitted as ``static f2c_i4 ik = int64;``, an identifier nothing
    introduces, and the reference in an ordinary expression compiled to
    whatever unrelated object happened to share the spelling.
    """
    if fortran_name and fortran_name.upper() in INTRINSIC_MODULE_KIND_WIDTH_ONLY:
        return None
    kind = intrinsic_module_kind(fortran_name)
    if kind is not None:
        return ("INTEGER", str(kind))
    return None


def intrinsic_module_entity(fortran_name: str) -> bool:
    """True when *fortran_name* names an intrinsic-module entity.

    Covers both the kind selectors (``ISO_C_BINDING`` C_INT / C_LONG,
    ``ISO_FORTRAN_ENV`` INT32 / REAL64) and the named constants
    (``ISO_FORTRAN_ENV`` ERROR_UNIT, ``ISO_C_BINDING`` C_NULL_PTR).  Used by
    the implicit-typing pass to avoid minting a local variable for a name
    that is really an intrinsic-module entity (MYSTRAN
    ``USE ISO_C_BINDING, ONLY: C_INT``).
    """
    return (intrinsic_module_kind(fortran_name) is not None
            or intrinsic_module_constant_ref(fortran_name) is not None
            or intrinsic_module_constant_value(fortran_name) is not None
            or intrinsic_module_kind_array(fortran_name) is not None)


def complex_ctor_for_kind(width: int) -> str:
    """Runtime COMPLEX constructor name for a kind-parameterized CMPLX.

    ``CMPLX(x, y, KIND=8)`` → ``"f2c::cmplx_double"``; ``KIND=4`` →
    ``"f2c::cmplx_float"``.  The two constructors are the runtime's
    authority for a COMPLEX result of the given component width.
    """
    return "f2c::cmplx_double" if width >= 8 else "f2c::cmplx_float"


def runtime_name(fortran_name: str, int_width: int = 4,
                 real_width: int = 4) -> str:
    """Return the C++ runtime function name for a Fortran intrinsic.

    Args:
        fortran_name: The Fortran intrinsic name (case-insensitive).
        int_width: The file's INTEGER width — a kind-less conversion
            intrinsic (``INT(x)``, ``FLOAT(x)``) stores through the default
            kind, whose name is the explicit width (``f2c_i4`` / ``f2c_i8``).
        real_width: The file's REAL width, for the same reason.

    Returns:
        The C++ runtime function name (e.g. "f2c::abs", "std::sqrt"),
        or the original name if not found in the table.
    """
    name = FORTRAN_INTRINSIC_TO_C.get(fortran_name.upper(), fortran_name)
    if "{w}" not in name:
        return name
    # Every ``{w}`` in the table sits inside one of three DESIGNATORS —
    # ``f2c_i{w}`` (default INTEGER), ``f2c_r{w}`` (default REAL) and
    # ``f2c_l{w}`` (default LOGICAL).  Only the REAL one follows real_width;
    # the LOGICAL width IS the default INTEGER width the LOGICAL declaration
    # is mapped with (``abi.names.default_logical_type_name`` /
    # ``type_mapping``'s LOGICAL entry).  The test is on the exact designator,
    # never a bare ``f2c_r`` substring — a runtime name that merely contains
    # those letters (``f2c::raw_trace<f2c_i{w}>``) states an INTEGER width.
    width = real_width if "f2c_r{w}" in name else int_width
    return name.replace("{w}", str(width))
