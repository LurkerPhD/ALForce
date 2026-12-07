"""Semantic constant array intrinsics, including empty and invalid operands."""

import pytest

from alforce.hir.semantic_values import ConstArrayValue, IntrinsicCategory
from alforce.passes.solve_array_const import (
    MAX_CONST_ARRAY_ELEMENTS, _fold_group, _identity_for_reduction,
    apply_binary_semantic_const, apply_unary_semantic_const, coerce_const_for_decl,
    coerce_scalar_to_type, default_scalar_for_type, eval_dot_product_const,
    eval_const_array_subscript, eval_reshape_const,
    eval_findloc_const, eval_matmul_const, eval_minmaxloc_const, eval_reduction_const,
    eval_transfer_bytes_for_const, eval_transfer_const, eval_transpose_const,
    infer_const_array_element_type,
)
from alforce.passes.solve_const import (
    apply_binary_const, apply_unary_const, char_len_value, make_intrinsic_type,
)


def vector(*values):
    return ConstArrayValue((len(values),), values, (1,))


def array(shape, *values):
    return ConstArrayValue(shape, values, (1,) * len(shape))


@pytest.mark.parametrize(("op", "values", "expected"), [
    ("SUM", (3, -2, 8), 9), ("SUM", (2.5, -0.5), 2.0),
    ("SUM", (1 + 2j, -(2 + 3j)), -1 - 1j), ("SUM", (True, 1), None),
    ("SUM", (1, False), None), ("SUM", (2, "text"), None),
    ("PRODUCT", (2, -3, 4), -24), ("PRODUCT", (1.5, 4.0), 6.0),
    ("PRODUCT", (1 + 1j, 1 - 1j), 2 + 0j), ("PRODUCT", (2, False), None),
    ("PRODUCT", ("text", 2), None),
    ("COUNT", (False, True, True), 2), ("ANY", (False, True), True),
    ("ALL", (True, False), False), ("PARITY", (True, False, True), False),
    ("PARITY", (True, True, True), True),
    ("IALL", (0b1110, 0b1011, 0b0111), 2), ("IANY", (2, 4, 8), 14),
    ("IPARITY", (2, 4, 2), 4), ("IANY", (1, False), None), ("IALL", ("text",), None),
    ("NORM2", (3.0, 4.0), 5.0), ("NORM2", (False, 4.0), None),
    ("MINVAL", ("zz", "aa", "bb"), "aa"), ("MAXVAL", ("zz", "aa", "bb"), "zz"),
    ("MINVAL", ("aa", 2), None), ("MAXVAL", (False, 2), None),
    ("UNSUPPORTED", (1,), None),
])
def test_scalar_reduction_respects_the_operand_domain(op, values, expected):
    result = eval_reduction_const(op, vector(*values), None, None)
    assert type(result) is type(expected)
    assert result == expected


@pytest.mark.parametrize(("op", "expected"), [
    ("ANY", False), ("ALL", True), ("PARITY", False), ("COUNT", 0),
    ("IALL", -1), ("IANY", 0), ("IPARITY", 0), ("NORM2", 0.0), ("UNKNOWN", None),
])
def test_empty_reduction_uses_the_operation_identity(op, expected):
    result = eval_reduction_const(op, vector(), 1, None)
    assert type(result) is type(expected)
    assert result == expected


@pytest.mark.parametrize(("category", "sum_identity", "product_identity"), [
    (IntrinsicCategory.INTEGER, 0, 1),
    (IntrinsicCategory.REAL, 0.0, 1.0),
    (IntrinsicCategory.COMPLEX, 0j, 1 + 0j),
    (IntrinsicCategory.CHARACTER, None, None),
])
def test_empty_sum_and_product_keep_the_declared_element_type(category, sum_identity, product_identity):
    element_type = make_intrinsic_type(category, None)
    for op, expected in (("SUM", sum_identity), ("PRODUCT", product_identity)):
        result = eval_reduction_const(op, vector(), None, None, elem_type=element_type)
        assert type(result) is type(expected)
        assert result == expected


def test_empty_minimum_and_maximum_use_their_declared_model_limits():
    integer_i1 = make_intrinsic_type(IntrinsicCategory.INTEGER, 1)
    real_r8 = make_intrinsic_type(IntrinsicCategory.REAL, 8)
    character = make_intrinsic_type(IntrinsicCategory.CHARACTER, 1, 3)
    assert eval_reduction_const("MINVAL", vector(), None, None, elem_type=integer_i1) == 127
    assert eval_reduction_const("MAXVAL", vector(), None, None, elem_type=real_r8) == -float.fromhex("0x1.fffffffffffffp+1023")
    assert eval_reduction_const("MINVAL", vector(), None, None, elem_type=character) == "\xff" * 3
    assert eval_reduction_const("MAXVAL", vector(), None, None, elem_type=character) == "\x00" * 3
    assert eval_reduction_const("MINVAL", vector(), None, None) is None


@pytest.mark.parametrize(("op", "values", "expected"), [
    ("PRODUCT", (3,), 1), ("PRODUCT", (3.0,), 1.0), ("PRODUCT", (3j,), 1 + 0j),
    ("PRODUCT", (False,), None), ("SUM", (True,), None),
    ("MINVAL", (4,), 32767), ("MAXVAL", (1.0,), -float.fromhex("0x1.fffffep+127")),
    ("MAXVAL", ("word",), "\0" * 4), ("MINVAL", (True,), None),
])
def test_masking_all_values_retains_the_identity_of_the_input_type(op, values, expected):
    result = eval_reduction_const(op, vector(*values), None, False, int_w=2)
    assert type(result) is type(expected)
    assert result == expected


def test_dimension_reduction_keeps_remaining_extents_and_handles_empty_slices():
    grid = array((2, 3), 1, 2, 3, 4, 5, 6)
    mask = array((2, 3), True, False, False, False, True, True)
    assert eval_reduction_const("SUM", grid, 1, mask) == vector(1, 0, 11)
    assert eval_reduction_const("PRODUCT", grid, 2, None) == vector(15, 48)
    assert eval_reduction_const("SUM", vector(1, 2), 1, None) == 3
    assert eval_reduction_const("SUM", grid, 3, None) is None
    assert eval_reduction_const("SUM", grid, None, vector(True)) is None
    assert eval_reduction_const("SUM", grid, None, array((2, 3), True, True, True, True, True, 1)) is None
    assert eval_reduction_const("SUM", grid, None, 1) is None
    assert eval_reduction_const("ALL", array((0, 2)), 1, None) == vector(True, True)
    assert eval_reduction_const("ALL", array((0, 2)), 2, None) == vector()
    assert eval_reduction_const("SUM", array((0, 2)), 1, None) is None
    assert eval_reduction_const("SUM", array((2, 2), 1, 2, "text", 4), 1, None) is None


@pytest.mark.parametrize(("left", "right", "expected"), [
    (vector(1 + 2j, 3), vector(2, 1j), 2 - 1j),
    (vector(1.5, 2), vector(2, 2), 7.0), (vector(), vector(), 0),
    (vector(True, False), vector(False, True), False),
    (vector(2, "text"), vector(3, 4), None), (vector(2), vector(True), None),
    (vector(2), vector(1, 2), None), (array((1, 1), 4), vector(1), None),
])
def test_dot_product_conjugates_complex_input_and_rejects_nonconforming_operands(left, right, expected):
    result = eval_dot_product_const(left, right)
    assert type(result) is type(expected)
    assert result == expected


@pytest.mark.parametrize(("left", "right", "expected"), [
    (array((2, 2), 1, 2, 3, 4), array((2, 2), 5, 6, 7, 8), array((2, 2), 23, 34, 31, 46)),
    (array((2, 2), 1, 2, 3, 4), vector(5, 6), vector(23, 34)),
    (vector(5, 6), array((2, 2), 1, 2, 3, 4), vector(17, 39)),
    (array((2, 2), True, False, False, True), array((2, 2), False, True, True, False),
     array((2, 2), False, True, True, False)),
    (array((2, 2), True, False, False, True), vector(True, False), vector(True, False)),
    (vector(False, True), array((2, 2), True, False, False, True), vector(False, True)),
    (array((1, 1), 2j), array((1, 1), 3j), array((1, 1), -6 + 0j)),
    (array((1, 1), "text"), array((1, 1), 3), None),
    (array((1, 1), "text"), vector(3), None), (vector(3), array((1, 1), True), None),
    (array((2, 1), 1, 2), array((2, 1), 1, 2), None),
    (array((2, 1), 1, 2), vector(1, 2), None),
    (vector(1, 2), array((1, 2), 1, 2), None), (vector(1), vector(2), None),
    (array((1, 1, 1), 1), vector(1), None),
])
def test_matmul_uses_the_fortran_contraction_and_preserves_result_rank(left, right, expected):
    assert eval_matmul_const(left, right) == expected


def test_location_reductions_return_zero_for_empty_arrays_and_invalid_inputs_are_rejected():
    empty = array((0, 2))
    for locate in (
        lambda arr, dim, mask: eval_minmaxloc_const("MINLOC", arr, dim, mask),
        lambda arr, dim, mask: eval_findloc_const(arr, 3, dim, mask),
    ):
        assert locate(empty, None, None) == vector(0, 0)
        assert locate(empty, 1, None) == vector(0, 0)
        assert locate(empty, 2, None) == vector()
        assert locate(vector(), 1, None) == 0
        assert locate(array((), 3), None, None) is None
        assert locate(vector(1, 2), 2, None) is None
        assert locate(vector(1, 2), None, vector(True)) is None
        assert locate(vector(1, 2), None, vector(True, 0)) is None
        assert locate(vector(1, 2), None, 1) is None


def test_minmaxloc_uses_one_based_locations_even_with_custom_lower_bounds():
    matrix = ConstArrayValue((2, 3), (2, 1, 9, 9, 9, 3), (-4, 0))
    mask = array((2, 3), True, False, True, True, False, False)
    assert eval_minmaxloc_const("MAXLOC", matrix, None, None) == vector(1, 2)
    assert eval_minmaxloc_const("MAXLOC", matrix, None, None, back=True) == vector(1, 3)
    assert eval_minmaxloc_const("MAXLOC", matrix, 1, mask, back=True) == vector(1, 2, 0)
    assert eval_minmaxloc_const("MINLOC", matrix, 1, None) == vector(2, 1, 2)
    assert eval_minmaxloc_const("MINLOC", matrix, 2, None) == vector(1, 1)
    assert eval_minmaxloc_const("MAXLOC", matrix, None, False) == vector(0, 0)
    assert eval_minmaxloc_const("MAXLOC", matrix, None, mask) == vector(1, 2)


@pytest.mark.parametrize(("op", "values", "dim", "mask", "back", "expected"), [
    ("MINLOC", ("b", "a ", "a"), 1, None, False, 2),
    ("MINLOC", ("b", "a ", "a"), 1, None, True, 3),
    ("MAXLOC", ("a", "b ", "b"), 1, None, False, 2),
    ("MAXLOC", ("a", "b ", "b"), 1, None, True, 3),
    ("MINLOC", (float("nan"), 4.0, float("nan"), 3.0), 1, None, False, 4),
    ("MAXLOC", (1, 2), 1, False, False, 0),
    ("MAXLOC", (1, 2), 1, vector(False, True), False, 2),
    ("MAXLOC", (1, True), 1, None, False, None),
    ("MAXLOC", (2, "text"), None, None, False, None),
])
def test_location_order_handles_padding_ties_nan_and_mask(op, values, dim, mask, back, expected):
    assert eval_minmaxloc_const(op, vector(*values), dim, mask, back) == expected


def test_locations_in_dimension_slices_reject_mixed_noncomparable_values():
    invalid = array((2, 2), 1, 2, "text", 3)
    assert eval_minmaxloc_const("MAXLOC", invalid, 1, None) is None


def test_findloc_finds_first_or_last_match_independently_in_each_slice():
    matrix = array((2, 3), 4, 4, 1, 4, 0, 0)
    mask = array((2, 3), False, True, True, False, True, False)
    assert eval_findloc_const(matrix, 4, 1, None) == vector(1, 2, 0)
    assert eval_findloc_const(matrix, 4, 1, None, back=True) == vector(2, 2, 0)
    assert eval_findloc_const(matrix, 4, 1, mask) == vector(2, 0, 0)
    assert eval_findloc_const(matrix, 4, 2, None, back=True) == vector(1, 2)
    assert eval_findloc_const(matrix, 4, None, mask) == vector(2, 1)
    assert eval_findloc_const(matrix, 4, None, False) == vector(0, 0)


@pytest.mark.parametrize(("values", "target", "back", "expected"), [
    (("AB", "AB "), "AB  ", True, 2), ((True, False), False, False, 2), ((1, False), True, False, 0),
    (("1", "2"), 1, False, 0), ((1 + 2j, 3), 1 + 2j, False, 1), ((1, 2, 1), 1, True, 3),
])
def test_findloc_respects_intrinsic_equality_and_logical_is_not_integer(values, target, back, expected):
    assert eval_findloc_const(vector(*values), target, 1, None, back) == expected


@pytest.mark.parametrize(("category", "value", "expected", "default"), [
    (IntrinsicCategory.INTEGER, -3.8 + 5j, -3, 0),
    (IntrinsicCategory.INTEGER, False, None, 0),
    (IntrinsicCategory.REAL, -3 + 5j, -3.0, 0.0),
    (IntrinsicCategory.REAL, "text", None, 0.0),
    (IntrinsicCategory.COMPLEX, 4.5, 4.5 + 0j, 0j),
    (IntrinsicCategory.COMPLEX, False, None, 0j),
    (IntrinsicCategory.LOGICAL, False, False, False),
    (IntrinsicCategory.LOGICAL, 1, None, False),
    (IntrinsicCategory.CHARACTER, "letter", "let", "   "),
    (IntrinsicCategory.CHARACTER, "q", "q  ", "   "),
    (IntrinsicCategory.CHARACTER, 7, None, "   "),
])
def test_declaration_scalar_conversion_enforces_the_target_type(category, value, expected, default):
    target = make_intrinsic_type(category, None, char_len_val=3)
    converted = coerce_scalar_to_type(value, target)
    assert type(converted) is type(expected)
    assert converted == expected
    fill = default_scalar_for_type(target)
    assert type(fill) is type(default)
    assert fill == default


def test_declaration_array_conversion_broadcasts_coerces_and_preserves_its_bounds():
    integers = make_intrinsic_type(IntrinsicCategory.INTEGER, 4)
    assert coerce_const_for_decl(1.9, integers, (2, 2), (-2, 0)) == ConstArrayValue((2, 2), (1, 1, 1, 1), (-2, 0))
    assert coerce_const_for_decl(vector(2.9, -1.1), integers, (2,)) == vector(2, -1)
    assert coerce_const_for_decl(vector(1), integers, None) is None
    assert coerce_const_for_decl(vector(1), integers, (2,)) is None
    assert coerce_const_for_decl(False, integers, (2,)) is None
    assert coerce_const_for_decl(vector(1, False), integers, (2,)) is None
    character = make_intrinsic_type(IntrinsicCategory.CHARACTER, None)
    assert default_scalar_for_type(character) == " "
    assert coerce_const_for_decl(vector("a", "long"), character, (2,)) == vector("a   ", "long")
    inferred = infer_const_array_element_type(vector("a", "long"))
    assert inferred.category is IntrinsicCategory.CHARACTER
    assert char_len_value(inferred) == 4
    assert infer_const_array_element_type(vector()) is None
    assert infer_const_array_element_type(vector(1), kind_override=integers) is integers


@pytest.mark.parametrize(("op", "left", "right", "expected"), [
    ("-", vector(3, 4), vector(1, 2), vector(2, 2)),
    ("-", vector(3, 4), 1, vector(2, 3)), ("-", 1, vector(3, 4), vector(-2, -3)),
    ("/", vector(1, 2), vector(1, 0), None), ("/", 1, vector(1, 0), None),
    ("/", vector(1, 2), 0, None), ("+", vector(1, 2), vector(1), None),
])
def test_binary_array_arithmetic_broadcasts_scalars_and_rejects_invalid_elements(op, left, right, expected):
    assert apply_binary_semantic_const(op, left, right, apply_binary_const) == expected


def test_unary_array_arithmetic_produces_a_one_based_value_of_the_same_shape():
    values = ConstArrayValue((2, 1), (1, -2), (-1, 0))
    assert apply_unary_semantic_const("-", values, apply_unary_const) == array((2, 1), -1, 2)
    assert apply_unary_semantic_const(".NOT.", vector(True, False), apply_unary_const) == vector(False, True)
    assert apply_unary_semantic_const(".NOT.", vector(True, 1), apply_unary_const) is None


@pytest.mark.parametrize(("category", "kind", "value", "raw_hex"), [
    (IntrinsicCategory.LOGICAL, 2, True, "01 00"), (IntrinsicCategory.LOGICAL, 4, False, "00 00 00 00"),
    (IntrinsicCategory.REAL, 4, 1.5, "00 00 c0 3f"), (IntrinsicCategory.REAL, 8, 1.5, "00 00 00 00 00 00 f8 3f"),
    (IntrinsicCategory.COMPLEX, 4, 1 + 2j, "00 00 80 3f 00 00 00 40"),
    (IntrinsicCategory.COMPLEX, 8, 1 + 2j, "00 00 00 00 00 00 f0 3f 00 00 00 00 00 00 00 40"),
])
def test_transfer_packs_and_unpacks_each_declared_storage_width(category, kind, value, raw_hex):
    target = make_intrinsic_type(category, kind)
    raw = bytes.fromhex(raw_hex)
    assert eval_transfer_bytes_for_const(value, target) == raw
    result = eval_transfer_const(None, target, 0, None, raw_source_bytes=raw)
    assert type(result) is type(value)
    assert result == value


@pytest.mark.parametrize(("operation", "sample", "identity"), [
    ("ANY", True, False), ("ALL", False, True), ("PARITY", True, False),
    ("COUNT", False, 0), ("IALL", 6, -1), ("IANY", 6, 0), ("IPARITY", 6, 0),
    ("NORM2", 4.0, 0.0), ("MINVAL", 5, None),
])
def test_reduction_identity_helper_preserves_logical_and_numeric_identities(operation, sample, identity):
    result = _identity_for_reduction(operation, sample)
    assert type(result) is type(identity)
    assert result == identity


def test_reduction_group_can_infer_its_identity_from_the_first_operand():
    assert _fold_group("SUM", [1j, 3j], sample=None) == 4j
    assert _fold_group("SUM", [False, True], sample=None) is None


def test_transpose_rejects_non_matrices_and_reverses_the_shape_of_an_empty_matrix():
    assert eval_transpose_const(vector(1, 2)) is None
    assert eval_transpose_const(array((2, 0))) == array((0, 2))


def test_transfer_zero_extends_short_numeric_storage_and_respects_mold_shape():
    logical = make_intrinsic_type(IntrinsicCategory.LOGICAL, 4)
    real = make_intrinsic_type(IntrinsicCategory.REAL, 4)
    complex_type = make_intrinsic_type(IntrinsicCategory.COMPLEX, 4)
    words = make_intrinsic_type(IntrinsicCategory.INTEGER, 2)
    assert eval_transfer_const(None, logical, 0, None, raw_source_bytes=b"\x01") is True
    assert eval_transfer_const(None, logical, 1, 2, raw_source_bytes=b"\x01") == vector(True, False)
    assert eval_transfer_const(None, real, 0, None, raw_source_bytes=b"") == 0.0
    assert eval_transfer_const(None, complex_type, 0, None, raw_source_bytes=bytes.fromhex("00 00 80 3f")) == 1 + 0j
    assert eval_transfer_const(None, words, 1, None, raw_source_bytes=b"") == vector()
    assert eval_transfer_const(None, words, 1, -2, raw_source_bytes=b"\x01") == vector()


def test_transfer_pads_character_storage_and_refuses_unknown_mold_length():
    fixed_text = make_intrinsic_type(IntrinsicCategory.CHARACTER, 1, 3)
    unknown_length = make_intrinsic_type(IntrinsicCategory.CHARACTER, 1)
    real = make_intrinsic_type(IntrinsicCategory.REAL, 4)
    empty_text = make_intrinsic_type(IntrinsicCategory.CHARACTER, 1, 0)
    assert eval_transfer_bytes_for_const("a", fixed_text) == b"a  "
    assert eval_transfer_bytes_for_const("alphabet", fixed_text) == b"alp"
    assert eval_transfer_bytes_for_const(2, real) == bytes.fromhex("00 00 00 40")
    assert eval_transfer_const(None, fixed_text, 0, None, raw_source_bytes=b"A") == "A\0\0"
    assert eval_transfer_const(65, unknown_length, 0, None) is None
    assert eval_transfer_const(None, empty_text, 1, None, raw_source_bytes=b"") == vector()
    assert eval_transfer_const(65, empty_text, 1, MAX_CONST_ARRAY_ELEMENTS + 1) is None


def test_constant_subscript_rejects_unregistered_selector_before_reading_values():
    values = array((2, 2), 11, 21, 12, 22)

    assert eval_const_array_subscript(values, ((None, None, None), 2)) == vector(12, 22)
    assert eval_const_array_subscript(values, ((None, None, None), True)) is None


def test_reshape_refuses_an_incomplete_permutation_instead_of_publishing_partial_values(monkeypatch):
    from alforce.passes import solve_array_const

    values = vector(1, 2, 3, 4)
    shape = vector(2, 2)
    order = vector(2, 1)
    assert eval_reshape_const(values, shape, None, order) == array((2, 2), 1, 3, 2, 4)

    monkeypatch.setattr(solve_array_const, "_col_major_strides", lambda _shape: (1, 1))

    assert eval_reshape_const(values, shape, None, order) is None


def test_transfer_rejects_absent_input_and_prevents_oversize_result():
    words = make_intrinsic_type(IntrinsicCategory.INTEGER, 2)
    assert eval_transfer_const(None, words, 0, None) is None
    assert eval_transfer_const(None, words, 1, MAX_CONST_ARRAY_ELEMENTS + 1, raw_source_bytes=b"") is None
    assert eval_transfer_const(None, words, 1, 2, raw_source_bytes=b"\x01\x00\x02\x00") == vector(1, 2)


def test_transfer_does_not_publish_prefix_bytes_if_a_source_element_cannot_be_packed(monkeypatch):
    from alforce.passes import solve_array_const

    words = make_intrinsic_type(IntrinsicCategory.INTEGER, 2)
    values = vector(1, 2, 3)
    assert eval_transfer_bytes_for_const(values, words) == b"\x01\x00\x02\x00\x03\x00"
    pack = solve_array_const._pack_scalar_bytes

    def fail_on_second(value, texpr, int_width, real_width):
        if value == 2:
            return None
        return pack(value, texpr, int_width, real_width)

    monkeypatch.setattr(solve_array_const, "_pack_scalar_bytes", fail_on_second)

    assert eval_transfer_bytes_for_const(values, words) is None
    assert eval_transfer_const(values, words, 1, None, src_type=words) is None


@pytest.mark.parametrize(
    "raw,zero_length_character",
    [(b"\x01\x00\x02\x00", False), (b"", True)],
    ids=["ordinary-element", "zero-length-character"],
)
def test_transfer_refuses_the_result_when_an_element_cannot_be_decoded(monkeypatch, raw, zero_length_character):
    from alforce.passes import solve_array_const

    mold = (
        make_intrinsic_type(IntrinsicCategory.CHARACTER, 1, 0)
        if zero_length_character else make_intrinsic_type(IntrinsicCategory.INTEGER, 2)
    )
    assert eval_transfer_const(None, mold, 1, 2, raw_source_bytes=raw) == (
        vector("", "") if zero_length_character else vector(1, 2)
    )
    unpack = solve_array_const._unpack_scalar_bytes
    failing_chunk = b"" if zero_length_character else b"\x02\x00"

    def fail_on_chunk(chunk, texpr, int_width, real_width):
        if chunk == failing_chunk:
            return None
        return unpack(chunk, texpr, int_width, real_width)

    monkeypatch.setattr(solve_array_const, "_unpack_scalar_bytes", fail_on_chunk)

    assert eval_transfer_const(None, mold, 1, 2, raw_source_bytes=raw) is None
