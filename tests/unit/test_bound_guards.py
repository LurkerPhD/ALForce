"""Guarded lowering preserves source directives and configuration-specific values."""

from dataclasses import replace

import pytest

from alforce.cpp_ir.cpp_types import CppFundamentalType
from alforce.cpp_ir.expressions import CppLiteral, CppPreprocessorArgChoice
from alforce.cpp_ir.nodes import CppFunction, CppParam, CppReturn
from alforce.hir.bound_program import BoundProgram
from alforce.hir.guards import GuardArena
from alforce.hir.semantic_builder import make_guarded_value
from alforce.hir.semantic_plans import DimensionPlan, NoBoundExpression, NoShape, ShapeForm, ShapeSpec
from alforce.hir.semantic_values import (
    CompilationID, DefaultKind, ExpansionID, FileID, GuardedCase, IntrinsicCategory,
    IntrinsicTypeExpr, NoCharacterLength, NodeID, OriginID, SourceSpan,
)
from alforce.hir.source_model import ArmID
from alforce.lowering.bound_guards import (
    expr_const_in_domain, expr_rank_in_domain, expr_type_in_domain, guarded_argument,
    guarded_case_value, guarded_function, guarded_parameter, guarded_statements, shape_state_rank,
    uniform_guarded_value,
)


@pytest.fixture
def source_guards():
    origin = OriginID(FileID(("option.F90",)), SourceSpan(1, 1, 1, 12), ExpansionID(None, ("root",), 0))
    arena = GuardArena()
    enabled = arena.atom(("option.F90",), (), ("defined", "WIDE"))
    disabled = arena.not_(enabled)
    on = ArmID(origin, 0)
    off = ArmID(origin, 1)
    program = BoundProgram(
        CompilationID("source", (), (), "semantic"),
        nodes=(), root_node_ids=(), entities=(), references=(), operations=(), layouts=(),
        storage=(), names=(), exports=(),
        conditional_groups=((origin, ((on, enabled), (off, disabled))),),
        arm_directives=((on, "#ifdef WIDE"), (off, "#else")),
        end_directives=((origin, "#endif /* WIDE */"),),
        guard_domain=arena.snapshot(),
    )
    return program, arena, enabled, disabled


def test_guarded_signature_and_call_keep_each_abi_choice(source_guards):
    program, arena, on, off = source_guards
    narrow = CppParam(name="value", type=CppFundamentalType("f2c_i4", 4), is_void_ptr=False)
    wide = CppParam(name="value", type=CppFundamentalType("f2c_i8", 8), is_void_ptr=False)
    domain = arena.true()

    parameter = guarded_parameter(program, arena, domain, ((on, wide), (off, narrow)))
    assert [arm.directive for arm in parameter.guard_arms] == ["#ifdef WIDE", "#else"]
    assert [arm.param for arm in parameter.guard_arms] == [wide, narrow]
    assert parameter.guard_end_directive == "#endif /* WIDE */"

    fn = CppFunction(name="update", module_name="options", source_file="option.F90", params=[wide])
    guarded = guarded_function(program, arena, domain, ((on, fn), (off, None)))
    assert guarded.name == fn.name and guarded.module_name == fn.module_name
    assert guarded.source_file == fn.source_file
    assert [arm.function for arm in guarded.guard_arms] == [fn, None]

    argument = CppLiteral(value="8", lit_type="INTEGER")
    choice = guarded_argument(program, arena, domain, ((on, argument), (off, None)))
    assert isinstance(choice, CppPreprocessorArgChoice)
    assert [arm.expr for arm in choice.arms] == [argument, None]
    assert choice.end_directive == "#endif /* WIDE */"


def test_guarded_lowering_synthesizes_else_for_partial_source_group(source_guards):
    program, arena, on, off = source_guards
    origin, arms = program.conditional_groups[0]
    partial = replace(program, conditional_groups=((origin, (arms[0],)),))
    explicit = CppReturn(value_expr=CppLiteral(value="8"))
    default = CppReturn(value_expr=CppLiteral(value="4"))

    block, = guarded_statements(partial, arena, arena.true(), ((on, [explicit]), (off, [default])))

    assert [arm.directive for arm in block.arms] == ["#ifdef WIDE", "#else"]
    assert [arm.body for arm in block.arms] == [[explicit], [default]]
    for lower in (guarded_argument, guarded_parameter, guarded_function):
        assert lower(partial, arena, off, ((on, None),)) is None
    for lower in (guarded_argument, guarded_function):
        assert lower(partial, arena, arena.true(), ((on, None),)) is None


def test_guarded_lowering_rejects_cases_without_corresponding_source_group(source_guards):
    program, arena, _, _ = source_guards
    orphan = arena.atom(("unregistered",), (), ("defined", "OTHER"))

    with pytest.raises(ValueError, match="cannot be represented by source conditional groups"):
        guarded_argument(
            program, arena, arena.true(),
            ((orphan, CppLiteral(value="1")), (arena.not_(orphan), CppLiteral(value="2"))),
        )


def test_expression_metadata_uses_the_active_configuration(source_guards):
    program, arena, on, off = source_guards
    origin = program.conditional_groups[0][0]
    node = NodeID(origin, ("native", "Identifier", 0))
    domain = arena.true()

    def guarded(active, fallback):
        return make_guarded_value(arena, domain, (GuardedCase(on, active, ()), GuardedCase(off, fallback, ())))

    def fixed(value):
        return make_guarded_value(arena, domain, (GuardedCase(domain, value, ()),))

    dimension = DimensionPlan(NoBoundExpression(), NoBoundExpression(), fixed(1), fixed(3))
    form = fixed(ShapeForm.EXPLICIT_SHAPE)
    array = ShapeSpec(form, fixed(1), (dimension,), ())
    integer = IntrinsicTypeExpr(IntrinsicCategory.INTEGER, DefaultKind(), NoCharacterLength())
    real = IntrinsicTypeExpr(IntrinsicCategory.REAL, DefaultKind(), NoCharacterLength())
    program = replace(
        program, expr_guarded_types=((node, guarded(integer, real)),),
        expr_guarded_shapes=((node, guarded(array, NoShape())),),
        expr_guarded_constants=((node, guarded(8, 4.5)),),
    )

    assert (expr_type_in_domain(program, node, on, arena), expr_type_in_domain(program, node, off, arena)) == (integer, real)
    assert (expr_rank_in_domain(program, node, on, arena), expr_rank_in_domain(program, node, off, arena)) == (1, 0)
    assert (expr_const_in_domain(program, node, on, arena), expr_const_in_domain(program, node, off, arena)) == (8, 4.5)
    assert expr_type_in_domain(program, node) is None
    assert expr_rank_in_domain(program, node) == 0
    assert expr_const_in_domain(program, node) is None

    raw_rank = guarded(1, 2)
    assert guarded_case_value(raw_rank, off, arena) == 2
    with pytest.raises(ValueError, match="ambiguous multi-arm GuardedValue"):
        uniform_guarded_value(raw_rank)
    with pytest.raises(ValueError, match="ambiguous guarded ShapeSpec rank"):
        shape_state_rank(replace(array, rank=raw_rank))


def test_guarded_argument_recurses_through_a_nested_partial_source_choice(source_guards):
    program, arena, on, off = source_guards
    outer, _ = program.conditional_groups[0]
    nested = replace(outer, source_span=SourceSpan(2, 1, 2, 13))
    unrelated = replace(outer, source_span=SourceSpan(3, 1, 3, 15))
    nested_arm, unrelated_arm = ArmID(nested, 0), ArmID(unrelated, 0)
    extra = arena.atom(("option.F90",), (), ("defined", "EXTRA"))
    unknown = arena.atom(("option.F90",), (), ("defined", "UNRELATED"))
    enabled_extra = arena.and_(on, extra)
    enabled_plain = arena.and_(on, arena.not_(extra))
    program = replace(
        program,
        conditional_groups=(
            *program.conditional_groups,
            (unrelated, ((unrelated_arm, unknown),)),
            (nested, ((nested_arm, enabled_extra),)),
        ),
        arm_directives=(
            *program.arm_directives,
            (unrelated_arm, "#ifdef UNRELATED"),
            (nested_arm, "#ifdef EXTRA"),
        ),
        end_directives=(*program.end_directives, (nested, "#endif /* EXTRA */")),
    )
    choices = [
        (enabled_extra, CppLiteral(value="12")),
        (enabled_plain, CppLiteral(value="8")),
        (off, CppLiteral(value="4")),
    ]

    expression = guarded_argument(program, arena, arena.true(), choices)

    outer_on, outer_off = expression.arms
    assert outer_on.directive == "#ifdef WIDE" and outer_off.directive == "#else"
    assert outer_off.expr == choices[2][1]
    assert [arm.directive for arm in outer_on.expr.arms] == ["#ifdef EXTRA", "#else"]
    assert [arm.expr for arm in outer_on.expr.arms] == [choices[0][1], choices[1][1]]
    assert outer_on.expr.end_directive == "#endif /* EXTRA */"


def test_shape_rank_tolerates_absent_shape_at_the_lowering_boundary():
    assert shape_state_rank(None) == 0
