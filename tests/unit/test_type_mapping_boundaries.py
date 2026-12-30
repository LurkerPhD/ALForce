"""Type mapping at literal, guard, and declaration boundaries."""

from types import SimpleNamespace

import pytest

from alforce.abi.types import type_to_string
from alforce.ast_nodes import ArrayType, CharacterType, FortranType, FunctionCall, Identifier, Literal, TypeMember
from alforce.cpp_ir.cpp_types import (
    CppArrayType, CppFundamentalType, CppNamedType, CppPointerType, CppStringType,
    CppTemplateType, KIND_CLASS_DESC, KIND_COMMON_REF, KIND_POLY, KIND_PTR_ARRAY, KIND_SCALAR_PTR,
)
from alforce.diagnostics import SourceLocation
from alforce.pipeline_utils import PipelineError
from alforce.type_mapping import (
    TypeMappingFlags, _eval_int_const, _fold_bound, _fundamental_name, _init_value_is_array,
    _poly_intrinsic_tag, array_result_type_name,
    derived_type_member_to_cpp_member, fold_const_extent, fortran_rule_to_cpp_type,
    fortran_to_cpp_type, int_type_name,
    is_bare_c_array, is_char_result_descriptor_type, is_intrinsic_type_name, nonneg_extent,
    bind_c_interop_element_type, character_literal_cpp, character_literal_cpp_text,
    character_literal_payload, cpp_literal_payload, fortran_literal_text, literal_to_cpp,
    local_array_is_farrs, module_array_is_farrs, param_array_is_c_storage,
    param_array_storage_type, poly_guard_cpp_type, poly_tag_for_cpp_type,
    poly_tag_for_guard_spec, ptr_array_carries_char_len, ptr_array_element_type,
)


@pytest.mark.parametrize(("payload", "fortran_spelling"), [
    ("back\\slash", "'back\\slash'"), ("it's cold", '"it\'s cold"'),
    ('she said "it\'s cold"', '\'she said "it\'\'s cold"\''),
])
def test_fortran_literal_uses_delimiters_and_doubling_without_backslash_escapes(payload, fortran_spelling):
    assert fortran_literal_text(payload) == fortran_spelling
    assert character_literal_payload(fortran_spelling) == payload
    assert cpp_literal_payload(literal_to_cpp("CHARACTER", fortran_spelling)) == payload


@pytest.mark.parametrize(("payload", "expected_cpp"), [
    ("x\0" + "7", r'"x\0007"'), ("\t\r\n", r'"\011\015\012"'),
    ('a"b\\c', r'"a\"b\\c"'), ("\x7f\xfe", r'"\177\376"'),
    (b"\xfe".decode("utf-8", errors="surrogateescape"), r'"\376"'),
    ("漢", '"漢"'),
])
def test_cpp_literal_escaping_preserves_byte_boundaries(payload, expected_cpp):
    assert character_literal_cpp(payload) == expected_cpp
    assert character_literal_cpp_text(expected_cpp) == expected_cpp
    assert cpp_literal_payload(expected_cpp) == payload.replace("\udcfe", "\xfe")


@pytest.mark.parametrize(("old_text", "expected"), [
    (r'"\n\t\r\7\70\7008"', "\n\t\r\x07\x38\u01c08"),
    ('"raw\nrecord"', "raw\nrecord"), (r'"\q"', "q"),
    ('"trailing' + '\\' + '"', "trailing\\"),
])
def test_cpp_literal_reader_handles_legacy_escape_spellings(old_text, expected):
    assert cpp_literal_payload(old_text) == expected


@pytest.mark.parametrize("not_literal", [None, 3, "x", "filename", "'Fortran only'", '"mismatched\''])
def test_cpp_literal_reescaping_leaves_nonliteral_operands_intact(not_literal):
    assert cpp_literal_payload(not_literal) is None
    assert character_literal_cpp_text(not_literal) == not_literal


@pytest.mark.parametrize(("category", "value", "expected"), [
    ("INTEGER", -31, "-31"), ("REAL", "42_8", "42.0"), ("DOUBLE", "1.25e2_large", "1.25e2"),
    ("LOGICAL", ".t.", "true"), ("LOGICAL", ".FALSE.", "false"),
    ("CHARACTER", "value\n", r'"value\012"'), ("HOLLERITH", "4HDATA", None), (None, "", None),
])
def test_literal_to_cpp_handles_scalar_kinds_and_defers_other_categories(category, value, expected):
    assert literal_to_cpp(category, value) == expected


@pytest.mark.parametrize(("spec", "name", "kind", "category"), [
    (" INTEGER ", "f2c_i8", 8, "integer"), ("integer(kind=1)", "f2c_i1", 1, "integer"),
    ("REAL", "f2c_r8", 8, "real"), ("DOUBLE PRECISION", "f2c_r8", 8, "real"),
    ("LOGICAL(2)", "f2c_l2", 2, "logical"), ("COMPLEX(4)", "f2c_c8", 4, "complex"),
    ("complex", "f2c_c16", 8, "complex"), (" CHARACTER ( LEN = * )", "f2c::fstring_dyn", 1, "character"),
])
def test_select_type_guard_tag_matches_the_associate_type_and_its_kind(spec, name, kind, category):
    storage_tag = f"f2c::poly_tag_scalar<{name}, f2c::poly_{category}, {kind}>()"
    lowered = poly_guard_cpp_type(spec, int_width=8, real_width=8)
    assert poly_tag_for_guard_spec(spec, int_width=8, real_width=8) == (storage_tag, kind)
    assert poly_tag_for_cpp_type(lowered) == (storage_tag, kind)
    size = kind * 2 if category == "complex" else kind
    if category == "character":
        assert lowered == CppStringType(length=0)
    else:
        assert lowered == CppFundamentalType(name, size)


@pytest.mark.parametrize("spec", ["", "   ", "CLASS(*)", "TYPE(*)", "integer(wp)", "real(3)"])
def test_incomplete_or_unsupported_type_guards_do_not_invent_a_tag(spec):
    assert poly_tag_for_guard_spec(spec) is None
    assert poly_guard_cpp_type(spec) is None


def test_dynamic_tags_for_arrays_and_pointers_track_their_element_type():
    derived = CppNamedType(name="sample")
    assert poly_guard_cpp_type("Sample") == derived
    assert poly_tag_for_guard_spec("Sample") == ("f2c::poly_tag_derived<sample>()", 0)
    for type_ in (
        derived, CppArrayType(element_type=derived, extents=["2"]),
        CppTemplateType(kind=KIND_CLASS_DESC, name="f2c::class_desc<sample>", element_type=derived),
        CppTemplateType(kind=KIND_PTR_ARRAY, name="f2c::ptr_array<sample>", element_type=derived),
        CppTemplateType(kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<sample>", element_type=derived),
    ):
        assert poly_tag_for_cpp_type(type_) == ("f2c::poly_tag_derived<sample>()", 0)
    assert poly_tag_for_cpp_type(CppNamedType(name="timeval")) == ("f2c::poly_tag_derived<timeval_>()", 0)
    assert poly_tag_for_cpp_type(CppTemplateType(kind=KIND_POLY, name="f2c::poly")) is None
    assert poly_tag_for_cpp_type(CppPointerType(pointee_type=derived)) is None
    assert poly_tag_for_cpp_type(CppFundamentalType("void", 0)) is None


@pytest.mark.parametrize(("dummy", "c_type"), [
    (CppFundamentalType("double", 8), CppFundamentalType("double", 8)),
    (CppStringType(length=1), CppFundamentalType("char", 1)), (CppStringType(length=3), None),
    (CppArrayType(element_type=CppStringType(length=1), extents=["8"]), CppFundamentalType("char", 1)),
    (CppArrayType(element_type=CppFundamentalType("int", 4), extents=["0"], is_assumed_shape=True), None),
    (CppArrayType(element_type=CppStringType(length=1), extents=[], is_assumed_shape=True, is_assumed_rank=True), None),
])
def test_bind_c_boundary_uses_elements_only_for_interoperable_shapes(dummy, c_type):
    assert bind_c_interop_element_type(dummy) == c_type


@pytest.mark.parametrize(("element", "normalized", "carries_length"), [
    (CppFundamentalType("int", 4), CppFundamentalType("int", 4), False),
    (CppStringType(length=5), CppStringType(length=5), False),
    (CppStringType(length=0, deferred=True, char_kind=4), CppStringType(length=0, char_kind=4), True),
    (CppStringType(length=0, pointer_view=True), CppStringType(length=0), True),
    (CppStringType(length="n"), CppStringType(length=0), True),
    (CppStringType(length=0), CppStringType(length=0), True),
])
def test_character_pointer_array_packs_dynamic_length_without_an_owning_element(element, normalized, carries_length):
    stored = ptr_array_element_type(element)
    assert stored == normalized
    ptr = CppTemplateType(kind=KIND_PTR_ARRAY, name=f"f2c::ptr_array<{type_to_string(stored)}>", element_type=stored)
    assert ptr_array_carries_char_len(ptr) is carries_length
    assert not ptr_array_carries_char_len(element)


@pytest.mark.parametrize(("extents", "bounds", "inline", "parameter_raw"), [
    (["3", " 4 "], ["0", "-2"], True, False), (["3"], ["lo"], False, False),
    (["0", "4"], [], False, False), (["count"], [], False, True),
    ([], [], False, False),
])
def test_array_storage_distinguishes_static_extents_symbolic_bounds_and_zero(extents, bounds, inline, parameter_raw):
    cpp = CppArrayType(element_type=CppFundamentalType("int", 4), extents=extents, lower_bounds=bounds,
                       local_inline_storage=True)
    assert module_array_is_farrs(cpp) is inline
    assert local_array_is_farrs(cpp) is inline
    assert param_array_is_c_storage(cpp) is parameter_raw
    selected = param_array_storage_type(cpp)
    assert selected.is_c_array is parameter_raw
    assert selected.extents == extents and selected.lower_bounds == bounds
    if not extents:
        assert selected is cpp


@pytest.mark.parametrize("storage", [{}, {"view_base": "shared_"}, {"is_c_array": True}, {"is_cray_pointee": True}])
def test_local_inline_choice_requires_explicit_permission_and_compatible_storage(storage):
    shape = CppArrayType(extents=["3"], local_inline_storage=bool(storage), **storage)
    assert not local_array_is_farrs(shape)


@pytest.mark.parametrize(("options", "expected_type", "expected_init"), [
    ({"var_type": "INTEGER", "is_pointer": True}, "f2c::scalar_ptr<f2c_i4>", None),
    ({"var_type": "INTEGER", "is_allocatable": True}, "f2c::scalar_ptr<f2c_i4>", None),
    ({"var_type": "CHARACTER", "char_len": 5, "is_pointer": True}, "f2c::scalar_ptr<f2c::fstring<5>>", None),
    ({"var_type": "CHARACTER", "is_pointer": True}, "f2c::fstring_view", None),
    ({"var_type": "CHARACTER", "is_allocatable": True}, "f2c::fortran_char", None),
    ({"var_type": "CHARACTER", "is_pointer": True, "dimension": [[":"]]}, "f2c::ptr_array<f2c::fstring<0>, 1>", None),
    ({"var_type": "CHARACTER", "char_len": 7, "is_pointer": True, "dimension": [[":"]]},
     "f2c::ptr_array<f2c::fstring<7>, 1>", None),
    ({"var_type": "TYPE(Cell)", "is_pointer": True, "is_polymorphic": True}, "f2c::class_desc<cell>", None),
    ({"var_type": "TYPE(Cell)", "is_allocatable": True, "is_polymorphic": True}, "f2c::class_desc<cell>", None),
    ({"var_type": "CLASS(*)", "is_pointer": True}, "f2c::poly", None),
    ({"var_type": "CLASS(*)", "is_allocatable": True}, "f2c::poly", None),
    ({"var_type": "CLASS(*)", "is_pointer": True, "dimension": [[":"]]}, "f2c::poly_array<1>", None),
    ({"var_type": "CLASS(*)", "is_allocatable": True, "dimension": [[":"]]}, "f2c::poly_array<1>", "{}"),
    ({"var_type": "TYPE(Cell)", "is_allocatable": True, "is_polymorphic": True, "dimension": [[":"], [":"]]},
     "f2c::poly_array<2, cell>", "{}"),
    ({"var_type": "TYPE(c_ptr)"}, "void*", None),
    ({"var_type": "TYPE(C_FUNPTR)"}, "void*", None),
])
def test_derived_member_chooses_storage_according_to_its_declaration(options, expected_type, expected_init):
    mapped = derived_type_member_to_cpp_member(TypeMember(name="Payload", **options))
    assert mapped.name == "payload"
    assert mapped.array_extents == []
    assert type_to_string(mapped.type) == expected_type
    assert mapped.init == expected_init
    if isinstance(mapped.type, CppTemplateType) and mapped.type.kind == KIND_PTR_ARRAY:
        assert ptr_array_carries_char_len(mapped.type) is (options.get("char_len", 0) == 0)
        assert mapped.type.rank == 1


@pytest.mark.parametrize("mixed_build", [True, False])
def test_allocatable_array_member_starts_with_an_unallocated_rank_two_descriptor(mixed_build):
    member = TypeMember(name="shape", var_type="REAL", dimension=[[":", ":"], [":"]], is_allocatable=True)
    result = derived_type_member_to_cpp_member(member, TypeMappingFlags(real_width=8, mixed_build=mixed_build))
    assert type_to_string(result.type) == "f2c::array<f2c_r8, 2, f2c::alloc>"
    assert result.array_extents == [] and result.init == "{}"
    if not mixed_build:
        assert result.type.owning_descriptor
        assert result.type.alloc_contiguous


def test_member_type_rename_uses_a_declared_name_and_the_struct_escape():
    member = TypeMember(name="Data", var_type="TYPE(Alias)")
    renamed = derived_type_member_to_cpp_member(member, resolve_type_name={"alias": "timeval"}.get)
    unchanged = derived_type_member_to_cpp_member(member, resolve_type_name={}.get)
    assert renamed.type == CppNamedType(name="timeval_")
    assert unchanged.type == CppNamedType(name="alias")


@pytest.mark.parametrize("owner", ["external_module", "", None])
def test_procedure_component_records_default_target_binding_only_when_resolved(owner):
    member = TypeMember(var_type="PROCEDURE(callback_iface)", name="Callback", is_pointer=True, pass_arg="This")
    result = derived_type_member_to_cpp_member(
        member, proc_default_name="invoke", resolve_proc_init={"invoke": owner}.get,
    )
    assert result.is_proc_component and result.type.is_proc_designator
    assert result.proc_iface == "callback_iface" and result.pass_arg == "this"
    assert result.name == "callback" and result.init is None
    if owner is None:
        assert result.proc_init is None and result.init_expr is None
    else:
        assert result.proc_init == (owner, "invoke")
        symbol = "F2C_ABI_MODULE(external_module, invoke)" if owner else "invoke_"
        assert f"&{symbol}" in result.init_expr.render()


def test_null_default_does_not_look_up_a_symbol_for_a_nopass_procedure():
    member = TypeMember(var_type="PROCEDURE", name="callback", is_pointer=True, nopass=True)

    def unexpected_lookup(_):
        pytest.fail("null-initialized procedure called the symbol resolver")

    mapped = derived_type_member_to_cpp_member(
        member, proc_null_init=True, proc_default_name="ignored", resolve_proc_init=unexpected_lookup,
    )
    assert mapped.init == "nullptr" and mapped.proc_init is None
    assert mapped.init_expr is None and mapped.nopass and mapped.proc_iface == ""


def test_symbolic_and_legacy_component_bounds_fold_before_selecting_array_storage():
    bounds = {"upper": 4, "n": 3}
    member = TypeMember(name="Array", var_type="INTEGER", dimension=[
        [{"value": -1}, {"value": 2}], [1, "upper"], ["n"], 2,
    ])
    item = derived_type_member_to_cpp_member(member, resolve_bound=bounds.get)
    assert item.type.extents == ["4", "4", "3", "2"] and item.array_extents == []
    assert type_to_string(item.type) == "f2c::array<f2c_i4, 4>"


def test_unresolved_component_bounds_and_default_report_their_own_locations():
    default = Identifier(name="missing_default")
    default.source_loc = SourceLocation("types.f90", 9, 25)
    member = TypeMember(name="extent", var_type="INTEGER", dimension=[[1, "missing"], ["unknown"]],
                        initial_value=default)
    member.source_loc = SourceLocation("types.f90", 9, 2)
    observed = []
    result = derived_type_member_to_cpp_member(member, diagnose=lambda *args: observed.append(args))
    assert observed == [
        ("extent", "dimension bound [1:'missing']", member.source_loc),
        ("extent", "dimension bound ['unknown']", member.source_loc),
        ("extent", "default initializer (it is not a constant expression this layer can fold)", default.source_loc),
    ]
    assert result.init is None and result.array_extents == []


def test_unrecognized_component_type_is_diagnosed_or_propagated_to_the_caller():
    member = TypeMember(name="payload", var_type="unknown")
    member.source_loc = SourceLocation("types.f90", 3, 2)
    with pytest.raises(PipelineError, match="unknown|UNKNOWN"):
        derived_type_member_to_cpp_member(member)
    observed = []
    assert derived_type_member_to_cpp_member(member, diagnose=lambda *args: observed.append(args)) is None
    (reported,) = observed
    assert reported[0] == "payload" and "UNKNOWN" in reported[1].upper()
    assert reported[2] == member.source_loc


@pytest.mark.parametrize(("initializer", "rendered", "expected"), [
    (Literal(value=9, lit_type="INTEGER"), "9", "{9, 9, 9}"),
    (FunctionCall(name="transfer", args=[1, 2], is_intrinsic=True), "scalar_transfer()",
     "{scalar_transfer(), scalar_transfer(), scalar_transfer()}"),
    (FunctionCall(name="transfer", args=[1, 2, 3], is_intrinsic=True), "array_transfer()", "array_transfer()"),
    (FunctionCall(name="reshape", args=[1, 2], is_intrinsic=True), "reshape()", "reshape()"),
    (FunctionCall(name="abs", args=[1], is_intrinsic=True), "abs(1)", "{abs(1), abs(1), abs(1)}"),
    (Literal(value=9, lit_type="INTEGER"), "{1, 2, 3}", "{1, 2, 3}"),
])
def test_array_component_default_broadcasts_only_a_scalar_initializer(initializer, rendered, expected):
    member = TypeMember(name="defaulted", var_type="INTEGER", dimension=[[3]], initial_value=initializer)

    def render(value, target_type):
        assert value is initializer
        assert target_type.extents == ["3"]
        assert target_type.element_type == CppFundamentalType("f2c_i4", 4)
        return rendered

    result = derived_type_member_to_cpp_member(member, render_init=render)
    assert result.init == expected
    assert result.type.extents == ["3"]


@pytest.mark.parametrize(("spell", "is_intrinsic"), [
    (" integer ", True), ("REAL*8", True), ("character*12", True),
    ("callback_interface", False), ("character*name", False), (None, False),
])
def test_procedure_type_spelling_distinguishes_intrinsic_type_from_interface_name(spell, is_intrinsic):
    assert is_intrinsic_type_name(spell) is is_intrinsic


@pytest.mark.parametrize(("spec", "expected"), [
    (CharacterType(base="CHARACTER*7", kind=4), CppStringType(length=7, char_kind=4)),
    (CharacterType(base="CHARACTER", length=0, length_specified=True), CppStringType(length=0)),
    (CharacterType(base="CHARACTER", deferred=True, kind=4), CppStringType(length=0, deferred=True, char_kind=4)),
    (CharacterType(base="CHARACTER", length=-1), CppStringType(length=0)),
    (FortranType(base="CLASS(Cell)"), CppNamedType(name="Cell")),
    (FortranType(base="TYPE(*)"), CppFundamentalType("char", 1)),
])
def test_assumed_and_deferred_types_keep_their_own_descriptor_semantics(spec, expected):
    assert fortran_to_cpp_type(spec) == expected


def test_array_mapping_preserves_old_kind_suffix_and_normalizes_extent_bounds():
    source = ArrayType(base="INTEGER*8", dimensions=[
        [{"value": -1}, {"value": 2}], [2, 1], ["N"], "-2", 3,
    ])
    result = fortran_to_cpp_type(source)
    assert result.element_type == CppFundamentalType("f2c_i8", 8)
    assert result.extents == ["4", "0", "n", "0", "3"]
    assert result.lower_bounds == ["-1", "2", "1", "1", "1"]

    for dimensions in ([["*"]], [":"]):
        unresolved = fortran_to_cpp_type(ArrayType(base="INTEGER*8", dimensions=dimensions))
        assert unresolved.extents == ["0"] and unresolved.lower_bounds == ["1"]


def test_character_result_kind_keeps_fixed_and_deferred_descriptor_boundaries_distinct():
    assert is_char_result_descriptor_type(CppStringType(length=0, deferred=True, allocatable=True))
    assert not is_char_result_descriptor_type(CppStringType(length=0, deferred=True, pointer_view=True))
    assert not is_char_result_descriptor_type(CppStringType(length=6, allocatable=True))
    assert not is_char_result_descriptor_type(CppFundamentalType("int", 4))
    assert array_result_type_name("f2c_i8", 2) == "f2c::array_result<f2c_i8, 2>"


@pytest.mark.parametrize(("shape", "expected"), [
    (["4"], True), (["0"], False), (["count"], False),
])
def test_bare_array_requires_a_complete_positive_shape_even_when_requested(shape, expected):
    raw = CppArrayType(extents=shape, is_c_array=True)
    assert is_bare_c_array(raw) is expected
    assert not is_bare_c_array(CppArrayType(extents=shape))


@pytest.mark.parametrize(("expression", "value"), [
    ("+(4-3)*(-2+7)", 5), ("2-3*4+5", -5), ("2 +", None), ("true", None), ("True", None),
    ("3.5", None), ("1+n", None), ("-n", None), ("8/4", None), ("2**3", None),
])
def test_extent_constant_evaluator_rejects_unsupported_or_malformed_expressions(expression, value):
    assert _eval_int_const(expression) == value
    assert fold_const_extent(expression) == (str(value) if value is not None else expression)
    assert nonneg_extent(expression) == (str(max(0, value)) if value is not None else expression)


def test_bound_lookup_accepts_a_constant_array_designator_and_leaves_unknowns_intact():
    reference = {"__type__": "FunctionCall", "name": "extents", "args": [
        {"__type__": "Literal", "value": 1}, {"__type__": "Identifier", "name": "axis"}, 3,
    ]}
    resolve = {"extents(1,axis,3)": 12, "axis": 2}.get
    assert _fold_bound(reference, resolve) == 12
    assert _fold_bound(reference, {}.get) is reference
    assert _fold_bound(reference, None) is reference
    assert _fold_bound({"value": -2}, resolve) == -2
    assert _fold_bound(" axis ", resolve) == 2 and _fold_bound("unknown", resolve) == "unknown"
    assert _fold_bound(" axis ", None) == " axis "


def test_shape_predicates_leave_scalar_types_and_assumed_shape_arrays_out_of_inline_storage():
    scalar = CppFundamentalType("int", 4)
    assert not local_array_is_farrs(scalar)
    assert not module_array_is_farrs(scalar)
    assert not param_array_is_c_storage(scalar)
    assert param_array_storage_type(scalar) is scalar
    shape_only = CppArrayType(element_type=scalar, extents=["4"], is_assumed_shape=True)
    assert not module_array_is_farrs(shape_only)


def test_initializer_array_identity_is_provided_by_the_resolved_type_or_elements():
    array_value = SimpleNamespace(cpp_type=CppArrayType(extents=["3"]), is_intrinsic=False)
    constructor = SimpleNamespace(elements=())
    assert _init_value_is_array(array_value)
    assert _init_value_is_array(constructor)
    assert not _init_value_is_array(SimpleNamespace(cpp_type=CppFundamentalType("int", 4)))


def test_integer_type_name_resolves_width_and_numeric_extents_stay_numeric():
    assert int_type_name(8) == "f2c_i8"
    assert fold_const_extent(12) == 12
    assert character_literal_payload(None) is None


def test_default_implicit_rules_keep_numeric_width_and_character_length_separate():
    assert fortran_rule_to_cpp_type("integer") == CppFundamentalType("f2c_i4", 4)
    assert fortran_rule_to_cpp_type(["logical", 0]) == CppFundamentalType("f2c_l4", 4)
    assert fortran_rule_to_cpp_type(["character", 8]) == CppStringType(length=8)
    assert _fundamental_name("CHARACTER", 8) == "char"


def test_legacy_array_type_without_element_metadata_keeps_explicit_kind():
    result = fortran_to_cpp_type(ArrayType(base="REAL", kind=8, dimensions=[3]))
    assert result.element_type == CppFundamentalType("f2c_r8", 8)
    assert result.extents == ["3"] and result.lower_bounds == ["1"]


def test_intrinsic_tag_lookup_rejects_unsupported_storage_categories():
    assert _poly_intrinsic_tag("procedure", 4) is None
    common = CppTemplateType(
        kind=KIND_COMMON_REF,
        name="f2c::common_ref<f2c_i4>",
        element_type=CppFundamentalType("f2c_i4", 4),
    )
    assert poly_tag_for_cpp_type(common) is None


def test_procedure_component_without_a_default_never_resolves_a_target():
    member = TypeMember(name="Callback", var_type="PROCEDURE(callback_iface)", is_pointer=True)

    def unexpected_lookup(_):
        pytest.fail("procedure without a default called the symbol resolver")

    result = derived_type_member_to_cpp_member(member, resolve_proc_init=unexpected_lookup)
    assert result.is_proc_component and result.type.is_proc_designator
    assert result.proc_iface == "callback_iface"
    assert (result.init, result.init_expr, result.proc_init) == (None, None, None)


def test_unresolved_component_bounds_stay_out_of_header_without_a_diagnostic_callback():
    member = TypeMember(name="extent", var_type="INTEGER", dimension=[[1, "hi"], ["count"], [], [4]])
    result = derived_type_member_to_cpp_member(member)
    assert result.type.element_type == CppFundamentalType("f2c_i4", 4)
    assert result.type.extents == ["4"]


def test_zero_extent_component_does_not_repeat_a_scalar_initializer():
    member = TypeMember(
        name="empty", var_type="INTEGER", dimension=[[2, 1]],
        initial_value=Literal(value=9, lit_type="INTEGER"),
    )

    def render(value, target_type):
        assert value.value == 9
        assert target_type.extents == ["0"]
        return "9"

    result = derived_type_member_to_cpp_member(member, render_init=render)
    assert result.type.extents == ["0"]
    assert result.init == "9"


@pytest.mark.parametrize("spec", ["CLASS(cell)", "TYPE(cell)"])
def test_guard_binding_rejects_class_and_type_wrappers_even_if_a_tag_is_available(monkeypatch, spec):
    from alforce import type_mapping

    def tag_for_spec(text, int_width, real_width):
        assert (text, int_width, real_width) == (spec, 8, 4)
        return "f2c::poly_tag_derived<cell>()", 0

    monkeypatch.setattr(type_mapping, "poly_tag_for_guard_spec", tag_for_spec)
    assert poly_guard_cpp_type(spec, int_width=8, real_width=4) is None


def test_scalar_initializer_is_retained_when_resolver_returns_a_nondigit_extent_spelling():
    class SymbolicBound(int):
        def __str__(self):
            return "symbolic_extent"

    member = TypeMember(
        name="defaulted", var_type="INTEGER", dimension=[["extent"]],
        initial_value=Literal(value=5, lit_type="INTEGER"),
    )

    def render(value, target_type):
        assert value is member.initial_value
        assert target_type.extents == ["symbolic_extent"]
        return "5"

    mapped = derived_type_member_to_cpp_member(
        member, resolve_bound={"extent": SymbolicBound(8)}.get, render_init=render,
    )
    assert mapped.type.extents == ["symbolic_extent"]
    assert mapped.init == "5"
