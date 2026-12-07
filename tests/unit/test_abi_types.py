"""
Unit tests for ``src/abi/types.py`` — ABI type-to-string printing.

``type_to_string`` is the single authoritative C++ type name printer
used by the emitter and expression layer.
"""

import pytest

from alforce.abi.types import (
    descriptor_element_name, emit_type, module_var_type_to_string, type_to_string,
)
from alforce.cpp_ir.cpp_types import (
    CppFundamentalType, CppArrayType, CppStringType, CppPointerType,
    CppNamedType, CppReferenceType, CppTemplateType, KIND_CLASS_DESC, KIND_POLY,
)


class TestFundamental:
    def test_f2c_integer(self):
        assert type_to_string(CppFundamentalType("f2c_integer", 4)) == "f2c_integer"

    def test_void(self):
        assert type_to_string(CppFundamentalType("void", 0)) == "void"

    def test_char(self):
        assert type_to_string(CppFundamentalType("char", 1)) == "char"


class TestString:
    def test_fixed_length(self):
        assert type_to_string(CppStringType(length=10)) == "f2c::fstring<10>"

    def test_default_length(self):
        assert type_to_string(CppStringType()) == "f2c::fstring<1>"


class TestArray:
    def test_single_extent_omit_rank(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["10"])
        assert type_to_string(arr) == "f2c::array<f2c_real>"

    def test_multi_extent(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["4", "8"])
        assert type_to_string(arr) == "f2c::array<f2c_real, 2>"

    def test_view(self):
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["4", "8"])
        assert type_to_string(arr) == "f2c::array<f2c_real, 2>"

    def test_an_empty_extents_array_is_not_a_produced_shape(self):
        """空 `extents` 没有任何产出者 —— 实测语料 0 次。

        本条原先断言 ``CppArrayType(extents=[], is_assumed_size=True)``
        渲染成 ``f2c::arr<f2c_real, 0>``，即"末维不存在"。但那个形状
        **不会被生产出来**：假定大小哑元携带的是已知各维 + 末维占位 ``"0"``
        加 ``is_assumed_size=True``（见 `abi.calling._emit_array_derefs`）。

        实测（6794 文件语料，仪器化 `type_to_string`）：数组类型被调用
        10750 次，全部 rank 1/2/3，**空 extents 0 次、is_assumed_size
        0 次**。所以这里钉的是契约本身：秩永远是 Fortran 秩。
        """
        arr = CppArrayType(element_type=CppFundamentalType("f2c_real", 4),
                           extents=["4"], is_assumed_size=True)
        assert type_to_string(arr) == "f2c::array<f2c_real>", (
            "假定大小哑元保留 Fortran 秩（末维由 binder 写成有界占位）："
            "秩不能塌成 0 —— 源码写 A(i,j)，operator() 要求 sizeof...(I)==N。"
            "rank 1 按既有约定走 omit_rank，即 arr<T>（默认模板参数为 1）")

    def test_nested_element_string(self):
        arr = CppArrayType(element_type=CppStringType(length=5), extents=["3"])
        assert type_to_string(arr) == "f2c::array<f2c::fstring<5>>"


class TestPointer:
    def test_raw_pointer(self):
        ptr = CppPointerType(pointee_type=CppFundamentalType("f2c_real", 4))
        assert type_to_string(ptr) == "f2c_real*"

    def test_function_pointer_uses_signature(self):
        ptr = CppPointerType(is_function=True, signature="void (*)(void*)")
        assert type_to_string(ptr) == "void (*)(void*)"

    def test_pointer_to_pointer(self):
        ptr = CppPointerType(pointee_type=CppPointerType(
            pointee_type=CppFundamentalType("f2c_real", 4)))
        assert type_to_string(ptr) == "f2c_real**"


class TestNamed:
    def test_named_type(self):
        assert type_to_string(CppNamedType(name="Point")) == "Point"

    def test_unknown_raises(self):
        # Unknown CppType must be a fatal diagnostic, never f2c_integer
        # (silently wrong C++ type → wrong ABI → silent numeric errors).
        class Unknown:
            pass
        from alforce.pipeline_utils import PipelineError
        with pytest.raises(PipelineError):
            type_to_string(Unknown())


class TestAlias:
    def test_emit_type_alias(self):
        assert emit_type(CppFundamentalType("f2c_real", 4)) == "f2c_real"


@pytest.mark.parametrize(("extents", "assumed_rank", "rank"), [
    (["0", "0"], False, 2), ([], True, 0),
])
def test_assumed_shape_and_rank_use_native_descriptors(extents, assumed_rank, rank):
    array = CppArrayType(
        element_type=CppFundamentalType("float", 4), extents=extents,
        is_assumed_shape=True, is_assumed_rank=assumed_rank,
    )
    assert type_to_string(array) == f"f2c::array<float, {rank}, f2c::abi>"


def test_descriptor_arrays_pack_deferred_character_elements():
    element = CppStringType(deferred=True)
    array = CppArrayType(element_type=element, extents=["0"], owning_descriptor=True)

    assert type_to_string(element) == "f2c::fstring_dyn"
    assert descriptor_element_name(array) == "f2c::fstring<0>"
    assert type_to_string(array) == "f2c::array<f2c::fstring<0>, 1, f2c::abi>"


@pytest.mark.parametrize(("element", "expected"), [
    (CppTemplateType(kind=KIND_POLY, name="f2c::poly"), "f2c::poly_array<2>"),
    (CppTemplateType(kind=KIND_CLASS_DESC, name="f2c::class_desc<Point>",
                     element_type=CppNamedType(name="Point")), "f2c::poly_array<2, Point>"),
    (CppTemplateType(kind=KIND_CLASS_DESC, name="f2c::class_desc<Point>"), "f2c::poly_array<2>"),
])
def test_polymorphic_array_spelling_preserves_known_declared_type(element, expected):
    array = CppArrayType(element_type=element, extents=["0", "0"])
    assert type_to_string(array) == expected


@pytest.mark.parametrize(("bounds", "expected_bounds"), [
    ([" 0 ", "-1"], "0, -1"), ([], "1, 1"),
])
def test_module_fixed_shape_uses_inline_storage_and_preserves_bounds(bounds, expected_bounds):
    array = CppArrayType(
        element_type=CppFundamentalType("int", 4), extents=[" 3 ", "5"], lower_bounds=bounds,
    )
    assert module_var_type_to_string(array) == f"f2c::array<int, 2, f2c::ext<3, 5, {expected_bounds}>, f2c::own>"


def test_module_symbol_with_runtime_shape_keeps_the_generic_array_type():
    element = CppFundamentalType("int", 4)
    array = CppArrayType(element_type=element, extents=["length"])
    assert module_var_type_to_string(array) == "f2c::array<int>"
    assert module_var_type_to_string(element) == "int"
    assert descriptor_element_name(array) == descriptor_element_name(element) == "int"


def test_non_character_descriptors_and_reference_category_preserve_their_types():
    element = CppNamedType(name="Point")
    array = CppArrayType(element_type=element, extents=["0"], owning_descriptor=True)
    assert type_to_string(array) == "f2c::array<Point, 1, f2c::abi>"
    assert type_to_string(CppReferenceType(pointee_type=element)) == "Point&"
    assert type_to_string(CppReferenceType(pointee_type=element, is_rvalue=True)) == "Point&&"


def test_character_pointer_uses_a_non_owning_string_view():
    pointer = CppStringType(deferred=True, pointer_view=True)
    assert type_to_string(pointer) == "f2c::fstring_view"


def test_scalar_template_preserves_its_rendered_name():
    scalar = CppTemplateType(kind=KIND_CLASS_DESC, name="f2c::class_desc<Point>",
                             element_type=CppNamedType(name="Point"))
    assert type_to_string(scalar) == "f2c::class_desc<Point>"
