"""Unit tests for the intrinsic-module entity tables (``src/intrinsics.py``).

The standard fixes the entities of the intrinsic modules (F2018 16.10 for
ISO_FORTRAN_ENV, 18.2 for ISO_C_BINDING), and they are declared in no Fortran
source — so the transpiler must know them itself.  These are the questions the
HIR gate and the kind evaluator ask of that knowledge, tested directly rather
than through a corpus case, because the ANSWER (a name resolves; a value
folds) is what the layers consume.
"""

import pytest

from src.hir.nodes import HirFunctionCall, HirLiteral, HirVariable
from src.hir.const_expr import eval_kind_constant
from src.intrinsics import (
    intrinsic_module_entity,
    intrinsic_module_kind,
    intrinsic_module_kind_array,
    intrinsic_module_constant_value,
)


class TestKindArrays:
    """ISO_FORTRAN_ENV kind arrays (F2018 16.10.2).

    ``LOGICAL_KINDS`` & co. are arrays of kind values whose LENGTH and
    ELEMENTS the processor's kind set fixes.  json-fortran derives its default
    LOGICAL kind from one of them —
    ``logical_kinds(min(3, size(logical_kinds)))`` — so both the length and an
    element must be answerable, not merely the name.
    """

    def test_the_name_is_an_intrinsic_module_entity(self):
        assert intrinsic_module_entity("logical_kinds")

    def test_the_length_is_the_processors_kind_count(self):
        kinds = intrinsic_module_kind_array("logical_kinds")
        assert kinds == [1, 2, 4, 8]
        assert len(kinds) == 4

    def test_size_of_the_array_folds(self):
        call = HirFunctionCall(
            name="size",
            args=[_arg(HirVariable(name="logical_kinds"))])
        assert eval_kind_constant(call, None) == 4

    def test_an_element_folds(self):
        # LOGICAL_KINDS(3) is the 4-byte LOGICAL kind — the value
        # json_kinds's expression selects.
        call = HirFunctionCall(
            name="logical_kinds",
            args=[_arg(HirLiteral(value="3", lit_type="INTEGER"))])
        assert eval_kind_constant(call, None) == 4

    def test_the_json_kinds_expression_folds(self):
        # ``logical_kinds(min(3, size(logical_kinds)))`` — MIN over the
        # length, then that element.  This is the declaration that made
        # json_kinds.F90 unemittable.
        size_call = HirFunctionCall(
            name="size", args=[_arg(HirVariable(name="logical_kinds"))])
        min_call = HirFunctionCall(
            name="min",
            args=[_arg(HirLiteral(value="3", lit_type="INTEGER")),
                  _arg(size_call)])
        elem = HirFunctionCall(name="logical_kinds", args=[_arg(min_call)])
        assert eval_kind_constant(elem, None) == 4

    def test_an_out_of_range_element_does_not_fold(self):
        # Past the end there is no kind to answer — the evaluator must say
        # "unknown" rather than invent one.
        call = HirFunctionCall(
            name="logical_kinds",
            args=[_arg(HirLiteral(value="99", lit_type="INTEGER"))])
        assert eval_kind_constant(call, None) is None

    def test_a_non_kind_array_is_untouched(self):
        assert intrinsic_module_kind_array("not_a_kind_array") is None


class TestNamedConstantValues:
    """Constants whose C++ form is the VALUE the standard fixes."""

    def test_iostat_end_is_the_runtime_eof_code(self):
        # The runtime's READ assigns -1 on end-of-file (io.h), and both
        # reference compilers report -1; the entity table must agree.
        assert intrinsic_module_constant_value("iostat_end") == ("INTEGER", "-1")

    def test_c_null_char_is_the_null_character(self):
        ftype, literal = intrinsic_module_constant_value("c_null_char")
        assert ftype == "CHARACTER"
        assert literal == "'\\0'"

    def test_unknown_names_have_no_value(self):
        assert intrinsic_module_constant_value("no_such_entity") is None


class TestKindSelectors:
    def test_c_long_double_is_the_x86_64_long_double_storage(self):
        # gfortran reports KIND 10 and ifort 16; both name the same 16-byte
        # x86-64 object, which is what the C++ side must use.
        assert intrinsic_module_kind("c_long_double") == 16

    @pytest.mark.parametrize("name,expected", [
        ("int32", 4), ("real64", 8), ("c_int", 4), ("c_char", 1),
    ])
    def test_the_existing_selectors_still_answer(self, name, expected):
        assert intrinsic_module_kind(name) == expected


def _arg(expr):
    """Wrap *expr* as a call argument (the HIR's HirCallArg shape)."""
    from src.hir.nodes import HirCallArg
    return HirCallArg(expr=expr)
