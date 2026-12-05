"""Constant evaluation preserves Fortran values, kinds, and invalid outcomes."""

import math
from textwrap import dedent

import pytest

from src.hir.guards import GuardArena
from src.hir.semantic_builder import SemanticBuilder
from src.hir.semantic_values import (
    CompilationID, ConstArrayValue, ExpansionID, FileCompileOptions, FileID,
    IntrinsicCategory, NodeID, OriginID, ScopeID, ScopeKind, SourceSpan, StorageKind,
)
from src.hir.source_model import SourceNode, SourceNodeKind
from src.passes.infrastructure import PassContext
from src.passes.pipeline_def import create_full_pipeline
from src.passes.solve_array_const import (
    MAX_CONST_ARRAY_ELEMENTS, eval_const_array_subscript, eval_cshift_const,
    eval_eoshift_const, eval_merge_const, eval_pack_const, eval_reshape_const,
    eval_spread_const, eval_transfer_bytes_for_const, eval_transfer_const, eval_unpack_const,
)
from src.passes.solve_const import (
    GuardConstEvaluator, apply_binary_const, apply_unary_const, make_intrinsic_type,
)
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


@pytest.mark.parametrize(("operator", "operand", "expected"), [
    ("+", -5, -5), ("+", True, None), ("-", 2.5, -2.5), ("-", 1 + 3j, -1 - 3j),
    ("-", "word", None), (".NOT.", True, False), (".NOT.", False, True),
    (".NOT.", 7, None), (".BOGUS.", 1, None),
])
def test_unary_constant_operators_distinguish_logical_and_numeric_values(operator, operand, expected):
    result = apply_unary_const(operator, operand)
    assert type(result) is type(expected)
    assert result == expected


@pytest.mark.parametrize(("operator", "left", "right", "expected"), [
    ("//", "left ", "right", "left right"), ("//", "left", 7, None),
    (".EQ.", "q", "q  ", True), (".NE.", "q", "q  ", False), ("<", "a", "b", True),
    (".LE.", "a  ", "a", True), (".GT.", "two", "three", True), (">=", "a", "b", False),
    ("+", "left", "right", None), ("==", "2", 2, None),
    (".AND.", True, False, False), (".OR.", False, True, True),
    (".EQV.", False, False, True), (".NEQV.", True, False, True), (".AND.", 1, True, None),
    ("+", True, 1, None), ("*", 1, True, None),
    ("+", 1 + 2j, 3, 4 + 2j), ("-", 3, 1 + 2j, 2 - 2j), ("*", 1 + 2j, 3j, -6 + 3j),
    ("/", 2 + 4j, 2, 1 + 2j), ("/", 2j, 0j, None), ("**", 1j, 2, -1 + 0j),
    ("**", 0j, -1, None), ("==", 2 + 0j, 2, True), ("/=", 2j, 1j, True),
    ("<", 2j, 3j, None),
    ("+", 2, 3, 5), ("-", 2, 3, -1), ("*", 2, 3, 6), ("**", 2, 3, 8),
    ("/", -9, 4, -2), ("/", -9, -4, 2), ("/", 9.0, 4, 2.25), ("/", 3, 0, None),
    ("**", 0, -1, None), (".EQ.", 3, 3.0, True), (".NE.", 3, 2.0, True),
    ("<", 3, 2, False), ("<=", 2.0, 2, True), (">", 2, 2, False), (">=", 2, 1.5, True),
    (".BOGUS.", 1, 2, None),
])
def test_binary_constant_operators_preserve_types_and_refuse_invalid_operands(operator, left, right, expected):
    result = apply_binary_const(operator, left, right)
    assert type(result) is type(expected)
    assert result == expected


@pytest.fixture
def scalar_eval():
    arena = GuardArena()
    builder = SemanticBuilder(CompilationID("intrinsic-unit", (), (), "sem"), arena.snapshot())
    file_id = FileID(("intrinsic.f90",))
    origin = OriginID(file_id, SourceSpan(1, 1, 1, 8), ExpansionID(None, (), 0))
    node_id = NodeID(origin, ("intrinsic", 0))
    scope = ScopeID(file_id, None, ScopeKind.PROGRAM, node_id)
    node = SourceNode(node_id, SourceNodeKind.EXPRESSION, origin, arena.true(), ())
    builder.add_scope(scope)
    builder.set_file_compile_options({file_id: FileCompileOptions(int_width=4, real_width=8)})
    evaluator = GuardConstEvaluator(builder, arena, {}, {}, int_w=8, real_w=4)

    def evaluate(name, operands):
        return evaluator._eval_scalar_intrinsic_vals(name, operands, node, [], scope, arena.true())

    return evaluate


@pytest.mark.parametrize(("name", "operands", "expected"), [
    ("ABS", (-7,), 7), ("CABS", (3 + 4j,), 5.0), ("ABS", (True,), None),
    ("INT", (-2.75 + 5j,), -2), ("REAL", (5,), 5.0), ("DBLE", ("five",), None),
    ("SQRT", (9,), 3.0), ("SQRT", (-1,), None), ("EXP", (0,), 1.0), ("EXP", (False,), None),
    ("LOG", (1,), 0.0), ("LOG", (0,), None), ("LOG10", (1000,), 3.0), ("LOG10", (-2,), None),
    ("SIN", (0,), 0.0), ("COS", (0,), 1.0), ("TAN", (0,), 0.0),
    ("ASIN", (-1,), -math.pi / 2), ("ACOS", (-1,), math.pi),
    ("ASIN", (2,), None), ("ACOS", (-2,), None), ("SIN", (True,), None),
    ("ATAN", (1,), math.pi / 4), ("ATAN", (-1, -1), -3 * math.pi / 4),
    ("ATAN2", (1, -1), 3 * math.pi / 4), ("ATAN2", (True, 1), None), ("ATAN2", (1,), None),
    ("SINH", (0,), 0.0), ("COSH", (0,), 1.0), ("TANH", (0,), 0.0),
    ("SIND", (30,), 0.5), ("COSD", (60,), 0.5), ("TAND", (45,), 1.0),
    ("ATAND", (1,), 45.0), ("COSD", (True,), None),
    ("ADJUSTL", (" a  ",), "a   "), ("ADJUSTR", (" a  ",), "   a"), ("ADJUSTL", (3,), None),
    ("LEN_TRIM", (" ab  ",), 3), ("TRIM", (" ab  ",), " ab"), ("TRIM", (True,), None),
    ("REPEAT", ("ab", 2), "abab"), ("REPEAT", ("ab", 0), ""), ("REPEAT", ("ab", -1), None),
    ("ACHAR", (65,), "A"), ("CHAR", (256,), None), ("CHAR", (True,), None),
    ("IACHAR", ("Az",), 65), ("ICHAR", ("",), None),
    ("FLOOR", (-2.1,), -3), ("CEILING", (-2.1,), -2), ("NINT", (-2.5,), -3),
    ("ANINT", (2.5,), 3.0), ("ANINT", (False,), None),
    ("MOD", (-7, 3), -1), ("MOD", (7, -3), 1), ("MOD", (7.5, -3), 1.5), ("MOD", (7, 0), None),
    ("MOD", (1j, 2), None), ("MOD", (True, 1), None),
    ("INDEX", ("aaaa", "aa"), 1), ("INDEX", ("aaaa", "aa", True), 3), ("INDEX", ("aa", "x"), 0),
    ("INDEX", ("aa", "", False), 1), ("INDEX", ("aa", "", True), 3),
    ("INDEX", ("aa", "a", 1), None), ("INDEX", ("aa", 3), None),
    ("SCAN", ("abcba", "b"), 2), ("SCAN", ("abcba", "b", True), 4), ("SCAN", ("abc", "z"), 0),
    ("VERIFY", ("abca", "a"), 2), ("VERIFY", ("abca", "a", True), 3), ("VERIFY", ("aa", "a"), 0),
    ("MIN", ("b", "a  "), "a  "), ("MAX", ("b", "a  "), "b  "),
    ("MIN0", (-1, 2), -1), ("MAX", (1, 2.5), 2.5), ("MAX", ("text", 1), None),
    ("MASKL", (0,), 0), ("MASKL", (4,), -268435456), ("MASKL", (33,), None),
    ("MASKR", (4,), 15), ("MASKR", (32,), -1), ("MASKR", (-1,), None), ("MASKR", (True,), None),
    ("POPCNT", (-1,), 32), ("POPPAR", (7,), 1), ("LEADZ", (0,), 32), ("LEADZ", (8,), 28),
    ("TRAILZ", (0,), 32), ("TRAILZ", (8,), 3),
    ("ISHFT", (-1, -1), 2147483647), ("ISHFT", (1, 31), -2147483648), ("ISHFT", (1, 32), 0),
    ("ISHFT", (True, 1), None), ("ISHFTC", (0xA8, 1, 4), 0xA1),
    ("ISHFTC", (0xA8, 4, 4), 0xA8), ("ISHFTC", (1, -1), -2147483648),
    ("ISHFTC", (1, 1, 0), None), ("ISHFTC", (1, 1, 33), None),
    ("UNKNOWN_INTRINSIC", (1,), None),
])
def test_elemental_scalar_kernel_preserves_fortran_numeric_and_character_rules(scalar_eval, name, operands, expected):
    result = scalar_eval(name, operands)
    assert type(result) is type(expected)
    if isinstance(expected, float):
        assert result == pytest.approx(expected)
    else:
        assert result == expected


def _solve_parameter_declarations(tmp_path, declarations, *, preprocess=False, imports=()):
    source = tmp_path / ("parameters.F90" if preprocess else "parameters.f90")
    source.write_text("\n".join([
        "program example", *imports, "implicit none", dedent(declarations), "end program", "",
    ]), encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "parameters", "path": str(source), "flags": {}}, [str(tmp_path)], "gfortran",
    )
    parsed = _parse_file_worker(preproc)
    assert parsed["status"] == "ok", parsed.get("errors")
    ctx = PassContext.from_config({"int_width": 4, "real_width": 4, "fortran_compiler": "gfortran"})
    pipeline = create_full_pipeline()
    pipeline.stop_after = "semantic-seal"
    result = pipeline.run(ctx, {"step": "parse", "files": [parsed]})
    return ctx, result


def _fold_parameters(tmp_path, declarations, *, imports=()):
    ctx, result = _solve_parameter_declarations(tmp_path, declarations, imports=imports)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    return {
        name.emitted_name: value.cases[0].value
        for entity in program.entities
        if (value := program.constant_value(entity.entity_id)) is not None and value.cases
        for name in program.names_for(entity.entity_id)
    }


def test_elemental_intrinsics_broadcast_scalars_and_preserve_element_order(tmp_path):
    values = _fold_parameters(tmp_path, '''
        logical, parameter :: reverse(2) = [.false., .true.]
        integer, parameter :: found(2) = index('aaaa', 'aa', back=reverse)
        integer, parameter :: shifts(2) = ishft([1, 8], [2, -1])
        real, parameter :: roots(2) = sqrt([4.0, 9.0])
    ''')
    assert values["found"] == ConstArrayValue((2,), (1, 3), (1,))
    assert values["shifts"] == ConstArrayValue((2,), (4, 4), (1,))
    assert values["roots"] == ConstArrayValue((2,), (2.0, 3.0), (1,))


def test_shape_inquiries_preserve_declared_bounds_while_array_results_are_one_based(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer, parameter :: grid(-1:0,0:2) = reshape([1,2,3,4,5,6], [2,3])
        integer, parameter :: extents(2) = shape(grid)
        integer, parameter :: lower(2) = lbound(grid), upper(2) = ubound(grid)
        integer, parameter :: size_all = size(grid), size_second = size(grid, dim=2)
        integer, parameter :: lower_first = lbound(grid, dim=1), upper_second = ubound(grid, dim=2)
        integer, parameter :: rank_grid = rank(grid)
        integer, parameter :: storage = storage_size(1_8), bits = bit_size(1_2)
        integer, parameter :: bytes = sizeof(grid), scalar_bytes = sizeof(1_8)
    ''')
    assert values["grid"] == ConstArrayValue((2, 3), (1, 2, 3, 4, 5, 6), (-1, 0))
    assert values["extents"] == ConstArrayValue((2,), (2, 3), (1,))
    assert values["lower"] == ConstArrayValue((2,), (-1, 0), (1,))
    assert values["upper"] == ConstArrayValue((2,), (0, 2), (1,))
    assert (values["size_all"], values["size_second"], values["rank_grid"]) == (6, 3, 2)
    assert (values["lower_first"], values["upper_second"]) == (-1, 2)
    assert (values["storage"], values["bits"], values["bytes"], values["scalar_bytes"]) == (64, 16, 24, 8)


def test_matrix_transforms_fold_in_fortran_column_major_order(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer, parameter :: matrix(2,3) = reshape([1,2,3,4,5,6], [2,3])
        integer, parameter :: transposed(3,2) = transpose(matrix)
        integer, parameter :: applied(2) = matmul(matrix, [1,0,1])
        integer, parameter :: scalar_product = dot_product([1,2,3], [4,-5,6])
        logical, parameter :: logical_product = dot_product([.false.,.true.], [.true.,.true.])
        integer, parameter :: reshaped(2,2) = reshape([1,2,3], [2,2], pad=[9], order=[2,1])
    ''')
    assert values["transposed"] == ConstArrayValue((3, 2), (1, 3, 5, 2, 4, 6), (1, 1))
    assert values["applied"] == ConstArrayValue((2,), (6, 8), (1,))
    assert values["scalar_product"] == 12
    assert values["logical_product"] is True
    assert values["reshaped"] == ConstArrayValue((2, 2), (1, 3, 2, 9), (1, 1))


def test_pack_unpack_and_shifts_use_masks_and_boundary_values(tmp_path):
    values = _fold_parameters(tmp_path, '''
        logical, parameter :: mask(4) = [.true., .false., .true., .false.]
        integer, parameter :: source(4) = [10,20,30,40]
        integer, parameter :: packed(2) = pack(source, mask)
        integer, parameter :: padded(4) = pack(source, mask, vector=[5,6,7,8])
        integer, parameter :: unpacked(4) = unpack([10,30], mask, field=-1)
        integer, parameter :: rotated(4) = cshift(source, -1)
        integer, parameter :: shifted(4) = eoshift(source, 2, boundary=-9)
        integer, parameter :: copied(2,3) = spread([10,20], dim=2, ncopies=3)
    ''')
    assert values["packed"] == ConstArrayValue((2,), (10, 30), (1,))
    assert values["padded"] == ConstArrayValue((4,), (10, 30, 7, 8), (1,))
    assert values["unpacked"] == ConstArrayValue((4,), (10, -1, 30, -1), (1,))
    assert values["rotated"] == ConstArrayValue((4,), (40, 10, 20, 30), (1,))
    assert values["shifted"] == ConstArrayValue((4,), (30, 40, -9, -9), (1,))
    assert values["copied"] == ConstArrayValue((2, 3), (10, 20, 10, 20, 10, 20), (1, 1))


def test_reductions_use_dimension_masks_and_back_for_ties(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer, parameter :: matrix(2,3) = reshape([3,2,3,8,1,8], [2,3])
        integer, parameter :: totals(3) = sum(matrix, dim=1)
        integer, parameter :: selected = sum(matrix, matrix > 2)
        integer, parameter :: smallest = minval(matrix), largest = maxval(matrix)
        integer, parameter :: min_location(2) = minloc(matrix)
        integer, parameter :: max_location(2) = maxloc(matrix, back=.true.)
        integer, parameter :: found(2) = findloc(matrix, 3, back=.true.)
        integer, parameter :: matches = count(matrix == 8)
        logical, parameter :: is_any = any(matrix == 3), is_all = all(matrix > 0)
    ''')
    assert values["totals"] == ConstArrayValue((3,), (5, 11, 9), (1,))
    assert (values["selected"], values["smallest"], values["largest"], values["matches"]) == (22, 1, 8, 2)
    assert values["min_location"] == ConstArrayValue((2,), (1, 3), (1,))
    assert values["max_location"] == ConstArrayValue((2,), (2, 3), (1,))
    assert values["found"] == ConstArrayValue((2,), (1, 2), (1,))
    assert values["is_any"] is True and values["is_all"] is True


def _vector(*elements):
    return ConstArrayValue((len(elements),), elements, (1,))


@pytest.mark.parametrize(("specs", "expected"), [
    ((-1, 0), 1), ((0, 1), 4), ((0,), None), ((-2, 0), None),
    (((None, None, -1), 0), _vector(2, 1)), ((_vector(0, -1, 0), 1), _vector(4, 3, 4)),
    (((0, -1, 1), 2), _vector()), (((-1, 0, 0), 1), None),
    (((-2, 0, 1), 1), None), ((_vector(-1, 1), 0), None), ((_vector(False), 0), None),
    ((ConstArrayValue((1, 1), (-1,), (1, 1)), 0), None),
    (((None, None, None), 3), None), ((False, 0), None),
    (((None, None, -1), (None, None, -1)), ConstArrayValue((2, 3), (6, 5, 4, 3, 2, 1), (1, 1))),
])
def test_constant_subscripts_use_declared_bounds_and_section_order(specs, expected):
    array = ConstArrayValue((2, 3), (1, 2, 3, 4, 5, 6), (-1, 0))
    assert eval_const_array_subscript(array, specs) == expected


def test_empty_constant_sections_are_valid_while_scalar_subscripts_are_out_of_bounds():
    empty = ConstArrayValue((0,), (), (-3,))
    assert eval_const_array_subscript(empty, ((None, None, None),)) == _vector()
    assert eval_const_array_subscript(empty, (-3,)) is None


@pytest.mark.parametrize(("shape", "pad", "order", "expected"), [
    (_vector(), None, None, None), (_vector(-1), None, None, None),
    (_vector(True), None, None, None), (_vector(MAX_CONST_ARRAY_ELEMENTS + 1), None, None, None),
    (_vector(5), None, None, None), (_vector(5), _vector(), None, None),
    (_vector(5), _vector(8, 9), None, _vector(1, 2, 8, 9, 8)),
    (_vector(1, 2), None, _vector(1), None), (_vector(1, 2), None, _vector(1, 1), None),
    (_vector(1, 2), None, _vector(1, True), None),
    (_vector(0, 2), None, _vector(2, 1), ConstArrayValue((0, 2), (), (1, 1))),
])
def test_reshape_rejects_invalid_shape_and_order_and_reuses_pad_values(shape, pad, order, expected):
    assert eval_reshape_const(_vector(1, 2), shape, pad, order) == expected


def test_shift_arrays_and_boundaries_apply_per_column():
    array = ConstArrayValue((2, 2), (1, 2, 3, 4), (-1, 0))
    shifts = _vector(1, -1)
    bounds = _vector(9, 8)
    assert eval_cshift_const(array, shifts, 1) == ConstArrayValue((2, 2), (2, 1, 4, 3), (1, 1))
    assert eval_eoshift_const(array, shifts, bounds, 1, 0) == ConstArrayValue((2, 2), (2, 9, 8, 3), (1, 1))
    assert eval_eoshift_const(array, shifts, None, 1, 0) == ConstArrayValue((2, 2), (2, 0, 0, 3), (1, 1))
    assert eval_cshift_const(array, _vector(1), 1) is None
    assert eval_cshift_const(array, _vector(True, 1), 1) is None
    assert eval_cshift_const(array, 1, 3) is None
    assert eval_eoshift_const(array, shifts, _vector(9), 1, 0) is None
    assert eval_eoshift_const(array, _vector(1), bounds, 1, 0) is None
    assert eval_eoshift_const(array, _vector(1, False), bounds, 1, 0) is None
    assert eval_eoshift_const(array, 1, None, 0, 0) is None
    assert eval_cshift_const(_vector(), 1, 1) == _vector()
    assert eval_eoshift_const(_vector(), 1, None, 1, 0) == _vector()


def test_pack_unpack_and_merge_validate_logical_masks_and_shapes():
    data = _vector(1, 2, 3)
    mask = _vector(True, False, True)
    assert eval_pack_const(data, True, None) == data
    assert eval_pack_const(data, False, None) == _vector()
    assert eval_pack_const(data, _vector(True), None) is None
    assert eval_pack_const(data, _vector(True, 1, True), None) is None
    assert eval_pack_const(data, mask, _vector(99)) is None
    assert eval_unpack_const(_vector(10, 20), mask, data) == _vector(10, 2, 20)
    assert eval_unpack_const(_vector(10), mask, -1) is None
    assert eval_unpack_const(_vector(10, 20), mask, _vector(9)) is None
    assert eval_unpack_const(_vector(10), _vector(1), -1) is None
    assert eval_merge_const(9, 0, True) == 9
    assert eval_merge_const(9, 0, False) == 0
    assert eval_merge_const(9, 0, 1) is None
    assert eval_merge_const(data, 9, mask) == _vector(1, 9, 3)
    assert eval_merge_const(9, data, False) == data
    assert eval_merge_const(data, _vector(8), mask) is None
    assert eval_merge_const(data, 9, _vector(True, 0, True)) is None
    assert eval_spread_const(7, 1, 3) == _vector(7, 7, 7)
    assert eval_spread_const(7, 2, 3) is None
    assert eval_spread_const(data, 3, 1) is None
    assert eval_spread_const(data, 1, MAX_CONST_ARRAY_ELEMENTS) is None


def test_transfer_preserves_little_endian_storage_at_the_mold_width():
    integer = IntrinsicCategory.INTEGER
    i1, i2, i4 = (make_intrinsic_type(integer, width) for width in (1, 2, 4))
    assert eval_transfer_bytes_for_const(_vector(0x0102, -2), i2) == bytes.fromhex("02 01 fe ff")
    assert eval_transfer_const(0x01020304, i1, 1, None, src_type=i4) == _vector(4, 3, 2, 1)
    assert eval_transfer_const(0x01020304, i2, 0, None, src_type=i4) == 0x0304
    assert eval_transfer_const(None, i2, 1, 3, raw_source_bytes=bytes.fromhex("01 02 03")) == _vector(513, 3, 0)
    assert eval_transfer_const(None, i2, 1, None) is None
    assert eval_transfer_const(1, i2, 1, MAX_CONST_ARRAY_ELEMENTS + 1) is None
    empty_char = make_intrinsic_type(IntrinsicCategory.CHARACTER, 1, 0)
    assert eval_transfer_const(9, empty_char, 1, 2) == _vector("", "")


def test_intrinsic_conversion_uses_boz_storage_and_complex_parts(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer(1), parameter :: signed_pattern = int(z'FF', kind=1)
        integer(2), parameter :: pattern = int(z'8001', kind=2)
        real, parameter :: one = real(z'3F800000')
        real(8), parameter :: two = dble(z'4000000000000000')
        complex(8), parameter :: z = cmplx(3, -4, kind=8)
        complex(8), parameter :: reflected = conjg(z)
        complex(8), parameter :: copy = cmplx(reflected, kind=8)
        real(8), parameter :: imag_part = aimag(z), magnitude = abs(z)
        integer, parameter :: to_int = int(-3.5)
        real, parameter :: to_real = real(z)
    ''')
    assert (values["signed_pattern"], values["pattern"]) == (-1, -32767)
    assert (values["one"], values["two"]) == (1.0, 2.0)
    assert values["z"] == 3 - 4j
    assert values["reflected"] == values["copy"] == 3 + 4j
    assert (values["imag_part"], values["magnitude"]) == (-4.0, 5.0)
    assert (values["to_int"], values["to_real"]) == (-3, 3.0)


def test_real_and_integer_intrinsics_round_and_transfer_sign(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer, parameter :: low = floor(-2.25), high = ceiling(-2.25)
        integer, parameter :: nearest_integer = nint(-2.5)
        real, parameter :: nearest_real = anint(2.5)
        integer, parameter :: int_remainder = mod(-7,3), modulus = modulo(-7,3)
        real, parameter :: real_remainder = mod(-7.5,3.0), real_modulus = modulo(-7.5,3.0)
        real(8), parameter :: wide_modulus = modulo(7.5d0,-3.0d0)
        integer, parameter :: int_sign = sign(-4, 2), int_dim = dim(4, 7)
        real, parameter :: negative_zero_sign = sign(2.0, -0.0), real_dim = dim(7.5, 4.0)
        real(8), parameter :: wide_product = dprod(1.5, 2.0)
    ''')
    assert (values["low"], values["high"], values["nearest_integer"], values["nearest_real"]) == (-3, -2, -3, 3.0)
    assert (values["int_remainder"], values["modulus"]) == (-1, 2)
    assert (values["real_remainder"], values["real_modulus"], values["wide_modulus"]) == (-1.5, 1.5, -1.5)
    assert (values["int_sign"], values["int_dim"], values["negative_zero_sign"], values["real_dim"]) == (4, 0, -2.0, 3.5)
    assert values["wide_product"] == 3.0


def test_integer_intrinsics_apply_unsigned_comparison_and_kind_width(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer(1), parameter :: mask_left = maskl(2, kind=1), mask_right = maskr(4, kind=1)
        integer(1), parameter :: narrowed_not = not(0_1), lshift = ishft(1_1, 7)
        integer, parameter :: common = iand(14,11), combined = ior(8,2), bit_parity = ieor(15,10)
        integer, parameter :: leading = leadz(1_1), trailing = trailz(16_8), count_bits = popcnt(-1_2)
        logical, parameter :: ge = bge(-1,1), gt = bgt(1,-1), le = ble(1,-1), lt = blt(-1,1)
    ''')
    assert (values["mask_left"], values["mask_right"], values["narrowed_not"], values["lshift"]) == (-64, 15, -1, -128)
    assert (values["common"], values["combined"], values["bit_parity"]) == (10, 10, 5)
    assert (values["leading"], values["trailing"], values["count_bits"]) == (7, 4, 16)
    assert (values["ge"], values["gt"], values["le"], values["lt"]) == (True, False, True, False)


def test_named_constant_inquiries_keep_keyword_and_character_semantics(tmp_path):
    values = _fold_parameters(tmp_path, '''
        integer, parameter :: int_kind = selected_int_kind(r=3)
        integer, parameter :: real_kind = selected_real_kind(r=300,p=6)
        integer, parameter :: unsupported_radix = selected_real_kind(p=5,radix=10)
        integer, parameter :: char_kind = selected_char_kind('iso_10646')
        character(len=5), parameter :: text = ' ab '
        integer, parameter :: trimmed_len = len_trim(text), declared_len = len(text)
        character(len=3), parameter :: trimmed = trim(text)
        character(len=5), parameter :: left = adjustl(text), right = adjustr(text)
        character(len=4), parameter :: repeated = repeat('ab',2)
        character, parameter :: letter = achar(65), newline = new_line('A')
        integer, parameter :: code = iachar(letter), match = index('abab','ab',back=.true.)
        integer, parameter :: scanned = scan('abcba','b'), verified = verify('aaba','a')
        character(len=3), parameter :: first = min('b','a '), last = max('a','b ')
    ''')
    assert (values["int_kind"], values["real_kind"], values["unsupported_radix"], values["char_kind"]) == (2, 8, -5, 4)
    assert (values["trimmed_len"], values["declared_len"], values["trimmed"]) == (3, 5, " ab")
    assert (values["left"], values["right"], values["repeated"]) == ("ab   ", "   ab", "abab")
    assert (values["letter"], values["newline"], values["code"]) == ("A", "\n", 65)
    assert (values["match"], values["scanned"], values["verified"]) == (3, 2, 3)
    assert (values["first"], values["last"]) == ("a  ", "b  ")


def test_derived_constructor_defaults_and_arrays_preserve_member_and_declared_subscript_values(tmp_path):
    folded = _fold_parameters(tmp_path, """
        type leaf
          integer :: n = 7
          character(len=3) :: text = 'x'
        end type
        type item
          integer :: id
          integer :: values(-1:1)
          type(leaf) :: nested
        end type
        type(leaf), parameter :: base = leaf()
        type(item), parameter :: entry = item(nested=base, values=[5, 6, 7], id=2)
        type(leaf), parameter :: row(-2:0) = [leaf(1, 'a'), leaf(3, 'b'), leaf(5, 'c')]
        type(leaf), parameter :: broadcast(4:5) = leaf(11, 'z')
        integer, parameter :: field_id = entry%id
        integer, parameter :: field_values(3) = entry%values
        integer, parameter :: default_count = base%n
        character(len=3), parameter :: default_text = base%text
        integer, parameter :: from_row = row(-1)%n
        integer, parameter :: from_broadcast = broadcast(5)%n
        integer, parameter :: all_numbers(3) = row%n
    """)
    assert folded["field_id"] == 2
    assert folded["field_values"] == ConstArrayValue(shape=(3,), elements=(5, 6, 7), lower_bounds=(1,))
    assert folded["default_count"] == 7
    assert folded["default_text"] == "x  "
    assert folded["from_row"] == 3
    assert folded["from_broadcast"] == 11
    assert folded["all_numbers"] == ConstArrayValue(shape=(3,), elements=(1, 3, 5), lower_bounds=(1,))


def test_transfer_roundtrip_recovers_nested_sequence_fields_and_all_array_elements(tmp_path):
    folded = _fold_parameters(tmp_path, """
        type leaf
          sequence
          integer(kind=4) :: n
        end type
        type record
          sequence
          integer(kind=4) :: id
          type(leaf) :: inner(2)
        end type
        type(record), parameter :: mold = record(0, [leaf(0), leaf(0)])
        type(record), parameter :: original = record(9, [leaf(3), leaf(-7)])
        integer(kind=4), parameter :: words(3) = transfer(original, [0_4])
        type(record), parameter :: roundtrip = transfer(words, mold)
        integer, parameter :: record_bits = storage_size(original)
        integer, parameter :: back_id = roundtrip%id
        integer(kind=4), parameter :: back_words(3) = transfer(roundtrip, [0_4])
        type(leaf), parameter :: stack(2) = transfer([4_4, 5_4], leaf(0), size=2)
        integer, parameter :: all_values(2) = stack%n
    """)
    assert folded["record_bits"] == 96
    assert folded["words"] == ConstArrayValue(shape=(3,), elements=(9, 3, -7), lower_bounds=(1,))
    assert folded["back_id"] == 9
    assert folded["back_words"] == folded["words"]
    assert folded["all_values"] == ConstArrayValue(shape=(2,), elements=(4, 5), lower_bounds=(1,))


def test_elemental_character_and_numeric_intrinsics_fold_arrays_and_scalar_fallbacks(tmp_path):
    folded = _fold_parameters(tmp_path, """
        character(len=4), parameter :: text(3) = ['ab  ', '    ', 'cab ']
        integer, parameter :: trimmed_widths(3) = len_trim(text)
        character(len=4), parameter :: trimmed_values(3) = trim(text)
        integer, parameter :: last_match(3) = index(text, 'a', back=.true.)
        integer, parameter :: empty_forward = index('both', '')
        integer, parameter :: empty_backward = index('both', '', back=.true.)
        real, parameter :: roots(3) = sqrt([0.0, 9.0, 16.0])
        real, parameter :: ten_power = log10(1000.0)
        integer, parameter :: merged(3) = merge([10,20,30], 5, [.true.,.false.,.true.])
        integer, parameter :: matrix(2,2) = reshape([9,4,8,3], [2,2])
        integer, parameter :: masked_position(2) = maxloc(matrix, matrix < 9)
        complex, parameter :: pair = cmplx(z'3F800000', z'40000000')
        complex, parameter :: first = cmplx(5.0)
    """)
    assert folded["trimmed_widths"].elements == (2, 0, 3)
    assert folded["trimmed_values"].elements == ("ab  ", "    ", "cab ")
    assert folded["last_match"].elements == (1, 0, 2)
    assert (folded["empty_forward"], folded["empty_backward"]) == (1, 5)
    assert folded["roots"].elements == (0.0, 3.0, 4.0)
    assert folded["ten_power"] == 3.0
    assert folded["merged"].elements == (10, 5, 30)
    assert folded["masked_position"].elements == (1, 2)
    assert folded["pair"] == 1 + 2j
    assert folded["first"] == 5 + 0j


def test_nested_derived_array_constants_flatten_in_order_and_keep_transfer_size(tmp_path):
    folded = _fold_parameters(tmp_path, """
        type leaf
          sequence
          integer(kind=4) :: value
        end type
        type holder
          sequence
          type(leaf) :: nested
          integer(kind=4) :: extra(0:1)
        end type
        type(leaf), parameter :: head(2) = [leaf(4), leaf(8)]
        type(leaf), parameter :: mixed(*) = [head, leaf(12), leaf(16)]
        type(holder), parameter :: original = holder(leaf(51), [3_4, 11_4])
        integer(kind=4), parameter :: mix_as_words(4) = transfer(mixed, [0_4])
        integer(kind=4), parameter :: selected_item = mixed(3)%value
        integer(kind=4), parameter :: words(3) = transfer(original, [0_4], size=3)
        type(holder), parameter :: copy = transfer(words, original)
        integer(kind=4), parameter :: back(3) = transfer(copy, [0_4])
        integer, parameter :: literal_storage = storage_size('abc')
        integer, parameter :: holder_bytes = sizeof(original)
    """)
    assert folded["mix_as_words"].elements == (4, 8, 12, 16)
    assert folded["selected_item"] == 12
    assert folded["words"].elements == (51, 3, 11)
    assert folded["back"] == folded["words"]
    assert folded["literal_storage"] == 24
    assert folded["holder_bytes"] == 12


@pytest.mark.parametrize("expression", [
    "int(sqrt(-1.0))",
    "iachar(repeat('x', -1))",
    "sum(reshape([1,2], [3]))",
    "lbound([1,2], dim=2)",
    "cells(5)%value",
    "sum(cshift(reshape([1,2,3,4], [2,2]), [1,2,3], dim=1))",
    "sum(pack([1,2], [.true.,.false.,.true.]))",
    "findloc([1,2], 1, dim=2)",
])
def test_invalid_constant_expression_is_reported_and_does_not_reach_semantic_seal(tmp_path, expression):
    ctx, result = _solve_parameter_declarations(tmp_path, f"""
        type cell
          integer :: value
        end type
        type(cell), parameter :: cells(2:3) = [cell(1), cell(2)]
        integer, parameter :: bad_value = {expression}
    """)
    assert not result.ok
    messages = [error.message for error in result.diagnostics.errors()]
    assert any("PARAMETER 'bad_value' initializer is not constant" in message for message in messages)
    assert ctx.bound_program is None


def test_constant_type_inquiries_do_not_evaluate_intrinsics_with_runtime_arguments(tmp_path):
    folded = _fold_parameters(tmp_path, """
        real(kind=8) :: v(4), x
        complex(kind=8) :: z
        integer, parameter :: hypot_kind = kind(hypot(x, x))
        integer, parameter :: bessel_kind = kind(bessel_jn(0, 2, x))
        integer, parameter :: norm_kind = kind(norm2(v))
        integer, parameter :: round_kind = kind(anint(1.25, kind=8))
        integer, parameter :: search_kind = kind(index('abc', 'b', kind=8))
        integer, parameter :: imag_kind = kind(aimag(z))
        integer, parameter :: conjugate_kind = kind(conjg(z))
        integer, parameter :: trimmed_length = len(trim('abc   '))
        integer, parameter :: repeated_length = len(repeat('xy', 4))
        integer, parameter :: max_string_length = len(max('ab', 'abcde'))
        logical, parameter :: any_both = dot_product([.true.,.false.], [.true.,.true.])
    """)
    assert [folded[name] for name in (
        "hypot_kind", "bessel_kind", "norm_kind", "round_kind", "search_kind", "imag_kind", "conjugate_kind",
    )] == [8] * 7
    assert [folded[name] for name in ("trimmed_length", "repeated_length", "max_string_length")] == [3, 8, 5]
    assert folded["any_both"] is True


def test_constant_evaluation_keeps_values_in_their_preprocessor_domains(tmp_path):
    from src.hir.guards import Proof

    ctx, result = _solve_parameter_declarations(tmp_path, """
        #ifdef WIDE
        integer, parameter :: extent = 5
        #else
        integer, parameter :: extent = 2
        #endif
        type cell
          integer :: value = extent
        end type
        type(cell), parameter :: data = cell()
        character(len=extent), parameter :: label = 'abcdefgh'
        integer, parameter :: field = data%value
        integer, parameter :: label_length = len(label)
    """, preprocess=True)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    arena = GuardArena.from_snapshot(program.guard_domain)
    def by_value(name):
        value_cases = [
            case
            for entity in program.entities
            if any(np.emitted_name == name for np in program.names_for(entity.entity_id))
            and (value := program.constant_value(entity.entity_id)) is not None
            for case in value.cases
        ]
        return {case.value: case.guard for case in value_cases}

    field_guards = by_value("field")
    length_guards = by_value("label_length")
    assert set(field_guards) == set(length_guards) == {2, 5}
    for value in (2, 5):
        assert arena.equivalent(field_guards[value], length_guards[value]) is Proof.YES
    assert arena.satisfiable(arena.and_(field_guards[2], field_guards[5])) is Proof.NO
    assert arena.equivalent(arena.or_(field_guards[2], field_guards[5]), arena.true()) is Proof.YES


def test_typed_array_constructors_and_assumed_character_lengths_preserve_declared_kind(tmp_path):
    folded = _fold_parameters(tmp_path, """
        integer, parameter :: small = selected_int_kind(2)
        integer(kind=small), parameter :: octets(2) = [integer(kind=small) :: -7, 12]
        integer, parameter :: element_kind = kind(octets)
        integer, parameter :: named_literal_kind = kind(12_small)
        integer, parameter :: real_component_kind = kind((1.0, 2.0d0))
        integer, parameter :: integer_component_kind = kind((1, 2))
        character(len=*), parameter :: scalar = ' ab '
        character(len=*), parameter :: texts(2) = [character(len=3) :: 'x', 'yz']
        character(len=*), parameter :: empty_texts(0) = [character(len=6) ::]
        integer, parameter :: scalar_width = len(scalar)
        integer, parameter :: element_width = len(texts)
        integer, parameter :: empty_element_width = len(empty_texts)
        character(len=len(scalar)), parameter :: from_inquiry = 'q'
        character(len=-2), parameter :: zero_width = 'x'
    """)
    assert folded["octets"].elements == (-7, 12)
    assert (folded["element_kind"], folded["named_literal_kind"]) == (1, 1)
    assert (folded["real_component_kind"], folded["integer_component_kind"]) == (8, 4)
    assert folded["texts"].elements == ("x  ", "yz ")
    assert folded["empty_texts"].elements == ()
    assert [folded[name] for name in ("scalar_width", "element_width", "empty_element_width")] == [4, 3, 6]
    assert folded["from_inquiry"] == "q   "
    assert folded["zero_width"] == ""


def test_array_and_storage_inquiries_read_imported_intrinsic_module_constants(tmp_path):
    folded = _fold_parameters(tmp_path, """
        integer, parameter :: number_of_int_kinds = size(kinds)
        integer, parameter :: first_kind = kinds(1), last_kind = kinds(size(kinds))
        integer, parameter :: start = lbound((kinds), dim=1), finish = ubound((kinds), dim=1)
        integer, parameter :: host_word = kind(3_machine_int)
        integer(c_int) :: table(-1:0,3:5)
        integer, parameter :: table_bytes = c_sizeof(table)
        integer, parameter :: element_bytes = c_sizeof(table(-1,3))
    """, imports=(
        "use iso_fortran_env, only: kinds => integer_kinds, machine_int => int64",
        "use iso_c_binding, only: c_int, c_sizeof",
    ))
    assert [folded[name] for name in ("number_of_int_kinds", "first_kind", "last_kind", "start", "finish")] == [
        4, 1, 8, 1, 4,
    ]
    assert folded["host_word"] == 8
    assert (folded["table_bytes"], folded["element_bytes"]) == (24, 4)


def test_shape_inquiries_distinguish_expression_bounds_and_zero_extent_dimensions(tmp_path):
    folded = _fold_parameters(tmp_path, """
        integer, parameter :: table(-2:-1,5:7) = 3
        integer, parameter :: empty(4:2,5:7) = 0
        integer, parameter :: direct_lower(2) = lbound(table)
        integer, parameter :: expr_lower(2) = lbound((table))
        integer, parameter :: expr_upper(2) = ubound((table))
        integer, parameter :: empty_lower(2) = lbound(empty)
        integer, parameter :: empty_upper(2) = ubound(empty)
        integer, parameter :: empty_first = ubound(empty, dim=1)
        integer, parameter :: scalar_rank = rank(123)
        integer, parameter :: scalar_shape(0) = shape(123)
    """)
    assert folded["direct_lower"].elements == (-2, 5)
    assert folded["expr_lower"].elements == (1, 1)
    assert folded["expr_upper"].elements == (2, 3)
    assert folded["empty_lower"].elements == (1, 5)
    assert folded["empty_upper"].elements == (0, 7)
    assert folded["empty_first"] == folded["scalar_rank"] == 0
    assert folded["scalar_shape"] == ConstArrayValue(shape=(0,), lower_bounds=(1,), elements=())


def test_nested_scope_uses_host_derived_constants_for_members_and_storage_inquiries(tmp_path):
    folded = _fold_parameters(tmp_path, """
        type leaf
          sequence
          integer :: value
        end type
        type record
          sequence
          type(leaf) :: part
          integer :: id
        end type
        type(record), parameter :: seed = record(leaf(5), 9)
        type(record), parameter :: table(2) = [seed, record(leaf(6), 2)]
        contains
          subroutine inspect
            type(record), parameter :: local_table(2) = [seed, seed]
            integer, parameter :: host_member = seed%id
            integer, parameter :: host_storage = storage_size(seed)
            integer, parameter :: child_storage = storage_size(seed%part)
            integer, parameter :: array_element_storage = storage_size(local_table(1))
            integer, parameter :: shifted_storage = storage_size(cshift(table, 1))
            integer, parameter :: reshaped_storage = storage_size(reshape(table, [2]))
            integer, parameter :: merged_storage = storage_size(merge(seed, seed, .true.))
          end subroutine
    """)
    assert folded["host_member"] == 9
    assert folded["child_storage"] == 32
    assert [folded[name] for name in (
        "host_storage", "array_element_storage", "shifted_storage", "reshaped_storage", "merged_storage",
    )] == [64] * 5


@pytest.mark.parametrize(("tag", "payload", "expected"), [
    ("logical", True, True), ("logical", False, False),
    ("double", "2.5D+2_8", 250.0), ("real", 11, 11.0), ("real", 1.25, 1.25),
    ("real", True, None), ("integer", "-123_8", -123), ("integer", True, None),
    ("character", "'it''s'", "it's"), ("string", "decoded", "decoded"),
    ("character", 3, "3"), ("hollerith", "4HABCD", "ABCD"), ("hollerith", "raw", "raw"),
    ("integer", None, None), ("unknown", "value", None),
])
def test_literal_decoder_preserves_payload_and_distinguishes_invalid_literals(tag, payload, expected):
    from src.hir.source_model import SourceField, SourceFieldName, SourceScalarValue
    from src.passes.solve_const import eval_literal_value

    origin = OriginID(FileID(("literal.f90",)), SourceSpan(1, 1, 1, 10), ExpansionID(None, (), 0))
    node = SourceNode(
        NodeID(origin, ("expr", "Literal")), SourceNodeKind.EXPRESSION, origin, GuardArena().true(),
        (
            SourceField(("lit_type",), SourceFieldName.EXPRESSION_KIND, (SourceScalarValue(tag),)),
            SourceField(("value",), SourceFieldName.LITERAL, () if payload is None else (SourceScalarValue(payload),)),
        ),
    )
    value, literal_kind = eval_literal_value(node)
    assert literal_kind == tag.upper()
    assert type(value) is type(expected)
    assert value == expected


def test_derived_transfer_copies_character_complex_and_empty_components_at_their_declared_width(tmp_path):
    folded = _fold_parameters(tmp_path, """
        type record
          sequence
          character(len=3) :: name
          integer(kind=1) :: code
          complex(kind=8) :: number
          integer(kind=4) :: empty(2:1)
        end type
        type(record), parameter :: original = record('a b', -2_1, cmplx(3, -5, kind=8), [integer ::])
        integer, parameter :: bits = storage_size(original)
        integer(kind=1), parameter :: bytes(bits/8) = transfer(original, [0_1])
        type(record), parameter :: copied = transfer(bytes, original)
        character(len=3), parameter :: copied_name = copied%name
        integer(kind=1), parameter :: copied_code = copied%code
        complex(kind=8), parameter :: copied_number = copied%number
    """)
    assert folded["bits"] == 192
    assert folded["bytes"].elements[:4] == (97, 32, 98, -2)
    assert folded["copied_name"] == "a b"
    assert folded["copied_code"] == -2
    assert folded["copied_number"] == 3 - 5j


@pytest.mark.parametrize(("expression", "expected"), [
    ("abs(.true.)", "requires numeric operand"),
    ("mod(2, .true.)", "requires two INTEGER or REAL operands"),
    ("max(.true., .false.)", "does not accept COMPLEX or LOGICAL operands"),
    ("min('a', 2)", "cannot mix CHARACTER and numeric operands"),
    ("iand(1, 2.5)", "requires INTEGER operands"),
    ("trim(2)", "requires CHARACTER operand"),
    ("index('ab')", "requires two CHARACTER operands"),
    ("scan('ab', 2)", "requires CHARACTER operands"),
    ("verify('ab', 'a', back=1)", "BACK argument must have LOGICAL type"),
    ("index('ab', 'a', kind=.false.)", "KIND argument must have INTEGER type"),
    ("achar(1.5)", "requires INTEGER operand"),
    ("selected_char_kind(2)", "requires CHARACTER operand"),
    ("any([1,2])", "requires a LOGICAL array MASK"),
    ("count(.true.)", "requires a LOGICAL array MASK"),
    ("dot_product([1,2], [.true.,.false.])", "incompatible operand types"),
    ("dot_product(matrix, vector)", "requires two rank-1 vectors"),
    ("matmul(vector, vector)", "invalid ranks (1, 1) for MATMUL"),
])
def test_semantic_solve_diagnoses_wrong_intrinsic_argument_types_and_ranks(tmp_path, expression, expected):
    ctx, result = _solve_parameter_declarations(tmp_path, f"""
        integer :: matrix(2,2), vector(2)
        print *, {expression}
    """)
    assert not result.ok and ctx.bound_program is None
    errors = result.diagnostics.errors()
    assert any(error.code == "E_TYPE" and expected in error.message for error in errors), [
        (error.code, error.message) for error in errors
    ]


@pytest.mark.parametrize(("shape_expr", "expected_rank"), [
    ("[n,m]", 2),
    ("out_shape", 2),
    ("[head, n]", 3),
    ("shape(matrix)", 2),
])
def test_semantic_solve_derives_reshape_rank_without_requiring_extent_values(tmp_path, shape_expr, expected_rank):
    from src.hir.semantic_plans import IntrinsicCallPlan, ShapeSpec

    ctx, result = _solve_parameter_declarations(tmp_path, f"""
        integer :: n, m, out_shape(-1:0), head(2)
        real(kind=8) :: input(12)
        integer :: matrix(2,3)
        print *, reshape(input, {shape_expr})
    """)
    assert result.ok, [(error.code, error.message) for error in result.diagnostics.errors()]
    program = ctx.bound_program
    reshape, = [
        case.value
        for _, op in program.operations if isinstance(op, IntrinsicCallPlan)
        for case in op.variant.cases if case.value.intrinsic_name.upper() == "RESHAPE"
    ]
    assert isinstance(reshape.result_shape, ShapeSpec)
    assert {case.value for case in reshape.result_shape.rank.cases} == {expected_rank}
    assert reshape.result_type.category is IntrinsicCategory.REAL
    assert reshape.result_type.kind.expression.value == 8


def test_semantic_solve_records_ranks_of_shifts_spread_and_keyword_reductions(tmp_path):
    from src.hir.semantic_plans import IntrinsicCallPlan, NoShape, ShapeSpec

    ctx, result = _solve_parameter_declarations(tmp_path, """
        integer(kind=8) :: values(2,3), vector(6)
        logical :: mask(2,3)
        print *, cshift(values, 1, dim=2)
        print *, eoshift(values, 1, boundary=0_8)
        print *, spread(values, 3, 2)
        print *, unpack(vector, mask, 0_8)
        print *, parity(mask, dim=2)
        print *, maxval(values, mask)
        print *, findloc(array=values, value=1_8, dim=2)
    """)
    assert result.ok, [(error.code, error.message) for error in result.diagnostics.errors()]
    plan_by_intrinsic = {
        variant.value.intrinsic_name.upper(): variant.value
        for _, op in ctx.bound_program.operations if isinstance(op, IntrinsicCallPlan)
        for variant in op.variant.cases
    }
    expected = {
        "CSHIFT": (2, IntrinsicCategory.INTEGER, 8),
        "EOSHIFT": (2, IntrinsicCategory.INTEGER, 8),
        "SPREAD": (3, IntrinsicCategory.INTEGER, 8),
        "UNPACK": (2, IntrinsicCategory.INTEGER, 8),
        "PARITY": (1, IntrinsicCategory.LOGICAL, None),
        "MAXVAL": (0, IntrinsicCategory.INTEGER, 8),
        "FINDLOC": (1, IntrinsicCategory.INTEGER, None),
    }
    assert plan_by_intrinsic.keys() == expected.keys()
    for name, (rank, category, kind) in expected.items():
        solved = plan_by_intrinsic[name]
        if rank == 0:
            assert isinstance(solved.result_shape, NoShape)
        else:
            assert isinstance(solved.result_shape, ShapeSpec)
            assert {case.value for case in solved.result_shape.rank.cases} == {rank}
        assert solved.result_type.category is category
        if kind is not None:
            assert solved.result_type.kind.expression.value == kind


@pytest.mark.parametrize(("declaration", "expression", "diagnostic"), [
    ("integer, allocatable :: dims(:)", "reshape([1,2], dims)", "constant-rank 1..7 SHAPE"),
    ("integer :: cube(1,1,1,1,1,1,1)", "spread(cube, 8, 1)", "SPREAD result rank > 7"),
])
def test_semantic_solve_reports_rank_limits_before_sealing(tmp_path, declaration, expression, diagnostic):
    ctx, result = _solve_parameter_declarations(tmp_path, f"{declaration}\nprint *, {expression}")
    assert not result.ok and ctx.bound_program is None
    assert any(diagnostic in entry.message for entry in result.diagnostics.errors())


@pytest.mark.parametrize(("specification", "expected"), [
    ("  double precision ", ("REAL", 8, "")),
    ("double complex", ("COMPLEX", 8, "")),
    ("type(tuple)", ("TYPE(TUPLE)", 0, "")),
    ("class(*)", ("CLASS(*)", 0, "")),
    ("integer*2", ("INTEGER", 2, "")),
    ("complex*8", ("COMPLEX", 4, "")),
    ("complex*16", ("COMPLEX", 8, "")),
    ("complex*32", ("COMPLEX", 16, "")),
    ("character*(*)", ("CHARACTER", 0, "")),
    ("real(kind=8)", ("REAL", 8, "")),
    ("integer(c_int64_t)", ("INTEGER", 0, "c_int64_t")),
    ("character(len=n)", ("CHARACTER", 0, "")),
    ("logical", ("LOGICAL", 0, "")),
])
def test_interface_type_spelling_recovers_base_and_kind(specification, expected):
    from src.passes.semantic_solve import _split_iface_ret_spec

    assert _split_iface_ret_spec(specification) == expected


@pytest.mark.parametrize(("declaration", "expected"), [
    ("integer :: n\ninteger(kind=n+1) :: bad", "kind selector for 'bad' is not covered/constant across guard"),
    ("integer(kind=2+1) :: bad", "unsupported kind selector value 3 for INTEGER"),
    ("integer, parameter :: k=3\ninteger(kind=k) :: bad", "unsupported kind"),
    ("integer :: n\ncharacter(len=n+1) :: bad", "CHARACTER length for 'bad' is unbound or non-constant"),
])
def test_semantic_solve_distinguishes_missing_from_unsupported_type_selectors(tmp_path, declaration, expected):
    ctx, result = _solve_parameter_declarations(tmp_path, declaration)
    assert not result.ok and ctx.bound_program is None
    assert any(expected in error.message for error in result.diagnostics.errors())


def test_semantic_solve_keeps_character_length_protocols_distinct_in_procedure_scope(tmp_path):
    from src.hir.semantic_values import (
        AssumedCharacterLength, DeferredCharacterLength, ExplicitCharacterLength, SpecificationCharacterLength,
    )

    ctx, result = _solve_parameter_declarations(tmp_path, """
        contains
        subroutine inspect(n, assumed, deferred)
          integer, intent(in) :: n
          character(len=*), intent(in) :: assumed
          character(len=:), allocatable :: deferred
          character(len=n+len(assumed)) :: variable
          character(len=3) :: fixed
          variable = fixed
        end subroutine inspect
    """)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    expected = {
        "assumed": AssumedCharacterLength,
        "deferred": DeferredCharacterLength,
        "variable": SpecificationCharacterLength,
        "fixed": ExplicitCharacterLength,
    }
    lengths = {}
    for entity in program.entities:
        if not entity.declarations:
            continue
        for name in program.names_for(entity.entity_id):
            if name.emitted_name in expected:
                declaration, = entity.declarations
                arm, = declaration.type.cases
                assert arm.value.category is IntrinsicCategory.CHARACTER
                lengths[name.emitted_name] = arm.value.character_length
    assert {name: type(value) for name, value in lengths.items()} == expected
    assert lengths["fixed"].expression.value == 3
    assert program.node(lengths["variable"].expression_node).node_id.structural_path[1] == "BinaryOp"


@pytest.mark.parametrize("expression", [
    "storage_size()", "rank()", "shape()", "size()",
    "reshape([1,2])", "transpose()", "sum()", "findloc([1,2])", "transfer(1)",
    "kind()", "bit_size()", "huge()",
    "selected_int_kind()", "selected_real_kind()", "selected_real_kind(p=.true.)", "selected_char_kind()",
    "len()", "len_trim()", "repeat('a')", "iachar(char())",
    "int()", "cmplx()", "aimag()", "abs()", "floor()",
    "mod(1,0)", "modulo(1,0)", "bge(1)", "merge(1,2)", "not()", "min(1)",
    "size([1,2],dim=.true.)", "sum(1)", "sum([1,2],dim=.false.)",
    "minloc(42,dim=1)", "maxloc([1,2],dim=.false.)",
    "findloc([1,2],[2],dim=1)", "findloc([1,2],2,dim=1,back=1)",
    "sum(reshape(5,[2]))", "sum(reshape([1,2],[2],pad=0))",
    "sum(reshape([1,2],[2],order=1))", "sum(reshape([1,2],[.true.]))",
    "sum(transpose([1,2]))", "sum(transfer(42,[1],size=.true.))",
    "len(2)", "len_trim(2)", "iachar(repeat(3,2))", "iachar(achar(.true.))",
    "int('wrong')", "aimag(1)", "abs('a')", "floor('a')",
    "mod(1,.true.)", "mod('a','b')", "bge(2,.true.)", "not(.true.)", "merge(1,2,3)",
])
def test_malformed_intrinsic_parameter_initializers_report_the_named_declaration(tmp_path, expression):
    ctx, result = _solve_parameter_declarations(
        tmp_path, f"integer, parameter :: bad_value = {expression}",
    )
    assert not result.ok and ctx.bound_program is None
    assert any(
        (error.code, error.message)
        == ("E_UNSUP", "[R2] PARAMETER 'bad_value' initializer is not constant across its guard")
        for error in result.diagnostics.errors()
    )


def test_real_remainder_folding_keeps_signed_zero_of_the_correct_operand(tmp_path):
    values = _fold_parameters(tmp_path, '''
        real, parameter :: mod_zero = mod(-6.0,3.0)
        real, parameter :: modulo_zero = modulo(6.0,-3.0)
        real(8), parameter :: wide_zero = modulo(6.d0,-3.d0)
    ''')
    assert all(type(value) is float and value == 0.0 for value in values.values())
    assert {name: math.copysign(1.0, value) for name, value in values.items()} == {
        "mod_zero": -1.0, "modulo_zero": -1.0, "wide_zero": -1.0,
    }


def test_positional_logical_arguments_select_masks_without_collapsing_dimension(tmp_path):
    values = _fold_parameters(tmp_path, """
        integer, parameter :: chosen = sum([2,3,5],[.true.,.false.,.true.])
        integer, parameter :: min_pos(1) = minloc([1,4,2],[.false.,.true.,.true.])
        integer, parameter :: found_pos(1) = findloc([5,5,5],5,[.false.,.true.,.false.])
    """)
    assert values["chosen"] == 7
    assert values["min_pos"] == ConstArrayValue(shape=(1,), elements=(3,), lower_bounds=(1,))
    assert values["found_pos"] == ConstArrayValue(shape=(1,), elements=(2,), lower_bounds=(1,))


def test_len_folds_a_computed_string_when_length_depends_on_constant_values(tmp_path):
    values = _fold_parameters(tmp_path, """
        integer, parameter :: produced = len(trim('hi  ')//repeat('x',3))
        integer, parameter :: empty = len(trim('   ')//repeat('x',0))
    """)
    assert values["produced"] == 5 and values["empty"] == 0


def _solve_data_writes(tmp_path, declarations):
    from src.hir.semantic_plans import StorageActionKind

    ctx, result = _solve_parameter_declarations(tmp_path, declarations)
    assert result.ok, [(error.code, error.message) for error in result.diagnostics.errors()]
    program = ctx.bound_program
    assert program is not None
    by_entity = {}
    for storage in program.storage:
        for action in storage.initialization:
            for case in action.cases:
                record = case.value
                if record.kind is StorageActionKind.DATA_INITIALIZE:
                    name = program.single_name_for(record.entity).emitted_name
                    by_entity.setdefault(name, []).extend(record.writes)
    return program, by_entity


def test_data_sections_initialize_in_source_order_and_column_major_order(tmp_path):
    from src.hir.semantic_plans import DataSubscriptStep, DataWriteKind

    _, writes = _solve_data_writes(tmp_path, """
        integer :: a(0:5), b(0:2,-1:1)
        data a(5:1:-2) / 2,3,4 /
        data b(:,-1:1:2) / 6*7 /
    """)
    assert all(write.kind is DataWriteKind.VALUE for group in writes.values() for write in group)
    assert [(write.target.steps, write.const_value) for write in writes["a"]] == [
        ((DataSubscriptStep((5,)),), 2),
        ((DataSubscriptStep((3,)),), 3),
        ((DataSubscriptStep((1,)),), 4),
    ]
    assert [(write.target.steps, write.const_value) for write in writes["b"]] == [
        ((DataSubscriptStep((row, col)),), 7) for col in (-1, 1) for row in range(3)
    ]


def test_data_implied_do_substitutes_nested_loop_variables_and_named_repeat_counts(tmp_path):
    from src.hir.semantic_plans import DataSubscriptStep

    _, writes = _solve_data_writes(tmp_path, """
        integer :: a(0:7), b(0:2,-1:1), c(-4:0), i, j
        integer, parameter :: copies=3, n=2
        data (a(i**2),i=0,n) / copies*7 /
        data ((b(i+1,j-1),i=-1,1),j=0,2) / 1,2,3,4,5,6,7,8,9 /
        data (c(-(i*2)/2),i=4,0,-2) / 1,2,3 /
    """)
    assert [(w.target.steps, w.const_value) for w in writes["a"]] == [
        ((DataSubscriptStep((index,)),), 7) for index in (0, 1, 4)
    ]
    assert [(w.target.steps, w.const_value) for w in writes["b"]] == [
        ((DataSubscriptStep((row, col)),), 3 * (col + 1) + row + 1)
        for col in (-1, 0, 1) for row in range(3)
    ]
    assert [(w.target.steps, w.const_value) for w in writes["c"]] == [
        ((DataSubscriptStep((index,)),), value)
        for index, value in [(-4, 1), (-2, 2), (0, 3)]
    ]


def test_data_substrings_keep_element_subscript_and_character_bounds_separate(tmp_path):
    from src.hir.semantic_plans import DataSubscriptStep, DataSubstringStep

    _, writes = _solve_data_writes(tmp_path, """
        character(len=6) :: text, labels(0:1)
        data text(:2),text(4:) /'ab','xyz'/
        data labels(0)(2:4),labels(1)(1:3) /'hi','xyz'/
    """)
    assert [(w.target.steps, w.const_value) for w in writes["text"]] == [
        ((DataSubstringStep(1, 2),), "ab"), ((DataSubstringStep(4, 6),), "xyz"),
    ]
    assert [(w.target.steps, w.const_value) for w in writes["labels"]] == [
        ((DataSubscriptStep((0,)), DataSubstringStep(2, 4)), "hi"),
        ((DataSubscriptStep((1,)), DataSubstringStep(1, 3)), "xyz"),
    ]


def test_data_derived_constructor_and_component_designators_target_the_same_components(tmp_path):
    from src.hir.semantic_plans import DataComponentStep, DataSubscriptStep

    program, writes = _solve_data_writes(tmp_path, """
        type cell
          integer :: val
          integer :: a(0:2)
        end type
        type(cell) :: x,y
        data x / cell(a=[1,2,3],val=3) /
        data y%val / 4 /
        data y%a / 5,6,7 /
    """)
    array_w, scalar_w = writes["x"]
    array_component, = array_w.target.steps
    scalar_component, = scalar_w.target.steps
    assert isinstance(array_component, DataComponentStep) and isinstance(scalar_component, DataComponentStep)
    assert program.single_name_for(array_component.component).emitted_name == "a"
    assert program.single_name_for(scalar_component.component).emitted_name == "val"
    assert array_w.const_value.elements == (1, 2, 3)
    assert scalar_w.const_value == 3
    assert [(w.target.steps, w.const_value) for w in writes["y"]] == [
        ((scalar_component,), 4),
        *[((array_component, DataSubscriptStep((index,))), value)
          for index, value in enumerate((5, 6, 7))],
    ]


def test_data_pointer_initialization_uses_distinct_null_and_target_actions(tmp_path):
    from src.hir.semantic_plans import DataWriteKind

    program, writes = _solve_data_writes(tmp_path, """
        integer, target, save :: element
        integer, pointer :: empty, associated_element
        data empty / null() /
        data associated_element / element /
    """)
    null, = writes["empty"]
    linked, = writes["associated_element"]
    assert null.kind is DataWriteKind.POINTER_NULL and null.target.steps == ()
    assert linked.kind is DataWriteKind.POINTER_TARGET and linked.target.steps == ()
    assert program.single_name_for(linked.pointer_target.base_entity).emitted_name == "element"
    assert linked.pointer_target.steps == ()


@pytest.mark.parametrize(("declarations", "code", "message"), [
    ("integer, pointer :: entry\ndata entry / 6 /", "E_UNBOUND", "DATA pointer target could not be resolved"),
    ("integer :: a(2), count\ndata a / count*4 /", "E_UNBOUND", "DATA repeat count 'count' is non-constant"),
    ("integer :: a,x\ndata a / x /", "E_UNSUP", "DATA value expression could not be constant-evaluated"),
])
def test_bad_data_initialization_is_diagnosed_before_sealing(tmp_path, declarations, code, message):
    ctx, result = _solve_parameter_declarations(tmp_path, declarations)
    assert not result.ok and ctx.bound_program is None
    assert any(error.code == code and message in error.message for error in result.diagnostics.errors())


def test_data_lowering_reaches_inherited_component_through_parent_storage(tmp_path):
    from src.lowering.bound_stmt import lower_scope_data_initializations

    program, writes = _solve_data_writes(tmp_path, """
        type base
          integer :: a(0:2)
        end type
        type, extends(base) :: child
          integer :: scalar
        end type
        type(child) :: obj
        data obj%a /1,2,3/
        data obj%scalar /4/
    """)
    target = writes["obj"][0].target.base_entity
    arena = GuardArena.from_snapshot(program.guard_domain)
    statements = lower_scope_data_initializations(
        program, arena, target.scope, 4, 4, name_overrides={target: "storage_alias"}, wrap_static_once=False,
    )
    assert [statement.expr_obj.render() for statement in statements] == [
        "storage_alias.base.a(0) = 1",
        "storage_alias.base.a(1) = 2",
        "storage_alias.base.a(2) = 3",
        "storage_alias.scalar = 4",
    ]


def test_data_lowering_wraps_pointer_associations_in_a_static_initializer(tmp_path):
    from src.lowering.bound_stmt import lower_scope_data_initializations

    program, writes = _solve_data_writes(tmp_path, """
        character(len=5), target, save :: text
        character(len=5), pointer :: fixed
        integer, target, save :: item
        integer, pointer :: stored_ptr, empty_ptr
        data fixed /text/
        data stored_ptr /item/
        data empty_ptr /null()/
    """)
    scope = writes["fixed"][0].target.base_entity.scope
    arena = GuardArena.from_snapshot(program.guard_domain)
    flag, use = lower_scope_data_initializations(program, arena, scope, 4, 4, init_id_suffix="pointers")

    assert flag.is_static and flag.is_const
    assert flag.name == "_f2c_data_init_pointers"
    bind_fixed, bind_scalar, bind_null, done = flag.init_expr.stmts
    assert bind_fixed.expr_obj.render() == "fixed.bind_address(text)"
    assert bind_scalar.expr_obj.render() == "stored_ptr = &item"
    assert bind_null.expr_obj.left.render() == "empty_ptr"
    assert bind_null.expr_obj.right.args == []
    assert bind_null.expr_obj.right.name == "f2c::null_ptr"
    assert done.value_expr.render() == "true"
    assert use.expr_obj.render() == "static_cast<void>(_f2c_data_init_pointers)"


def test_data_initializer_keeps_alternative_constant_values_under_disjoint_guards(tmp_path):
    from src.cpp_ir.nodes import CppPreprocessorChoice
    from src.hir.guards import Proof
    from src.hir.semantic_plans import StorageActionKind
    from src.lowering.bound_stmt import lower_scope_data_initializations

    ctx, result = _solve_parameter_declarations(tmp_path, """
#ifdef WIDE
        integer, parameter :: initial=41
#else
        integer, parameter :: initial=67
#endif
        integer :: stored
        data stored /initial/
    """, preprocess=True)
    assert result.ok, [(error.code, error.message) for error in result.diagnostics.errors()]
    program = ctx.bound_program
    (action,) = (
        action for storage in program.storage for action in storage.initialization
        if any(case.value.kind is StorageActionKind.DATA_INITIALIZE for case in action.cases)
    )
    arena = GuardArena.from_snapshot(program.guard_domain)
    first, second = action.cases
    assert arena.disjoint(first.guard, second.guard) is Proof.YES
    assert arena.equivalent(arena.or_(first.guard, second.guard), action.domain) is Proof.YES
    assert action.domain == arena.true()
    assert sorted(case.value.writes[0].const_value for case in action.cases) == [41, 67]

    scope = first.value.entity.scope
    statements = lower_scope_data_initializations(program, arena, scope, 4, 4, wrap_static_once=False)
    observed = {}
    for choice in statements:
        assert isinstance(choice, CppPreprocessorChoice)
        for arm in choice.arms:
            observed.setdefault(arm.directive, []).extend(stmt.expr_obj.render() for stmt in arm.body)
    assert observed == {"#ifdef WIDE": ["stored = 41"], "#else": ["stored = 67"]}


def test_storage_layout_accounts_for_padding_descriptors_and_entity_extent(tmp_path):
    from src.hir.semantic_plans import StaticByteExtent

    ctx, result = _solve_parameter_declarations(tmp_path, """
        type record
          character(len=3) :: tag
          complex(kind=8) :: z
          integer(2) :: counts(0:2)
          character(len=:),allocatable :: text
          class(*),allocatable :: payload
          real(8),pointer :: a(:)
        end type
        type(record) :: fixed(2)
        integer(1) :: bytes(-2:1)
    """)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    layout = next(
        value for value in program.layouts
        if program.single_name_for(value.type_id.defining_entity).emitted_name == "record"
    )
    members = [program.single_name_for(c.value.entity).emitted_name
               for entry in layout.members for c in entry.cases]
    assert members == ["tag", "z", "counts", "text", "payload", "a"]
    assert [(c.value, c.guard) for c in layout.size.cases] == [(StaticByteExtent(224), layout.guard)]
    assert [c.value for c in layout.alignment.cases] == [8]
    storage = {
        program.single_name_for(plan.members[0].entity).emitted_name:
        ([c.value for c in plan.byte_size.cases], [c.value for c in plan.alignment.cases])
        for plan in program.storage
    }
    assert storage["fixed"] == ([StaticByteExtent(448)], [8])
    assert storage["bytes"] == ([StaticByteExtent(4)], [1])


def test_storage_layout_preserves_runtime_extents_for_automatic_arrays_and_dummies(tmp_path):
    from src.hir.semantic_plans import DynamicByteExtent, StaticByteExtent

    ctx, result = _solve_parameter_declarations(tmp_path, """
        contains
        subroutine inspect(token,n,s,x,y)
          type(*), intent(in) :: token
          integer, intent(in) :: n
          character(len=n) :: s
          real :: x(-n:n,n)
          type local
            integer :: value
          end type
          type(local) :: y(n,2)
        end subroutine
    """)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    layouts = {
        program.single_name_for(plan.type_id.defining_entity).emitted_name:
        ([c.value for c in plan.size.cases], [c.value for c in plan.alignment.cases])
        for plan in program.layouts
    }
    assert layouts["local"] == ([StaticByteExtent(4)], [4])
    assert layouts["n"] == ([StaticByteExtent(4)], [4])
    for entity, alignment in (("token", 1), ("s", 1), ("x", 4), ("y", 4)):
        assert layouts[entity] == ([DynamicByteExtent()], [alignment])


def test_equivalence_anchors_arrays_and_substrings_and_offsets_data_writes(tmp_path):
    from src.hir.semantic_plans import StaticByteExtent

    ctx, result = _solve_parameter_declarations(tmp_path, """
        integer, parameter :: j = 3
        integer :: matrix(-1:0,1:3), ref(3)
        equivalence (matrix(0,j),ref(2))
        data matrix(0,3) /17/
        character(len=5) :: alpha, beta
        equivalence (alpha(3:4), beta(1:2))
        data beta(1:2) /'xy'/
    """)
    assert result.ok, [error.message for error in result.diagnostics.errors()]
    program = ctx.bound_program
    association = {}
    for plan in program.storage:
        if plan.storage_id.kind is not StorageKind.EQUIVALENCE:
            continue
        offsets = {
            program.single_name_for(member.entity).emitted_name: member.byte_offset.cases[0].value
            for member in plan.members
        }
        writes = [(w.byte_offset, w.const_value) for action in plan.initialization
                  for c in action.cases for w in c.value.writes]
        association[frozenset(offsets)] = (offsets, plan.byte_size.cases[0].value, writes)

    assert association == {
        frozenset({"matrix", "ref"}): ({"matrix": 0, "ref": 16}, StaticByteExtent(28), [(20, 17)]),
        frozenset({"alpha", "beta"}): ({"alpha": 0, "beta": 2}, StaticByteExtent(7), [(2, "xy")]),
    }


@pytest.mark.parametrize("declarations", [
    "integer :: a(3), b, n\nequivalence (a(n), b)",
    "character(5) :: a,b\nequivalence (a(0:1), b)",
    "integer :: a(3), b\nequivalence (a(1,2), b)",
    "integer :: a,b\nequivalence (a(1), b)",
])
def test_equivalence_rejects_invalid_subscripts_before_sealing(tmp_path, declarations):
    ctx, result = _solve_parameter_declarations(tmp_path, declarations)
    assert not result.ok and ctx.bound_program is None
    assert any(
        error.code == "E_STORAGE_LAYOUT" and "subscript/substring for 'a'" in error.message
        for error in result.diagnostics.errors()
    )
