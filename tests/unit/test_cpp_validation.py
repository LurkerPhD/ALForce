"""
Unit tests for ``src/cpp_ir/validation.py`` — IR invariant checks.

Covers label matching, type None-checks, and duplicate function names.
"""

import pytest

from src.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppCompound,
    CppVarDecl, CppGoto, CppLabel, CppFor, CppIf, CppSwitch, CppCase,
    CppParam, CppGlobalVar,
)
from src.cpp_ir.cpp_types import CppFundamentalType
from src.cpp_ir.validation import (
    validate_translation_unit, _validate_labels, _validate_types,
    _validate_stmt_types, _validate_function_names, ValidationError,
)


def _func(name="f_", body=None, return_type=None, params=None):
    return CppFunction(
        name=name,
        return_type=return_type if return_type is not None else CppFundamentalType("void", 0),
        params=params or [],
        body=body or [],
    )


def _tu(*functions):
    return CppTranslationUnit(
        source_path="t.f", header_name="t.h",
        extern_c_blocks=[CppExternBlock(functions=list(functions))],
    )


# ── Label validation ─────────────────────────────────────────────

class TestLabels:
    def test_no_labels_no_gotos(self):
        diags = _validate_labels(_tu(_func()))
        assert diags == []

    def test_matching_label_and_goto(self):
        body = [CppGoto(label=100), CppLabel(label=100)]
        assert _validate_labels(_tu(_func(body=body))) == []

    def test_orphan_goto_reported(self):
        body = [CppGoto(label=100)]
        diags = _validate_labels(_tu(_func(body=body)))
        assert len(diags) == 1
        assert diags[0].code == "V001"
        assert "100" in diags[0].message

    def test_label_without_goto_ok(self):
        body = [CppLabel(label=100)]
        assert _validate_labels(_tu(_func(body=body))) == []

    def test_nested_compound_goto(self):
        body = [CppCompound(stmts=[CppGoto(label=7)]), CppLabel(label=7)]
        assert _validate_labels(_tu(_func(body=body))) == []

    def test_goto_inside_for(self):
        body = [CppFor(body=[CppGoto(label=5)]), CppLabel(label=5)]
        assert _validate_labels(_tu(_func(body=body))) == []

    def test_goto_inside_if_branches(self):
        body = [CppIf(then_body=[CppGoto(label=1)], else_body=[CppGoto(label=2)]),
                CppLabel(label=1), CppLabel(label=2)]
        assert _validate_labels(_tu(_func(body=body))) == []

    def test_goto_inside_switch_case(self):
        body = [CppSwitch(expr_obj=None, cases=[CppCase(body=[CppGoto(label=9)])]),
                CppLabel(label=9)]
        assert _validate_labels(_tu(_func(body=body))) == []


# ── Type validation ──────────────────────────────────────────────

class TestTypes:
    def test_valid_function_ok(self):
        assert _validate_types(_tu(_func(params=[CppParam(name="a")]))) == []

    def test_none_return_type(self):
        f = CppFunction(name="f_", return_type=None, params=[], body=[])
        diags = _validate_types(_tu(f))
        assert len(diags) == 1
        assert diags[0].code == "V002"

    def test_none_param_type(self):
        f = CppFunction(name="f_", return_type=CppFundamentalType("void", 0),
                        params=[CppParam(name="a", type=None)], body=[])
        diags = _validate_types(_tu(f))
        assert len(diags) == 1
        assert diags[0].code == "V003"

    def test_var_decl_none_type(self):
        body = [CppVarDecl(name="x", type=None)]
        diags = _validate_types(_tu(_func(body=body)))
        assert any(d.code == "V004" for d in diags)

    def test_var_decl_none_type_nested_compound(self):
        body = [CppCompound(stmts=[CppVarDecl(name="x", type=None)])]
        diags = _validate_types(_tu(_func(body=body)))
        assert any(d.code == "V004" for d in diags)

    def test_var_decl_valid_type_ok(self):
        body = [CppVarDecl(name="x", type=CppFundamentalType("f2c_i4", 4))]
        assert _validate_types(_tu(_func(body=body))) == []


# ── Function name uniqueness ─────────────────────────────────────

class TestFunctionNames:
    def test_unique_names_ok(self):
        assert _validate_function_names(_tu(_func("a_"), _func("b_"))) == []

    def test_duplicate_names_reported(self):
        diags = _validate_function_names(_tu(_func("a_"), _func("a_")))
        assert len(diags) == 1
        assert diags[0].code == "V005"
        assert "a_" in diags[0].message


# ── Aggregate entry point ────────────────────────────────────────

class TestValidateTranslationUnit:
    def test_valid_unit(self):
        tu = _tu(_func("a_"), _func("b_"))
        assert validate_translation_unit(tu) == []

    def test_invalid_unit_reports_all(self):
        # duplicate name + orphan goto + none type
        body = [CppGoto(label=5)]
        f = CppFunction(name="a_", return_type=None, params=[], body=body)
        f2 = CppFunction(name="a_", return_type=CppFundamentalType("void", 0))
        diags = validate_translation_unit(_tu(f, f2))
        codes = {d.code for d in diags}
        assert "V001" in codes
        assert "V002" in codes
        assert "V005" in codes


# ── ValidationError legacy class ─────────────────────────────────

class TestValidationError:
    def test_is_exception(self):
        assert issubclass(ValidationError, Exception)

    def test_can_be_raised(self):
        with pytest.raises(ValidationError):
            raise ValidationError("boom")
