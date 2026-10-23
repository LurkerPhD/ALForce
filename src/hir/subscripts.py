"""What a SUBSCRIPT denotes — one fold, shared by every layer that asks.

F2018 9.5.3 splits a subscript list into two kinds, and the difference decides
the RANK of the reference:

* a SCALAR subscript (9.5.3.2.2) selects one element of its dimension, so that
  dimension is REMOVED;
* a TRIPLET (``lo:hi:step``) and a VECTOR subscript (9.5.3.3, an
  array-valued index) both select a SEQUENCE from the dimension, so it is
  KEPT — the result is a section of the same rank as the base.

Reading only triplets as "ranged" and everything else as scalar therefore
loses a dimension of every vector-subscripted section.  Measured:
``c = matmul(a(:,v), b(v,:))`` typed both operands rank ONE, so the MATMUL
result rank (F2018 16.9.127) was answered rank one and the call was emitted
where the operands' C++ types were rank two (gap_dg_inline_matmul_10).

Three layers ask this question and may not import each other:

* ``passes.expr_type_resolution._array_expr_rank`` (a section's rank),
* ``passes.expr_type_resolution``'s RESHAPE/SHAPE rules,
* ``lowering.expr_hir``'s vector-subscript path and
  ``lowering.stmt_hir``'s section-write path (does this subscript need the
  gather helper?).

It lives in ``src/hir/`` for the reason stated in ``owning.py`` and
``cray.py``: the fact is a property of the HIR node, and one traversal with
several importers is how the layers stay in agreement.
"""

from __future__ import annotations

from typing import Any


def subscript_is_triplet(idx: Any) -> bool:
    """Whether *idx* is a triplet (``lo:hi:step``) — a KEPT dimension.

    The HIR spells a triplet as a list/tuple; every other spelling of a
    "sequence" subscript (an array-valued index) is answered by
    ``subscript_is_array_valued`` below.
    """
    return isinstance(idx, (list, tuple))


def subscript_is_array_valued(idx: Any) -> bool:
    """Whether *idx* DENOTES AN ARRAY — a vector subscript (F2018 9.5.3.3).

    Two authorities, both already recorded on the node by the passes:

    * ``part_ref_of_array`` — a whole-array part reference (``a%c`` over an
      array of derived type) denotes an array of the component, and its VALUE
      type may still read as the scalar component because that type was
      resolved before the flag was known;
    * ``cpp_type`` being an array — a section, a descriptor, a pointer array.

    A scalar selector (an element reference, a literal) answers False.
    """
    if getattr(idx, 'part_ref_of_array', False):
        return True
    from src.cpp_ir.cpp_types import CppArrayType
    return isinstance(getattr(idx, 'cpp_type', None), CppArrayType)


def subscript_keeps_dimension(idx: Any) -> bool:
    """Whether *idx* KEEPS its dimension in the reference's rank.

    True for a triplet and for a vector subscript; False for a scalar
    subscript, which removes the dimension (9.5.3.2.2).  This is the single
    answer ``_array_expr_rank`` and the vector-subscript lowering both read.
    """
    return subscript_is_triplet(idx) or subscript_is_array_valued(idx)
