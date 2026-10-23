"""``src/hir/subscripts.py`` — a vector subscript KEEPS its dimension.

F2018 9.5.3.2.2 removes a dimension for a SCALAR subscript; 9.5.3.3 makes an
array-valued (vector) subscript select a SEQUENCE, exactly as a triplet does,
so the section keeps the base's rank.  Reading only triplets as "ranged" lost
a dimension of every vector-subscripted section: ``c = matmul(a(:,v), b(v,:))``
typed both operands rank ONE instead of rank TWO, so the MATMUL rank rule
(F2018 16.9.127) answered rank one while the operands' C++ types were rank two
(gap_dg_inline_matmul_10).

The predicate is one fold because three layers ask it: the rank rule, the
vector-subscript lowering, and the section-write path that chooses between
``.col()`` and the gather helper.
"""
from src.hir.subscripts import (subscript_is_array_valued,
                                subscript_is_triplet,
                                subscript_keeps_dimension)
from src.hir.nodes import HirArrayRef, HirLiteral
from src.cpp_ir.cpp_types import CppArrayType, CppFundamentalType


def _i4():
    return CppFundamentalType(name='f2c_i4', size=4)


def _vector():
    """An array-valued index expression — a declared integer array."""
    return HirLiteral(cpp_type=CppArrayType(element_type=_i4(), extents=['0']))


def _scalar():
    return HirLiteral(cpp_type=_i4())


def test_triplet_keeps_dimension():
    assert subscript_is_triplet([None, None])
    assert subscript_keeps_dimension([None, None])


def test_vector_subscript_keeps_dimension():
    # The regression: this answered False, so `a(:,v)` was rank 1.
    assert not subscript_is_triplet(_vector())
    assert subscript_is_array_valued(_vector())
    assert subscript_keeps_dimension(_vector())


def test_scalar_subscript_removes_dimension():
    assert not subscript_keeps_dimension(_scalar())


def test_part_ref_of_array_is_a_vector_subscript():
    # A whole-array part reference denotes an array even when its VALUE type
    # still reads as the scalar component (the flag outranks the type).
    node = _scalar()
    node.part_ref_of_array = True
    assert subscript_is_array_valued(node)
    assert subscript_keeps_dimension(node)


def test_a_rank2_section_counts_both_dimensions():
    # `a(:,v)` — the mixed case that was rank 1.  Both subscripts keep.
    keep = [i for i in ([None, None], _vector())
            if subscript_keeps_dimension(i)]
    assert len(keep) == 2


def test_an_element_reference_counts_no_dimension():
    keep = [i for i in (_scalar(), _scalar()) if subscript_keeps_dimension(i)]
    assert keep == []
