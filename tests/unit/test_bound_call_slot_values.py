"""Value conversion, hidden length, and recovered subscripts for bound calls."""

import pytest

from alforce.cpp_ir.cpp_types import CppFundamentalType, CppStringType
from alforce.cpp_ir.expressions import CppStringLiteral, CppVariableRef
from alforce.hir.semantic_plans import (
    AbsentActual,
    ActualBinding,
    ArgumentPlan,
    ConversionKind,
    NoDummyEntity,
    PassingKind,
    TemporaryLifetime,
)
from alforce.hir.semantic_values import (
    DefaultKind,
    ExplicitCharacterLength,
    IntegerLiteral,
    IntrinsicCategory,
    IntrinsicTypeExpr,
    NoCharacterLength,
    NoPlan,
    PlanFamily,
)
from alforce.lowering.bound_call import (
    _absent_by_value_expr,
    _cast_by_value_expr,
    _length,
    _lower_subscript_tokens,
    _next_retbuf_idx,
    reset_retbuf_counter,
)


def _argument(**type_details):
    return ArgumentPlan(
        actual_binding=ActualBinding(AbsentActual(), NoDummyEntity(), 0),
        representation=PassingKind.BY_REFERENCE,
        conversion=ConversionKind.NONE,
        adaptation_steps=(),
        prefix_actions=(),
        expression_access=NoPlan(PlanFamily.ACCESS),
        suffix_copyback=(),
        temporary_lifetime=TemporaryLifetime.CALL,
        **type_details,
    )


@pytest.mark.parametrize(("dummy_type", "expected"), [
    (CppFundamentalType("f2c_i8", 8), "static_cast<f2c_i8>(0)"),
    (CppStringType(length=4), "f2c::fstring<4>()"),
])
def test_missing_value_slot_gets_zero_of_its_abi_type(dummy_type, expected):
    assert _absent_by_value_expr(dummy_type).render() == expected


def test_by_value_character_copies_character_bytes_and_numeric_cast_keeps_expression():
    value = CppVariableRef(name="actual")
    numeric = _cast_by_value_expr(CppFundamentalType("f2c_i8", 8), value, None)
    assert numeric.inner is value
    assert numeric.render() == "static_cast<f2c_i8>(actual)"
    character = _cast_by_value_expr(CppStringType(length=4), value, None)
    assert character.args[0].args[0] is value
    assert character.render() == "f2c::fstring<4>(f2c::char_value(actual))"


@pytest.mark.parametrize(("rank", "expected"), [
    (0, "static_cast<f2c::f2c_len_t>(static_cast<ptrdiff_t>(sizeof(f2c_i8)))"),
    (2, "static_cast<f2c::f2c_len_t>(static_cast<ptrdiff_t>(sizeof(f2c_i8)) * static_cast<ptrdiff_t>(f2c::size<f2c_i8>(values)))"),
])
def test_hollerith_compatible_length_counts_the_whole_numeric_payload_in_bytes(rank, expected):
    actual_type = IntrinsicTypeExpr(IntrinsicCategory.INTEGER, DefaultKind(), NoCharacterLength())
    actual = CppVariableRef(name="values")
    assert _length(actual, _argument(actual_type=actual_type, actual_rank=rank), int_width=8).render() == expected


@pytest.mark.parametrize(("actual", "properties", "expected"), [
    (CppStringLiteral(value='""'), {}, "0"),
    (CppStringLiteral(value='"abc"'), {}, "3"),
    (CppStringLiteral(value='"abc"'), {"actual_type": IntrinsicTypeExpr(
        IntrinsicCategory.CHARACTER, DefaultKind(), ExplicitCharacterLength(IntegerLiteral(5, DefaultKind())),
    )}, "5"),
    (CppVariableRef(name="text"), {}, "f2c::len<f2c_i4>(text)"),
    (CppVariableRef(name="records"), {"actual_is_char_array": True}, "f2c::char_array_elem_len(records)"),
])
def test_hidden_character_length_uses_literal_semantics_or_the_storage_accessor(actual, properties, expected):
    assert _length(actual, _argument(**properties)).render() == f"static_cast<f2c::f2c_len_t>({expected})"


@pytest.mark.parametrize(("tokens", "locals_", "expected"), [
    ((), None, "1"),
    (("(", "I", "+", "2", ")", "*", "-", "STRIDE", "/", "3"), {"i": "idx"}, "(idx + 2) * -(stride) / 3"),
    (("J", "-", "2", "*", "N"), {}, "j - 2 * n"),
    (("_OFFSET",), None, "_offset"),
    (("2_8",), None, "2_8"),
])
def test_recovered_subscript_respects_precedence_unary_sign_and_local_identifiers(tokens, locals_, expected):
    assert _lower_subscript_tokens(None, None, tokens, locals_).render() == expected


def test_character_result_temporaries_restart_index_for_each_procedure():
    reset_retbuf_counter()
    try:
        assert (_next_retbuf_idx(), _next_retbuf_idx()) == (0, 1)
        reset_retbuf_counter()
        assert _next_retbuf_idx() == 0
    finally:
        reset_retbuf_counter()
