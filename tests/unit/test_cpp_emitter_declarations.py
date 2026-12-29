"""Declaration and definition contracts for the C++ emitter."""

import pytest

from alforce.abi.calling import param_void_ptr_name
from alforce.cpp_ir.cpp_types import (
    CppArrayType, CppFundamentalType, CppNamedType, CppPointerType, CppReferenceType,
    CppStringType, CppTemplateType, KIND_POLY, KIND_SCALAR_PTR,
)
from alforce.cpp_ir.emitter import _is_scalar_aggregate_init, emit_fwd_decl, emit_header, emit_translation_unit
from alforce.cpp_ir.expressions import CppFunctionCall, CppLiteral, CppTemplateInstantiation, CppVariableRef
from alforce.cpp_ir.nodes import (
    CppExprStmt, CppExternBlock, CppFunction, CppGlobalVar, CppLambda, CppParam,
    CppPreprocessorFunctionArm, CppPreprocessorParamArm, CppReturn,
    CppStructDef, CppTranslationUnit, CppVarDecl,
)


def _type(name="int", width=4):
    return CppFundamentalType(name, width)


def _param(name, type_name="int", **kwargs):
    return CppParam(name=name, type=_type(type_name), is_void_ptr=False, **kwargs)


def _source(*functions):
    return emit_translation_unit(CppTranslationUnit(
        source_path="test.f90", header_name="test.h",
        extern_c_blocks=[CppExternBlock(functions=list(functions))],
    ))


def _declaration(function):
    return emit_fwd_decl(function, param_void_ptr_name)


def _signature_lines(text):
    start = text.index("F2C_ABI_PROC(compute)(")
    end = text.index(")", start + len("F2C_ABI_PROC(compute)("))
    return [line.strip() for line in text[start:end].splitlines()]


def test_guarded_parameters_put_commas_inside_optional_arms():
    choices = CppParam(guard_arms=[
        CppPreprocessorParamArm("#if ENABLE_EXTRA", CppParam(guard_arms=[
            CppPreprocessorParamArm("#if WIDE", _param("extra", "long")),
            CppPreprocessorParamArm("#else", _param("extra")),
        ])),
        CppPreprocessorParamArm("#else"),
    ])
    complete = CppParam(guard_arms=[
        CppPreprocessorParamArm("#if WIDE", _param("length", "long")),
        CppPreprocessorParamArm("#else", _param("length")),
    ])
    function = CppFunction(name="compute", params=[_param("head"), choices, complete, _param("tail")])
    expected = [
        "F2C_ABI_PROC(compute)(int head", "#if ENABLE_EXTRA", "#if WIDE", ", long extra",
        "#else", ", int extra", "#endif", "#else", "#endif", ",", "#if WIDE", "long length",
        "#else", "int length", "#endif", ", int tail",
    ]
    assert _signature_lines(_declaration(function)) == expected
    assert _signature_lines(_source(function)) == expected


def test_a_required_guarded_parameter_can_start_the_list():
    selected = CppParam(guard_arms=[
        CppPreprocessorParamArm("#if WIDE", _param("count", "long")),
        CppPreprocessorParamArm("#else", _param("count")),
    ])
    function = CppFunction(name="compute", params=[selected, _param("next")])
    assert _signature_lines(_declaration(function)) == [
        "F2C_ABI_PROC(compute)(", "#if WIDE", "long count", "#else", "int count", "#endif", ", int next",
    ]


def test_first_parameter_conditionally_absent_under_nested_guard_places_trailing_comma_when_followed():
    selected = CppParam(guard_arms=[
        CppPreprocessorParamArm("#if OPEN", CppParam(guard_arms=[
            CppPreprocessorParamArm("#if PRESENT", _param("payload")),
            CppPreprocessorParamArm("#else"),
        ])),
        CppPreprocessorParamArm("#else", _param("payload")),
    ])
    sole = CppFunction(name="compute", params=[selected])
    assert _signature_lines(_declaration(sole)) == [
        "F2C_ABI_PROC(compute)(", "#if OPEN", "#if PRESENT", "int payload", "#else", "#endif",
        "#else", "int payload", "#endif",
    ]
    followed = CppFunction(name="compute", params=[selected, _param("tail")])
    assert _signature_lines(_declaration(followed)) == [
        "F2C_ABI_PROC(compute)(", "#if OPEN", "#if PRESENT", "int payload,", "#else", "#endif",
        "#else", "int payload,", "#endif", "int tail",
    ]


def test_guarded_return_and_function_presence_are_preserved_in_both_outputs():
    returns = CppParam(guard_arms=[
        CppPreprocessorParamArm("#if WIDE", _param("", "long")),
        CppPreprocessorParamArm("#else", _param("", "int")),
    ])
    body = CppFunction(name="compute", comment="source function", return_type=_type(),
                       guarded_return_type=returns, body=[CppReturn(value_expr=CppLiteral(value="4"))])
    function = CppFunction(name="compute", guard_arms=[
        CppPreprocessorFunctionArm("#if ENABLED", body), CppPreprocessorFunctionArm("#else"),
    ])

    decl = _declaration(function)
    assert decl == "#if ENABLED\n#if WIDE\nlong\n#else\nint\n#endif\n F2C_ABI_PROC(compute)();\n#else\n#endif"
    cpp = _source(function)
    assert "#if ENABLED\n// source function\n#if WIDE\nlong\n#else\nint\n#endif\n F2C_ABI_PROC(compute)() {" in cpp
    assert cpp.count("return 4;") == 1


def test_a_present_function_cannot_omit_its_return_type_under_a_guard():
    returns = CppParam(guard_arms=[CppPreprocessorParamArm("#if OMIT_TYPE")])
    with pytest.raises(ValueError, match="return type is missing under a source guard"):
        _declaration(CppFunction(name="compute", guarded_return_type=returns))


def test_bind_c_forward_and_definition_agree_on_values_and_the_array_boundary():
    array_view = CppArrayType(element_type=_type("char", 1), extents=["length"])
    array = CppParam(name="bytes", type=array_view, bind_c_abi_type=_type("char", 1))
    function = CppFunction(name="receive", is_bind_c=True, params=[
        CppParam(name="length", type=_type(), is_value=True),
        array,
        _param("mode"),
    ])
    signature = "void receive(int length, char* _p_bytes, int mode)"
    assert _declaration(function) == signature + ";"
    assert signature + " {" in _source(function)


@pytest.mark.parametrize("bind_c", [False, True])
def test_forward_declaration_avoids_reusing_generated_parameter_names(bind_c):
    function = CppFunction(name="repeat", is_bind_c=bind_c, params=[
        _param("item"), _param("item_1"), _param("item"), _param("item"),
    ])
    fn = "repeat" if bind_c else "F2C_ABI_PROC(repeat)"
    assert _declaration(function) == f"void {fn}(int item, int item_1, int item_2, int item_3);"
    if bind_c:
        assert "void repeat(int item, int item_1, int item_, int item__) {" in _source(function)


def test_default_argument_is_emitted_only_on_the_forward_declaration():
    function = CppFunction(name="compute", params=[_param("hidden_len", default_value="-1")])
    declaration = _declaration(function)
    assert declaration == "void F2C_ABI_PROC(compute)(int hidden_len = -1);"
    cpp = _source(function)
    assert cpp.count("hidden_len = -1") == 1
    assert "void F2C_ABI_PROC(compute)(int hidden_len) {" in cpp


def test_recursive_lambda_declares_then_assigns_its_signature():
    ret = _type()
    params = [_param("n")]
    cpp = _source(CppFunction(name="host", body=[
        CppLambda(name="child", return_type=ret, params=params, is_recursive=True, declare_only=True),
        CppLambda(name="child", return_type=ret, params=params, is_recursive=True,
                  body=[CppReturn(value_expr=CppLiteral(value="n"))]),
    ]))
    declaration = "std::function<int(int n)> child;"
    assignment = "child = [&](int n) -> int {"
    assert cpp.index(declaration) < cpp.index(assignment) < cpp.index("return n;")
    assert "auto child" not in cpp


def test_constructor_is_local_and_retains_its_block_data_body():
    ctor = CppFunction(name="initialize_block", is_constructor=True,
                       body=[CppExprStmt(expr_obj="initialize()")])
    cpp = _source(ctor)
    assert "__attribute__((constructor)) static void initialize_block() {\n    initialize();\n}" in cpp
    assert "F2C_ABI_PROC(initialize_block)() {" not in cpp


def test_header_emits_guarded_declarations_before_struct_definitions():
    header = emit_header(CppTranslationUnit(source_path="test.f90", header_name="4-types.h",
        forward_decls=["#if WITH_FACTORY", "Shape make_shape()", "#endif"],
        struct_defs=[CppStructDef(name="Shape")],
    ))
    assert "#ifndef F2C_4_TYPES_H" in header
    assert header.index("struct Shape;") < header.index("#if WITH_FACTORY") < header.index("Shape make_shape();")
    assert header.index("Shape make_shape();") < header.index("struct Shape {")


@pytest.mark.parametrize(("initializer", "definition_suffix"), [
    ("{0}", ""), ("0", ""), ("7", " = {7, 7, 7, 7}"), ("{1, 2, 3, 4}", " = {1, 2, 3, 4}"),
])
def test_module_array_definition_and_header_share_the_inline_storage_type(initializer, definition_suffix):
    grid = CppGlobalVar(name="grid", module_name="mesh", init=initializer,
                        type=CppArrayType(element_type=_type(), extents=["2", "2"], lower_bounds=["0", "-1"]))
    tu = CppTranslationUnit(header_name="mesh.h", global_vars=[grid])
    declaration = "f2c::array<int, 2, f2c::ext<2, 2, 0, -1>, f2c::own> F2C_ABI_MODULE(mesh, grid)"
    assert f"extern {declaration};" in emit_header(tu)
    assert f"{declaration}{definition_suffix};" in emit_translation_unit(tu)


@pytest.mark.parametrize(("extents", "lower_bounds", "declared", "defined"), [
    (["3"], ["lower"], "[3]", "[3]"), (["bound"], [], "[]", "[bound]"),
])
def test_module_noninline_arrays_keep_c_storage_with_the_correct_bound(
    extents, lower_bounds, declared, defined,
):
    array = CppGlobalVar(name="values", module_name="mesh", init="{0}", type=CppArrayType(
        element_type=_type(), extents=extents, lower_bounds=lower_bounds,
    ))
    tu = CppTranslationUnit(header_name="mesh.h", global_vars=[array])
    symbol = "F2C_ABI_MODULE(mesh, values)"
    assert f"extern int {symbol}{declared};" in emit_header(tu)
    assert f"int {symbol}{defined};" in emit_translation_unit(tu)


@pytest.mark.parametrize(("descriptor_flags", "initializer"), [
    ({"is_assumed_shape": True}, " = {}"), ({"owning_descriptor": True}, "{}"),
])
def test_module_deferred_arrays_use_the_same_abi_descriptor_in_both_outputs(descriptor_flags, initializer):
    array = CppGlobalVar(name="records", module_name="storage", init="{0}", type=CppArrayType(
        element_type=CppStringType(deferred=True), extents=["0"], **descriptor_flags,
    ))
    tu = CppTranslationUnit(header_name="storage.h", global_vars=[array])
    declaration = "f2c::array<f2c::fstring<0>, 1, f2c::abi> F2C_ABI_MODULE(storage, records)"
    assert f"extern {declaration};" in emit_header(tu)
    assert f"{declaration}{initializer};" in emit_translation_unit(tu)


def test_deferred_character_module_descriptor_uses_the_length_symbol():
    allocatable = CppGlobalVar(name="buffer", module_name="storage", init="{0}",
                               type=CppStringType(deferred=True, allocatable=True))
    pointer = CppGlobalVar(name="view", module_name="storage", init="association",
                           type=CppStringType(deferred=True, pointer_view=True))
    tu = CppTranslationUnit(header_name="storage.h", global_vars=[allocatable, pointer])
    header, cpp = emit_header(tu), emit_translation_unit(tu)
    assert "extern f2c::fortran_char F2C_ABI_CHAR_LEN_SYM(storage, buffer);" in header
    assert "extern f2c::fortran_char F2C_ABI_CHAR_LEN_SYM(storage, view);" in header
    assert "f2c::fortran_char F2C_ABI_CHAR_LEN_SYM(storage, buffer) = {};" in cpp
    assert "f2c::fortran_char F2C_ABI_CHAR_LEN_SYM(storage, view) = association;" in cpp


def test_cray_pointee_stays_a_rebindable_array_and_has_no_namespace_alias():
    selected = CppGlobalVar(name="selected", module_name="storage", init="{0}",
                            type=CppArrayType(element_type=_type(), extents=["8"], is_cray_pointee=True))
    tu = CppTranslationUnit(header_name="storage.h", global_vars=[selected])
    declaration = "f2c::array<int> F2C_ABI_MODULE(storage, selected);"
    header = emit_header(tu)
    assert f"extern {declaration}" in header
    assert declaration in emit_translation_unit(tu)
    assert "inline auto& selected" not in header


def test_global_aliases_are_references_and_only_the_defining_unit_binds_them():
    target = CppArrayType(element_type=_type(), extents=["2", "2"], lower_bounds=["0", "-1"])
    alias = CppGlobalVar(name="alias", module_name="mesh", type=CppReferenceType(pointee_type=target),
                         ref_init=CppVariableRef(name="grid", module_name="mesh"))
    native = CppGlobalVar(name="imported", module_name="native", is_ext_module_stub=True)
    external = CppGlobalVar(name="other", module_name="mesh", type=CppReferenceType(pointee_type=target))
    tu = CppTranslationUnit(header_name="mesh.h", global_vars=[alias, external, native])
    header, cpp = emit_header(tu), emit_translation_unit(tu)
    typ = "f2c::array<int, 2, f2c::ext<2, 2, 0, -1>, f2c::own>&"
    assert f"extern {typ} F2C_ABI_MODULE(mesh, alias);" in header
    assert f"extern {typ} F2C_ABI_MODULE(mesh, other);" in header
    assert f"{typ} F2C_ABI_MODULE(mesh, alias) = F2C_ABI_MODULE(mesh, grid);" in cpp
    assert "F2C_ABI_MODULE(mesh, other)" not in cpp
    assert "inline auto& alias = F2C_ABI_MODULE(mesh, grid);" in header
    assert "inline auto& other" not in header
    assert "#ifndef F2C_MOD_ALIAS_native_imported" in header
    assert "inline auto& imported = F2C_ABI_MODULE(native, imported);" in header


def test_header_orders_globals_around_the_structs_their_types_name():
    cell = CppNamedType(name="Cell")
    globals_ = [
        CppGlobalVar(name="size", type=_type()),
        CppGlobalVar(name="address", type=CppPointerType(pointee_type=cell)),
        CppGlobalVar(name="cells", type=CppArrayType(element_type=cell, extents=["3"])),
        CppGlobalVar(name="selected", type=CppTemplateType(
            kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<Cell>", element_type=cell,
        )),
        CppGlobalVar(name="legacy", type=CppTemplateType(
            kind=KIND_SCALAR_PTR, name="f2c::scalar_ptr<Cell>",
        )),
    ]
    tu = CppTranslationUnit(header_name="cells.h", struct_defs=[CppStructDef(name="Cell")], global_vars=globals_)
    header = emit_header(tu)
    definition = header.index("struct Cell {")
    assert header.index("extern int size;") < definition
    for declaration in ("extern Cell* address;", "extern f2c::array<Cell> cells(3);",
                        "extern f2c::scalar_ptr<Cell> selected;", "extern f2c::scalar_ptr<Cell> legacy;"):
        assert definition < header.index(declaration)


def test_guarded_globals_stay_between_their_directives_and_lose_no_branch():
    tu = CppTranslationUnit(header_name="views.h", global_vars=[
        CppGlobalVar(preproc_directive="#if ACTIVE"),
        CppGlobalVar(name="first", type=_type(), module_name="storage", init="1"),
        CppGlobalVar(preproc_directive="#else"),
        CppGlobalVar(name="second", type=_type(), module_name="storage", init="2"),
        CppGlobalVar(preproc_directive="#endif"),
    ])
    header, cpp = emit_header(tu), emit_translation_unit(tu)
    assert "#if ACTIVE\nextern int F2C_ABI_MODULE(storage, first);\n#else\nextern int F2C_ABI_MODULE(storage, second);\n#endif" in header
    assert "#if ACTIVE\nint F2C_ABI_MODULE(storage, first) = 1;\n#else\nint F2C_ABI_MODULE(storage, second) = 2;\n#endif" in cpp
    assert "inline auto& first" not in header and "inline auto& second" not in header


@pytest.mark.parametrize(("extents", "init", "fill_hint", "relative_declaration"), [
    (["3"], '"word"', False, 'value(3, "word");'),
    (["3"], '{"word"}', False, 'value(3, {"word"});'),
    (["3"], '{"one", "two"}', False, 'value = {"one", "two"};'),
    (["3"], "false", False, "value(3, false);"),
    (["3"], "Point{Pair{2, 3}, 4}", False, "value(3, Point{Pair{2, 3}, 4});"),
    (["3"], "f2c::array<int>{1, 2, 3}", False, "value = f2c::array<int>{1, 2, 3};"),
    (["2", "3"], "{1, 2, 3, 4, 5, 6}", False,
     "value(std::array<int, 2>{2, 3}, {1, 2, 3, 4, 5, 6});"),
    (["2", "3"], "seed", True, "value(std::array<int, 2>{2, 3}, seed);"),
    (["2", "3"], "source_array", False, "value = source_array;"),
])
def test_local_array_initialization_distinguishes_shape_fill_and_element_lists(
    extents, init, fill_hint, relative_declaration,
):
    if '"' in init:
        element, element_text = CppStringType(length=4), "f2c::fstring<4>"
    elif init.startswith("Point"):
        element, element_text = CppNamedType(name="Point"), "Point"
    elif init == "false":
        element, element_text = _type("bool", 1), "bool"
    else:
        element, element_text = _type(), "int"
    arr = CppArrayType(element_type=element, extents=extents)
    var = CppVarDecl(name="value", type=arr, init_expr=CppLiteral(value=init), init_is_scalar_fill=fill_hint)
    cpp = _source(CppFunction(name="use_arrays", body=[var]))
    rank = ", 2" if len(extents) == 2 else ""
    assert f"f2c::array<{element_text}{rank}> {relative_declaration}" in cpp


@pytest.mark.parametrize("initializer", ["Point{Pair{2, 3}", "Point{}}"])
def test_unbalanced_braces_are_not_a_scalar_aggregate_initializer(initializer):
    assert not _is_scalar_aggregate_init(initializer)


@pytest.mark.parametrize("explicit", [False, True])
def test_local_polymorphic_descriptor_starts_disassociated_without_dimension_arguments(explicit):
    element = CppTemplateType(kind=KIND_POLY, name="f2c::poly")
    array = CppArrayType(element_type=element, extents=["0"])
    stmt = CppVarDecl(name="objects", type=array, init_expr=CppLiteral(value="{}") if explicit else None)
    cpp = _source(CppFunction(name="use_array", body=[stmt]))
    assert "f2c::poly_array<1> objects = {};" in cpp


def test_local_raw_storage_and_inline_arrays_use_distinct_type_and_alignment_syntax():
    body = [
        CppVarDecl(name="buffer", type=CppArrayType(element_type=_type("char", 1), extents=["3", "4"],
                                                    is_c_array=True),
                   alignas="16", is_static=True, init_expr=CppLiteral(value="{}"), lead_comment="shared buffer"),
        CppVarDecl(name="inline_array", type=CppArrayType(element_type=_type(), extents=["3", "4"],
                                                          local_inline_storage=True)),
        CppVarDecl(name="number", type=_type(), is_extern=True),
        CppVarDecl(name="alias", type=_type("auto", 0),
                   init_expr=CppVariableRef(name="number", module_name="shared")),
        CppVarDecl(name="temporary", type=CppReferenceType(pointee_type=_type("auto", 0), is_rvalue=True),
                   init_expr=CppFunctionCall(name="make_object")),
    ]
    cpp = _source(CppFunction(name="local_storage", body=body))
    assert "// shared buffer\n    alignas(16) static char buffer[3 * 4] = {};" in cpp
    assert "f2c::array<int, 2, f2c::ext<3, 4, 1, 1>, f2c::own> inline_array;" in cpp
    assert "extern int number;" in cpp
    assert "auto &alias = F2C_ABI_MODULE(shared, number);" in cpp
    assert "auto &&temporary = make_object();" in cpp


def test_direct_scalar_initializers_forward_constructor_arguments_without_an_assignment():
    body = [
        CppVarDecl(name="first", type=CppNamedType(name="Pair"), init_direct=True,
                   init_expr=CppFunctionCall(name="Pair", args=[CppLiteral(value="left"), CppLiteral(value="right")])),
        CppVarDecl(name="second", type=CppNamedType(name="Pair"), init_direct=True,
                   init_expr=CppTemplateInstantiation(template_name="Pair", ctor_args=[CppLiteral(value="value")])),
    ]
    cpp = _source(CppFunction(name="create_pairs", body=body))
    assert "Pair first(left, right);" in cpp
    assert "Pair second(value);" in cpp


@pytest.mark.parametrize(("extents", "init", "expected"), [
    (["3"], "{1, 2, 3}", "values = {1, 2, 3};"),
    (["2", "3"], "{1, 2, 3, 4, 5, 6}", "values(std::array<int, 2>{2, 3}, {1, 2, 3, 4, 5, 6});"),
    (["3"], "7", "values(3, 7);"),
    (["2", "3"], "7", "values(std::array<int, 2>{2, 3}, 7);"),
    (["2", "3"], "matrix", "values = matrix;"),
])
def test_global_array_initializer_has_the_same_shape_spelling_in_both_outputs(extents, init, expected):
    array = CppGlobalVar(name="values", type=CppArrayType(element_type=_type(), extents=extents),
                         is_extern=False, init=init)
    tu = CppTranslationUnit(header_name="values.h", global_vars=[array])
    array_type = "f2c::array<int, 2>" if len(extents) == 2 else "f2c::array<int>"
    assert f"{array_type} {expected}" in emit_header(tu)
    assert f"{array_type} {expected}" in emit_translation_unit(tu)


@pytest.mark.parametrize("env_value", [None, "1"])
def test_file_scope_static_arrays_always_emit_array_preserving_initializers_and_bounds(
    monkeypatch, env_value,
):
    if env_value is not None:
        monkeypatch.setenv("F2C_FIXED_ARR", env_value)
    else:
        monkeypatch.delenv("F2C_FIXED_ARR", raising=False)
    array = CppArrayType(element_type=_type(), extents=["4"])
    custom_bound_array = CppArrayType(element_type=_type(), extents=["4"], lower_bounds=["0"])
    tu = CppTranslationUnit(global_vars=[
        CppGlobalVar(name="zeros", type=array, init="{0}", is_extern=False, is_static=True),
        CppGlobalVar(name="values", type=array, init="{1, 2, 3, 4}", is_extern=False, is_static=True),
        CppGlobalVar(name="offset", type=custom_bound_array, is_extern=False, is_static=True),
    ])
    cpp = emit_translation_unit(tu)
    assert "static f2c::array<int> zeros(4);" in cpp
    assert "static f2c::array<int> values = {1, 2, 3, 4};" in cpp
    assert "static f2c::array<int> offset(std::array<int, 1>{4}, std::array<int, 1>{0});" in cpp
    assert "fixed_arr" not in cpp


def test_header_does_not_publish_an_alias_to_file_local_shared_storage():
    target = CppGlobalVar(name="private_storage", type=_type(), is_static=True, is_extern=False)
    alias = CppGlobalVar(name="reference", module_name="client", is_static=False,
                         type=CppReferenceType(pointee_type=_type()),
                         ref_init=CppVariableRef(name="private_storage"))
    tu = CppTranslationUnit(header_name="client.h", global_vars=[target, alias])
    header, cpp = emit_header(tu), emit_translation_unit(tu)
    assert "extern int& F2C_ABI_MODULE(client, reference);" in header
    assert "int& F2C_ABI_MODULE(client, reference) = private_storage;" in cpp
    assert "private_storage" not in header
    assert "inline auto& reference" not in header


def test_parameter_constants_appear_on_only_their_chosen_side():
    tu = CppTranslationUnit(header_name="parameters.h", global_vars=[
        CppGlobalVar(name="public_value", type=_type(), is_constexpr=True, init="42", is_extern=False),
        CppGlobalVar(name="file_value", type=_type(), is_constexpr_def=True, init="11", is_extern=False),
    ])
    header, cpp = emit_header(tu), emit_translation_unit(tu)
    assert "constexpr int public_value = 42;" in header and "public_value" not in cpp
    assert "constexpr int file_value = 11;" in cpp and "file_value" not in header


def test_struct_member_scalar_fill_fallback_preserves_non1_lower_bounds():
    """Fallback f2c::array scalar-fill member initializers must preserve non-1 lower bounds (#28)."""
    from alforce.cpp_ir.nodes import CppStructDef, CppStructMember

    sd = CppStructDef(
        name="s_non1",
        members=[
            CppStructMember(
                name="sym1d",
                type=CppArrayType(element_type=_type(), extents=["n"], lower_bounds=["-2"]),
                init_expr=CppLiteral(value="7"),
                init_is_scalar_fill=True,
            ),
            CppStructMember(
                name="mixed2d",
                type=CppArrayType(element_type=_type(), extents=["6", "0"], lower_bounds=["-2", "5"]),
                init_expr=CppLiteral(value="9"),
                init_is_scalar_fill=True,
            ),
            CppStructMember(
                name="default1d",
                type=CppArrayType(element_type=_type(), extents=["n"], lower_bounds=["1"]),
                init_expr=CppLiteral(value="3"),
                init_is_scalar_fill=True,
            ),
        ],
    )
    header = emit_header(CppTranslationUnit(header_name="s_non1.h", struct_defs=[sd]))
    assert "set_lbound(0, -2)" in header, header
    assert "set_lbound(1, 5)" in header, header
    assert "f2c::array<int> default1d = f2c::array<int>(n, 3);" in header, header
