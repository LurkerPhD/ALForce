"""Call-side storage and lifetime contracts for nonpolymorphic actuals."""

from types import SimpleNamespace

import pytest

from alforce.abi.call_lowering import proc_pointer_address_name, wrap_call_arg
from alforce.cpp_ir.cpp_types import CppArrayType, CppFundamentalType, CppStringType
from alforce.cpp_ir.expressions import (
    CppF2CArg,
    CppFunctionCall,
    CppLiteral,
    CppReinterpretCast,
    CppSliceRange,
    CppSliceRef,
    CppStringLiteral,
    CppSubstringRef,
    CppVariableRef,
)


@pytest.mark.parametrize(("flags", "expected"), [
    ({"poly_descriptor_actual": True}, "a.data()"),
    ({"is_descriptor_view": True}, "a.base()"),
    ({"is_bare_c_array": True}, "a"),
    ({"declared_cpp_type": CppFundamentalType("f2c_i4", 4)}, "&a"),
    ({"assumed_rank_dummy": True}, "f2c_arg(a)"),
])
def test_array_actual_exposes_its_storage_in_the_form_the_callee_expects(flags, expected):
    actual = CppVariableRef(name="a")
    slot, setup, counter, length = wrap_call_arg("array", actual, temp_counter=3, **flags)
    assert slot.render() == expected
    assert setup == [] and counter == 3 and length is None


@pytest.mark.parametrize("actual", [
    CppSliceRef(name="a", slices=[CppSliceRange(lo="5", hi="1", step="-2")]),
    CppSubstringRef(name="a", lo=CppLiteral(value="5"), hi=CppLiteral(value="1"),
                    step=CppLiteral(value="-2"), numeric_slice=True),
])
def test_noncontiguous_section_passes_through_the_owning_copyback_adapter(actual):
    slot, setup, _, length = wrap_call_arg("array", actual, int_width=8, real_width=8)
    assert isinstance(slot, CppF2CArg)
    assert slot.inner.name == "f2c::arg_section"
    assert slot.inner.args[0] is actual
    assert slot.int_width == slot.real_width == 8
    assert setup == [] and length is None


@pytest.mark.parametrize(("node_flags", "range_"), [
    ({}, CppSliceRange(lo="1", hi="5")),
    ({}, CppSliceRange(lo="1", hi="5", step=" 1 ")),
    ({}, CppSliceRange(kind="scalar", lo="2")),
    ({"descriptor_slice": True}, CppSliceRange(lo="1", hi="5", step="2")),
    ({"raw_array": True}, CppSliceRange(lo="1", hi="5", step="2")),
])
def test_assumed_rank_slice_path_avoids_double_packing(node_flags, range_):
    actual = CppSliceRef(name="a", slices=[range_], **node_flags)
    slot, setup, _, length = wrap_call_arg("array", actual, assumed_rank_dummy=True)
    assert isinstance(slot, CppF2CArg) and slot.inner is actual
    assert setup == [] and length is None


def test_character_array_section_with_stride_materializes_before_passing_data():
    section = CppSubstringRef(name="names", is_char_array=True, step=CppLiteral(value="2"))
    slot, setup, _, length = wrap_call_arg("array", section, char_len=6)
    assert slot.inner.target is section and slot.inner.method == "to_arr"
    assert setup == [] and length.render() == "6"


@pytest.mark.parametrize(("abi", "actual", "flags", "expected"), [
    ("omitted", CppVariableRef(name="unused"), {}, "nullptr"),
    ("proc_pointer_ref", None, {}, "nullptr"),
    ("proc_pointer_ref", CppVariableRef(name="address"), {}, "&address"),
    ("external_dummy", None, {}, "nullptr"),
    ("external_dummy", CppVariableRef(name="ptr"), {}, "ptr"),
    ("external_dummy", CppVariableRef(name="ptr"),
     {"ea": SimpleNamespace(name="PTR"), "is_dummy_actual": False}, "ptr"),
    ("external_dummy", None, {"ea": SimpleNamespace(name="MISSING"), "is_dummy_actual": False}, "nullptr"),
    ("contained_proc", CppVariableRef(name="double"),
     {"ea": SimpleNamespace(name="DOUBLE")}, "f2c::proc_address(double_)"),
    ("external_func", CppVariableRef(name="fn"),
     {"ea": SimpleNamespace(name="INDEX"), "is_intrinsic_actual": True, "proc_mod_name": "resolver"},
     "reinterpret_cast<void*>(&F2C_ABI_MODULE(resolver, index))"),
    ("external_func", CppVariableRef(name="fn"),
     {"ea": SimpleNamespace(name="unknown_intrinsic"), "is_intrinsic_actual": True},
     "reinterpret_cast<void*>(&unknown_intrinsic_)"),
])
def test_procedure_argument_preserves_address_value_or_passes_pointer_storage(abi, actual, flags, expected):
    slot, setup, counter, length = wrap_call_arg(abi, actual, temp_counter=7, **flags)
    assert slot.render() == expected
    assert setup == [] and counter == 7 and length is None


def test_intrinsic_actual_supplies_a_thunk_and_resolves_the_selected_width():
    slot, setup, _, length = wrap_call_arg(
        "external_func", CppVariableRef(name="abs"), ea=SimpleNamespace(name="iabs"),
        is_intrinsic_actual=True, int_width=8,
    )
    assert isinstance(slot, CppReinterpretCast) and slot.target_type == "void*"
    thunk = slot.inner.operand
    assert thunk.return_type == "f2c_i8" and thunk.params == ["void* _a0"]
    assert thunk.body.render().endswith("(*static_cast<f2c_i8*>(_a0))")
    assert setup == [] and length is None
    assert proc_pointer_address_name("abs", None) is None


@pytest.mark.parametrize(("declared", "expected"), [(CppStringType(length=12), "12"), (None, None)])
def test_common_character_already_lowered_to_void_pointer_passes_with_its_declared_length(declared, expected):
    actual = CppReinterpretCast(target_type="void*", inner=CppVariableRef(name="common_member"))
    slot, setup, counter, length = wrap_call_arg(
        "char_star", actual, declared_cpp_type=declared, callee_is_assumed_char=True,
    )
    assert slot is actual and setup == [] and counter == 0
    assert (length.render() if length is not None else None) == expected


def test_array_valued_character_component_is_materialized_with_element_width():
    actual = CppFunctionCall(name="component_view")
    type_ = CppArrayType(element_type=CppStringType(length=4), extents=["10"])
    slot, setup, counter, length = wrap_call_arg(
        "char_star", actual, ea=SimpleNamespace(cpp_type=type_), temp_counter=2, char_len=4,
    )
    captured, = setup
    assert captured.name == "_f2c_arr_3" and captured.init_expr.target is actual
    assert captured.init_expr.method == "to_arr"
    assert slot.render() == "f2c::char_array_elems(_f2c_arr_3)" and counter == 3
    assert length.render() == "4"


@pytest.mark.parametrize(("flags", "expected"), [
    ({"is_bare_c_array": True}, "s"),
    ({"is_descriptor_view": True}, "s.base()"),
    ({"is_const_lvalue": True}, "f2c_arg(s)"),
])
def test_addressable_character_array_uses_the_storage_accessor_for_its_representation(flags, expected):
    actual = CppVariableRef(name="s")
    slot, setup, _, length = wrap_call_arg(
        "char_star", actual, ea=SimpleNamespace(name="s"), char_len=6, **flags,
    )
    assert slot.render() == expected and length.render() == "6"
    assert setup == []


@pytest.mark.parametrize("hidden_length", [False, True])
def test_empty_literal_uses_a_zero_width_temporary_and_explicit_zero_for_character_dummy(hidden_length):
    actual = CppStringLiteral(value='""')
    slot, setup, counter, length = wrap_call_arg(
        "char_star", actual, callee_is_assumed_char=hidden_length,
    )
    temporary, = setup
    assert temporary.init_expr.name == "f2c::fstring<0>" and temporary.init_expr.args[0] is actual
    assert slot.render() == "_f2c_cat_1.data()" and counter == 1
    assert (length.render() if length is not None else None) == ("0" if hidden_length else None)


@pytest.mark.parametrize("actual", [CppVariableRef(name="n"), CppLiteral(value="42")])
def test_const_or_nonaddressable_scalar_uses_f2c_arg(actual):
    slot, setup, counter, length = wrap_call_arg(
        "scalar", actual, is_const_lvalue=isinstance(actual, CppVariableRef), int_width=8,
    )
    assert isinstance(slot, CppF2CArg) and slot.inner is actual and slot.int_width == 8
    assert setup == [] and counter == 0 and length is None


@pytest.mark.parametrize("declared", [None, CppFundamentalType("f2c_i4", 4)])
def test_scalar_target_materializes_a_pointer_descriptor_when_element_type_is_available(declared):
    actual = CppVariableRef(name="n")
    slot, setup, counter, length = wrap_call_arg(
        "scalar", actual, callee_dummy_is_descriptor=True, declared_cpp_type=declared,
    )
    assert length is None
    if declared is None:
        assert setup == [] and counter == 0 and slot.render() == "&n"
    else:
        descriptor, = setup
        assert descriptor.name == "_f2c_desc_1" and counter == 1
        assert descriptor.init_expr.render() == "f2c::scalar_ptr<f2c_i4>(&n)"
        assert descriptor.init_expr.args[0].inner is actual
        assert slot.render() == "f2c::descriptor_object(_f2c_desc_1)"


@pytest.mark.parametrize(("abi", "data_slot"), [
    ("char_star", "_f2c_charflat_2.data()"),
    ("array", "f2c_arg(_f2c_charflat_2.data())"),
])
def test_dynamic_character_array_passes_flat_data_with_the_original_element_length(abi, data_slot):
    actual = CppFunctionCall(name="make_labels")
    type_ = CppArrayType(element_type=CppStringType(length=0, deferred=True), extents=["12"])
    after = []
    slot, setup, counter, length = wrap_call_arg(
        abi, actual, actual_cpp_type=type_, callee_is_assumed_char=True, post_stmts=after,
    )
    capture, buffer = setup
    assert capture.init_expr is actual and counter == 2
    assert buffer.init_expr.render() == "f2c::char_array_flat(_f2c_charval_1)"
    assert slot.render() == data_slot
    assert length.render() == "f2c::char_array_elem_len(_f2c_charval_1)"
    assert after[0].expr_obj.render() == (
        "f2c::char_array_unflat(_f2c_charval_1, _f2c_charflat_2, "
        "f2c::char_array_elem_len(_f2c_charval_1))"
    )


def test_substring_lvalue_aliases_parent_storage_without_a_temporary():
    section = CppSubstringRef(name="s", lo=CppLiteral(value="2"), hi=CppLiteral(value="4"))
    slot, setup, counter, length = wrap_call_arg("char_star", section, is_substr_lvalue=True)
    assert slot.inner.inner is section and length.target is section
    assert slot.render() == f"f2c_arg({section.render()}.data())"
    assert length.render() == f"{section.render()}.size()"
    assert setup == [] and counter == 0


def test_character_value_marked_as_substring_does_not_lose_temporary_storage():
    value = CppFunctionCall(name="build_string")
    slot, setup, counter, length = wrap_call_arg("char_star", value, is_substr_lvalue=True)
    assert setup[0].init_expr is value
    assert slot.render() == "_f2c_cat_1.data()" and counter == 1
    assert length.render() == "_f2c_cat_1.size()"


def test_assumed_character_array_element_passes_the_element_size():
    element = CppFunctionCall(name="element_at", args=[CppLiteral(value="2")])
    original = SimpleNamespace(name="labels", indices=[SimpleNamespace(value="2")])
    slot, setup, _, length = wrap_call_arg("char_star", element, ea=original, callee_is_assumed_char=True)
    assert slot.inner is element and length.target is element
    assert length.render() == "element_at(2).size()"
    assert setup == []


def test_character_lvalue_without_element_view_or_known_width_preserves_its_buffer():
    actual = CppFunctionCall(name="label_storage")
    slot, setup, counter, length = wrap_call_arg(
        "char_star", actual, ea=SimpleNamespace(name="label"), callee_is_assumed_char=True,
    )
    assert slot.inner is actual and slot.render() == "label_storage().data()"
    assert setup == [] and counter == 0 and length is None
