"""Call-side descriptor associations and hidden CHARACTER length slots."""

from types import SimpleNamespace

import pytest

from alforce.abi.call_lowering import (
    char_array_hidden_len, chars_flattened_actual, descriptor_arg_parts,
    descriptor_char_elem_len, descriptor_value_expr, pack_descriptor_slice,
    intrinsic_procedure_address, poly_array_view_arg, poly_descriptor_arg,
    proc_pointer_address_name, substring_arg_parts, wrap_call_arg, wrap_proc_pointer_target,
)
from alforce.cpp_ir.cpp_types import (
    CppArrayType, CppFundamentalType, CppNamedType, CppStringType,
    CppTemplateType, KIND_CLASS_DESC, KIND_POLY, KIND_SCALAR_PTR,
)
from alforce.cpp_ir.expressions import (
    CppF2CArg, CppFunctionCall, CppLiteral, CppMethodCall, CppSliceRange, CppSliceRef,
    CppSubstringRef, CppVariableRef,
)
from alforce.pipeline_utils import PipelineError


_INT = CppFundamentalType("f2c_i4", 4)
_TAG = "f2c::poly_tag_scalar<f2c_i4, f2c::poly_integer, 4>()"
_POLY = CppTemplateType(kind=KIND_POLY, name="f2c::poly")
_FINITE = CppTemplateType(kind=KIND_CLASS_DESC, name="f2c::class_desc<cell>", element_type=CppNamedType(name="cell"))


def test_pack_only_materializes_native_descriptor_or_strided_sections():
    ordinary = CppSliceRef(name="a", slices=[CppSliceRange(lo="2", hi="4")])
    native = CppSliceRef(name="a", slices=[CppSliceRange(lo="2", hi="4")], descriptor_slice=True)
    strided = CppSliceRef(name="a", slices=[CppSliceRange(lo="2", hi="8", step="2")])
    whole = CppVariableRef(name="a")
    assert pack_descriptor_slice(ordinary) is ordinary
    assert pack_descriptor_slice(whole) is whole
    for expression in (native, strided):
        packed = pack_descriptor_slice(expression)
        assert isinstance(packed, CppMethodCall)
        assert packed.target is expression and packed.method == "to_arr" and packed.args == []


@pytest.mark.parametrize(("abi", "extra", "expected"), [
    ("class_descriptor", {}, "f2c_arg(f2c::make_class_desc(source))"),
    ("class_descriptor_tagged", {}, "f2c_arg(f2c::make_class_desc_tagged(source))"),
    ("class_descriptor_tagged", {"dynamic_type_tag": "child_tag"},
     "f2c_arg(f2c::make_class_desc_parent(source, child_tag))"),
    ("class_descriptor", {"actual_cpp_type": _FINITE}, "f2c_arg(source)"),
])
def test_finite_class_argument_preserves_an_existing_descriptor_or_selects_the_correct_builder(abi, extra, expected):
    source = CppVariableRef(name="source")
    slot, before, counter, length = wrap_call_arg(abi, source, int_width=8, real_width=8, **extra)
    assert slot.render() == expected
    assert slot.int_width == slot.real_width == 8
    assert before == [] and counter == 0 and length is None


@pytest.mark.parametrize(("rank_erased", "builder"), [(False, "make_poly"), (True, "make_poly_scalar")])
def test_polymorphic_scalar_and_assumed_rank_use_different_descriptor_objects(rank_erased, builder):
    actual = CppVariableRef(name="number")
    result = poly_descriptor_arg(actual, _INT, 4, 8, assumed_rank_dummy=rank_erased)
    assert result.render() == f"f2c_arg(f2c::{builder}(number, {_TAG}))"
    assert result.inner.args[0] is actual


def test_whole_array_view_keeps_storage_and_uses_the_dummy_bounds_and_extents():
    actual = CppVariableRef(name="matrix")
    declared = CppArrayType(element_type=_INT, extents=["4", "6"])
    result = poly_descriptor_arg(actual, declared, 4, 4, dummy_bounds=["0", "-1"],
                                 dummy_extents=["3", "*", "0", " "])
    assert result.inner.args[0] is actual
    assert result.render() == (
        f"f2c_arg(f2c::poly_array_view<2>(matrix, {_TAG}, "
        "{static_cast<ptrdiff_t>(0), static_cast<ptrdiff_t>(-1)}, {static_cast<ptrdiff_t>(3)}, true))"
    )


def test_poly_array_value_gets_a_copy_with_rank_and_explicit_dummy_extent():
    actual = CppFunctionCall(name="build_array")
    wrapped = poly_descriptor_arg(actual, _INT, 4, 4, poly_rank=1, dummy_extents=["upper"])
    assert wrapped.inner.args[0] is actual
    assert wrapped.render() == (
        f"f2c_arg(f2c::make_poly_array<1>(build_array(), {_TAG}, "
        "{}, {static_cast<ptrdiff_t>(upper)}, true))"
    )


def test_poly_array_with_dynamic_rank_uses_rank_erased_view():
    actual = CppFunctionCall(name="array_result")
    type_ = CppArrayType(element_type=_INT, extents=[], is_assumed_shape=True, is_assumed_rank=True)
    assert poly_descriptor_arg(actual, type_, 4, 4).render() == (
        f"f2c_arg(f2c::poly_array_view<0>(array_result(), {_TAG}))"
    )


def test_polymorphic_descriptor_without_explicit_dummy_extents_is_forwarded_by_identity():
    actual = CppVariableRef(name="existing")
    for element_type in (_POLY, _FINITE):
        array_type = CppArrayType(element_type=element_type, extents=["4"])
        wrapped = poly_descriptor_arg(actual, array_type, 4, 4, dummy_extents=["*", "0"])
        assert wrapped.inner is actual
        assert poly_array_view_arg(actual, 1, array_type, 4, 4).inner is actual
        assert poly_descriptor_arg(actual, element_type, 4, 4).inner is actual


def test_finite_polymorphic_array_is_rebound_when_the_dummy_states_an_extent():
    actual = CppVariableRef(name="existing")
    finite_array = CppArrayType(element_type=_FINITE, extents=["4"])
    wrapped = poly_array_view_arg(actual, 1, finite_array, 4, 4, dummy_bounds=["-1"], dummy_extents=["2"])
    assert wrapped.inner.args[0] is actual
    assert wrapped.render() == (
        "f2c_arg(f2c::poly_array_view<1>(existing, f2c::poly_tag_derived<cell>(), "
        "{static_cast<ptrdiff_t>(-1)}, {static_cast<ptrdiff_t>(2)}, true))"
    )


def test_array_and_scalar_poly_builders_refuse_an_actual_without_a_dynamic_type_tag():
    actual = CppVariableRef(name="unknown")
    for value_type in (None, CppFundamentalType("void", 0)):
        with pytest.raises(PipelineError, match="no dynamic-type tag"):
            poly_descriptor_arg(actual, value_type, 4, 4)
        with pytest.raises(PipelineError, match="no dynamic-type tag"):
            poly_array_view_arg(actual, 1, value_type, 4, 4)


@pytest.mark.parametrize(("type_", "association", "sync"), [
    (_POLY, "poly_scalar_assoc", "poly_scalar_sync"),
    (_FINITE, "poly_class_assoc", "poly_class_sync"),
])
@pytest.mark.parametrize("needs_copyback", [False, True])
def test_assumed_rank_pointer_uses_one_designator_for_association_and_copyback(type_, association, sync, needs_copyback):
    actual = CppFunctionCall(name="component_at_index")
    after = [] if needs_copyback else None
    slot, before, counter, length = wrap_call_arg(
        "poly_descriptor", actual, assumed_rank_dummy=True, assumed_rank_keeps_bounds=True,
        declared_cpp_type=type_, actual_cpp_type=_INT, post_stmts=after, temp_counter=5,
    )
    assert slot.render() == "&_f2c_arsc_6"
    assert len(before) == 2 and counter == 6 and length is None
    reference, descriptor = before
    assert reference.name == "_f2c_arref_6" and reference.init_expr is actual
    assert descriptor.init_expr.render() == f"f2c::{association}(_f2c_arref_6)"
    if needs_copyback:
        assert [statement.expr_obj.render() for statement in after] == [
            f"f2c::{sync}(_f2c_arsc_6, _f2c_arref_6)",
        ]


@pytest.mark.parametrize(("dummy_descriptor", "expected"), [
    (True, "f2c::descriptor_object(actual)"), (False, "f2c::target_object(actual)"),
])
def test_scalar_pointer_actual_passes_the_descriptor_or_the_target_as_required(dummy_descriptor, expected):
    actual = CppVariableRef(name="actual")
    type_ = CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<f2c_i4>", element_type=_INT)
    slot, before, counter, length = wrap_call_arg(
        "descriptor", actual, callee_dummy_is_descriptor=dummy_descriptor, actual_cpp_type=type_,
    )
    assert slot.render() == expected
    assert before == [] and counter == 0 and length is None
    assert descriptor_value_expr(actual).render() == "f2c::target_value(actual)"


def test_plain_target_is_associated_by_address_when_dummy_expects_a_descriptor():
    actual = CppVariableRef(name="target")
    slot, before, counter, length = wrap_call_arg(
        "descriptor", actual, callee_dummy_is_descriptor=True, actual_cpp_type=_INT,
    )
    (temporary,) = before
    assert temporary.name == "_f2c_desc_1"
    assert temporary.init_expr.render() == "f2c::scalar_ptr<f2c_i4>(&target)"
    assert slot.render() == "f2c::descriptor_object(_f2c_desc_1)"
    assert counter == 1 and length is None


@pytest.mark.parametrize(("cpp_type", "known_length", "exact_length", "expected"), [
    (None, 6, 2, "6"), (None, 0, 0, "0"), (None, 0, -1, None),
    (CppArrayType(element_type=CppStringType(length=0, deferred=True), extents=["4"]),
     0, -1, "f2c::char_array_elem_len(records)"),
])
def test_hidden_array_length_prefers_declared_width_then_the_runtime_descriptor(cpp_type, known_length, exact_length, expected):
    result = char_array_hidden_len(known_length, CppVariableRef(name="records"), cpp_type, exact_length)
    assert (result.render() if result is not None else None) == expected


def test_assumed_shape_character_descriptor_carries_a_separate_element_length_slot():
    actual = CppVariableRef(name="records")
    char_dummy = CppArrayType(element_type=CppStringType(length=0), extents=["0"], is_assumed_shape=True)
    char_actual_type = CppArrayType(element_type=CppStringType(length=7), extents=["4"])
    numeric_dummy = CppArrayType(element_type=_INT, extents=["0"], is_assumed_shape=True)
    elem, data = descriptor_arg_parts(char_dummy, actual)
    assert elem == "f2c::fstring<0>" and data.render() == "f2c::char_array_elems(records)"
    assert descriptor_char_elem_len(char_dummy, SimpleNamespace(cpp_type=char_actual_type), actual).render() == "7"
    assert descriptor_char_elem_len(numeric_dummy, SimpleNamespace(cpp_type=char_actual_type), actual) is None
    elem, data = descriptor_arg_parts(numeric_dummy, actual, actual_is_descriptor=True)
    assert elem == "f2c_i4" and data.render() == "f2c::elem_ptr_of(records)"


@pytest.mark.parametrize("copy_back", [False, True])
def test_flat_character_call_captures_a_dynamic_string_array_once(copy_back):
    returned = CppFunctionCall(name="make_records")
    type_ = CppArrayType(element_type=CppStringType(length=0, deferred=True), extents=["4"])
    before, after = [], [] if copy_back else None
    data, length_source, counter = chars_flattened_actual(returned, type_, 9, before, after, True)
    capture, buffer = before
    assert capture.init_expr is returned and capture.name == "_f2c_charval_10"
    assert buffer.init_expr.render() == "f2c::char_array_flat(_f2c_charval_10)"
    assert data.render() == "_f2c_charflat_11.data()" and counter == 11
    assert length_source.render() == "_f2c_charval_10"
    if copy_back:
        assert [stmt.expr_obj.render() for stmt in after] == [
            "f2c::char_array_unflat(_f2c_charval_10, _f2c_charflat_11, f2c::char_array_elem_len(_f2c_charval_10))",
        ]


@pytest.mark.parametrize("copy_back", [False, True])
def test_short_scalar_character_uses_dummy_width_and_writes_back_to_actual(copy_back):
    text = CppVariableRef(name="label")
    after = [] if copy_back else None
    slot, before, counter, length = wrap_call_arg(
        "char_star", text, temp_counter=4, char_len=8,
        actual_cpp_type=CppStringType(length=3), post_stmts=after,
        callee_is_assumed_char=True,
    )
    assert slot.render() == "_f2c_chararg_5.data()"
    assert length.render() == "8"
    assert counter == 5
    temporary, = before
    assert temporary.init_expr.render() == "f2c::fstring<8>(label)"
    assert temporary.init_expr.args[0] is text
    if copy_back:
        assignment, = after
        assert assignment.expr_obj.left is text
        assert assignment.expr_obj.render() == "label = _f2c_chararg_5"


@pytest.mark.parametrize(("dummy_length", "actual_type", "expected"), [
    (12, CppStringType(length=4), "12"),
    (0, CppStringType(length=4), "4"),
    (0, CppStringType(length=0, deferred=True), "text.len()"),
])
def test_character_descriptor_length_prefers_dummy_then_declaration_then_runtime(dummy_length, actual_type, expected):
    text = CppVariableRef(name="text")
    slot, before, counter, length = wrap_call_arg(
        "descriptor", text, char_len=dummy_length,
        callee_is_assumed_char=True, actual_cpp_type=actual_type,
    )
    assert slot.render() == "f2c::target_object(text)"
    assert length.render() == expected
    assert before == [] and counter == 0


@pytest.mark.parametrize("hi", [None, CppVariableRef(name="last")])
def test_substring_passes_storage_and_length_of_same_section(hi):
    section = CppSubstringRef(name="s", lo=CppVariableRef(name="first"), hi=hi)
    data, length = substring_arg_parts(section, int_width=8, real_width=8)
    assert isinstance(data, CppF2CArg)
    assert data.inner.inner is section
    assert data.int_width == data.real_width == 8
    assert length.target is section
    assert data.render() == f"f2c_arg({section.render()}.data())"
    assert length.render() == f"{section.render()}.size()"


@pytest.mark.parametrize("flag", ["is_char_array", "address_mode", "single_char"])
def test_non_proxy_substring_forms_cannot_supply_both_abi_slots(flag):
    section = CppSubstringRef(name="s", lo=CppLiteral(value="2"), **{flag: True})
    assert substring_arg_parts(section) is None


@pytest.mark.parametrize(("name", "is_param", "flags", "expected"), [
    ("double", False, {"is_internal": True}, "f2c::proc_address(double_)"),
    ("callback", True, {}, "_p_callback"),
    ("double", True, {"is_proc_pointer": True}, "double_"),
    ("callback", False, {"bind_c_name": "callback_c"}, "reinterpret_cast<void*>(&callback_c)"),
    ("callback", False, {"mod_name": "workers"}, "reinterpret_cast<void*>(&F2C_ABI_MODULE(workers, callback))"),
])
def test_procedure_pointer_association_uses_the_storage_that_holds_the_address(name, is_param, flags, expected):
    assert wrap_proc_pointer_target(name, is_param, **flags).render() == expected


@pytest.mark.parametrize(("symbol", "expected"), [
    (None, None),
    (SimpleNamespace(is_proc_pointer=False), None),
    (SimpleNamespace(is_proc_pointer=True, cpp_name="saved_address"), "saved_address"),
    (SimpleNamespace(is_proc_pointer=True, cpp_name=""), "double_"),
])
def test_procedure_pointer_address_recovers_the_body_name(symbol, expected):
    def lookup(name):
        assert name == "double"
        return symbol

    assert proc_pointer_address_name("DOUBLE", SimpleNamespace(lookup=lookup)) == expected


def test_intrinsic_procedure_thunk_dereferences_scalar_slot_at_intrinsic_width():
    thunk = intrinsic_procedure_address("dacos").inner.operand
    assert thunk.params == ["void* _a0"]
    assert thunk.return_type == "double"
    assert thunk.capture == ""
    assert thunk.body.render() == "std::acos(*static_cast<double*>(_a0))"
    assert intrinsic_procedure_address("user_callback") is None


@pytest.mark.parametrize(("by_value", "slot", "size_expr"), [
    (False, "void* _a1", "static_cast<size_t>(reinterpret_cast<uintptr_t>(_a1))"),
    (True, "f2c::f2c_len_t _len0", "static_cast<size_t>(_len0)"),
])
def test_len_procedure_thunk_returns_the_hidden_length_as_default_integer(by_value, slot, size_expr):
    thunk = intrinsic_procedure_address("len", int_width=8, len_by_value=by_value).inner.operand
    assert thunk.params == ["void* _a0", slot]
    assert thunk.return_type == "f2c_i8"
    assert thunk.body.render() == f"static_cast<f2c_i8>({size_expr})"


def test_index_procedure_thunk_keeps_explicit_arguments_before_hidden_lengths():
    thunk = intrinsic_procedure_address("index", len_by_value=True).inner.operand
    assert thunk.params == ["void* _a0", "void* _a1", "f2c::f2c_len_t _len0", "f2c::f2c_len_t _len1"]
    assert thunk.body.render() == (
        "f2c::index<f2c_i4>(f2c::fstring_view(static_cast<char*>(_a0), static_cast<size_t>(_len0)), "
        "std::string(static_cast<char*>(_a1), static_cast<size_t>(_len1)))"
    )


@pytest.mark.parametrize("state", ["direct", "bounds-only"])
def test_poly_array_view_preserves_element_tag_without_forcing_explicit_extents(state):
    actual = CppVariableRef(name="numbers")
    declared = CppArrayType(element_type=_INT, extents=["6"])
    bounds = ["0"] if state == "bounds-only" else None
    slot = poly_array_view_arg(actual, 1, declared, 4, 4, dummy_bounds=bounds)
    suffix = ", {static_cast<ptrdiff_t>(0)}" if bounds else ""
    assert slot.inner.args[0] is actual
    assert slot.render() == f"f2c_arg(f2c::poly_array_view<1>(numbers, {_TAG}{suffix}))"


def test_scalar_pointer_actual_contributes_its_pointee_tag_to_class_star_slot():
    actual = CppVariableRef(name="p")
    pointer_type = CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<f2c_i4>", element_type=_INT)
    slot, setup, counter, length = wrap_call_arg(
        "poly_descriptor", actual, declared_cpp_type=pointer_type,
    )
    assert slot.inner.args[0] is actual
    assert slot.render() == f"f2c_arg(f2c::make_poly(p, {_TAG}))"
    assert setup == [] and counter == 0 and length is None


def test_scalar_pointer_without_element_type_cannot_supply_a_class_star_tag():
    actual = CppVariableRef(name="p")
    incomplete = CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr")
    with pytest.raises(PipelineError, match="no dynamic-type tag"):
        poly_descriptor_arg(actual, incomplete, 4, 4)


def test_scalar_pointer_with_untaggable_element_reports_the_descriptor_type():
    actual = CppVariableRef(name="p")
    pointer_type = CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<void>",
                                   element_type=CppFundamentalType("void", 0))
    with pytest.raises(PipelineError, match=r"no dynamic-type tag \(f2c::scalar_ptr<void>\)"):
        poly_descriptor_arg(actual, pointer_type, 4, 4)


def test_assumed_size_polymorphic_dummy_uses_source_extent():
    actual = CppVariableRef(name="numbers")
    declared = CppArrayType(element_type=_INT, extents=["6"])
    slot = poly_descriptor_arg(actual, declared, 4, 4, dummy_extents=["*"])
    assert slot.inner.args[0] is actual
    assert slot.render() == f"f2c_arg(f2c::poly_array_view<1>(numbers, {_TAG}))"


def test_fixed_character_pointer_uses_the_pointee_type_for_hidden_length():
    actual = CppVariableRef(name="label")
    type_ = CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<f2c::fstring<6>>",
                            element_type=CppStringType(length=6))
    slot, setup, counter, length = wrap_call_arg(
        "descriptor", actual, declared_cpp_type=type_, callee_dummy_is_descriptor=True,
        callee_is_assumed_char=True,
    )
    assert slot.render() == "f2c::descriptor_object(label)"
    assert length.render() == "6"
    assert setup == [] and counter == 0


def test_argument_dispatch_fails_closed_when_the_vocabulary_adds_an_unimplemented_class(monkeypatch):
    from alforce.abi import arg_classes

    future_class = "future_descriptor"
    monkeypatch.setattr(arg_classes, "ARG_ABI_CLASSES", arg_classes.ARG_ABI_CLASSES | {future_class})
    assert arg_classes.require_arg_abi(future_class) == future_class

    with pytest.raises(AssertionError, match="known class but has no arm"):
        wrap_call_arg(future_class, CppVariableRef(name="actual"))


def test_character_intrinsic_thunk_rejects_a_signature_with_no_character_adapter(monkeypatch):
    from alforce import intrinsics

    signatures = dict(intrinsics.INTRINSIC_PROCEDURE_SIGNATURES)
    signatures["SCAN"] = ("int", ("char", "char"))
    monkeypatch.setattr(intrinsics, "INTRINSIC_PROCEDURE_SIGNATURES", signatures)
    assert intrinsic_procedure_address("scan", len_by_value=True) is None
    assert intrinsic_procedure_address("index", len_by_value=True) is not None
