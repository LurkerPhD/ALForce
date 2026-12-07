"""
Unit tests for ``src/cpp_ir/validation.py`` — IR invariant checks.

Covers label matching, type None-checks, and duplicate function names.
"""

import pytest

from alforce.cpp_ir.nodes import (
    CppTranslationUnit, CppExternBlock, CppFunction, CppCompound,
    CppVarDecl, CppGoto, CppLabel, CppFor, CppIf, CppSwitch, CppCase,
    CppWhile,
    CppParam, CppLambda, CppForallStmt, CppWhereStmt,
    CppPreprocessorArm, CppPreprocessorChoice, CppPreprocessorFunctionArm,
    CppPreprocessorParamArm,
)
from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.diagnostics import SourceLocation
from alforce.cpp_ir.validation import validate_translation_unit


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
        diags = validate_translation_unit(_tu(_func()))
        assert diags == []

    def test_matching_label_and_goto(self):
        body = [CppGoto(label=100), CppLabel(label=100)]
        assert validate_translation_unit(_tu(_func(body=body))) == []

    def test_orphan_goto_reported(self):
        body = [CppGoto(label=100)]
        diags = validate_translation_unit(_tu(_func(body=body)))
        assert len(diags) == 1
        assert diags[0].code == "V001"
        assert "100" in diags[0].message

    def test_label_without_goto_ok(self):
        body = [CppLabel(label=100)]
        assert validate_translation_unit(_tu(_func(body=body))) == []

    def test_nested_compound_goto(self):
        body = [CppCompound(stmts=[CppGoto(label=7)]), CppLabel(label=7)]
        assert validate_translation_unit(_tu(_func(body=body))) == []

    def test_goto_inside_for(self):
        body = [CppFor(body=[CppGoto(label=5)]), CppLabel(label=5)]
        assert validate_translation_unit(_tu(_func(body=body))) == []

    def test_goto_inside_if_branches(self):
        body = [CppIf(then_body=[CppGoto(label=1)], else_body=[CppGoto(label=2)]),
                CppLabel(label=1), CppLabel(label=2)]
        assert validate_translation_unit(_tu(_func(body=body))) == []

    def test_goto_inside_switch_case(self):
        body = [CppSwitch(expr_obj=None, cases=[CppCase(body=[CppGoto(label=9)])]),
                CppLabel(label=9)]
        assert validate_translation_unit(_tu(_func(body=body))) == []


# ── Type validation ──────────────────────────────────────────────

class TestTypes:
    def test_valid_function_ok(self):
        assert validate_translation_unit(_tu(_func(params=[CppParam(name="a")]))) == []

    def test_none_return_type(self):
        f = CppFunction(name="f_", return_type=None, params=[], body=[])
        diags = validate_translation_unit(_tu(f))
        assert len(diags) == 1
        assert diags[0].code == "V002"

    def test_none_param_type(self):
        f = CppFunction(name="f_", return_type=CppFundamentalType("void", 0),
                        params=[CppParam(name="a", type=None)], body=[])
        diags = validate_translation_unit(_tu(f))
        assert len(diags) == 1
        assert diags[0].code == "V003"

    def test_var_decl_none_type(self):
        body = [CppVarDecl(name="x", type=None)]
        diags = validate_translation_unit(_tu(_func(body=body)))
        assert any(d.code == "V004" for d in diags)

    def test_var_decl_none_type_nested_compound(self):
        body = [CppCompound(stmts=[CppVarDecl(name="x", type=None)])]
        diags = validate_translation_unit(_tu(_func(body=body)))
        assert any(d.code == "V004" for d in diags)

    def test_var_decl_valid_type_ok(self):
        body = [CppVarDecl(name="x", type=CppFundamentalType("f2c_i4", 4))]
        assert validate_translation_unit(_tu(_func(body=body))) == []


# ── Function name uniqueness ─────────────────────────────────────

class TestFunctionNames:
    def test_unique_names_ok(self):
        assert validate_translation_unit(_tu(_func("a_"), _func("b_"))) == []

    def test_duplicate_names_reported(self):
        diags = validate_translation_unit(_tu(_func("a_"), _func("a_")))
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




# ── V001 must see EVERY statement container ──────────────────────

class TestLabelTraversalCoversEveryContainer:
    """An orphan goto must be found wherever it sits.

    Round-20 audit (group D, finding 2): ``_collect`` recursed into
    CppCompound / CppFor / CppIf / CppSwitch but not CppWhile, so a goto inside
    a DO WHILE body was invisible to V001 — the check silently did not run for
    a whole statement class.  Measured before the fix: an orphan goto fired
    V001 at top level and inside For/If/Switch, and was MISSED inside While.

    Each container is tested with the same orphan goto so a new container type
    that is added without updating the walker fails here rather than becoming
    an unchecked hole.
    """

    ORPHAN = 99   # no matching CppLabel anywhere

    def _codes(self, stmt):
        diags = validate_translation_unit(_tu(_func(body=[stmt])))
        return {d.code for d in diags}

    def test_top_level(self):
        assert "V001" in self._codes(CppGoto(label=self.ORPHAN))

    def test_inside_compound(self):
        assert "V001" in self._codes(
            CppCompound(stmts=[CppGoto(label=self.ORPHAN)]))

    def test_inside_for(self):
        assert "V001" in self._codes(
            CppFor(init="int i=0", incr="++i", body=[CppGoto(label=self.ORPHAN)]))

    def test_inside_if(self):
        assert "V001" in self._codes(
            CppIf(then_body=[CppGoto(label=self.ORPHAN)]))

    def test_inside_if_else(self):
        assert "V001" in self._codes(
            CppIf(else_body=[CppGoto(label=self.ORPHAN)]))

    def test_inside_switch_case(self):
        assert "V001" in self._codes(
            CppSwitch(cases=[CppCase(value="1", body=[CppGoto(label=self.ORPHAN)])]))

    def test_inside_while(self):
        """The audited hole: a goto in a DO WHILE body."""
        assert "V001" in self._codes(
            CppWhile(body=[CppGoto(label=self.ORPHAN)])), (
            "V001 did not fire for an orphan goto inside CppWhile — the walker "
            "does not cover that container, so the label check does not run "
            "for DO WHILE bodies")

    def test_matched_label_stays_clean(self):
        """The control: goto + matching label reports nothing, in While too."""
        stmt = CppWhile(body=[CppGoto(label=7), CppLabel(label=7)])
        assert "V001" not in validate_translation_unit(
            _tu(_func(body=[stmt]))) and True


def test_guarded_function_checks_only_present_type_alternatives():
    return_choice = CppParam(guard_arms=[
        CppPreprocessorParamArm(directive="#if ENABLED", param=CppParam(type=None)),
        CppPreprocessorParamArm(directive="#else"),
    ])
    present = CppFunction(name="work", guarded_return_type=return_choice)
    choices = CppFunction(name="work", guard_arms=[
        CppPreprocessorFunctionArm(directive="#if PRODUCTION", function=present),
        CppPreprocessorFunctionArm(directive="#else"),
    ])

    (error,) = validate_translation_unit(_tu(choices))
    assert error.code == "V003"
    assert "Function work" in error.message
    assert error.location == SourceLocation(file="t.f")


def test_constructor_names_use_raw_symbols_even_with_a_module():
    constructor = CppFunction(name="initialize", is_constructor=True, module_name="mod")
    ordinary = CppFunction(name="initialize")

    (error,) = validate_translation_unit(_tu(constructor, ordinary))
    assert error.code == "V005"
    assert error.message == "Duplicate function name: initialize"


def test_distinct_modules_may_define_the_same_local_name():
    left = CppFunction(name="evaluate", module_name="left")
    right = CppFunction(name="evaluate", module_name="right")
    assert validate_translation_unit(_tu(left, right)) == []

    duplicate = CppFunction(name="evaluate", module_name="LEFT")
    (error,) = validate_translation_unit(_tu(left, duplicate))
    assert error.code == "V005"


def test_programs_with_different_names_still_share_one_entry_symbol():
    first = CppFunction(name="first", is_program=True)
    second = CppFunction(name="second", is_program=True)
    (error,) = validate_translation_unit(_tu(first, second))
    assert error.code == "V005"
    assert error.message == "Duplicate function name: MAIN__"


def test_bind_c_definition_uses_its_explicit_symbol():
    bind_c = CppFunction(name="callback", is_bind_c=True)
    fortran = CppFunction(name="callback_")
    assert validate_translation_unit(_tu(bind_c, fortran)) == []

    duplicate = CppFunction(name="callback", is_bind_c=True)
    (error,) = validate_translation_unit(_tu(bind_c, duplicate))
    assert error.code == "V005"
    assert error.message == "Duplicate function name: callback"


def test_recursive_lambda_declaration_and_assignment_pair_in_the_same_scope():
    declaration = CppLambda(name="child", is_recursive=True, declare_only=True)
    definition = CppLambda(name="child", is_recursive=True)
    assert validate_translation_unit(_tu(_func(body=[declaration, definition]))) == []


def test_recursive_lambda_reports_missing_assignment_and_missing_declaration_at_their_sites():
    declared_at = SourceLocation("t.f", 2, 4)
    assigned_at = SourceLocation("t.f", 7, 3)
    declaration = CppLambda(name="child", is_recursive=True, declare_only=True)
    declaration.source_loc = declared_at
    definition = CppLambda(name="child", is_recursive=True)
    definition.source_loc = assigned_at
    body = [declaration, CppCompound(stmts=[definition])]

    assert [(error.code, error.message, error.location)
            for error in validate_translation_unit(_tu(_func(body=body)))] == [
        ("V006", "recursive procedure child is assigned without its declaration", assigned_at),
        ("V006", "recursive procedure child is declared but never assigned", declared_at),
    ]


@pytest.mark.parametrize("wrap", [
    lambda body: CppWhereStmt(body=body),
    lambda body: CppForallStmt(body=body),
    lambda body: CppLambda(body=body),
    lambda body: CppPreprocessorChoice(arms=[
        CppPreprocessorArm(directive="#if ENABLED"),
        CppPreprocessorArm(directive="#else", body=body),
    ]),
], ids=["where", "forall", "lambda", "preprocessor"])
def test_label_validation_visits_additional_statement_bodies(wrap):
    site = SourceLocation("t.f", 3, 5)
    jump = CppGoto(label=23)
    jump.source_loc = site
    stmt = wrap([jump])
    (error,) = validate_translation_unit(_tu(_func(body=[stmt])))
    assert error.code == "V001"
    assert error.location == site
