"""SourceProgram construction and closed AST registry checks."""

from copy import deepcopy
from dataclasses import fields, is_dataclass, replace

import pytest

import alforce.ast_nodes as ast_nodes
import alforce.hir.source_program_builder as source_program_builder
from alforce.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from alforce.hir.source_model import (
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY,
    SOURCE_AST_FIELD_REGISTRY,
    SOURCE_PROGRAM_NODE_FIELD_REGISTRY,
    SourceChild,
    SourceChoice,
    SourceDummyArgument,
    SourceMappingValue,
    SourceScalarValue,
    SourceSequenceValue,
    SourceSyntaxClass,
    SourceSyntaxDiagnostic,
    SourceNodeKind,
    SourceNameSyntax,
    SourceFieldValueChoice,
    SourceUnitBodySyntax,
    SourceActual,
    ActualKeywordToken,
    ExpressionActual,
    NoActualKeyword,
    PercentValueActual,
    SourceTokenSlice,
    SourceLiteralKindSyntax,
    SourceLiteralKindSite,
    SourceLiteralKindForm,
    SourceTypeSelectorSyntax,
    SourceTypeSelectorKind,
    SourceTypeSelectorSiteSyntax,
    NoSourceValue,
)
from alforce.hir.source_program_builder import (
    build_source_program,
    source_program_from_data,
    source_program_to_data,
)
from alforce.parser.guarded import parse_token_dag
from alforce.hir.guards import GuardArena, Proof
from alforce.hir.source_program_builder import (
    _native_syntax_values, _syntax_fields, _validate_syntax_value, _tokens,
)
from alforce.parser.production_values import (
    NativeSyntaxProgram,
    NumericKindSuffix,
    ActualArgumentProductionResult,
    SyntaxActualArgumentSequence,
    SyntaxNameSyntax as NativeSyntaxNameSyntax,
    SyntaxAbsent,
    SyntaxField,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxArm,
    SyntaxChoice,
    SyntaxTokenValue,
)
from alforce.lexer.lexer import TokenKind


def _parse_source(text: str, source_path: str, *, include_text: dict[str, str] | None = None):
    include_text = include_text or {}
    bundle = build_source_event_bundle(
        text, source_path,
        lambda name, _including: f"/src/{name}" if name in include_text else None,
        lambda path: include_text.get(path.removeprefix("/src/")),
    )
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=source_path, free_format=True)
    return build_source_program(syntax, bundle, dag)


def _native_literal(text: str = "program p\ninteger :: x\nx = 3_8\nend program p\n"):
    bundle = build_source_event_bundle(text, "/src/native.f90", lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    literal_token = next(token for token in _tokens(dag.items) if token.spelling == "3")
    token = next(token for token in _tokens(dag.items) if token.spelling == "_8")
    guard = GuardArena.from_snapshot(bundle.guard_domain).true()
    suffix_slice = SourceTokenSlice(token, 1, 2)
    suffix = SyntaxTokenValue(
        TokenKind.INTEGER_LIT, "8", "8", token.origin.source_span.start_line,
        token.origin.source_span.start_column + 1, "/src/native.f90",
        bundle.source_id, (suffix_slice,))
    node = SyntaxNode(
        SourceSyntaxClass.LITERAL,
        (SyntaxField("value", SyntaxScalar(3)),
         SyntaxField("lit_type", SyntaxScalar("INTEGER")),
         SyntaxField("kind_syntax", NumericKindSuffix(suffix))),
        (literal_token, token))
    return bundle, dag, guard, node, token


@pytest.mark.parametrize(("source", "syntax_class", "native_fields"), [
    ("program p\ninteger :: x(2)\nx = [1,2]\nend program p\n",
     SourceSyntaxClass.ARRAYCONSTRUCTOR, ("values", "type_spec")),
    ("program p\ninteger :: x(2), i\nx = [(i, i=1,2)]\nend program p\n",
     SourceSyntaxClass.IMPLIEDDO, ("body", "var", "start", "end", "step")),
])
def test_native_constructor_syntax_uses_its_registered_source_fields(
        source, syntax_class, native_fields):
    program = _parse_source(source, "/src/native-constructor-schema.f90")

    node = next(node for node in program.nodes
                if node.syntax_class is syntax_class)
    assert tuple(field.field_key[0] for field in node.fields) == native_fields


def test_repeated_projection_choices_union_distinct_opaque_guards(monkeypatch):
    from itertools import product

    from alforce.hir.semantic_values import GuardID
    from alforce.hir.source_model import SourceChoice

    source = (
        "      PROGRAM P\n"
        "      INTEGER V,W,U\n"
        "#define LOCAL_SET\n"
        "#ifdef LOCAL_SET\n"
        "      V=42\n"
        "#else\n"
        "      V=7\n"
        "#endif\n"
        "#if OUTER_NUM > 1\n"
        "      W=11\n"
        "#else\n"
        "      W=12\n"
        "#endif\n"
        "#if INNER_NUM > 1\n"
        "      U=5\n"
        "#else\n"
        "      U=6\n"
        "#endif\n"
        "      END\n"
    )
    source_path = "/src/repeated-projection-opaque-guards.F"

    bundle = build_source_event_bundle(
        source, source_path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    candidates = source_program_builder._choice_index(dag.items)
    target_key = next(key for key in candidates
                      if "start_line=14" in repr(key))
    signatures = {}
    for candidate in candidates[target_key]:
        signature = tuple((
            alternative.arm_id,
            tuple((token.spelling, token.origin)
                  for token in _tokens(alternative.items)),
        ) for alternative in candidate.alternatives)
        signatures.setdefault(signature, []).append(candidate)
    repeated_group = max(signatures.values(), key=len)
    assert len(repeated_group) >= 2
    active_group = [candidate for candidate in repeated_group
                    if arena.satisfiable(candidate.source_guard) is not Proof.NO]
    assert len(active_group) == 2

    def opaque_predicates(guard):
        key = guard.expression_key
        if key[0] == "unknown":
            return {key[1]}
        if key[0] in ("and", "or"):
            return set().union(*(opaque_predicates(GuardID(part))
                                 for part in key[1:]))
        if key[0] == "not":
            return opaque_predicates(GuardID(key[1]))
        return set()

    assert len(set().union(*(opaque_predicates(candidate.source_guard)
                             for candidate in active_group))) == 2

    def variables(guard):
        key = guard.expression_key
        if key[0] in ("atom", "unknown"):
            return {tuple(key)}
        if key[0] in ("and", "or"):
            return set().union(*(variables(GuardID(part))
                                 for part in key[1:]))
        if key[0] == "not":
            return variables(GuardID(key[1]))
        return set()

    def evaluate(guard, assignment):
        key = guard.expression_key
        if key[0] == "bool":
            return bool(key[1])
        if key[0] in ("atom", "unknown"):
            return assignment[tuple(key)]
        if key[0] == "not":
            return not evaluate(GuardID(key[1]), assignment)
        if key[0] == "and":
            return all(evaluate(GuardID(part), assignment)
                       for part in key[1:])
        if key[0] == "or":
            return any(evaluate(GuardID(part), assignment)
                       for part in key[1:])
        raise AssertionError(f"unexpected guard expression {key!r}")

    helper_outcomes = []
    original_equivalence = source_program_builder._symbolically_equivalent_guards

    def observe_equivalence(arena, left, right):
        result = original_equivalence(arena, left, right)
        variables_for_pair = sorted(variables(left) | variables(right),
                                    key=repr)
        truth_table_result = all(
            evaluate(left, dict(zip(variables_for_pair, values)))
            == evaluate(right, dict(zip(variables_for_pair, values)))
            for values in product((False, True), repeat=len(variables_for_pair)))
        assert result is truth_table_result
        opaque_count = sum(variable[0] == "unknown"
                           for variable in variables_for_pair)
        if opaque_count >= 2:
            helper_outcomes.append(result)
        return result

    monkeypatch.setattr(source_program_builder,
                        "_symbolically_equivalent_guards", observe_equivalence)
    program = _parse_source(source, source_path)

    assert sum(outcome is True for outcome in helper_outcomes) >= 1
    assert sum(outcome is False for outcome in helper_outcomes) >= 1

    projected_choices = []
    pending = [program]
    seen = set()
    while pending:
        value = pending.pop()
        if id(value) in seen:
            continue
        seen.add(id(value))
        if isinstance(value, SourceChoice):
            if value.continuation_key == target_key:
                projected_choices.append(value)
        if is_dataclass(value):
            pending.extend(getattr(value, field.name) for field in fields(value))
        elif isinstance(value, (list, tuple)):
            pending.extend(value)
        elif isinstance(value, dict):
            pending.extend(value.values())

    assert len(projected_choices) == 1
    projected = projected_choices[0]
    source_arena = GuardArena.from_snapshot(program.guard_domain)
    assert source_arena.equivalent(
        projected.source_guard, source_arena.true()) is Proof.YES
    union_guard = source_arena.or_(*(alternative.guard
                                     for alternative in projected.alternatives))
    assert source_arena.equivalent(
        union_guard, projected.source_guard) is Proof.YES


def test_data_repeat_count_dictionary_is_registered_source_syntax():
    program = _parse_source(
        "program p\n"
        "integer, parameter :: n = 3\n"
        "integer :: x(3)\n"
        "data x /n*7/\n"
        "end program p\n",
        "/src/data-repeat-count-schema.f90",
    )

    repeat = next(node for node in program.nodes
                  if node.syntax_class.value == "DataRepeatCount")
    assert tuple(field.field_key[0] for field in repeat.fields) == (
        "count_name", "value")


def test_equivalence_statement_dictionary_is_registered_source_syntax():
    program = _parse_source(
        "program p\n"
        "integer a, b\n"
        "equivalence (a, b)\n"
        "end program p\n",
        "/src/equivalence-schema.f90",
    )

    statement = next(node for node in program.nodes
                     if node.syntax_class.value == "Equivalence")
    assert tuple(field.field_key[0] for field in statement.fields) == ("groups",)


def test_equivalence_substring_objects_keep_literal_bounds_in_source_graph():
    program = _parse_source(
        "program p\n"
        "character a*2, b*3\n"
        "equivalence (a(1:1), b(2:2))\n"
        "end program p\n",
        "/src/equivalence-substring-schema.f90",
    )

    statement = next(node for node in program.nodes
                     if node.syntax_class.value == "Equivalence")
    assert tuple(field.field_key[0] for field in statement.fields) == ("groups",)
    literals = sorted(
        (node for node in program.nodes
         if node.syntax_class is SourceSyntaxClass.LITERAL
         and node.origin.source_span.start_line == 3),
        key=lambda node: node.origin.source_span.start_column)
    assert [(node.origin.source_span.start_column,
             node.fields[0].items[0].value) for node in literals] == [
                 (16, 1), (18, 1), (24, 2), (26, 2)]
    assert all(isinstance(node.fields[-1].items[0], SourceLiteralKindSyntax)
               for node in literals)
    assert all(node.fields[-1].items[0].site is SourceLiteralKindSite.NONE
               for node in literals)


def test_cray_pointer_statement_is_registered_source_syntax():
    program = _parse_source(
        "program p\n"
        "integer ptr, x\n"
        "pointer (ptr, x)\n"
        "end program p\n",
        "/src/cray-pointer-schema.f90",
    )

    statement = next(node for node in program.nodes
                     if node.syntax_class.value == "PointerStmt")
    assert tuple(field.field_key[0] for field in statement.fields) == ("pairs",)


def test_print_format_function_call_dictionary_projects_typed_actuals():
    program = _parse_source(
        "program p\n"
        "integer i\n"
        "character(len=4), external :: fmt\n"
        "print fmt(i), i\n"
        "end program p\n"
        "character(len=4) function fmt(i)\n"
        "integer i\n"
        "fmt='(i1)'\n"
        "end function fmt\n",
        "/src/print-function-format.f90",
    )

    call = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL)
    assert tuple(field.field_key[0] for field in call.fields) == ("name", "actuals")
    assert isinstance(call.fields[0].items[0], SourceNameSyntax)
    assert isinstance(call.fields[1].items[0], SourceSequenceValue)
    assert len(call.fields[1].items[0].items) == 1
    actual = call.fields[1].items[0].items[0]
    assert isinstance(actual, SourceActual)
    assert isinstance(actual.value, ExpressionActual)
    argument = next(node for node in program.nodes
                    if node.node_id == actual.value.expression_node)
    assert argument.syntax_class is SourceSyntaxClass.IDENTIFIER
    assert argument.origin.source_span.start_column == 11
    assert isinstance(argument.fields[0].items[0], SourceNameSyntax)


def test_source_defined_cpp_macro_preserves_proven_impossible_arm_provenance():
    program = _parse_source(
        "#define FEATURE\n"
        "program p\n"
        "integer x\n"
        "#ifdef FEATURE\n"
        "x = 1\n"
        "#else\n"
        "x = 2\n"
        "#endif\n"
        "print *, x\n"
        "end program p\n",
        "/src/source-defined-choice.F90",
    )

    unit = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.PROGRAM)
    body = next(field.items[0] for field in unit.fields
                if field.field_key == ("body",))
    choice = next(item.child for item in body.source_order
                  if isinstance(item.child, SourceChoice))
    assert len(choice.alternatives) == 2
    arena = GuardArena.from_snapshot(program.guard_domain)
    impossible = [alternative for alternative in choice.alternatives
                  if arena.satisfiable(alternative.guard) is Proof.NO]
    assert len(impossible) == 1
    assert impossible[0].items == ()
    assignment = next(node for node in program.nodes
                      if node.syntax_class is SourceSyntaxClass.ASSIGNMENT)
    assert assignment.origin.source_span.start_line == 5


def test_step3_choice_reference_accepts_parser_pruned_dead_arm(tmp_path):
    from dataclasses import fields, is_dataclass

    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "source-defined-choice.F90"
    source_path.write_text(
        "#define FEATURE\n"
        "program p\n"
        "integer x\n"
        "#ifdef FEATURE\n"
        "x = 1\n"
        "#else\n"
        "x = 2\n"
        "#endif\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "f0", "path": str(source_path), "flags": {}},
        [str(tmp_path)], "gfortran")

    result = _parse_file_worker(preproc)

    # The compatibility shell and its SourceProgram choice references must
    # still encode cleanly when preprocessing proves one source arm impossible.
    assert result["status"] == "ok"
    assert result["errors"] == []
    program = source_program_from_data(result["source_program"])

    def source_choices(value):
        if isinstance(value, SourceChoice):
            yield value
        elif is_dataclass(value):
            for field in fields(value):
                yield from source_choices(getattr(value, field.name))
        elif isinstance(value, (tuple, list)):
            for child in value:
                yield from source_choices(child)

    choices = [choice for node in program.nodes for choice in source_choices(node)]
    arena = GuardArena.from_snapshot(program.guard_domain)
    assert any(len(choice.alternatives) == 2
               and sum(arena.satisfiable(alternative.guard) is Proof.NO
                   for alternative in choice.alternatives) == 1
               for choice in choices)


def test_no_dummy_subroutine_does_not_scan_body_parentheses_as_header_slots():
    program = _parse_source(
        "subroutine s\n"
        "integer x(2)\n"
        "x = 3\n"
        "print *, x(1)\n"
        "end subroutine s\n",
        "/src/no-dummy-subroutine-body-parens.f90",
    )

    subroutine = next(node for node in program.nodes
                      if node.syntax_class is SourceSyntaxClass.SUBROUTINE)
    params = next(field for field in subroutine.fields
                  if field.field_key == ("params",))
    assert params.items == ()


def test_entry_dummy_slots_bind_to_entry_statement_header():
    program = _parse_source(
        "subroutine s(a)\n"
        "integer a, b\n"
        "a = 1\n"
        "entry t(b)\n"
        "b = 7\n"
        "end subroutine s\n",
        "/src/entry-dummy-header.f90",
    )

    procedures = [node for node in program.nodes
                  if node.syntax_class is SourceSyntaxClass.SUBROUTINE]
    assert len(procedures) == 2
    parameter_fields = [next(field for field in node.fields
                             if field.field_key == ("params",))
                        for node in procedures]
    assert all(len(field.items) == 1
               and isinstance(field.items[0], SourceDummyArgument)
               for field in parameter_fields)
    assert {field.items[0].source_tokens[0].spelling.casefold()
            for field in parameter_fields} == {"a", "b"}


def test_entry_alternate_return_dummy_gets_its_own_ordinal():
    program = _parse_source(
        "subroutine s(x)\n"
        "entry t(*)\n"
        "return 1\n"
        "end subroutine s\n",
        "/src/entry-alternate-return-ordinal.f90",
    )

    entry = next(node for node in program.nodes
                 if node.syntax_class is SourceSyntaxClass.SUBROUTINE
                 and any(field.field_key == ("is_entry",)
                         and field.items == (SourceScalarValue(True),)
                         for field in node.fields))
    params = next(field.items for field in entry.fields
                  if field.field_key == ("params",))
    assert len(params) == 1
    assert isinstance(params[0], SourceDummyArgument)
    fields = {entry.key: entry.value for entry in params[0].value.entries}
    assert fields["type"] == SourceScalarValue("alt_return")
    assert fields["index"] == SourceScalarValue(1)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_parenthesized_member_array_ref_keeps_its_native_source_marker():
    program = _parse_source(
        "program p\n"
        "type :: t\n"
        "integer :: a(2)\n"
        "end type\n"
        "type(t) :: x\n"
        "x%a(1) = (x%a(1))\n"
        "end program p\n",
        "/src/parenthesized-member-array.f90",
    )

    node = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
                and any(field.field_key == ("parenthesized",) for field in node.fields))
    assert tuple(field.field_key[0] for field in node.fields) == (
        "target", "member", "indices", "keyword_args", "parenthesized")


def test_typed_array_constructor_uses_a_closed_type_spec_node():
    program = _parse_source(
        "program p\n"
        "character(:), allocatable :: z(:)\n"
        "allocate(z, source=[character(0)::'a'])\n"
        "end program p\n",
        "/src/typed-array-constructor.f90",
    )

    constructor = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.ARRAYCONSTRUCTOR)
    type_spec_field = next(field for field in constructor.fields
                           if field.field_key == ("type_spec",))
    assert len(type_spec_field.items) == 1
    type_spec_ref = type_spec_field.items[0]
    assert isinstance(type_spec_ref, SourceChild)
    type_spec = next(node for node in program.nodes
                     if node.node_id == type_spec_ref.node_id)
    assert type_spec.kind is SourceNodeKind.TYPE_SPECIFICATION
    assert type_spec.syntax_class is SourceSyntaxClass.DECLARATION
    assert tuple(field.field_key[0] for field in type_spec.fields) == (
        "var_type", "kind", "kind_name", "length_selector")


def test_array_constructor_derived_type_parameters_keep_order_and_expression():
    from alforce.hir import source_model

    program = _parse_source(
        "program p\n"
        "type t(k,n)\ninteger, kind :: k\ninteger, len :: n\n"
        "integer(kind=k) :: x(n)\nend type\n"
        "type(t(4,2)) :: a\na%x = [1,2]\n"
        "print *, [t(4,n=1+1)::a]\nend program\n",
        "/src/derived-constructor-parameters.f90",
    )
    spec = next(node for node in program.nodes
                if node.kind is SourceNodeKind.TYPE_SPECIFICATION
                and node.syntax_class is SourceSyntaxClass.DECLARATION
                and node.node_id.structural_path[-1:] == ("type_spec",))
    name = next(field.items[0] for field in spec.fields
                if field.field_key == ("derived_name",))
    assert isinstance(name, SourceNameSyntax) and name.spelling.casefold() == "t"
    params = next(field.items[0] for field in spec.fields
                  if field.field_key == ("type_parameters",))
    assert isinstance(params, SourceSequenceValue)
    param_type = source_model.SourceTypeParameterSyntax
    actuals = [item for item in params.items if isinstance(item, param_type)]
    assert len(actuals) == 2
    assert [part.spelling for part in params.items
            if isinstance(part, SourceTokenSlice)] == ["(", ",", ")"]
    assert isinstance(actuals[0].keyword_clause, NoSourceValue)
    keyword = actuals[1].keyword_clause
    assert isinstance(keyword, source_model.SourceTypeParameterKeywordSyntax)
    assert keyword.name.spelling.casefold() == "n" and keyword.equals.spelling == "="
    assert all(isinstance(item.value, SourceChild) for item in actuals)
    values = [next(node for node in program.nodes if node.node_id == item.value.node_id)
              for item in actuals]
    assert [node.syntax_class for node in values] == [
        SourceSyntaxClass.LITERAL, SourceSyntaxClass.BINARYOP]
    assert all(item.source_guard == spec.source_guard for item in actuals)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_guarded_derived_type_parameter_keeps_choice_inside_shared_spec():
    from alforce.hir import source_model

    program = _parse_source(
        "program p\n"
        "type t(k,n)\ninteger, kind :: k\ninteger, len :: n\n"
        "integer(kind=k) :: x(n)\nend type\n"
        "type(t(4,2)) :: a\na%x = [1,2]\n"
        "print *, [t(4,n= &\n#if FLAG\n1+1 &\n#else\n2 &\n#endif\n"
        ")::a]\nend program\n",
        "/src/derived-constructor-guarded.F90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION
             and node.syntax_class is SourceSyntaxClass.DECLARATION
             and node.node_id.structural_path[-1:] == ("type_spec",)]
    assert len(specs) == 1
    field = next(field for field in specs[0].fields
                 if field.field_key == ("type_parameters",))
    assert len(field.items) == 1 and isinstance(field.items[0], SourceSequenceValue)
    params = [item for item in field.items[0].items
              if isinstance(item, source_model.SourceTypeParameterSyntax)]
    assert len(params) == 2
    choice = params[1].value
    assert isinstance(choice, SourceChoice) and len(choice.alternatives) == 2
    arena = GuardArena.from_snapshot(program.guard_domain)
    first, second = (arm.guard for arm in choice.alternatives)
    assert arena.disjoint(first, second) is Proof.YES
    assert arena.equivalent(arena.or_(first, second), choice.source_guard) is Proof.YES
    assert source_program_from_data(source_program_to_data(program)) == program


def test_guarded_type_parameter_keyword_keeps_clause_choice_and_shared_expression():
    from alforce.hir import source_model

    program = _parse_source(
        "program p\n"
        "type t(n,m)\ninteger, len :: n=1,m=1\ncharacter(n+m) :: x\nend type\n"
        "type(t(1,1)) :: a\n"
        "print *, [t( &\n#if CHOOSE_N\n n= &\n#else\n m= &\n#endif\n 1)::a]\n"
        "end program\n",
        "/src/guarded-type-parameter-keyword.F90",
    )
    spec, = (node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION
             and node.node_id.structural_path[-1:] == ("type_spec",))
    sequence = next(field.items[0] for field in spec.fields
                    if field.field_key == ("type_parameters",))
    assert isinstance(sequence, SourceSequenceValue)
    param, = (item for item in sequence.items
              if isinstance(item, source_model.SourceTypeParameterSyntax))
    assert isinstance(param.value, SourceChild)
    choice = param.keyword_clause
    assert isinstance(choice, SourceFieldValueChoice)
    names = []
    for arm in choice.alternatives:
        assert isinstance(arm.value, SourceSequenceValue)
        clause, = arm.value.items
        assert isinstance(clause, source_model.SourceTypeParameterKeywordSyntax)
        assert clause.equals.spelling == "="
        names.append(clause.name.spelling.casefold())
    assert names == ["n", "m"]
    assert source_program_from_data(source_program_to_data(program)) == program



def test_guarded_equals_in_type_parameter_keyword_preserves_both_tokens():
    from alforce.hir import source_model

    program = _parse_source(
        "program p\n"
        "type t(n)\ninteger, len :: n=1\ncharacter(n) :: x\nend type\n"
        "type(t(1)) :: a\n"
        "print *, [t( &\nn &\n#if A\n = &\n#else\n = &\n#endif\n 1 &\n )::a]\n"
        "end program\n",
        "/src/guarded-type-parameter-equals.F90",
    )
    spec, = (node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION
             and node.node_id.structural_path[-1:] == ("type_spec",))
    sequence = next(field.items[0] for field in spec.fields
                    if field.field_key == ("type_parameters",))
    param, = (item for item in sequence.items
              if isinstance(item, source_model.SourceTypeParameterSyntax))
    assert isinstance(param.value, SourceChild)
    assert isinstance(param.keyword_clause, SourceFieldValueChoice)
    assert len(param.keyword_clause.alternatives) == 2
    equals = []
    for arm in param.keyword_clause.alternatives:
        assert isinstance(arm.value, SourceSequenceValue)
        clause, = arm.value.items
        assert isinstance(clause, source_model.SourceTypeParameterKeywordSyntax)
        assert clause.name.spelling.casefold() == "n"
        assert clause.equals.spelling == "="
        equals.append(clause.equals.token.origin)
    assert equals[0] != equals[1]
    assert source_program_from_data(source_program_to_data(program)) == program

def test_invalid_guarded_type_parameter_diagnoses_marker_and_keeps_valid_arm():
    program = _parse_source(
        "program p\n"
        "type t(n)\ninteger, kind :: n\ninteger(kind=n) :: x\nend type\n"
        "type(t(4)) :: a\n"
        "print *, [t(n= &\n#ifdef BAD\n  * &\n#else\n4 &\n#endif\n)::a]\n"
        "end program\n",
        "/src/invalid-derived-parameter.F90",
    )

    def syntax_diagnostics(value):
        if isinstance(value, SourceSyntaxDiagnostic):
            yield value
        elif is_dataclass(value):
            for field in fields(value):
                yield from syntax_diagnostics(getattr(value, field.name))
        elif isinstance(value, tuple):
            for child in value:
                yield from syntax_diagnostics(child)

    diagnostic, = tuple(syntax_diagnostics(program.nodes))
    assert diagnostic.origin.file_id.key == ("/src/invalid-derived-parameter.F90",)
    assert diagnostic.origin.source_span.start_line == 9
    assert diagnostic.origin.source_span.start_column == 3
    assert any(node.syntax_class is SourceSyntaxClass.LITERAL
               and node.origin.source_span.start_line == 11
               for node in program.nodes)
    assert source_program_from_data(source_program_to_data(program)) == program



def test_empty_guarded_type_parameter_diagnoses_bad_arm_and_keeps_valid_arm():
    program = _parse_source(
        "program p\n"
        "type t(n)\ninteger, kind :: n\ninteger(kind=n) :: x\nend type\n"
        "type(t(4)) :: a\n"
        "print *, [t( &\n#if A\n 4 &\n#else\n#endif\n )::a]\n"
        "end program\n",
        "/src/empty-guarded-type-parameter.F90",
    )

    def syntax_diagnostics(value):
        if isinstance(value, SourceSyntaxDiagnostic):
            yield value
        elif is_dataclass(value):
            for field in fields(value):
                yield from syntax_diagnostics(getattr(value, field.name))
        elif isinstance(value, tuple):
            for child in value:
                yield from syntax_diagnostics(child)

    diagnostic, = tuple(syntax_diagnostics(program.nodes))
    assert diagnostic.origin.file_id.key == ("/src/empty-guarded-type-parameter.F90",)
    assert diagnostic.origin.source_span.start_line == 12
    assert any(node.syntax_class is SourceSyntaxClass.LITERAL
               and node.origin.source_span.start_line == 9
               for node in program.nodes)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_empty_guarded_type_parameter_rejects_retargeted_diagnostic():
    program = _parse_source(
        "program p\n"
        "type t(n)\ninteger, kind :: n\ninteger(kind=n) :: x\nend type\n"
        "type(t(4)) :: a\n"
        "print *, [t( &\n#if A\n#else\n 4 &\n#endif\n )::a]\n"
        "end program\n",
        "/src/empty-guarded-diagnostic-origin.F90",
    )
    encoded = source_program_to_data(program)

    def diagnostics(value):
        if isinstance(value, dict):
            if value.get("record") == "SourceSyntaxDiagnostic":
                yield value
            for child in value.values():
                yield from diagnostics(child)
        elif isinstance(value, list):
            for child in value:
                yield from diagnostics(child)

    diagnostic, = tuple(diagnostics(encoded))
    diagnostic["origin"] = encoded["files"][0]["origins"][0]
    with pytest.raises(ValueError):
        source_program_from_data(encoded)


def test_type_parameter_rejects_swapped_expression_source():
    program = _parse_source(
        "program p\n"
        "type t(k)\ninteger, kind :: k\ninteger(kind=k) :: x\nend type\n"
        "type(t(4)) :: a\nprint *, [t(k=4)::a]\nprint *, 5\nend program\n",
        "/src/swapped-type-parameter-expression.F90",
    )
    encoded = source_program_to_data(program)

    def records(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from records(child)
        elif isinstance(value, list):
            for child in value:
                yield from records(child)

    all_records = tuple(records(encoded))
    parameter, = (item for item in all_records
                  if item.get("record") == "SourceTypeParameterSyntax")
    parameter_node = deepcopy(parameter["value"]["node_id"])
    other_node, = (item["node_id"] for item in all_records
                   if item.get("record") == "SourceNode"
                   and item.get("syntax_class", {}).get("value") == "Literal"
                   and item["node_id"] != parameter_node)
    other_ref, = (item for item in all_records
                  if item.get("record") == "SourceChild"
                  and item["node_id"] == other_node)
    parameter["value"]["node_id"] = deepcopy(other_node)
    other_ref["node_id"] = parameter_node
    with pytest.raises(ValueError):
        source_program_from_data(encoded)


def test_type_parameter_rejects_swapped_nested_expression_source():
    program = _parse_source(
        "program p\n"
        "type t(k)\ninteger, kind :: k\ninteger(kind=k) :: x\nend type\n"
        "type(t(4)) :: a\nprint *, [t(k=1+2)::a]\nprint *, 5\nend program\n",
        "/src/swapped-nested-parameter-expression.F90",
    )
    encoded = source_program_to_data(program)

    def records(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from records(child)
        elif isinstance(value, list):
            for child in value:
                yield from records(child)

    all_records = tuple(records(encoded))
    literals = [item for item in all_records
                if item.get("record") == "SourceNode"
                and item.get("syntax_class", {}).get("value") == "Literal"]
    second, third = (deepcopy(node["node_id"]) for node in literals[1:])
    references = [item for item in all_records if item.get("record") == "SourceChild"]
    nested, = (ref for ref in references if ref["node_id"] == second)
    later, = (ref for ref in references if ref["node_id"] == third)
    nested["node_id"], later["node_id"] = third, second
    with pytest.raises(ValueError):
        source_program_from_data(encoded)


def test_type_parameter_rejects_swapped_binary_operand_sources():
    program = _parse_source(
        "program p\n"
        "type t(k)\ninteger, kind :: k\ninteger(kind=k) :: x\nend type\n"
        "type(t(4)) :: a\nprint *, [t(k=1+2)::a]\nend program\n",
        "/src/swapped-parameter-operands.F90",
    )
    encoded = source_program_to_data(program)

    def records(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from records(child)
        elif isinstance(value, list):
            for child in value:
                yield from records(child)

    all_records = tuple(records(encoded))
    literals = [item for item in all_records
                if item.get("record") == "SourceNode"
                and item.get("syntax_class", {}).get("value") == "Literal"]
    left_id, right_id = (deepcopy(node["node_id"]) for node in literals)
    references = [item for item in all_records if item.get("record") == "SourceChild"]
    left, = (ref for ref in references if ref["node_id"] == left_id)
    right, = (ref for ref in references if ref["node_id"] == right_id)
    left["node_id"], right["node_id"] = right_id, left_id
    with pytest.raises(ValueError):
        source_program_from_data(encoded)


def test_deep_type_parameter_source_order_validation_is_iterative():
    from dataclasses import replace
    from alforce.hir.source_model import (
        SourceField,
        SourceFieldName,
    )
    from alforce.hir.source_program_builder import (
        _tokens,
        _validate_type_parameter_source_order,
    )

    depth = 1050
    chunks = ["-(" * 30 + " &\n  &" for _ in range(depth // 30)]
    if depth % 30:
        chunks.append("-(" * (depth % 30) + " &\n  &")
    closes = [")" * 60 + " &\n  &" for _ in range(depth // 60)]
    if depth % 60:
        closes.append(")" * (depth % 60))
    source = (
        "program p\n"
        "type t(k)\ninteger, kind :: k\ninteger(kind=k) :: x\nend type\n"
        "type(t(4)) :: a\n"
        "print *, [t(k= &\n  &"
        + "".join(chunks)
        + "4"
        + "".join(closes)
        + ")::a]\n"
        "print *, 5\n"
        "end program\n"
    )
    path = "/src/deep-type-parameter.F90"
    bundle = build_source_event_bundle(source, path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    program = build_source_program(
        parse_token_dag(dag, source_path=path, free_format=True), bundle, dag)
    round_tripped = source_program_from_data(source_program_to_data(program))
    assert round_tripped == program

    spec = next(
        node for node in program.nodes
        if node.kind is SourceNodeKind.TYPE_SPECIFICATION
        and node.node_id.structural_path[-1:] == ("type_spec",))
    name = next(field.items[0] for field in spec.fields
                if field.field_key == ("derived_name",))
    sequence = next(field.items[0] for field in spec.fields
                    if field.field_key == ("type_parameters",))
    assert isinstance(name, SourceNameSyntax)
    assert isinstance(sequence, SourceSequenceValue)
    token_positions: dict = {}
    origin_positions: dict = {}
    for index, token in enumerate(_tokens(dag.items)):
        token_positions.setdefault(token, []).append(index)
        origin_positions.setdefault(token.origin, []).append(index)
    nodes = {node.node_id: node for node in program.nodes}
    arena = GuardArena.from_snapshot(program.guard_domain)
    _validate_type_parameter_source_order(
        name, sequence, spec.source_guard, arena,
        token_positions, origin_positions, nodes)

    later_literal = next(
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.LITERAL
        and any(field.field_key == ("value",) and field.items[0].value == 5
                for field in node.fields))
    param_item = sequence.items[1]
    assert hasattr(param_item, "value") and isinstance(param_item.value, SourceChild)
    current = nodes[param_item.value.node_id]
    while True:
        operand_field = next(
            (field for field in current.fields if field.field_key == ("operand",)),
            None)
        if operand_field is None:
            break
        child_ref = operand_field.items[0]
        assert isinstance(child_ref, SourceChild)
        child_node = nodes[child_ref.node_id]
        if child_node.syntax_class is SourceSyntaxClass.LITERAL:
            nodes[current.node_id] = replace(
                current,
                fields=tuple(
                    SourceField(("operand",), SourceFieldName.OPERANDS,
                                (SourceChild(later_literal.node_id),))
                    if field.field_key == ("operand",) else field
                    for field in current.fields))
            break
        current = child_node
    with pytest.raises(ValueError, match="escapes its source delimiter"):
        _validate_type_parameter_source_order(
            name, sequence, spec.source_guard, arena,
            token_positions, origin_positions, nodes)

def test_independent_guarded_derived_parameters_share_one_type_spec():
    from alforce.hir import source_model

    program = _parse_source(
        "program p\n"
        "type t(p0,p1)\ninteger, kind :: p0,p1\n"
        "integer(kind=p0) :: x\nend type\n"
        "type(t(2,2)) :: a\n"
        "print *, [t(p0= &\n#if A0\n1+1 &\n#else\n2 &\n#endif\n"
        ", p1= &\n#if A1\n1+1 &\n#else\n2 &\n#endif\n)::a]\n"
        "end program\n",
        "/src/independent-derived-parameters.F90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION
             and node.syntax_class is SourceSyntaxClass.DECLARATION
             and node.node_id.structural_path[-1:] == ("type_spec",)]
    assert len(specs) == 1
    sequence = next(field.items[0] for field in specs[0].fields
                    if field.field_key == ("type_parameters",))
    assert isinstance(sequence, SourceSequenceValue)
    params = [item for item in sequence.items
              if isinstance(item, source_model.SourceTypeParameterSyntax)]
    assert len(params) == 2
    assert all(isinstance(item.value, SourceChoice) for item in params)
    assert params[0].value.continuation_key != params[1].value.continuation_key
    assert source_program_from_data(source_program_to_data(program)) == program


def test_fixed_independent_guarded_derived_parameters_share_one_type_spec():
    from alforce.hir import source_model

    source = (
        "      PROGRAM P\n"
        "      TYPE T(P0,P1)\n"
        "      INTEGER, KIND :: P0,P1\n"
        "      INTEGER(KIND=P0) :: X\n"
        "      END TYPE\n"
        "      TYPE(T(2,2)) :: A\n"
        "      PRINT *, [T(P0=\n"
        "#if A0\n     1 1+1\n#else\n     1 2\n#endif\n"
        "     1 ,P1=\n"
        "#if A1\n     1 1+1\n#else\n     1 2\n#endif\n"
        "     1 )::A]\n"
        "      END PROGRAM\n"
    )
    path = "/src/fixed-independent-derived-parameters.F"
    bundle = build_source_event_bundle(source, path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle, fixed_form=True)
    syntax = parse_token_dag(dag, source_path=path, free_format=False)
    program = build_source_program(syntax, bundle, dag)
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION
             and node.syntax_class is SourceSyntaxClass.DECLARATION
             and node.node_id.structural_path[-1:] == ("type_spec",)]
    assert len(specs) == 1
    sequence = next(field.items[0] for field in specs[0].fields
                    if field.field_key == ("type_parameters",))
    assert isinstance(sequence, SourceSequenceValue)
    params = [item for item in sequence.items
              if isinstance(item, source_model.SourceTypeParameterSyntax)]
    assert len(params) == 2
    assert all(isinstance(item.value, SourceChoice) for item in params)
    assert params[0].value.continuation_key != params[1].value.continuation_key
    assert source_program_from_data(source_program_to_data(program)) == program


def test_independent_guarded_type_parameters_do_not_expand_lookahead_worlds(monkeypatch):
    from alforce.parser.production_machine import LookaheadID, ProductionMachine

    original = ProductionMachine._record_boolean_lookahead
    outcome_counts = []

    def observe(machine, item, lookahead, scanned):
        if lookahead is LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC:
            outcome_counts.append(len(scanned))
        return original(machine, item, lookahead, scanned)

    monkeypatch.setattr(ProductionMachine, "_record_boolean_lookahead", observe)
    for count in range(1, 9):
        lines = ["program p", "print *, [t( &"]
        for index in range(count):
            lines.extend((
                f"p{index}= &", f"#if A{index}", "1+1 &", "#else",
                "2 &", "#endif", ", &" if index + 1 < count else ")::a]",
            ))
        lines.append("end program")
        outcome_counts.clear()
        _parse_source("\n".join(lines) + "\n", f"/src/parameter-scale-{count}.F90")
        assert outcome_counts and max(outcome_counts) <= 2 * count


def test_independent_guarded_type_parameters_do_not_expand_machine_paths(monkeypatch):
    from alforce.parser.production_machine import ProductionMachine

    original = ProductionMachine.apply
    max_paths = [0]

    def observe(machine, item, effect):
        result = original(machine, item, effect)
        for work_item in result.work_items:
            max_paths[0] = max(max_paths[0], len(work_item.source_paths))
        return result

    monkeypatch.setattr(ProductionMachine, "apply", observe)
    for count in range(1, 9):
        lines = ["program p", "print *, [t( &"]
        for index in range(count):
            lines.extend((
                f"p{index}= &", f"#if A{index}", "1+1 &", "#else",
                "2 &", "#endif", ", &" if index + 1 < count else ")::a]",
            ))
        lines.append("end program")
        max_paths[0] = 0
        _parse_source("\n".join(lines) + "\n", f"/src/parameter-paths-{count}.F90")
        assert max_paths[0] <= 2 * count


def test_array_constructor_character_selectors_retain_distinct_expressions():
    program = _parse_source(
        "program p\n"
        "print *, len([character(0)::'a']), len([character(1)::'a'])\n"
        "end program\n",
        "/src/array-constructor-length.f90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION]
    assert len(specs) == 2
    values = []
    for spec in specs:
        selector = next(field.items[0] for field in spec.fields
                        if field.field_key == ("length_selector",))
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert isinstance(selector.expression, SourceSequenceValue)
        child = selector.expression.items[0]
        assert isinstance(child, SourceChild)
        literal = next(node for node in program.nodes if node.node_id == child.node_id)
        assert literal.syntax_class is SourceSyntaxClass.LITERAL
        values.append(next(field.items[0].value for field in literal.fields
                           if field.field_key == ("value",)))
    assert values == [0, 1]


def test_array_constructor_kind_selector_keeps_full_expression():
    program = _parse_source(
        "program p\n"
        "integer, parameter :: k=4\n"
        "print *, kind([integer(kind=k)::1]), kind([integer(kind=k+4)::1])\n"
        "end program\n",
        "/src/array-constructor-kind.f90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION]
    assert len(specs) == 2
    classes = []
    for spec in specs:
        selector = next(field.items[0] for field in spec.fields
                        if field.field_key == ("kind_selector",))
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert isinstance(selector.expression, SourceChild)
        expression = next(node for node in program.nodes
                          if node.node_id == selector.expression.node_id)
        classes.append(expression.syntax_class)
    assert classes == [SourceSyntaxClass.IDENTIFIER, SourceSyntaxClass.BINARYOP]


def test_array_constructor_positional_kind_selectors_retain_values():
    program = _parse_source(
        "program p\n"
        "print *, kind([integer(4)::1]), kind([integer(8)::1])\n"
        "end program\n",
        "/src/array-constructor-positional-kind.f90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION]
    assert len(specs) == 2
    values = []
    for spec in specs:
        selector = next(field.items[0] for field in spec.fields
                        if field.field_key == ("kind_selector",))
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert isinstance(selector.expression, SourceChild)
        literal = next(node for node in program.nodes
                       if node.node_id == selector.expression.node_id)
        assert literal.syntax_class is SourceSyntaxClass.LITERAL
        values.append(next(field.items[0].value for field in literal.fields
                           if field.field_key == ("value",)))
    assert values == [4, 8]


def test_guarded_array_constructor_kind_keeps_both_selector_expressions():
    program = _parse_source(
        "program p\n"
        "print *, [integer(kind= &\n"
        "#if FLAG\n4 &\n#else\n8 &\n#endif\n"
        ") :: 1]\n"
        "end program\n",
        "/src/array-constructor-guarded-kind.F90",
    )
    spec = next(node for node in program.nodes
                if node.kind is SourceNodeKind.TYPE_SPECIFICATION)
    selector = next(field.items[0] for field in spec.fields
                    if field.field_key == ("kind_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    choice = selector.expression
    assert isinstance(choice, SourceChoice)
    assert len(choice.alternatives) == 2
    arena = GuardArena.from_snapshot(program.guard_domain)
    first, second = (arm.guard for arm in choice.alternatives)
    assert arena.disjoint(first, second) is Proof.YES
    assert arena.equivalent(arena.or_(first, second), choice.source_guard) is Proof.YES
    values = []
    for arm in choice.alternatives:
        assert len(arm.items) == 1 and isinstance(arm.items[0], SourceChild)
        literal = next(node for node in program.nodes
                       if node.node_id == arm.items[0].node_id)
        values.append(next(field.items[0].value for field in literal.fields
                           if field.field_key == ("value",)))
    assert values == [4, 8]
    assert source_program_from_data(source_program_to_data(program)) == program


def test_array_constructor_selector_codec_rejects_wrong_kind_and_guard():
    program = _parse_source(
        "program p\nprint *, [integer(kind=4)::1]\nend program\n",
        "/src/array-constructor-selector-codec.f90",
    )
    encoded = source_program_to_data(program)

    def selector_record(value):
        if isinstance(value, dict):
            if value.get("record") == "SourceTypeSelectorSyntax":
                return value
            for child in value.values():
                found = selector_record(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = selector_record(child)
                if found is not None:
                    return found
        return None

    wrong_kind = deepcopy(encoded)
    selector = selector_record(wrong_kind)
    assert selector is not None
    selector["selector"]["value"] = "character_length"
    with pytest.raises(ValueError):
        source_program_from_data(wrong_kind)

    wrong_guard = deepcopy(encoded)
    selector = selector_record(wrong_guard)
    assert selector is not None
    selector["source_guard"]["expression_key"] = ["bool", 0]
    with pytest.raises(ValueError):
        source_program_from_data(wrong_guard)

    wrong_category = deepcopy(encoded)

    def type_spec_record(value):
        if isinstance(value, dict):
            if (value.get("record") == "SourceNode"
                    and value.get("kind", {}).get("value") == "type_specification"):
                return value
            for child in value.values():
                found = type_spec_record(child)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = type_spec_record(child)
                if found is not None:
                    return found
        return None

    type_spec = type_spec_record(wrong_category)
    assert type_spec is not None
    type_spec["fields"][0]["items"][0]["value"] = "CHARACTER"
    with pytest.raises(ValueError):
        source_program_from_data(wrong_category)


def test_array_constructor_character_len_and_kind_in_either_order():
    program = _parse_source(
        "program p\ninteger, parameter :: k=1, n=2\n"
        "print *, [character(kind=k,len=n+1)::'a'], "
        "[character(len=3,kind=k)::'b']\nend program\n",
        "/src/array-constructor-character-both.f90",
    )
    specs = [node for node in program.nodes
             if node.kind is SourceNodeKind.TYPE_SPECIFICATION]
    assert len(specs) == 2
    classes = []
    for spec in specs:
        selector = next(field.items[0] for field in spec.fields
                        if field.field_key == ("length_selector",))
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert isinstance(selector.expression, SourceSequenceValue)
        assert len(selector.expression.items) == 2
        assert all(isinstance(item, SourceChild) for item in selector.expression.items)
        classes.append([next(node.syntax_class for node in program.nodes
                             if node.node_id == item.node_id)
                        for item in selector.expression.items])
    assert classes == [[SourceSyntaxClass.BINARYOP, SourceSyntaxClass.IDENTIFIER],
                       [SourceSyntaxClass.LITERAL, SourceSyntaxClass.IDENTIFIER]]
    assert source_program_from_data(source_program_to_data(program)) == program


def test_interface_dummy_bounds_are_retained_in_source_program():
    program = _parse_source(
        "module m\n"
        "interface\n"
        "  subroutine s(n,a,b)\n"
        "    integer, intent(in) :: n\n"
        "    real, intent(in) :: a(n)\n"
        "    real, intent(in) :: b(n)\n"
        "  end subroutine s\n"
        "end interface\n"
        "end module m\n",
        "/src/interface-dummy-bounds.f90",
    )

    identifiers = [node for node in program.nodes
                   if node.syntax_class is SourceSyntaxClass.IDENTIFIER]
    assert sum(any(field.field_key == ("name",)
                   and len(field.items) == 1
                   and isinstance(field.items[0], SourceNameSyntax)
                   and field.items[0].spelling == "n"
                   for field in node.fields)
               for node in identifiers) == 2
    interface = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.INTERFACEBLOCK)
    dims = next(field for field in interface.fields
                if field.field_key == ("proc_param_dims",))
    assert isinstance(dims.items[0], SourceMappingValue)
    proc_dims = next(entry.value for entry in dims.items[0].entries
                     if entry.key == "s")
    assert isinstance(proc_dims, SourceMappingValue)
    for dummy in ("a", "b"):
        shape = next(entry.value for entry in proc_dims.entries
                     if entry.key == dummy)
        assert isinstance(shape, SourceSequenceValue)
        assert isinstance(shape.items[0], SourceSequenceValue)
        assert isinstance(shape.items[0].items[0], SourceChild)


def test_interface_dummy_bound_shell_reference_is_registered(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "interface-dummy-shell.f90"
    source_path.write_text(
        "module m\n"
        "interface\n"
        "subroutine s(n,a)\n"
        "integer, intent(in) :: n\n"
        "real, intent(in) :: a(n)\n"
        "end subroutine s\n"
        "end interface\n"
        "end module m\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "interface-dummy-shell", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    interface = next(item for item in result["units"][0]["body"]
                     if item.get("__type__") == "InterfaceBlock")
    bound_ref = interface["proc_param_dims"]["s"]["a"][0][0]
    assert bound_ref["record"] == "SourceProgramNodeRef"
    assert bound_ref["node_id"] in [node["node_id"]
                                    for node in result["source_program"]["nodes"]]


@pytest.mark.parametrize("actual_expression", [
    "x(:,1)",
    "identity(x(:,1))",
])
def test_call_keyword_survives_named_expression_actual_in_production_worker(
        tmp_path, actual_expression):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "keyword-array-section.f90"
    source_path.write_text(
        "subroutine consume(a, b)\n"
        "real :: a(:,:)\n"
        "real :: b(:,:)\n"
        "end subroutine consume\n"
        "program p\n"
        "real :: x(2,3)\n"
        f"call consume(x, b={actual_expression})\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "keyword-array-section", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    call = next(node for node in result["source_program"]["nodes"]
                if node["syntax_class"]["value"] == "Call")
    actuals = next(field["items"][0] for field in call["fields"]
                   if field["field_key"] == ["actuals"])
    assert len(actuals["items"]) == 2
    assert actuals["items"][1]["keyword"]["spelling"] == "b"


@pytest.mark.parametrize(("type_spec", "field_key", "selector"), [
    ("INTEGER(4)", "kind_selector", "type_kind"),
    ("CHARACTER(LEN=5)", "length_selector", "character_length"),
])
def test_procedure_decl_transfers_inline_result_selector_to_emitted_declaration(
        type_spec, field_key, selector):
    program = _parse_source(
        f"program p\nprocedure({type_spec}), pointer :: proc\nend program p\n",
        "/src/procedure-type-selector.f90")

    selected = [field for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.DECLARATION
                for field in node.fields if field.field_key == (field_key,)]
    assert len(selected) == 1
    value = selected[0].items[0]
    assert isinstance(value, SourceTypeSelectorSyntax)
    assert value.selector.value == selector


def test_interface_derived_type_declaration_does_not_leave_selector_slot():
    program = _parse_source(
        "program p\n"
        "interface\n"
        "function f(x) bind(c)\n"
        "type, bind(c) :: t\n"
        "integer :: n\n"
        "end type t\n"
        "type(t) :: x\n"
        "integer :: f\n"
        "end function f\n"
        "end interface\n"
        "end program p\n",
        "/src/interface-derived-type-selector.f90")

    selectors = [field for node in program.nodes for field in node.fields
                 if field.field_key in {
                     ("kind_selector",), ("length_selector",),
                     ("proc_return_kind_selectors",),
                 }]
    assert selectors == []


def test_array_dimension_bounds_have_an_exact_native_source_owner(tmp_path):
    program = _parse_source(
        "program p\ninteger :: a(1:2)\nend program p\n", "/src/dimension.f90")

    variables = [node for node in program.nodes
                 if node.syntax_class is SourceSyntaxClass.VARIABLEINFO]
    variable = next(node for node in variables
                    if any(field.field_key == ("name",)
                           and field.items == (SourceScalarValue("a"),)
                           for field in node.fields))
    dimension = next(field for field in variable.fields
                     if field.field_key == ("dimension",))
    assert len(dimension.items) == 1
    assert isinstance(dimension.items[0], SourceSequenceValue)
    bounds = dimension.items[0].items
    assert len(bounds) == 2
    assert all(isinstance(bound, SourceChild) for bound in bounds)
    literal_nodes = {node.node_id: node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.LITERAL}
    values = {next(field.items[0].value for field in literal_nodes[bound.node_id].fields
                   if field.field_key == ("value",)) for bound in bounds}
    assert values == {1, 2}

    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "dimension.F90"
    source_path.write_text(
        "program p\ninteger :: a(1:2)\nend program p\n", encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "dimension", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    references = [record for record in walk(result["units"])
                  if record.get("record") == "SourceProgramNodeRef"]
    assert len(references) == 2
    source_nodes = source_program_from_data(result["source_program"]).nodes
    source_values = {next(field.items[0].value for field in node.fields
                          if field.field_key == ("value",))
                     for node in source_nodes
                     if node.syntax_class is SourceSyntaxClass.LITERAL}
    assert source_values == {1, 2}


def test_derived_type_member_dimension_keeps_its_native_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "member_dimension.f90"
    source_path.write_text(
        "module m\n"
        "type :: t\n"
        "integer :: flags(3)\n"
        "end type t\n"
        "end module m\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "member_dimension", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    member = next(node for node in program.nodes
                  if node.syntax_class is SourceSyntaxClass.TYPEMEMBER
                  and any(field.field_key == ("name",)
                          and field.items == (SourceScalarValue("flags"),)
                          for field in node.fields))
    dimension = next(field for field in member.fields
                     if field.field_key == ("dimension",))
    assert len(dimension.items) == 1
    assert isinstance(dimension.items[0], SourceSequenceValue)
    bound, = dimension.items[0].items
    assert isinstance(bound, SourceChild)
    literal = next(node for node in program.nodes
                   if node.node_id == bound.node_id)
    assert literal.syntax_class is SourceSyntaxClass.LITERAL
    assert any(field.field_key == ("value",)
               and field.items == (SourceScalarValue(3),)
               for field in literal.fields)


def test_derived_type_dimension_attribute_keeps_its_native_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "member_dimension_attribute.f90"
    source_path.write_text(
        "module m\n"
        "type :: t\n"
        "integer, dimension(3) :: flags, mask\n"
        "end type t\n"
        "end module m\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "member_dimension_attribute", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    members = [node for node in program.nodes
               if node.syntax_class is SourceSyntaxClass.TYPEMEMBER
               and any(field.field_key == ("name",)
                       and field.items[0] in (SourceScalarValue("flags"),
                                              SourceScalarValue("mask"))
                       for field in node.fields)]
    assert len(members) == 2
    for member in members:
        dimension = next(field for field in member.fields
                         if field.field_key == ("dimension",))
        assert len(dimension.items) == 1
        assert isinstance(dimension.items[0], SourceSequenceValue)
        bound, = dimension.items[0].items
        assert isinstance(bound, SourceChild)


def test_allocate_character_type_selector_keeps_exact_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "allocate_character_selector.f90"
    source_path.write_text(
        "program p\n"
        "integer, parameter :: ck=1\n"
        "character(:), allocatable :: x\n"
        "allocate(character(kind=ck,len=4) :: x)\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "allocate_character_selector", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    allocate = next(node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.ALLOCATE)
    selector_field = next(field for field in allocate.fields
                          if field.field_key == ("length_selector",))
    selector, = selector_field.items
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
    assert tuple(part.token.spelling for part in selector.source_slices) == (
        "(", "kind", "=", "ck", ",", "len", "=", ")")
    assert isinstance(selector.expression, SourceSequenceValue)
    length_expr, kind_expr = selector.expression.items
    assert isinstance(length_expr, SourceChild)
    assert isinstance(kind_expr, SourceChild)
    expression_nodes = {node.node_id: node for node in program.nodes}
    assert expression_nodes[length_expr.node_id].syntax_class is SourceSyntaxClass.LITERAL
    assert any(field.field_key == ("value",)
               and field.items == (SourceScalarValue(4),)
               for field in expression_nodes[length_expr.node_id].fields)
    assert expression_nodes[kind_expr.node_id].syntax_class is SourceSyntaxClass.IDENTIFIER
    name_field = next(field for field in expression_nodes[kind_expr.node_id].fields
                      if field.field_key == ("name",))
    assert name_field.items[0].spelling == "ck"

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    selector_refs = [record for unit in result["units"] for record in walk(unit)
                     if record.get("record") == "SourceProgramFieldRef"]
    allocate_refs = [record for record in selector_refs
                     if record["node_id"]["structural_path"][1] == "Allocate"]
    assert len(allocate_refs) == 1
    assert allocate_refs[0]["field_key"] == ["length_selector"]


def test_io_specifier_array_element_keeps_exact_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "io_specifier_array_element.f90"
    source_path.write_text(
        "program p\n"
        "integer :: ios(2), x\n"
        "read(*,*,iostat=ios(1)) x\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "io_specifier_array_element", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    io_statement = next(node for node in program.nodes
                        if node.syntax_class is SourceSyntaxClass.IOSTATEMENT)
    iostat_field = next(field for field in io_statement.fields
                        if field.field_key == ("iostat_var",))
    assert len(iostat_field.items) == 1
    assert isinstance(iostat_field.items[0], SourceChild)

    def walk(value, path=()):
        if isinstance(value, dict):
            yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    refs = [(path, record) for unit in result["units"]
            for path, record in walk(unit)
            if path[-1:] == ("iostat_var",)
            and record.get("record") == "SourceProgramNodeRef"]
    assert len(refs) == 1


def test_io_positional_unit_expression_keeps_exact_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "io_positional_unit_expression.f90"
    source_path.write_text(
        "program p\n"
        "integer :: i\n"
        "open(100+i,status=\"scratch\")\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "io_positional_unit_expression", "path": str(source_path),
         "flags": {}}, [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    io_statement = next(node for node in program.nodes
                        if node.syntax_class is SourceSyntaxClass.IOSTATEMENT)
    unit_field = next(field for field in io_statement.fields
                      if field.field_key == ("unit",))
    assert len(unit_field.items) == 1
    assert isinstance(unit_field.items[0], SourceChild)

    def walk(value, path=()):
        if isinstance(value, dict):
            yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    refs = [(path, record) for unit in result["units"]
            for path, record in walk(unit)
            if path[-1:] == ("unit",)
            and record.get("record") == "SourceProgramNodeRef"]
    assert len(refs) == 1


def test_io_file_expression_keeps_exact_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "io_file_expression.f90"
    source_path.write_text(
        "program p\n"
        "integer :: i\n"
        "character(80) :: files(2)\n"
        "open(unit=10,file=files(i))\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "io_file_expression", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    io_statement = next(node for node in program.nodes
                        if node.syntax_class is SourceSyntaxClass.IOSTATEMENT)
    file_field = next(field for field in io_statement.fields
                      if field.field_key == ("file",))
    assert len(file_field.items) == 1
    assert isinstance(file_field.items[0], SourceChild)

    def walk(value, path=()):
        if isinstance(value, dict):
            yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    refs = [(path, record) for unit in result["units"]
            for path, record in walk(unit)
            if path[-1:] == ("file",)
            and record.get("record") == "SourceProgramNodeRef"]
    assert len(refs) == 1


def test_stop_character_code_slot_binds_to_its_message_field(tmp_path):
    program = _parse_source(
        "program p\nstop 'halt'\nend program p\n", "/src/stop-message.f90")

    stop = next(node for node in program.nodes
                if node.syntax_class is SourceSyntaxClass.STOP)
    message = next(field for field in stop.fields
                   if field.field_key == ("message",))
    assert len(message.items) == 1
    assert isinstance(message.items[0], SourceChild)
    literal = next(node for node in program.nodes
                   if node.node_id == message.items[0].node_id)
    assert literal.syntax_class is SourceSyntaxClass.LITERAL
    assert any(field.field_key == ("value",)
               and field.items[0] == SourceScalarValue("'halt'")
               for field in literal.fields)

    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "stop-message.F90"
    source_path.write_text(
        "program p\nstop 'halt'\nend program p\n", encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "stop-message", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok"

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    references = [record for record in walk(result["units"])
                  if record.get("record") == "SourceProgramNodeRef"]
    assert len(references) == 1


def test_native_builder_visitor_preserves_exact_kind_origin_and_slice():
    bundle, dag, guard, node, token = _native_literal()
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, "/src/native.f90", bundle.guard_domain, (node,)), bundle, dag)
    values, nodes = _native_syntax_values((node,), dag, guard, GuardArena.from_snapshot(bundle.guard_domain))

    assert len(values) == len(nodes) == 1
    assert program.nodes == nodes
    assert source_program_from_data(source_program_to_data(program)) == program
    kind_field = next(field for field in nodes[0].fields if field.field_key == ("kind_syntax",))
    kind = kind_field.items[0]
    assert isinstance(kind, SourceLiteralKindSyntax)
    assert (kind.site, kind.form, kind.spelling) == (
        SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NUMERIC, "_8")
    assert kind.source_slices == (
        SourceTokenSlice(token, 0, 1), SourceTokenSlice(token, 1, 2))
    assert kind.source_slices[0].token is token
    assert nodes[0].origin is node.source_tokens[0].origin
    assert kind.source_guard == guard


def test_ast_only_parser_result_cannot_be_promoted_to_canonical_source_program():
    from alforce.lexer.lexer import FortranLexer
    from alforce.parser.parser import FortranParser
    from alforce.parser.production_values import ExpressionProductionResult

    source_path = "/src/ast-only-native.f90"
    bundle = build_source_event_bundle(
        "3_8", source_path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    parser = FortranParser(FortranLexer("3_8", source_path, free_format=True).tokenize(),
                           source_path)
    assert parser.parse_expression() is not None
    native_result = parser._last_native_expression_result
    assert type(native_result) is ExpressionProductionResult
    with pytest.raises(ValueError, match="exact source token origin"):
        build_source_program(NativeSyntaxProgram(
            bundle.source_id, source_path, bundle.guard_domain,
            (native_result.expression,)), bundle, dag)


def test_native_builder_visitor_rejects_foreign_source_token_slice():
    bundle, dag, guard, node, _token = _native_literal()
    foreign = next(token for token in _tokens(dag.items) if token.spelling == "_8")
    from dataclasses import replace

    foreign = replace(foreign)
    foreign_suffix = SyntaxTokenValue(
        TokenKind.INTEGER_LIT, "8", "8", 1, 1, "/src/native.f90",
        bundle.source_id, (SourceTokenSlice(foreign, 1, 2),))
    retargeted = SyntaxNode(node.syntax_class, (
        SyntaxField("value", SyntaxScalar(3)),
        SyntaxField("lit_type", SyntaxScalar("INTEGER")),
        SyntaxField("kind_syntax", NumericKindSuffix(foreign_suffix))),
        node.source_tokens)

    with pytest.raises(ValueError, match="outside the supplied SourceTokenDAG"):
        _native_syntax_values((retargeted,), dag, guard, GuardArena.from_snapshot(bundle.guard_domain))


def test_native_literal_kind_rejects_guard_different_from_owner():
    bundle, _dag, guard, _node, token = _native_literal()
    arena = GuardArena.from_snapshot(bundle.guard_domain)
    wrong_guard = arena.false()
    value = SourceLiteralKindSyntax(
        SourceLiteralKindSite.SUFFIX, SourceLiteralKindForm.NUMERIC, "_8",
        (SourceTokenSlice(token, 0, 2),), NoSourceValue(), wrong_guard)

    with pytest.raises(ValueError, match="owning syntax node"):
        _validate_syntax_value(value, {}, arena, guard)


def test_native_function_call_projects_typed_actual_without_ast_sidecars():
    text = "program p\nresult = factory(input)\nend program p\n"
    bundle = build_source_event_bundle(text, "/src/call.f90", lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    tokens = tuple(_tokens(dag.items))
    function_token = next(token for token in tokens if token.spelling == "factory")
    argument_token = next(token for token in tokens if token.spelling == "input")
    def name(token):
        lexical = SyntaxTokenValue(
            TokenKind.IDENTIFIER, token.spelling, token.spelling,
            token.origin.source_span.start_line,
            token.origin.source_span.start_column, "/src/call.f90",
            bundle.source_id, (SourceTokenSlice(token, 0, len(token.spelling)),))
        return NativeSyntaxNameSyntax(lexical)

    expression = SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", name(argument_token)),), (argument_token,))
    function = SyntaxNode(
        SourceSyntaxClass.FUNCTIONCALL,
        (SyntaxField("name", name(function_token)),
         SyntaxField("args", SyntaxActualArgumentSequence((
             ActualArgumentProductionResult(expression, SyntaxAbsent(), False),)))),
        (function_token, argument_token))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, "/src/call.f90", bundle.guard_domain, (function,)), bundle, dag)

    function_node = next(node for node in program.nodes
                         if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL)
    actual_field = next(field for field in function_node.fields
                        if field.field_key == ("actuals",))
    actuals = actual_field.items[0]
    assert isinstance(actuals, SourceSequenceValue)
    assert len(actuals.items) == 1
    assert isinstance(actuals.items[0], SourceActual)
    assert actuals.items[0].source_ordinal == 0


def test_native_member_array_ref_keeps_target_name_indices_and_absence():
    text = "program p\nx = object%member(index)\nend program p\n"
    bundle = build_source_event_bundle(text, "/src/member.f90", lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    tokens = tuple(_tokens(dag.items))
    token_by_spelling = {token.spelling: token for token in tokens}

    def name(spelling: str) -> NativeSyntaxNameSyntax:
        token = token_by_spelling[spelling]
        lexical = SyntaxTokenValue(
            TokenKind.IDENTIFIER, spelling, spelling,
            token.origin.source_span.start_line,
            token.origin.source_span.start_column, "/src/member.f90",
            bundle.source_id, (SourceTokenSlice(token, 0, len(spelling)),))
        return NativeSyntaxNameSyntax(lexical)

    target_token = token_by_spelling["object"]
    index_token = token_by_spelling["index"]
    target = SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", name("object")),), (target_token,))
    index = SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", name("index")),), (index_token,))
    member_ref = SyntaxNode(
        SourceSyntaxClass.MEMBERARRAYREF,
        (SyntaxField("target", target),
         SyntaxField("member", name("member")),
         SyntaxField("indices", SyntaxSequence((index,))),
         SyntaxField("keyword_args", SyntaxAbsent())),
        (target_token, token_by_spelling["%"], token_by_spelling["member"],
         token_by_spelling["("], index_token, token_by_spelling[")"]))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, "/src/member.f90", bundle.guard_domain, (member_ref,)), bundle, dag)

    ref_node = next(node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF)
    fields_by_key = {field.field_key: field.items[0] for field in ref_node.fields}
    assert isinstance(fields_by_key[("target",)], SourceChild)
    member_name = fields_by_key[("member",)]
    assert isinstance(member_name, SourceNameSyntax)
    assert member_name.spelling == "member"
    assert isinstance(fields_by_key[("indices",)], SourceSequenceValue)
    assert isinstance(fields_by_key[("keyword_args",)], NoSourceValue)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_native_member_array_ref_projects_keyword_actual_records():
    text = "program p\nx = object%member(index=value)\nend program p\n"
    bundle = build_source_event_bundle(text, "/src/member-keyword.f90", lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    token_by_spelling = {token.spelling: token for token in _tokens(dag.items)}

    def name(spelling: str) -> NativeSyntaxNameSyntax:
        token = token_by_spelling[spelling]
        return NativeSyntaxNameSyntax(SyntaxTokenValue(
            TokenKind.IDENTIFIER, spelling, spelling,
            token.origin.source_span.start_line,
            token.origin.source_span.start_column, "/src/member-keyword.f90",
            bundle.source_id, (SourceTokenSlice(token, 0, len(spelling)),)))

    target_token = token_by_spelling["object"]
    value_token = token_by_spelling["value"]
    target = SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", name("object")),), (target_token,))
    value = SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", name("value")),), (value_token,))
    member_ref = SyntaxNode(
        SourceSyntaxClass.MEMBERARRAYREF,
        (SyntaxField("target", target),
         SyntaxField("member", name("member")),
         SyntaxField("indices", SyntaxSequence((value,))),
         SyntaxField("keyword_args", SyntaxActualArgumentSequence((
             ActualArgumentProductionResult(value, name("index"), False),)))),
        (target_token, token_by_spelling["%"], token_by_spelling["member"],
         token_by_spelling["("], token_by_spelling["index"],
         token_by_spelling["="], value_token, token_by_spelling[")"]))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, "/src/member-keyword.f90", bundle.guard_domain,
        (member_ref,)), bundle, dag)

    ref_node = next(node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF)
    keyword_args = next(field for field in ref_node.fields
                        if field.field_key == ("keyword_args",)).items[0]
    assert isinstance(keyword_args, SourceSequenceValue)
    assert len(keyword_args.items) == 1
    keyword_actual = keyword_args.items[0]
    assert isinstance(keyword_actual, SourceActual)
    assert isinstance(keyword_actual.keyword, ActualKeywordToken)
    assert keyword_actual.keyword.spelling == "index"
    assert keyword_actual.keyword.origin is token_by_spelling["index"].origin


def _native_name_node(token, bundle, source_path: str) -> SyntaxNode:
    lexical = SyntaxTokenValue(
        TokenKind.IDENTIFIER, token.spelling, token.spelling,
        token.origin.source_span.start_line,
        token.origin.source_span.start_column, source_path, bundle.source_id,
        (SourceTokenSlice(token, 0, len(token.spelling)),))
    return SyntaxNode(
        SourceSyntaxClass.IDENTIFIER,
        (SyntaxField("name", NativeSyntaxNameSyntax(lexical)),), (token,))


def _native_choice_bundle(text: str):
    source_path = "/src/native-choice.f90"
    bundle = build_source_event_bundle(text, source_path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(choices) == 1
    return source_path, bundle, dag, choices[0]


def _native_choice(source_choice, values) -> SyntaxChoice:
    return SyntaxChoice(
        source_choice.continuation_key, source_choice.source_guard,
        tuple(SyntaxArm(alt.arm_id, alt.guard, value)
              for alt, value in zip(source_choice.alternatives, values)))


def test_native_root_choice_preserves_source_arms_and_round_trips_checkpoint():
    source_path, bundle, dag, source_choice = _native_choice_bundle(
        "#if FEATURE\nleft\n#else\nright\n#endif\n")
    tokens_by_spelling = {token.spelling: token for token in _tokens(dag.items)}
    native_choice = _native_choice(source_choice, tuple(
        _native_name_node(tokens_by_spelling[spelling], bundle, source_path)
        for spelling in ("left", "right")))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, source_path, bundle.guard_domain,
        (native_choice,)), bundle, dag)

    root = program.files[0].root_items[0]
    assert isinstance(root, SourceChoice)
    assert root.continuation_key == source_choice.continuation_key
    assert root.source_guard == source_choice.source_guard
    assert tuple((arm.arm_id, arm.guard) for arm in root.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
    assert all(isinstance(item, SourceChild)
               for arm in root.alternatives for item in arm.items)
    for spelling, alternative in zip(("left", "right"), root.alternatives):
        child = alternative.items[0]
        assert isinstance(child, SourceChild)
        identifier = next(node for node in program.nodes if node.node_id == child.node_id)
        name = next(field.items[0] for field in identifier.fields
                    if field.field_key == ("name",))
        assert isinstance(name, SourceNameSyntax)
        assert name.source_slices[0].token is tokens_by_spelling[spelling]
    assert source_program_from_data(source_program_to_data(program)) == program


def test_native_nested_root_choices_preserve_nested_token_dag_ownership():
    source_path = "/src/native-nested-choice.f90"
    text = ("#if OUTER\nouter_left\n#if INNER\nnested_left\n#else\n"
            "nested_right\n#endif\n#else\nouter_right\n#endif\n")
    bundle = build_source_event_bundle(text, source_path, lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    outer = next(item for item in dag.items if isinstance(item, SourceChoice))
    nested = next(item for item in outer.alternatives[0].items
                  if isinstance(item, SourceChoice))
    tokens = {token.spelling: token for token in _tokens(dag.items)}
    nested_syntax = _native_choice(nested, tuple(
        _native_name_node(tokens[name], bundle, source_path)
        for name in ("nested_left", "nested_right")))
    outer_syntax = _native_choice(outer, (
        SyntaxSequence((_native_name_node(tokens["outer_left"], bundle, source_path),
                        nested_syntax)),
        _native_name_node(tokens["outer_right"], bundle, source_path),
    ))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, source_path, bundle.guard_domain,
        (outer_syntax,)), bundle, dag)

    root = program.files[0].root_items[0]
    assert isinstance(root, SourceChoice)
    nested_source = next(item for item in root.alternatives[0].items
                         if isinstance(item, SourceChoice))
    assert nested_source.continuation_key == nested.continuation_key
    assert tuple(arm.arm_id for arm in nested_source.alternatives) == tuple(
        arm.arm_id for arm in nested.alternatives)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_native_expression_field_child_choice_preserves_arms_and_round_trips():
    source_path, bundle, dag, source_choice = _native_choice_bundle(
        "base\n#if FEATURE\nleft\n#else\nright\n#endif\n")
    tokens_by_spelling = {token.spelling: token for token in _tokens(dag.items)}
    child_choice = _native_choice(source_choice, tuple(
        _native_name_node(tokens_by_spelling[spelling], bundle, source_path)
        for spelling in ("left", "right")))
    base = _native_name_node(tokens_by_spelling["base"], bundle, source_path)
    expression = SyntaxNode(
        SourceSyntaxClass.BINARYOP,
        (SyntaxField("op", SyntaxScalar("+")),
         SyntaxField("left", base), SyntaxField("right", child_choice)),
        (tokens_by_spelling["base"], tokens_by_spelling["left"],
         tokens_by_spelling["right"]))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, source_path, bundle.guard_domain, (expression,)), bundle, dag)

    root = program.files[0].root_items[0]
    assert isinstance(root, SourceChild)
    binary = next(node for node in program.nodes if node.node_id == root.node_id)
    right = next(field for field in binary.fields if field.field_key == ("right",))
    assert len(right.items) == 1 and isinstance(right.items[0], SourceChoice)
    projected_choice = right.items[0]
    assert projected_choice.continuation_key == source_choice.continuation_key
    assert projected_choice.source_guard == source_choice.source_guard
    assert tuple((arm.arm_id, arm.guard) for arm in projected_choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
    for spelling, alternative in zip(("left", "right"), projected_choice.alternatives):
        child = alternative.items[0]
        assert isinstance(child, SourceChild)
        identifier = next(node for node in program.nodes if node.node_id == child.node_id)
        name = next(field.items[0] for field in identifier.fields
                    if field.field_key == ("name",))
        assert isinstance(name, SourceNameSyntax)
        assert name.source_slices[0].token is tokens_by_spelling[spelling]
    assert source_program_from_data(source_program_to_data(program)) == program


def test_native_expression_scalar_choice_projects_field_value_choice():
    source_path, bundle, dag, source_choice = _native_choice_bundle(
        "base\n#if FEATURE\nleft\n#else\nright\n#endif\n")
    tokens_by_spelling = {token.spelling: token for token in _tokens(dag.items)}
    base = _native_name_node(tokens_by_spelling["base"], bundle, source_path)
    op_choice = _native_choice(
        source_choice, (SyntaxScalar("+"), SyntaxScalar("-")))
    expression = SyntaxNode(
        SourceSyntaxClass.BINARYOP,
        (SyntaxField("op", op_choice), SyntaxField("left", base),
         SyntaxField("right", base)),
        (tokens_by_spelling["base"], tokens_by_spelling["left"],
         tokens_by_spelling["right"]))
    program = build_source_program(NativeSyntaxProgram(
        bundle.source_id, source_path, bundle.guard_domain, (expression,)), bundle, dag)

    root = program.files[0].root_items[0]
    assert isinstance(root, SourceChild)
    binary = next(node for node in program.nodes if node.node_id == root.node_id)
    op = next(field for field in binary.fields if field.field_key == ("op",))
    assert len(op.items) == 1 and isinstance(op.items[0], SourceFieldValueChoice)
    projected_choice = op.items[0]
    assert projected_choice.continuation_key == source_choice.continuation_key
    assert projected_choice.source_guard == source_choice.source_guard
    assert tuple((arm.arm_id, arm.guard) for arm in projected_choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_native_syntax_choice_rejects_wrong_source_domain():
    from dataclasses import replace

    source_path, bundle, dag, source_choice = _native_choice_bundle(
        "#if FEATURE\nleft\n#else\nright\n#endif\n")
    tokens_by_spelling = {token.spelling: token for token in _tokens(dag.items)}
    native_choice = _native_choice(source_choice, tuple(
        _native_name_node(tokens_by_spelling[spelling], bundle, source_path)
        for spelling in ("left", "right")))
    wrong_domain = replace(
        native_choice, source_guard=GuardArena.from_snapshot(
            bundle.guard_domain).false())

    with pytest.raises(ValueError, match="no unique exact SourceTokenDAG choice owner"):
        build_source_program(NativeSyntaxProgram(
            bundle.source_id, source_path, bundle.guard_domain,
            (wrong_domain,)), bundle, dag)


def test_native_syntax_choice_rejects_ambiguous_token_dag_owner():
    from dataclasses import replace

    source_path, bundle, dag, source_choice = _native_choice_bundle(
        "#if FEATURE\nleft\n#else\nright\n#endif\n")
    tokens_by_spelling = {token.spelling: token for token in _tokens(dag.items)}
    native_choice = _native_choice(source_choice, tuple(
        _native_name_node(tokens_by_spelling[spelling], bundle, source_path)
        for spelling in ("left", "right")))
    ambiguous_dag = replace(dag, items=(*dag.items, source_choice))
    arena = GuardArena.from_snapshot(bundle.guard_domain)

    with pytest.raises(ValueError, match="no unique exact SourceTokenDAG choice owner"):
        _native_syntax_values(
            (native_choice,), ambiguous_dag, arena.true(), arena)


def test_sourceprogram_registry_covers_every_parser_ast_dataclass_field():
    discovered = {
        name: tuple(field.name for field in fields(value))
        for name, value in vars(ast_nodes).items()
        if isinstance(value, type) and is_dataclass(value)
        and value.__module__ == ast_nodes.__name__
    }
    registered = {
        syntax_class.value: field_names
        for syntax_class, field_names in SOURCE_AST_FIELD_REGISTRY.items()
    }

    assert registered == discovered
    assert {syntax_class.value for syntax_class in SourceSyntaxClass
            if syntax_class not in (SourceSyntaxClass.GENERIC,
                                   SourceSyntaxClass.MEMBERARRAYREF,
                                   SourceSyntaxClass.DATAREPEATCOUNT,
                                   SourceSyntaxClass.EQUIVALENCE,
                                   SourceSyntaxClass.POINTERSTMT)} == set(discovered)
    assert SOURCE_PROGRAM_NODE_FIELD_REGISTRY[
        SourceSyntaxClass.DATAREPEATCOUNT] == ("count_name", "value")
    assert SOURCE_PROGRAM_NODE_FIELD_REGISTRY[
        SourceSyntaxClass.EQUIVALENCE] == ("groups",)
    assert SOURCE_PROGRAM_NODE_FIELD_REGISTRY[
        SourceSyntaxClass.POINTERSTMT] == ("pairs",)


def test_sourceprogram_preserves_root_choice_and_strict_round_trip():
    program = _parse_source(
        "#if FEATURE\nprogram left\nend program left\n#else\n"
        "program right\nend program right\n#endif\n",
        "/src/root.f90",
    )

    root_items = program.files[0].root_items
    assert len(root_items) == 1
    assert isinstance(root_items[0], SourceChoice)
    assert all(isinstance(root, SourceChild) for alt in root_items[0].alternatives for root in alt.items)
    restored = source_program_from_data(source_program_to_data(program))
    assert restored == program
    assert len(restored.nodes) == 2


def test_sourceprogram_keeps_repeated_include_origin_identity():
    program = _parse_source(
        '#include "unit.inc"\n#include "unit.inc"\n',
        "/src/root.F90",
        include_text={"unit.inc": "program repeated\nend program repeated\n"},
    )

    roots = next(source_file.root_items for source_file in program.files
                 if source_file.file_id.key == ("/src/unit.inc",))
    assert not next(source_file.root_items for source_file in program.files
                    if source_file.file_id.key == ("/src/root.F90",))
    assert len(roots) == 2
    root_nodes = [next(node for node in program.nodes if node.node_id == root.node_id)
                  for root in roots if isinstance(root, SourceChild)]
    assert len(root_nodes) == 2
    assert root_nodes[0].origin.file_id == root_nodes[1].origin.file_id
    assert root_nodes[0].origin.source_span == root_nodes[1].origin.source_span
    assert root_nodes[0].origin.expansion_id != root_nodes[1].origin.expansion_id
    assert root_nodes[0].node_id != root_nodes[1].node_id


def test_sourceprogram_repeated_include_literal_kind_slices_keep_expansion_identity():
    from alforce.hir.source_model import SourceLiteralKindSyntax

    program = _parse_source(
        'program p\n#include "literal.inc"\n#include "literal.inc"\n'
        'end program p\n',
        "/src/repeated-kind.F90",
        include_text={"literal.inc": "integer :: x=2_wp\n"},
    )
    kinds = [field.items[0] for node in program.nodes
             if node.syntax_class is SourceSyntaxClass.LITERAL
             for field in node.fields if field.field_key == ("kind_syntax",)
             and field.items and isinstance(field.items[0], SourceLiteralKindSyntax)]
    assert len(kinds) == 2
    first, second = kinds
    assert first.spelling == second.spelling == "_wp"
    first_token = first.source_slices[0].token
    second_token = second.source_slices[0].token
    assert first_token.spelling == second_token.spelling == "_wp"
    assert first_token.origin.file_id == second_token.origin.file_id
    assert first_token.origin.source_span == second_token.origin.source_span
    assert first_token is not second_token
    assert first_token.origin.expansion_id != second_token.origin.expansion_id
    assert source_program_from_data(source_program_to_data(program)) == program


def test_sourceprogram_cross_file_choice_is_owned_by_conditional_source_file():
    program = _parse_source(
        '#if FEATURE\n#include "left.inc"\n#else\n#include "right.inc"\n#endif\n',
        "/src/root.F90",
        include_text={
            "left.inc": "program left\nend program left\n",
            "right.inc": "program right\nend program right\n",
        },
    )
    root_file = next(source_file for source_file in program.files
                     if source_file.file_id.key == ("/src/root.F90",))
    assert len(root_file.root_items) == 1
    assert isinstance(root_file.root_items[0], SourceChoice)
    assert all(source_file.root_items == () for source_file in program.files
               if source_file.file_id != root_file.file_id)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_sourceprogram_codec_rejects_root_moved_to_wrong_file():
    from dataclasses import replace

    program = _parse_source(
        '#include "unit.inc"\n', "/src/root.F90",
        include_text={"unit.inc": "program included\nend program included\n"},
    )
    main_index = next(index for index, source_file in enumerate(program.files)
                      if source_file.file_id.key == ("/src/root.F90",))
    include_index = next(index for index, source_file in enumerate(program.files)
                         if source_file.file_id.key == ("/src/unit.inc",))
    files = list(program.files)
    main_file = files[main_index]
    include_file = files[include_index]
    files[main_index] = replace(main_file, root_items=include_file.root_items)
    files[include_index] = replace(include_file, root_items=())
    tampered = replace(program, files=tuple(files))

    with pytest.raises(ValueError, match="wrong source-file owner"):
        source_program_from_data(source_program_to_data(tampered))


def test_sourceprogram_rejects_unregistered_ast_dictionary_fields():
    from alforce.hir.source_program_builder import _syntax_fields

    with pytest.raises(ValueError, match="fields differ from registry"):
        _syntax_fields({"__type__": "Identifier", "line": 1, "surprise": "name"},
                       SourceSyntaxClass.IDENTIFIER)


def test_sourceprogram_codec_rejects_unregistered_record_fields():
    encoded = source_program_to_data(_parse_source(
        "program p\nend program p\n", "/src/closed.f90"))
    field_record = encoded["nodes"][0]["fields"][0]
    field_record["extra"] = "unregistered"

    with pytest.raises(ValueError, match="malformed SourceField"):
        source_program_from_data(encoded)


def test_registered_parser_dynamic_syntax_fields_are_preserved():
    program = _parse_source(
        "program p\nwrite(*,unknown=1) 2\ndo i=1,2\ncycle outer\n"
        "enddo\nend program p\n",
        "/src/dynamic-fields.f90",
    )
    by_class = {node.syntax_class: node for node in program.nodes}
    io_statement = by_class[SourceSyntaxClass.IOSTATEMENT]
    dynamic_specifiers = next(field for field in io_statement.fields
                              if field.field_key == ("dynamic_specifiers",))
    assert isinstance(dynamic_specifiers.items[0], SourceMappingValue)
    ast_node = by_class[SourceSyntaxClass.ASTNODE]
    loop_name = next(field for field in ast_node.fields
                     if field.field_key == ("loop_name",))
    assert isinstance(loop_name.items[0], SourceScalarValue)
    assert loop_name.items[0].value == "outer"
    assert set(SOURCE_AST_DYNAMIC_FIELD_REGISTRY) == {
        SourceSyntaxClass.ASTNODE, SourceSyntaxClass.IOSTATEMENT,
        SourceSyntaxClass.LITERAL, SourceSyntaxClass.BINARYOP,
        SourceSyntaxClass.MEMBERACCESS,
    }


def test_astnode_serialization_type_marker_must_match_node_type():
    node = ast_nodes.ASTNode(node_type=ast_nodes.NodeType.PAUSE)
    node.__dict__["__type__"] = "STOP"

    with pytest.raises(ValueError, match="disagrees with node_type"):
        _syntax_fields(node, SourceSyntaxClass.ASTNODE)


def test_sourceprogram_projects_unit_specification_and_execution_in_source_order():
    program = _parse_source(
        "program phases\ninteger :: value\nvalue = 1\ncontains\n"
        "subroutine inner()\nend subroutine inner\nend program phases\n",
        "/src/phases.f90",
    )
    root = program.files[0].root_items[0]
    unit = next(node for node in program.nodes if node.node_id == root.node_id)
    body_field = next(field for field in unit.fields if field.field_key == ("body",))
    body = body_field.items[0]
    assert isinstance(body, SourceUnitBodySyntax)
    assert len(body.specification_items) == 1
    assert len(body.execution_items) == 1
    assert len(body.contained_units) == 1
    assert [item.phase.value for item in body.source_order] == [
        "specification", "execution", "contained_unit",
    ]
    child_classes = {node.node_id: node.syntax_class for node in program.nodes}
    assert child_classes[body.specification_items[0].node_id] is SourceSyntaxClass.DECLARATION
    assert child_classes[body.execution_items[0].node_id] is SourceSyntaxClass.ASSIGNMENT


def test_call_actual_projection_owns_keyword_and_percent_value_syntax():
    program = _parse_source(
        "program actuals\ncall worker(first, Key=second, third=%VAL(fourth))\n"
        "result = factory(input, Name=other)\n"
        "end program actuals\n",
        "/src/actuals.f90",
    )
    call_node = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.CALL)
    actual_field = next(field for field in call_node.fields
                        if field.field_key == ("actuals",))
    actuals = actual_field.items[0].items
    assert len(actuals) == 3
    assert all(isinstance(actual, SourceActual) for actual in actuals)
    assert [actual.source_ordinal for actual in actuals] == [0, 1, 2]
    assert isinstance(actuals[0].value, ExpressionActual)
    assert isinstance(actuals[0].keyword, NoActualKeyword)
    assert isinstance(actuals[1].keyword, ActualKeywordToken)
    assert actuals[1].keyword.spelling == "Key"
    assert isinstance(actuals[1].value, ExpressionActual)
    assert isinstance(actuals[2].value, PercentValueActual)
    assert actuals[2].value.expression_node != actuals[2].actual_id
    assert actuals[2].actual_id.origin == actuals[2].value.introducer_origin
    assert isinstance(actuals[2].keyword, ActualKeywordToken)
    assert actuals[2].keyword.spelling == "third"
    by_id = {node.node_id: node for node in program.nodes}
    def identifier_name(actual: SourceActual) -> str:
        expression = by_id[actual.value.expression_node]
        name_field = next(field for field in expression.fields
                          if field.field_key == ("name",))
        return name_field.items[0].spelling
    assert [identifier_name(actual) for actual in actuals] == [
        "first", "second", "fourth",
    ]
    assert not {"args", "keyword_args", "paren_args", "by_val_args"} & {
        field.field_key[0] for field in call_node.fields
    }
    function_call = next(node for node in program.nodes
                         if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL)
    function_actual_field = next(field for field in function_call.fields
                                 if field.field_key == ("actuals",))
    function_actuals = function_actual_field.items[0].items
    assert len(function_actuals) == 2
    assert isinstance(function_actuals[1].keyword, ActualKeywordToken)
    assert function_actuals[1].keyword.spelling == "Name"
    assert not {"args", "keyword_args", "paren_args"} & {
        field.field_key[0] for field in function_call.fields
    }
    restored = source_program_from_data(source_program_to_data(program))
    assert restored == program


def test_keyword_actual_before_unary_value_keeps_its_source_keyword():
    program = _parse_source(
        "program unary_keyword\n"
        "call worker(boundary=-0.5)\n"
        "print *, 'PASS'\n"
        "contains\n"
        "subroutine worker(boundary)\n"
        "real :: boundary\n"
        "end subroutine worker\n"
        "end program unary_keyword\n",
        "/src/unary-keyword-actual.f90",
    )
    call_node = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.CALL)
    actual_field = next(field for field in call_node.fields
                        if field.field_key == ("actuals",))
    actual = actual_field.items[0].items[0]

    assert isinstance(actual, SourceActual)
    assert isinstance(actual.keyword, ActualKeywordToken)
    assert actual.keyword.spelling.casefold() == "boundary"


def test_nested_keyword_actual_before_array_constructor_keeps_source_keyword():
    program = _parse_source(
        "program nested_keyword\n"
        "type bar\n"
        "integer :: limit(1)\n"
        "end type bar\n"
        "type(bar) :: value\n"
        "data value / bar(reshape(source=[10],shape=[1])) /\n"
        "print *, 'PASS'\n"
        "end program nested_keyword\n",
        "/src/nested-keyword-array-actual.f90",
    )
    reshape = next(node for node in program.nodes
                   if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL
                   and next((field.items[0].value for field in node.fields
                             if field.field_key == ("name",)
                             and field.items), "").casefold() == "reshape")
    actual_field = next(field for field in reshape.fields
                        if field.field_key == ("actuals",))
    actuals = actual_field.items[0].items

    assert [actual.keyword.spelling.casefold() for actual in actuals
            if isinstance(actual, SourceActual)
            and isinstance(actual.keyword, ActualKeywordToken)] == [
                "source", "shape",
            ]


def test_step3_publishes_typed_source_program_for_guarded_default_input(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded.f90"
    source_path.write_text(
        "#if FEATURE\nprogram left\nend program left\n#else\n"
        "program right\nend program right\n#endif\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "guarded", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc_file)

    assert result["status"] == "ok"
    assert result["errors"] == []
    assert result["units"] == []
    assert "source_model_required" not in result
    assert result["source_program"]["record"] == "SourceProgram"
    decoded = source_program_from_data(result["source_program"])
    assert isinstance(decoded.files[0].root_items[0], SourceChoice)


def test_step3_native_expression_slots_link_exact_kind_syntax_and_shell_refs(tmp_path):
    from copy import deepcopy
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import (
        _parse_file_worker, validate_source_syntax_references, freeze_data,
    )

    source_path = tmp_path / "native-kind.F90"
    source_path.write_text(
        "program p\ninteger, parameter :: wp=8, x=2_wp\nend program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "native-kind", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    literal = next(node for node in program.nodes
                   if node.syntax_class is SourceSyntaxClass.LITERAL
                   and any(field.field_key == ("kind_syntax",)
                           and isinstance(field.items[0], SourceLiteralKindSyntax)
                           and field.items[0].spelling == "_wp"
                           for field in node.fields))
    kind = next(field.items[0] for field in literal.fields
                if field.field_key == ("kind_syntax",))
    assert isinstance(kind, SourceLiteralKindSyntax)
    assert kind.form is SourceLiteralKindForm.NAMED
    assert kind.spelling == "_wp"
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in kind.source_slices) == (("_wp", 0, 1), ("_wp", 1, 3))

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    records = list(walk(result["units"]))
    node_refs = [record for record in records
                 if record.get("record") == "SourceProgramNodeRef"]
    assert node_refs
    assert all(record["source"] == result["source_program"]["source_id"]["key"]
               for record in node_refs)
    assert not any(record.get("__type__") == "SyntaxChoice" for record in records)


    def native_ref_paths(value, path=()):
        if isinstance(value, list):
            for index, child in enumerate(value):
                yield from native_ref_paths(child, (*path, index))
        elif isinstance(value, dict):
            if value.get("record") == "SourceProgramNodeRef":
                yield path, freeze_data(value["node_id"])
            else:
                for key, child in value.items():
                    yield from native_ref_paths(child, (*path, key))

    expected_native_refs = dict(native_ref_paths(result["units"]))
    validate_source_syntax_references(
        result["units"], result["source_program"], expected_native_refs)

    malformed = deepcopy(result["units"])
    bad_ref = next(record for record in walk(malformed)
                   if record.get("record") == "SourceProgramNodeRef")
    bad_ref["node_id"]["structural_path"] = ["retargeted"]
    with pytest.raises(ValueError, match="unknown NodeID"):
        validate_source_syntax_references(
            malformed, result["source_program"], expected_native_refs)

    other_node = next(node["node_id"] for node in result["source_program"]["nodes"]
                      if freeze_data(node["node_id"]) not in expected_native_refs.values())
    retargeted_existing = deepcopy(result["units"])
    next(record for record in walk(retargeted_existing)
         if record.get("record") == "SourceProgramNodeRef")["node_id"] = other_node
    with pytest.raises(ValueError, match="not attached to its exact native expression field"):
        validate_source_syntax_references(
            retargeted_existing, result["source_program"], expected_native_refs)

    misplaced = deepcopy(result["units"])
    declaration_value = next(record for record in walk(misplaced)
                             if record.get("__type__") == "VariableInfo"
                             and isinstance(record.get("initial_value"), dict)
                             and record["initial_value"].get("record")
                             == "SourceProgramNodeRef")
    declaration_value["name"], declaration_value["initial_value"] = (
        declaration_value["initial_value"], declaration_value["name"])
    with pytest.raises(ValueError, match="not attached to its exact native expression field"):
        validate_source_syntax_references(
            misplaced, result["source_program"], expected_native_refs)

    unknown_record = deepcopy(result["units"])
    next(record for record in walk(unknown_record)
         if record.get("record") == "SourceProgramNodeRef")["record"] = "SourceProgramMysteryRef"
    with pytest.raises(ValueError, match="unknown source syntax reference"):
        validate_source_syntax_references(
            unknown_record, result["source_program"], expected_native_refs)

    foreign_scope = deepcopy(result["units"])
    next(record for record in walk(foreign_scope)
         if record.get("record") == "SourceProgramNodeRef")["source"] = ["foreign"]
    with pytest.raises(ValueError, match="outside its SourceProgram"):
        validate_source_syntax_references(
            foreign_scope, result["source_program"], expected_native_refs)


def test_inquire_size_component_expression_has_exact_io_source_owner(tmp_path):
    from alforce.hir.source_event_builder import source_token_dag_from_data
    from alforce.steps.step2_preproc import _build_preproc_file_record

    source_path = tmp_path / "inquire-size-component.f90"
    source_path.write_text(
        "program p\n"
        "  type box\n"
        "    integer :: filesize\n"
        "  end type box\n"
        "  type(box) :: x\n"
        "  inquire(unit=1, size=x%filesize)\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "inquire-size-component", "path": str(source_path), "flags": {}},
        [], "gfortran")
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    syntax = parse_token_dag(
        dag, source_path=str(source_path), free_format=True)

    def walk(value):
        if is_dataclass(value):
            yield value
            for field in fields(value):
                yield from walk(getattr(value, field.name))
        elif isinstance(value, (list, tuple)):
            for child in value:
                yield from walk(child)

    io = next(node for node in walk(syntax.items)
              if type(node).__name__ == "IoStatement")
    slots = [slot for slot in syntax.native_expression_slots
             if slot.slot.owner is io and slot.slot.field_key == "size_var"]

    assert len(slots) == 1
    assert type(slots[0].slot.projected).__name__ == "MemberAccess"

    from alforce.steps.step3_parse import _parse_file_worker
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert any(node.syntax_class is SourceSyntaxClass.MEMBERACCESS
               for node in program.nodes)


def test_step3_read_component_substring_is_one_internal_file_designator(tmp_path):
    from alforce.lexer.lexer import tokenize
    from alforce.parser.parser import FortranParser
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source = (
        "program p\n"
        "type :: t\n"
        "character :: a\n"
        "end type\n"
        "type(t) :: d\n"
        "integer :: x\n"
        "read(d%a(1:4),'(i4)') x\n"
        "end program p\n"
    )
    source_path = tmp_path / "read-component-substring.f90"
    source_path.write_text(source, encoding="utf-8")

    parser = FortranParser(
        tokenize(source, source_file=str(source_path), free_format=True),
        str(source_path),
    )
    ast = parser.parse()
    assert parser.errors == []
    body = ast[0].body
    io = next(node for node in body if type(node).__name__ == "IoStatement")

    assert io.unit is None
    assert io.fmt == "'(i4)'"
    assert io.fmt_label == 0
    assert len(body) == 4
    assert [item.name for item in io.io_list] == ["x"]
    assert isinstance(io.internal_file, dict)
    assert io.internal_file.get("__type__") == "MemberArrayRef"
    assert io.internal_file.get("member") == "a"

    preproc = _build_preproc_file_record(
        {"id": "read-component-substring", "path": str(source_path),
         "flags": {}}, [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert any(node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF
               for node in program.nodes)


def test_derived_fortran_type_shape_does_not_duplicate_source_dimension():
    source = (
        "program array_shape_expression_source\n"
        "integer, parameter :: n = 2\n"
        "integer :: values(n + 1)\n"
        "values = 0\n"
        "values(3) = 7\n"
        "print *, size(values), values(3)\n"
        "end program array_shape_expression_source\n"
    )

    program = _parse_source(source, "/src/array-shape-expression.f90")

    assert not any(node.syntax_class is SourceSyntaxClass.FORTRANTYPE
                   for node in program.nodes)
    binary_expressions = [node for node in program.nodes
                          if node.syntax_class is SourceSyntaxClass.BINARYOP]
    assert len(binary_expressions) == 1
    declarations = [node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.DECLARATION]
    assert len(declarations) == 2
    derived_type_views = [node for node in program.nodes
                          if node.syntax_class in (
                              SourceSyntaxClass.DECLARATION,
                              SourceSyntaxClass.VARIABLEINFO)]
    assert all(any(field.field_key == ("fortran_type",)
                   and len(field.items) == 1
                   and isinstance(field.items[0], NoSourceValue)
                   for field in node.fields)
               for node in derived_type_views)


def test_scalar_case_value_shares_its_single_source_child():
    source = (
        "program p\n"
        "integer :: x\n"
        "x = 7\n"
        "select case (x)\n"
        "case (7)\n"
        "print *, 'matched'\n"
        "end select\n"
        "end program p\n"
    )

    program = _parse_source(source, "/src/scalar-case-value.f90")
    select_case = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.SELECTCASE)
    cases = next(field.items[0] for field in select_case.fields
                 if field.field_key == ("cases",))
    assert isinstance(cases, SourceSequenceValue)
    case_tuple = cases.items[0]
    assert isinstance(case_tuple, SourceSequenceValue)
    selector = case_tuple.items[0]
    assert isinstance(selector, SourceMappingValue)
    bounds = {entry.key: entry.value for entry in selector.entries}
    assert set(bounds) == {"low", "high"}
    assert isinstance(bounds["low"], SourceChild)
    assert bounds["low"] == bounds["high"]
    assert sum(node.syntax_class is SourceSyntaxClass.LITERAL
               and any(field.field_key == ("value",)
                       and field.items == (SourceScalarValue(7),)
                       for field in node.fields)
               for node in program.nodes) == 2


def test_step3_native_type_selector_keeps_exact_source_and_owner_field_ref(tmp_path):
    from copy import deepcopy
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker, validate_source_syntax_references, freeze_data

    source_path = tmp_path / "type-selector.F90"
    source_path.write_text(
        "program p\ninteger(kind=8) :: x\nend program p\n", encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "type-selector", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    declaration = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION
                       and any(field.field_key == ("kind_selector",)
                               for field in node.fields))
    selector = next(field.items[0] for field in declaration.fields
                    if field.field_key == ("kind_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.TYPE_KIND
    assert tuple(part.token.spelling for part in selector.source_slices) == (
        "(", "kind", "=", ")")
    assert isinstance(selector.expression, SourceChild)
    assert selector.source_guard == declaration.source_guard

    def walk(value, path=()):
        if isinstance(value, dict):
            if value.get("record") in (
                    "SourceProgramFieldRef", "SourceProgramNodeRef"):
                yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    shell_field_refs = list(walk(result["units"]))
    assert len(shell_field_refs) == 1
    field_path, reference = shell_field_refs[0]
    expected = {field_path: (freeze_data(reference["node_id"]),
                             freeze_data(reference["field_key"]))}
    validate_source_syntax_references(
        result["units"], result["source_program"], {}, expected)

    misplaced = deepcopy(result["units"])
    declaration_shell = next(item for item in walk(misplaced)
                             if item[1].get("record") == "SourceProgramFieldRef")[0]
    # Rebuild the reference under a different Declaration field.
    path = list(declaration_shell)
    assert path[-1] == "kind_expr"
    path[-1] = "kind"
    target = misplaced
    for component in path[:-1]:
        target = target[component]
    target[path[-1]] = target.pop("kind_expr")
    with pytest.raises(ValueError, match="not attached to its exact selector owner"):
        validate_source_syntax_references(
            misplaced, result["source_program"], {}, expected)


def test_character_length_inquiry_actuals_keep_selector_source_tokens():
    program = _parse_source(
        "subroutine p(c)\n"
        "character(*) :: c\n"
        "character(len=len(c)) :: x\n"
        "end subroutine p\n",
        "/src/selector-length-inquiry.f90",
    )
    declaration = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION
                       and any(field.field_key == ("length_selector",)
                               for field in node.fields)
                       and any("LEN" in tuple(
                           part.token.spelling.upper()
                           for part in field.items[0].source_slices)
                           for field in node.fields
                           if field.field_key == ("length_selector",)))
    selector = next(field.items[0] for field in declaration.fields
                    if field.field_key == ("length_selector",))

    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
    assert tuple(part.token.spelling.upper() for part in selector.source_slices) == (
        "(", "LEN", "=", "LEN", "(", "C", ")", ")")
    assert isinstance(selector.expression, SourceSequenceValue)
    assert isinstance(selector.expression.items[0], SourceChild)
    assert selector.source_guard == declaration.source_guard


def test_step3_guarded_type_selector_keeps_all_choice_arms_and_source_tokens(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded-type-selector.F90"
    source_path.write_text(
        "#if A\n#define V 4\n#else\n#define V 8\n#endif\n"
        "program p\nreal(kind=V) :: x\nend program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "guarded-type-selector", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    declaration = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION
                       and any(field.field_key == ("kind_selector",)
                               for field in node.fields))
    selector = next(field.items[0] for field in declaration.fields
                    if field.field_key == ("kind_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert isinstance(selector.expression, SourceChoice)
    assert len(selector.expression.alternatives) == 2
    assert len({arm.arm_id for arm in selector.expression.alternatives}) == 2
    assert all(arm.items and isinstance(arm.items[0], SourceChild)
               for arm in selector.expression.alternatives)
    assert all(arm.guard != selector.source_guard
               for arm in selector.expression.alternatives)

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    shell = list(walk(result["units"]))
    assert sum(item.get("record") == "SourceProgramFieldRef" for item in shell) == 1
    assert not any(item.get("__type__") == "SyntaxChoice" for item in shell)

    from dataclasses import replace
    from alforce.hir.semantic_values import NodeID
    from alforce.hir.source_model import (
        SourceTokenSlice,
    )
    from alforce.hir.source_program_builder import validate_source_program
    foreign_bundle = build_source_event_bundle(
        "program q\ninteger :: y\nend\n", str(tmp_path / "foreign.F90"),
        lambda _name, _path: None, lambda _path: "")
    foreign_token = next(_tokens(token_dag_from_source_bundle(foreign_bundle).items))
    declaration_index = program.nodes.index(declaration)

    def with_selector(updated_selector):
        updated_nodes = list(program.nodes)
        node = updated_nodes[declaration_index]
        updated_fields = tuple(
            replace(field, items=(updated_selector,))
            if field.field_key == ("kind_selector",) else field
            for field in node.fields)
        updated_nodes[declaration_index] = replace(node, fields=updated_fields)
        return replace(program, nodes=tuple(updated_nodes))

    unknown_child = replace(
        selector,
        expression=SourceChild(NodeID(
            selector.source_slices[0].token.origin, ("missing-selector-child",))))
    with pytest.raises(ValueError, match="missing node"):
        validate_source_program(with_selector(unknown_child), program.guard_domain)

    foreign_slice = replace(
        selector,
        source_slices=(SourceTokenSlice(
            foreign_token, 0, len(foreign_token.spelling)), *selector.source_slices[1:]))
    with pytest.raises(ValueError, match="independent source provenance"):
        validate_source_program(with_selector(foreign_slice), program.guard_domain)

    wrong_choice = replace(
        selector.expression,
        source_guard=selector.expression.alternatives[0].guard)
    wrong_nested_guard = replace(selector, expression=wrong_choice)
    with pytest.raises(ValueError, match="source guard differs"):
        validate_source_program(with_selector(wrong_nested_guard), program.guard_domain)


def test_step3_split_kind_selector_equals_choice_preserves_exact_arms(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "split-kind-selector.F90"
    source_path.write_text(
        "program p\nreal(kind &\n#if A\n= &\n#else\n= &\n#endif\n"
        "8) :: x\nend program p\n", encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "split-kind-selector", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    declaration = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION
                       and any(field.field_key == ("kind_selector",)
                               for field in node.fields))
    selector = next(field.items[0] for field in declaration.fields
                    if field.field_key == ("kind_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert isinstance(selector.syntax, SourceSequenceValue)
    choice = next(item for item in selector.syntax.items
                  if isinstance(item, SourceFieldValueChoice))
    assert len(choice.alternatives) == 2
    assert tuple(arm.source_tokens[0].spelling for arm in choice.alternatives) == (
        "=", "=")
    assert choice.alternatives[0].arm_id != choice.alternatives[1].arm_id
    assert all(arm.guard != selector.source_guard for arm in choice.alternatives)
    assert tuple(item.spelling for item in selector.source_slices) == (
        "(", "kind", "=", "=", ")")
    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)
    assert any(record.get("record") == "SourceProgramFieldRef"
               for record in walk(result["units"]))


def test_step3_interface_type_selectors_use_exact_procedure_token_anchors(tmp_path):
    from copy import deepcopy
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import (
        _parse_file_worker, validate_source_syntax_references, freeze_data,
    )

    source_path = tmp_path / "interface-type-selectors.F90"
    source_path.write_text(
        "program p\ninterface\nreal(kind=8) function f(x)\n"
        "integer :: x\nend function f\n"
        "real(kind=4) function g(x)\ninteger :: x\nend function g\n"
        "end interface\nend program p\n", encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "interface-type-selectors", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok"

    program = source_program_from_data(result["source_program"])
    interface = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.INTERFACEBLOCK
                     and any(field.field_key == ("proc_return_kind_selectors",)
                             for field in node.fields))
    sites = next(field.items[0] for field in interface.fields
                 if field.field_key == ("proc_return_kind_selectors",))
    assert isinstance(sites, SourceSequenceValue)
    assert len(sites.items) == 2
    assert all(isinstance(site, SourceTypeSelectorSiteSyntax)
               for site in sites.items)
    site_anchors = [site.site_anchor for site in sites.items]
    assert len({tuple((part.token.origin, part.start, part.end)
                      for part in anchor.source_slices)
                for anchor in site_anchors}) == 2

    def refs(value, path=()):
        if isinstance(value, dict):
            if value.get("record") == "SourceProgramTypeSelectorSiteRef":
                yield path, value
            for key, child in value.items():
                yield from refs(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from refs(child, (*path, index))

    refs_by_path = list(refs(result["units"]))
    assert len(refs_by_path) == 2
    expected = {
        path: (freeze_data(ref["node_id"]), freeze_data(ref["field_key"]),
               freeze_data(ref["site_anchor"]))
        for path, ref in refs_by_path
    }
    validate_source_syntax_references(
        result["units"], result["source_program"], {}, {}, expected)

    retargeted = deepcopy(result["units"])
    bad_refs = [ref for _path, ref in refs(retargeted)]
    bad_refs[0]["site_anchor"], bad_refs[1]["site_anchor"] = (
        bad_refs[1]["site_anchor"], bad_refs[0]["site_anchor"])
    with pytest.raises(ValueError, match="wrong owner anchor"):
        validate_source_syntax_references(
            retargeted, result["source_program"], {}, {}, expected)

    same_spelling_other_token = deepcopy(result["units"])
    same_spelling_refs = [ref for _path, ref in refs(same_spelling_other_token)]
    assert same_spelling_refs[0]["site_anchor"]["spelling"] == "f"
    same_spelling_refs[0]["site_anchor"]["source_slices"][0]["token"]\
        ["origin"]["source_span"]["start_line"] = 5
    with pytest.raises(ValueError, match="site anchor is absent"):
        validate_source_syntax_references(
            same_spelling_other_token, result["source_program"], {}, {}, expected)

    wrong_field = deepcopy(result["units"])
    next(ref for _path, ref in refs(wrong_field))["field_key"] = ["return_kind_selector"]
    with pytest.raises(ValueError, match="invalid schema"):
        validate_source_syntax_references(
            wrong_field, result["source_program"], {}, {}, expected)


def test_step3_interface_accepts_prefix_before_keyword_procedure_name(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "interface-keyword-name.f90"
    source_path.write_text(
        "program p\n"
        "interface\n"
        "pure function double(string)\n"
        "character(*) :: string\n"
        "character(len=len(string)*2) :: double\n"
        "end function double\n"
        "end interface\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "interface-keyword-name", "path": str(source_path),
         "flags": {}}, [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    interface = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.INTERFACEBLOCK)
    procedures = next(field for field in interface.fields
                      if field.field_key == ("procedures",))
    assert procedures.items == (SourceScalarValue("DOUBLE"),)


def test_step3_function_return_kind_selector_is_owner_bound(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "function-return-kind.F90"
    source_path.write_text(
        "real(kind=8) function f(x)\ninteger :: x\nf=x\nend function f\n",
        encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "function-return-kind", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    function = next(node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.FUNCTION
                    and any(field.field_key == ("return_kind_selector",)
                            for field in node.fields))
    selector = next(field.items[0] for field in function.fields
                    if field.field_key == ("return_kind_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.TYPE_KIND
    assert selector.source_guard == function.source_guard
    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)
    field_refs = [record for unit in result["units"] for record in walk(unit)
                  if record.get("record") == "SourceProgramFieldRef"]
    assert len(field_refs) == 1
    assert field_refs[0]["field_key"] == ["return_kind_selector"]


def test_step3_character_length_selectors_keep_exact_owner_refs(tmp_path):
    from copy import deepcopy
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker, validate_source_syntax_references, freeze_data

    source_path = tmp_path / "character-length-selector.F90"
    source_path.write_text(
        "program p\ncharacter(len=8) :: x\nend program p\n"
        "character(len=4) function f()\nf='abcd'\nend function f\n",
        encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "character-length-selector", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")

    program = source_program_from_data(result["source_program"])
    selector_nodes = [node for node in program.nodes
                      if any(field.field_key in (
                          ("length_selector",), ("return_length_selector",))
                             for field in node.fields)]
    declaration = next(node for node in selector_nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION)
    function = next(node for node in selector_nodes
                    if node.syntax_class is SourceSyntaxClass.FUNCTION)
    for node, field_key in ((declaration, ("length_selector",)),
                            (function, ("return_length_selector",))):
        selector = next(field.items[0] for field in node.fields
                        if field.field_key == field_key)
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
        assert selector.source_guard == node.source_guard
        assert tuple(part.token.spelling for part in selector.source_slices) == (
            "(", "len", "=", ")")

    def walk(value, path=()):
        if isinstance(value, dict):
            if value.get("record") in (
                    "SourceProgramFieldRef", "SourceProgramNodeRef"):
                yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    references = list(walk(result["units"]))
    field_references = [(path, reference) for path, reference in references
                        if reference["record"] == "SourceProgramFieldRef"]
    node_references = [(path, reference) for path, reference in references
                       if reference["record"] == "SourceProgramNodeRef"]
    assert len(field_references) == 2
    expected_fields = {path: (freeze_data(reference["node_id"]),
                              freeze_data(reference["field_key"]))
                       for path, reference in field_references}
    expected_nodes = {path: freeze_data(reference["node_id"])
                      for path, reference in node_references}
    validate_source_syntax_references(
        result["units"], result["source_program"], expected_nodes, expected_fields)
    assert {tuple(reference["field_key"]) for _path, reference in field_references} == {
        ("length_selector",), ("return_length_selector",)}
    return_length_path, _return_length_ref = next(
        (path, reference) for path, reference in field_references
        if reference["field_key"] == ["return_length_selector"])
    wrong_owner_field = deepcopy(result["units"])
    target = wrong_owner_field
    for component in return_length_path[:-1]:
        target = target[component]
    target[return_length_path[-1]]["field_key"] = ["name"]
    with pytest.raises(ValueError, match="exact selector owner"):
        validate_source_syntax_references(
            wrong_owner_field, result["source_program"], expected_nodes,
            expected_fields)


def test_step3_type_component_selector_is_owned_by_type_member(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "type-component-selector.f90"
    source_path.write_text(
        "module m\n"
        "type :: t\n"
        "character(len=10) :: x\n"
        "end type t\n"
        "end module m\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "type-component-selector", "path": str(source_path),
         "flags": {}}, [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    member = next(node for node in program.nodes
                  if node.syntax_class is SourceSyntaxClass.TYPEMEMBER
                  and any(field.field_key == ("length_selector",)
                          for field in node.fields))
    selector = next(field.items[0] for field in member.fields
                    if field.field_key == ("length_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
    assert tuple(part.token.spelling for part in selector.source_slices) == (
        "(", "len", "=", ")")
    assert selector.source_guard == member.source_guard


def test_step3_guarded_character_length_selectors_keep_choice_arms(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded-character-length.F90"
    source_path.write_text(
        "program p\n#if A\ncharacter(len=8) :: x\n#else\n"
        "character(len=4) :: x\n#endif\nend program p\n",
        encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "guarded-character-length", "path": str(source_path), "flags": {}},
        [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")

    program = source_program_from_data(result["source_program"])
    declarations = [node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.DECLARATION
                    and any(field.field_key == ("length_selector",)
                            for field in node.fields)]
    assert len(declarations) == 2
    selectors = [next(field.items[0] for field in node.fields
                      if field.field_key == ("length_selector",))
                 for node in declarations]
    assert all(isinstance(selector, SourceTypeSelectorSyntax)
               for selector in selectors)
    assert all(selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
               and selector.source_guard == declaration.source_guard
               and tuple(part.token.spelling for part in selector.source_slices)
               == ("(", "len", "=", ")")
               for declaration, selector in zip(declarations, selectors, strict=True))
    assert len({selector.source_guard for selector in selectors}) == 2
    assert {selector.source_slices[0].token.origin.source_span.start_line
            for selector in selectors} == {3, 5}

    def source_choices(value):
        found = []
        if isinstance(value, SourceChoice):
            found.append(value)
        if is_dataclass(value):
            for field in fields(value):
                found.extend(source_choices(getattr(value, field.name)))
        elif isinstance(value, (tuple, list)):
            for child in value:
                found.extend(source_choices(child))
        return found

    body_choices = [choice for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.PROGRAM
                    for choice in source_choices(node)]
    matching_choices = [choice for choice in body_choices
                        if {alternative.guard for alternative in choice.alternatives}
                        == {selector.source_guard for selector in selectors}]
    assert len(matching_choices) == 2
    assert all(len(choice.alternatives) == 2 for choice in matching_choices)
    assert all(len(alternative.items) == 1
               and isinstance(alternative.items[0], SourceChild)
               for choice in matching_choices for alternative in choice.alternatives)
    assert ({alternative.arm_id for alternative in matching_choices[0].alternatives}
            == {alternative.arm_id for alternative in matching_choices[1].alternatives})

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    shell_records = list(walk(result["units"]))
    choice_refs = [record for record in shell_records
                   if record.get("record") == "SourceProgramChoiceRef"]
    assert len(choice_refs) == 1
    shell_alternatives = choice_refs[0]["choice_key"]["alternatives"]
    assert len(shell_alternatives) == 2
    source_arm_ids = {
        alternative.arm_id.source_index
        for choice in matching_choices for alternative in choice.alternatives
    }
    assert {alternative["arm_id"]["source_index"]
            for alternative in shell_alternatives} == source_arm_ids
    assert all(alternative["arm_id"]["record"] == "ArmID"
               for alternative in shell_alternatives)
    assert not any(record.get("__type__") == "SyntaxChoice"
                   for record in shell_records)


def test_step3_character_length_expression_choice_keeps_exact_native_arms(tmp_path):
    from alforce.hir.source_model import SourceChoice
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import (
        _parse_file_worker, freeze_data, validate_source_syntax_references,
    )

    source_path = tmp_path / "character-length-expression-choice.F90"
    source_path.write_text(
        "program p\n#if A\n#define N 4\n#else\n#define N 8\n#endif\n"
        "character(len=N+1) :: x\nend program p\n",
        encoding="utf-8")
    preproc = _build_preproc_file_record(
        {"id": "character-length-expression-choice", "path": str(source_path),
         "flags": {}}, [], "gfortran")
    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")

    source_data = result["source_program"]
    program = source_program_from_data(source_data)
    declaration = next(node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.DECLARATION
                       and any(field.field_key == ("length_selector",)
                               for field in node.fields))
    selector = next(field.items[0] for field in declaration.fields
                    if field.field_key == ("length_selector",))
    assert isinstance(selector, SourceTypeSelectorSyntax)
    assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
    assert selector.source_guard == declaration.source_guard
    assert tuple(part.token.spelling for part in selector.source_slices) == (
        "(", "len", "=", ")")
    assert isinstance(selector.expression, SourceSequenceValue)
    assert isinstance(selector.expression.items[0], SourceChoice)
    expression_choice = selector.expression.items[0]
    assert len(expression_choice.alternatives) == 2
    assert len({alternative.arm_id for alternative in expression_choice.alternatives}) == 2
    assert len({alternative.guard for alternative in expression_choice.alternatives}) == 2
    assert expression_choice.source_guard == selector.source_guard
    assert all(alternative.guard != selector.source_guard
               and len(alternative.items) == 1
               and isinstance(alternative.items[0], SourceChild)
               for alternative in expression_choice.alternatives)

    by_id = {node.node_id: node for node in program.nodes}
    branch_values = []
    for alternative in expression_choice.alternatives:
        expression_node = by_id[alternative.items[0].node_id]
        assert expression_node.syntax_class is SourceSyntaxClass.BINARYOP
        assert expression_node.source_guard == alternative.guard
        left = next(field.items[0] for field in expression_node.fields
                    if field.field_key == ("left",))
        right = next(field.items[0] for field in expression_node.fields
                     if field.field_key == ("right",))
        assert isinstance(left, SourceChild) and isinstance(right, SourceChild)
        left_node = by_id[left.node_id]
        right_node = by_id[right.node_id]
        left_value = next(field.items[0].value for field in left_node.fields
                          if field.field_key == ("value",))
        right_value = next(field.items[0].value for field in right_node.fields
                           if field.field_key == ("value",))
        branch_values.append((left_value, right_value))
    assert set(branch_values) == {(4, 1), (8, 1)}

    def source_choices(value):
        found = []
        if isinstance(value, SourceChoice):
            found.append(value)
        if is_dataclass(value):
            for field in fields(value):
                found.extend(source_choices(getattr(value, field.name)))
        elif isinstance(value, (tuple, list)):
            for child in value:
                found.extend(source_choices(child))
        return found

    syntax_choices = source_choices(selector.syntax)
    assert syntax_choices
    assert all({alternative.arm_id for alternative in choice.alternatives}
               == {alternative.arm_id for alternative in expression_choice.alternatives}
               for choice in syntax_choices)

    def walk(value, path=()):
        if isinstance(value, dict):
            if value.get("record") in (
                    "SourceProgramFieldRef", "SourceProgramNodeRef"):
                yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    shell_refs = list(walk(result["units"]))
    field_refs = [(path, reference) for path, reference in shell_refs
                  if reference["record"] == "SourceProgramFieldRef"]
    selector_refs = [(path, reference) for path, reference in field_refs
                     if reference["field_key"] == ["length_selector"]]
    assert len(selector_refs) == 1
    selector_path, selector_ref = selector_refs[0]
    declaration_data = next(node for node in source_data["nodes"]
                             if node["syntax_class"]["value"] == "Declaration"
                             and any(field["field_key"] == ["length_selector"]
                                     for field in node["fields"]))
    assert freeze_data(selector_ref["node_id"]) == freeze_data(
        declaration_data["node_id"])
    expected_fields = {path: (freeze_data(reference["node_id"]),
                              freeze_data(reference["field_key"]))
                       for path, reference in field_refs}
    node_refs = [(path, reference) for path, reference in shell_refs
                 if reference["record"] == "SourceProgramNodeRef"]
    expected_nodes = {path: freeze_data(reference["node_id"])
                      for path, reference in node_refs}
    validate_source_syntax_references(
        result["units"], source_data, expected_nodes, expected_fields)
    assert selector_path[-1] == "length_expr"


@pytest.mark.parametrize(("declaration", "expected_spans"), [
    ("character a*5, b*(7)", (("*", "5"), ("*", "(", ")"))),
    ("character a*(len=5), b*(*)",
     (("*", "(", "len", "=", ")"), ("*", "(", "*", ")"))),
    ("character a*(:)", (("*", "(", ":", ")"),)),
])
def test_step3_variableinfo_length_selector_has_exact_owner_and_shell_ref(
    tmp_path, declaration, expected_spans,
):
    from copy import deepcopy
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import (
        _parse_file_worker, freeze_data, validate_source_syntax_references,
    )

    source_path = tmp_path / "variableinfo-length-selector.F90"
    source_path.write_text(
        f"program p\n{declaration}\nend program p\n", encoding="utf-8")
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "variableinfo-length-selector", "path": str(source_path),
         "flags": {}}, [], "gfortran"))
    assert result["status"] == "ok", result.get("errors")

    source_data = result["source_program"]
    program = source_program_from_data(source_data)
    variable_nodes = [node for node in program.nodes
                      if node.syntax_class is SourceSyntaxClass.VARIABLEINFO
                      and any(field.field_key == ("length_selector",)
                              for field in node.fields)]
    assert len(variable_nodes) == len(expected_spans)
    for node, expected in zip(variable_nodes, expected_spans, strict=True):
        assert next(field.items[0] for field in node.fields
                    if field.field_key == ("char_len",)) == NoSourceValue()
        selector = next(field.items[0] for field in node.fields
                        if field.field_key == ("length_selector",))
        assert isinstance(selector, SourceTypeSelectorSyntax)
        assert selector.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
        assert selector.source_guard == node.source_guard
        assert tuple(part.token.spelling for part in selector.source_slices) == expected

    def walk(value, path=()):
        if isinstance(value, dict):
            if value.get("record") in (
                    "SourceProgramFieldRef", "SourceProgramNodeRef"):
                yield path, value
            for key, child in value.items():
                yield from walk(child, (*path, key))
        elif isinstance(value, list):
            for index, child in enumerate(value):
                yield from walk(child, (*path, index))

    shell_refs = list(walk(result["units"]))
    selector_refs = [(path, reference) for path, reference in shell_refs
                     if reference["record"] == "SourceProgramFieldRef"
                     and reference["field_key"] == ["length_selector"]]
    assert len(selector_refs) == len(variable_nodes)
    source_node_by_id = {
        freeze_data(node["node_id"]): node
        for node in source_data["nodes"]
        if node["syntax_class"]["value"] == "VariableInfo"
        and any(field["field_key"] == ["length_selector"] for field in node["fields"])
    }
    assert {freeze_data(reference["node_id"]) for _path, reference in selector_refs} \
        == set(source_node_by_id)
    for path, reference in selector_refs:
        assert path[-1] == "char_len"
        assert freeze_data(reference["node_id"]) in source_node_by_id

    field_refs = [(path, reference) for path, reference in shell_refs
                  if reference["record"] == "SourceProgramFieldRef"]
    expected_fields = {path: (freeze_data(reference["node_id"]),
                              freeze_data(reference["field_key"]))
                       for path, reference in field_refs}
    node_refs = [(path, reference) for path, reference in shell_refs
                 if reference["record"] == "SourceProgramNodeRef"]
    expected_nodes = {path: freeze_data(reference["node_id"])
                      for path, reference in node_refs}
    validate_source_syntax_references(
        result["units"], source_data, expected_nodes, expected_fields)

    if len(selector_refs) > 1:
        original_path, original_ref = selector_refs[0]
        other_node_id = next(
            freeze_data(reference["node_id"])
            for path, reference in selector_refs[1:]
            if path != original_path)
        wrong_owner = deepcopy(result["units"])
        target = wrong_owner
        for part in original_path[:-1]:
            target = target[part]
        target[original_path[-1]]["node_id"] = other_node_id
        with pytest.raises(ValueError, match="exact selector owner"):
            validate_source_syntax_references(
                wrong_owner, source_data, expected_nodes, expected_fields)

    original_path, _original_ref = selector_refs[0]
    wrong_field = deepcopy(result["units"])
    target = wrong_field
    for part in original_path[:-1]:
        target = target[part]
    target[original_path[-1]]["field_key"] = ["name"]
    with pytest.raises(ValueError, match="exact selector owner"):
        validate_source_syntax_references(
            wrong_field, source_data, expected_nodes, expected_fields)

def test_unit_body_branch_slots_keep_arm_guard_and_exact_literal_source(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import (
        _parse_file_worker, validate_source_syntax_references,
    )
    from alforce.hir.source_event_builder import (
        source_token_dag_from_data,
    )

    source_path = tmp_path / "branch-slots.F90"
    source_path.write_text(
        "program p\n#if FEATURE\nx=2_wp\n#else\nx=3_4\n#endif\nend program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "branch-slots", "path": str(source_path), "flags": {}},
        [], "gfortran")
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    syntax = parse_token_dag(dag, source_path=str(source_path), free_format=True)

    assert len(syntax.native_expression_slots) == 2
    arm_ids = tuple(slot.outer_arm_path[-1].arm_id
                    for slot in syntax.native_expression_slots)
    assert len(set(arm_ids)) == 2
    assert all(slot.slot.active_guard == slot.outer_guard
               for slot in syntax.native_expression_slots)
    assert all(slot.outer_arm_path[-1].guard == slot.outer_guard
               for slot in syntax.native_expression_slots)

    program = build_source_program(
        syntax, dag.source_bundle, dag)
    literal_nodes = [node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.LITERAL]
    kinds = [field.items[0] for node in literal_nodes for field in node.fields
             if field.field_key == ("kind_syntax",)]
    assert {kind.spelling for kind in kinds if isinstance(kind, SourceLiteralKindSyntax)} == {
        "_wp", "_4"}
    dag_tokens = {id(token) for token in _tokens(dag.items)}
    assert all(id(part.token) in dag_tokens for kind in kinds
               if isinstance(kind, SourceLiteralKindSyntax)
               for part in kind.source_slices)

    result = _parse_file_worker(preproc)
    assert result["status"] == "ok"
    worker_program = source_program_from_data(result["source_program"])
    assert all(node.node_id.structural_path[:1] == ("native",)
               for node in worker_program.nodes
               if node.syntax_class is SourceSyntaxClass.LITERAL)
    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)
    records = list(walk(result["units"]))
    assert any(record.get("record") == "SourceProgramChoiceRef" for record in records)
    assert not any(record.get("record") == "SourceProgramNodeRef" for record in records)
    validate_source_syntax_references(result["units"], result["source_program"], {})


@pytest.mark.parametrize("construct", ["if", "do"])
def test_open_construct_branch_expression_slots_are_native_and_guarded(
    tmp_path, construct,
):
    from alforce.hir.source_event_builder import (
        source_token_dag_from_data,
    )
    from alforce.hir.source_model import SourceChoice
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    body = ("if (.true.) then\n" if construct == "if" else "do i=1,2\n")
    end = "end if\n" if construct == "if" else "end do\n"
    source_path = tmp_path / f"{construct}-branch-expression.F90"
    source_path.write_text(
        "program p\n" + body + "#if A\nx=2_wp\n#else\nx=3_4\n#endif\n"
        + end + "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": f"{construct}-branch-expression", "path": str(source_path), "flags": {}},
        [], "gfortran")
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    bundle = dag.source_bundle
    syntax = parse_token_dag(dag, source_path=str(source_path), free_format=True)
    branch_slots = [slot for slot in syntax.native_expression_slots
                    if slot.outer_arm_path]
    assert len(branch_slots) == 2
    assert len({slot.outer_arm_path[-1].arm_id for slot in branch_slots}) == 2
    assert all(slot.outer_guard == slot.outer_arm_path[-1].guard
               and slot.slot.active_guard == slot.outer_guard
               for slot in branch_slots)

    program = build_source_program(syntax, bundle, dag)
    native_literals = [node for node in program.nodes
                       if node.syntax_class is SourceSyntaxClass.LITERAL
                       and node.node_id.structural_path[:1] == ("native",)]
    branch_literals = [node for node in native_literals
                       if any(field.field_key == ("kind_syntax",)
                              and isinstance(field.items[0], SourceLiteralKindSyntax)
                              and field.items[0].spelling in ("_wp", "_4")
                              for field in node.fields)]
    assert len(branch_literals) == 2
    kinds = [field.items[0] for node in branch_literals for field in node.fields
             if field.field_key == ("kind_syntax",)]
    assert {kind.spelling for kind in kinds
            if isinstance(kind, SourceLiteralKindSyntax)} == {"_wp", "_4"}
    source_tokens = {id(token) for token in _tokens(dag.items)}
    assert all(id(part.token) in source_tokens for kind in kinds
               if isinstance(kind, SourceLiteralKindSyntax)
               for part in kind.source_slices)

    dag_choice = next(item for item in dag.items if isinstance(item, SourceChoice))
    def source_value_walk(value):
        if isinstance(value, SourceChoice):
            yield value
        elif is_dataclass(value):
            for field in fields(value):
                yield from source_value_walk(getattr(value, field.name))
        elif isinstance(value, (list, tuple)):
            for child in value:
                yield from source_value_walk(child)

    program_choices = [
        value for node in program.nodes for field in node.fields for item in field.items
        for value in source_value_walk(item)]
    branch_choice = next(choice for choice in program_choices
                         if choice.continuation_key == dag_choice.continuation_key)
    assert tuple((arm.arm_id, arm.guard) for arm in branch_choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in dag_choice.alternatives)

    result = _parse_file_worker(preproc)
    assert result["status"] == "ok"


def test_step3_nested_expression_choice_uses_outer_native_node_ref(tmp_path):
    from alforce.hir.source_event_builder import source_token_dag_from_data
    from alforce.hir.source_model import SourceChild, SourceChoice
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "macro-choice-suffix.F90"
    source_path.write_text(
        "program p\n#if A\n#define V 2_wp\n#else\n#define V 3_4\n#endif\n"
        "x=1+V+5\nend program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "macro-choice-suffix", "path": str(source_path), "flags": {}},
        [], "gfortran")
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    source_choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(source_choices) == 1
    result = _parse_file_worker(preproc)

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    native_nodes = {node.node_id: node for node in program.nodes
                    if node.node_id.structural_path[:1] == ("native",)}
    outer = next(node for node in native_nodes.values()
                 if node.syntax_class.value == "BinaryOp"
                 and node.node_id.structural_path[-1:] == ("expression",))
    fields = {field.field_key: field.items[0] for field in outer.fields}
    left = fields[("left",)]
    assert isinstance(left, SourceChild)
    inner = native_nodes[left.node_id]
    choice = next(value for field in inner.fields for value in field.items
                  if isinstance(value, SourceChoice))
    assert choice.continuation_key == source_choices[0].continuation_key
    assert choice.source_guard == source_choices[0].source_guard
    assert tuple((arm.arm_id, arm.guard) for arm in choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choices[0].alternatives)

    literal_kinds = [field.items[0] for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.LITERAL
                     for field in node.fields if field.field_key == ("kind_syntax",)]
    assert {kind.spelling for kind in literal_kinds
            if isinstance(kind, SourceLiteralKindSyntax)} >= {"_wp", "_4"}
    suffix_fives = [node for node in program.nodes
                    if node.syntax_class is SourceSyntaxClass.LITERAL
                    and any(field.field_key == ("value",)
                            and isinstance(field.items[0], SourceScalarValue)
                            and field.items[0].value == 5
                            for field in node.fields)]
    assert len(suffix_fives) == 1

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    assignments = [value for value in walk(result["units"])
                   if value.get("__type__") == "Assignment"]
    assert len(assignments) == 1
    assignment_value = assignments[0]["value"]
    assert assignment_value["record"] == "SourceProgramNodeRef"
    assert assignment_value["node_id"] == next(
        encoded["node_id"] for encoded in result["source_program"]["nodes"]
        if encoded.get("syntax_class", {}).get("value") == "BinaryOp"
        and encoded["node_id"]["structural_path"][-1:] == ["expression"])
    assert not any(value.get("__type__") == "SyntaxChoice"
                   for value in walk(result["units"]))


def test_step3_arrayref_indices_use_exact_native_list_slot_and_field_ref(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "native-indices.f90"
    source_path.write_text(
        "program p\ninteger :: a, i\na(i+1_wp)=2\nend program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "native-indices", "path": str(source_path), "flags": {}},
        [], "gfortran"))

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    array_ref = next(node for node in program.nodes
                     if node.syntax_class is SourceSyntaxClass.ARRAYREF)
    indices_field = next(field for field in array_ref.fields
                         if field.field_key == ("indices",))
    assert len(indices_field.items) == 1
    assert isinstance(indices_field.items[0], SourceSequenceValue)
    index_actual = indices_field.items[0].items[0]
    assert isinstance(index_actual, SourceMappingValue)
    expression = next(entry.value for entry in index_actual.entries
                      if entry.key == "expression")
    assert isinstance(expression, SourceChild)
    native_nodes = {node.node_id: node for node in program.nodes
                    if node.node_id.structural_path[:1] == ("native",)}
    index_expression = native_nodes[expression.node_id]
    assert index_expression.syntax_class is SourceSyntaxClass.BINARYOP
    right = next(field.items[0] for field in index_expression.fields
                 if field.field_key == ("right",))
    assert isinstance(right, SourceChild)
    literal = native_nodes[right.node_id]
    literal_kind = next(field.items[0] for field in literal.fields
                        if field.field_key == ("kind_syntax",))
    assert isinstance(literal_kind, SourceLiteralKindSyntax)
    assert literal_kind.spelling == "_wp"
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in literal_kind.source_slices) == (("_wp", 0, 1), ("_wp", 1, 3))

    def walk(value):
        if isinstance(value, dict):
            yield value
            for child in value.values():
                yield from walk(child)
        elif isinstance(value, list):
            for child in value:
                yield from walk(child)

    refs = [(path, item) for path, item in _walk_path(result["units"])
            if isinstance(item, dict) and item.get("record") == "SourceProgramFieldRef"]
    assert any(path[-2:] == ("target", "indices") for path, _ref in refs)
    assert any(ref.get("field_key") == ["indices"] for _path, ref in refs)
    assert not any(item.get("__type__") == "SyntaxActualArgumentSequence"
                   for item in walk(result["units"]))


def test_entry_body_reuses_native_array_index_slot_without_double_consumption(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "entry-reused-array-index.f"
    source_path.write_text(
        "      SUBROUTINE S(A)\n"
        "      DIMENSION A(1)\n"
        "      A(1)=1\n"
        "      RETURN\n"
        "      ENTRY E(A)\n"
        "      A(1)=2\n"
        "      RETURN\n"
        "      END\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "entry-reused-array-index", "path": str(source_path), "flags": {}},
        [str(tmp_path)], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    entry_body_assignment_nodes = [
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.ASSIGNMENT
        and node.origin.source_span.start_line == 6
    ]
    assert len(entry_body_assignment_nodes) == 1


def test_module_contained_suffix_after_guarded_declaration_keeps_native_slots(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded-module-contained-suffix.F90"
    source_path.write_text(
        "module m\n"
        "#if FOO\n"
        "integer, parameter :: ik=4\n"
        "#else\n"
        "integer, parameter :: ik=8\n"
        "#endif\n"
        "contains\n"
        "subroutine set(x)\n"
        "integer :: x\n"
        "x=7\n"
        "end subroutine\n"
        "end module\n"
        "program p\n"
        "use m, only: set\n"
        "integer :: x\n"
        "call set(x)\n"
        "print *, x\n"
        "end program\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "guarded-module-contained-suffix", "path": str(source_path),
         "flags": {}}, [str(tmp_path)], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert sum(node.syntax_class is SourceSyntaxClass.SUBROUTINE
               for node in program.nodes) == 1
    assert sum(node.syntax_class is SourceSyntaxClass.ASSIGNMENT
               and node.origin.source_span.start_line == 10
               for node in program.nodes) == 1


def test_module_contains_after_guarded_kind_name_initializer_is_retained(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "guarded-kind-module-contains.F90"
    source_path.write_text(
        "module m\n"
        "use, intrinsic :: iso_fortran_env, only: int8, int32\n"
        "#if SELECT_INT8\n"
        "integer, parameter :: ik=int8\n"
        "#else\n"
        "integer, parameter :: ik=int32\n"
        "#endif\n"
        "contains\n"
        "subroutine marker()\n"
        "end subroutine marker\n"
        "end module m\n"
        "program p\n"
        "use m\n"
        "call marker()\n"
        "print *, 'PASS'\n"
        "end program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "guarded-kind-module-contains", "path": str(source_path),
         "flags": {}}, [str(tmp_path)], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert sum(node.syntax_class is SourceSyntaxClass.SUBROUTINE
               and node.origin.source_span.start_line == 9
               for node in program.nodes) == 1


def test_repeated_interface_result_dimension_expressions_keep_distinct_slots():
    program = _parse_source(
        "program p\n"
        "interface\n"
        "pure function intf(x) result(y)\n"
        "real, intent(in) :: x(:,:)\n"
        "real :: y(size(x,1), size(x,1))\n"
        "end function intf\n"
        "end interface\n"
        "print *, 'PASS'\n"
        "end program p\n",
        "/src/repeated-interface-result-dims.f90",
    )
    dimension_calls = [
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.FUNCTIONCALL
        and node.origin.source_span.start_line == 5
    ]

    assert len(dimension_calls) == 2


def test_enum_initializer_expression_has_declaration_source_owner(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "enum-initializer-owner.f90"
    source_path.write_text(
        "program p\n"
        "implicit none\n"
        "enum, bind(c)\n"
        "  enumerator :: red, black=127\n"
        "  enumerator blue\n"
        "end enum\n"
        "if (red /= 0) stop 1\n"
        "if (black /= 127) stop 2\n"
        "if (blue /= 128) stop 3\n"
        "print *, red, black, blue\n"
        "end program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "enum-initializer-owner", "path": str(source_path),
         "flags": {}}, [str(tmp_path)], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    explicit_initializer = [
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.LITERAL
        and node.origin.source_span.start_line == 4
        and node.origin.source_span.start_column == 28
    ]
    assert len(explicit_initializer) == 1
    value_field = next(field for field in explicit_initializer[0].fields
                       if field.field_key == ("value",))
    assert value_field.items == (SourceScalarValue(127),)


def test_step3_data_array_element_target_has_registered_ast_fields(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "data-array-element.f90"
    source_path.write_text(
        "program p\n"
        "integer :: nums(2)\n"
        "data nums(1) /23/\n"
        "print *, nums(1)\n"
        "end program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "data-array-element", "path": str(source_path), "flags": {}},
        [], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    data_target = next(
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.ARRAYREF
        and node.origin.source_span.start_line == 3)
    name_field = next(field for field in data_target.fields
                      if field.field_key == ("name",))
    assert name_field.items == (SourceScalarValue("nums"),)
    indices_field = next(field for field in data_target.fields
                         if field.field_key == ("indices",))
    assert len(indices_field.items) == 1
    assert isinstance(indices_field.items[0], SourceChild)
    nodes_by_id = {node.node_id: node for node in program.nodes}
    assert nodes_by_id[indices_field.items[0].node_id].syntax_class is (
        SourceSyntaxClass.LITERAL)


def test_step3_data_named_constant_value_has_registered_ast_fields(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "data-named-constant.f90"
    source_path.write_text(
        "program p\n"
        "integer, parameter :: k = 23\n"
        "integer :: n\n"
        "data n /k/\n"
        "print *, n\n"
        "end program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "data-named-constant", "path": str(source_path), "flags": {}},
        [], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert any(node.syntax_class is SourceSyntaxClass.IDENTIFIER
               and node.origin.source_span.start_line == 4
               for node in program.nodes)


def test_step3_open_character_specifier_has_registered_identifier_fields(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "open-character-specifier.f90"
    source_path.write_text(
        "program p\n"
        "character(len=10) :: mode\n"
        "mode = 'SEQUENTIAL'\n"
        "open(10, file='unused.dat', access=mode)\n"
        "close(10)\n"
        "end program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "open-character-specifier", "path": str(source_path),
         "flags": {}}, [], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert any(node.syntax_class is SourceSyntaxClass.IDENTIFIER
               and node.origin.source_span.start_line == 4
               for node in program.nodes)


@pytest.mark.parametrize("separator", ["", "::"])
def test_step3_intent_statement_has_unit_body_phase(tmp_path, separator):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "intent-statement.f90"
    source_path.write_text(
        "subroutine s(x)\n"
        "real :: x\n"
        f"intent(in) {separator} x\n"
        "end subroutine s\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "intent-statement", "path": str(source_path), "flags": {}},
        [], "gfortran"))

    assert result["status"] == "ok", result.get("errors")
    statement = next(node for node in result["units"][0]["body"]
                     if node["line"] == 3)
    assert statement["var_type"] == ""
    assert statement["attributes"] == ["INTENT(IN)"]
    assert [variable["name"] for variable in statement["variables"]] == ["x"]


def test_step3_memberarrayref_indices_use_exact_native_list_slot_and_field_ref(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "native-member-indices.f90"
    source_path.write_text(
        "program p\ninteger :: obj, i\nobj%a(i+1_wp)=2\nend program p\n",
        encoding="utf-8",
    )
    result = _parse_file_worker(_build_preproc_file_record(
        {"id": "native-member-indices", "path": str(source_path), "flags": {}},
        [], "gfortran"))

    assert result["status"] == "ok"
    program = source_program_from_data(result["source_program"])
    member_ref = next(node for node in program.nodes
                      if node.syntax_class is SourceSyntaxClass.MEMBERARRAYREF)
    indices_field = next(field for field in member_ref.fields
                         if field.field_key == ("indices",))
    assert len(indices_field.items) == 1
    assert isinstance(indices_field.items[0], SourceSequenceValue)
    member_field = next(field for field in member_ref.fields
                        if field.field_key == ("member",))
    assert isinstance(member_field.items[0], SourceScalarValue)
    assert member_field.items[0].value == "a"
    index_actual = indices_field.items[0].items[0]
    assert isinstance(index_actual, SourceMappingValue)
    expression = next(entry.value for entry in index_actual.entries
                      if entry.key == "expression")
    assert isinstance(expression, SourceChild)
    native_nodes = {node.node_id: node for node in program.nodes
                    if node.node_id.structural_path[:1] == ("native",)}
    index_expression = native_nodes[expression.node_id]
    assert index_expression.syntax_class is SourceSyntaxClass.BINARYOP
    right = next(field.items[0] for field in index_expression.fields
                 if field.field_key == ("right",))
    literal = native_nodes[right.node_id]
    kind = next(field.items[0] for field in literal.fields
                if field.field_key == ("kind_syntax",))
    assert isinstance(kind, SourceLiteralKindSyntax)
    assert tuple((part.token.spelling, part.start, part.end)
                 for part in kind.source_slices) == (("_wp", 0, 1), ("_wp", 1, 3))

    refs = [(path, item) for path, item in _walk_path(result["units"])
            if isinstance(item, dict) and item.get("record") == "SourceProgramFieldRef"]
    assert any(path[-2:] == ("target", "indices") for path, _ref in refs)
    assert any(ref.get("field_key") == ["indices"] for _path, ref in refs)


def _walk_path(value, path=()):
    if isinstance(value, dict):
        yield path, value
        for key, child in value.items():
            yield from _walk_path(child, (*path, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk_path(child, (*path, index))


def test_source_builder_rejects_wrong_native_expression_list_owner_or_field():
    from dataclasses import replace

    text = "program p\ninteger :: a, i\na(i+1)=2\nend program p\n"
    bundle = build_source_event_bundle(
        text, "/src/list-owner.f90", lambda *_: None, lambda *_: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path="/src/list-owner.f90", free_format=True)
    assert len(syntax.native_expression_list_slots) == 1
    guarded_slot = syntax.native_expression_list_slots[0]

    wrong_owner_slot = replace(
        guarded_slot.slot, owner=syntax.items[0])
    wrong_owner = replace(guarded_slot, slot=wrong_owner_slot)
    with pytest.raises(ValueError, match="absent from its exact AST owner"):
        build_source_program(replace(
            syntax, native_expression_list_slots=(wrong_owner,)), bundle, dag)

    wrong_field_slot = replace(guarded_slot.slot, field_key="values")
    wrong_field = replace(guarded_slot, slot=wrong_field_slot)
    with pytest.raises(ValueError, match="unregistered owner field"):
        build_source_program(replace(
            syntax, native_expression_list_slots=(wrong_field,)), bundle, dag)


def test_step3_projects_native_member_access_with_registered_source_fields(tmp_path):
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "member-access.f90"
    source_path.write_text(
        "program p\n"
        "type t\n"
        "  integer :: value\n"
        "end type t\n"
        "type(t) :: x\n"
        "print *, x%value\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "member-access", "path": str(source_path), "flags": {}},
        [], "gfortran")

    result = _parse_file_worker(preproc)

    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    member = next(node for node in program.nodes
                  if node.syntax_class is SourceSyntaxClass.MEMBERACCESS)
    assert tuple(field.field_key for field in member.fields) == (
        ("target",), ("member",))


def test_read_pos_component_expression_has_exact_io_source_owner(tmp_path):
    from alforce.hir.source_event_builder import source_token_dag_from_data
    from alforce.steps.step2_preproc import _build_preproc_file_record
    from alforce.steps.step3_parse import _parse_file_worker

    source_path = tmp_path / "read-pos-component.f90"
    source_path.write_text(
        "program p\n"
        "  type reader_t\n"
        "    integer :: ipos\n"
        "  end type reader_t\n"
        "  type(reader_t) :: r\n"
        "  integer :: x\n"
        "  read(unit=10, pos=r%ipos) x\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "read-pos-component", "path": str(source_path), "flags": {}},
        [], "gfortran")
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    syntax = parse_token_dag(
        dag, source_path=str(source_path), free_format=True)

    def walk(value):
        if is_dataclass(value):
            yield value
            for field in fields(value):
                yield from walk(getattr(value, field.name))
        elif isinstance(value, (list, tuple)):
            for child in value:
                yield from walk(child)

    io = next(node for node in walk(syntax.items)
              if type(node).__name__ == "IoStatement")
    slots = [slot for slot in syntax.native_expression_slots
             if slot.slot.owner is io and slot.slot.field_key == "pos"]
    assert len(slots) == 1
    assert type(slots[0].slot.projected).__name__ == "MemberAccess"

    result = _parse_file_worker(preproc)
    assert result["status"] == "ok", result.get("errors")
    program = source_program_from_data(result["source_program"])
    assert any(node.syntax_class is SourceSyntaxClass.MEMBERACCESS
               for node in program.nodes)


def test_sequential_choices_after_param_divergent_choice_preserve_arm_paths(tmp_path):
    from alforce.hir.source_event_builder import (
        source_token_dag_from_data,
    )
    from alforce.hir.source_model import SourceFieldName, SourceUnitBodySyntax
    from alforce.steps.step2_preproc import _build_preproc_file_record

    source_path = tmp_path / "sequential-choices-after-param.F90"
    source_path.write_text(
        "program p\n"
        "  implicit none\n"
        "#ifdef USE_WIDE_ARM\n"
        "  integer, parameter :: rk = 8\n"
        "  integer, parameter :: bias = 400\n"
        "  real(8) :: x\n"
        "#else\n"
        "  integer, parameter :: rk = 4\n"
        "  integer, parameter :: bias = 100\n"
        "  real(4) :: x\n"
        "#endif\n"
        "  integer(rk) :: acc\n"
        "  double precision :: scale\n"
        "  logical :: ok\n"
        "  scale = 2.5d0\n"
        "#ifdef EXTRA_STEP\n"
        "  acc = bias + 25\n"
        "  x = 12.5\n"
        "#else\n"
        "  acc = bias + 5\n"
        "  x = 3.5\n"
        "#endif\n"
        "  ok = (acc > 200) .and. .true.\n"
        "  print *, acc, ok\n"
        "  write(*, '(I6,1X,F6.1)') acc, x + scale\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc = _build_preproc_file_record(
        {"id": "sequential-choices-after-param", "path": str(source_path), "flags": {}},
        [], "gfortran",
    )
    dag = source_token_dag_from_data(preproc["source_token_dag"])
    bundle = dag.source_bundle
    syntax = parse_token_dag(dag, source_path=str(source_path), free_format=True)
    program = build_source_program(syntax, bundle, dag)

    root_ref = program.files[0].root_items[0]
    assert isinstance(root_ref, SourceChild)
    unit_node = next(node for node in program.nodes if node.node_id == root_ref.node_id)
    unit_body = next(
        field.items[0] for field in unit_node.fields
        if field.name is SourceFieldName.UNIT_BODY
    )
    assert isinstance(unit_body, SourceUnitBodySyntax)
    choices = [
        body_item.child for body_item in unit_body.source_order
        if isinstance(body_item.child, SourceChoice)
    ]
    assert len(choices) == 2


def test_not_line_origin_stays_in_inherited_statement_before_later_procedure():
    from alforce.parser.guarded import parse_token_dag

    source = (
        "module m_alloc\n"
        "  type :: box\n"
        "    integer, allocatable :: val(:)\n"
        "  end type box\n"
        "contains\n"
        "  subroutine first_sub(n)\n"
        "    integer, intent(in) :: n\n"
        "    type(box) :: obj\n"
        "    allocate(obj%val(n))\n"
        "  end subroutine first_sub\n"
        "  subroutine second_sub(val)\n"
        "    integer, intent(in) :: val\n"
        "  end subroutine second_sub\n"
        "end module m_alloc\n"
    )
    path = "/src/alloc-origin-cursor.f90"
    bundle = build_source_event_bundle(source, path, lambda _n, _f: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    sub_nodes = [node for node in program.nodes
                 if node.syntax_class is SourceSyntaxClass.SUBROUTINE]
    assert len(sub_nodes) == 2
    assert sub_nodes[1].origin.source_span.start_line == 11
    second_params = next(field.items for field in sub_nodes[1].fields
                         if field.field_key == ("params",))
    assert len(second_params) == 1
    assert isinstance(second_params[0], SourceDummyArgument)
    assert second_params[0].source_tokens[0].spelling.casefold() == "val"


def test_module_procedure_resolves_interface_dummy_headers_and_deepcopies_dim_slots():
    from alforce.parser.guarded import parse_token_dag

    source = (
        "module m_modproc\n"
        "  interface\n"
        "    module function compute(a, n, b) result(res)\n"
        "      integer, intent(in) :: n\n"
        "      integer :: a(n + 1), b(n)\n"
        "      integer :: res\n"
        "    end function compute\n"
        "  end interface\n"
        "contains\n"
        "  module procedure compute\n"
        "    res = a(1) + b(1)\n"
        "  end procedure compute\n"
        "end module m_modproc\n"
    )
    path = "/src/mod-proc-shape.f90"
    bundle = build_source_event_bundle(source, path, lambda _n, _f: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    fn_nodes = [
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.FUNCTION
        and any(field.field_key == ("name",)
                and isinstance(field.items[0], SourceScalarValue)
                and isinstance(field.items[0].value, str)
                and field.items[0].value.casefold() == "compute"
                for field in node.fields)
    ]
    assert len(fn_nodes) == 1
    params = next(field.items for field in fn_nodes[0].fields
                  if field.field_key == ("params",))
    assert [item.source_tokens[0].spelling.casefold()
            for item in params] == ["a", "n", "b"]


def test_call_actual_keyword_resolves_type_bound_and_subscripted_designators():
    from alforce.parser.guarded import parse_token_dag

    source = (
        "module m_tbp\n"
        "  type :: holder\n"
        "  contains\n"
        "    procedure :: set => set_impl\n"
        "  end type holder\n"
        "contains\n"
        "  subroutine set_impl(this, key)\n"
        "    class(holder), intent(inout) :: this\n"
        "    integer, intent(in) :: key\n"
        "  end subroutine set_impl\n"
        "  subroutine caller(arr, single)\n"
        "    type(holder), intent(inout) :: arr(:), single\n"
        "    call single%set(key=1)\n"
        "    call arr(1)%set(key=2)\n"
        "  end subroutine caller\n"
        "end module m_tbp\n"
    )
    path = "/src/tbp-keyword-call.f90"
    bundle = build_source_event_bundle(source, path, lambda _n, _f: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    calls = [node for node in program.nodes
             if node.syntax_class is SourceSyntaxClass.CALL]
    assert len(calls) == 2
    for call_node in calls:
        args_field = next(field for field in call_node.fields
                          if field.field_key in (("args",), ("actuals",)))
        assert len(args_field.items) == 1
        seq = args_field.items[0]
        assert isinstance(seq, SourceSequenceValue)
        assert len(seq.items) == 1
        actual = seq.items[0]
        assert isinstance(actual, SourceActual)
        assert isinstance(actual.keyword, ActualKeywordToken)
        assert actual.keyword.spelling == "key"


def test_unit_body_syntax_projects_guarded_contained_procedure_phase():
    from alforce.hir.source_model import SourceUnitBodyPhase
    from alforce.parser.guarded import parse_token_dag

    source = (
        "module m_phase\n"
        "contains\n"
        "  logical function outer_fn(x)\n"
        "    real, intent(in) :: x\n"
        "#ifdef FAST\n"
        "    outer_fn = .true.\n"
        "#else\n"
        "    outer_fn = inner_fn(x)\n"
        "  contains\n"
        "    logical function inner_fn(y)\n"
        "      real, intent(in) :: y\n"
        "      inner_fn = (y == y)\n"
        "    end function inner_fn\n"
        "#endif\n"
        "  end function outer_fn\n"
        "end module m_phase\n"
    )
    path = "/src/guarded-contained-phase.F90"
    bundle = build_source_event_bundle(source, path, lambda _n, _f: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    fn_nodes = [
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.FUNCTION
        and any(field.field_key == ("name",)
                and isinstance(field.items[0], SourceScalarValue)
                and isinstance(field.items[0].value, str)
                and field.items[0].value.casefold() == "outer_fn"
                for field in node.fields)
    ]
    assert len(fn_nodes) == 1
    body_syntax = next(field.items[0] for field in fn_nodes[0].fields
                       if field.field_key == ("body",))
    assert isinstance(body_syntax, SourceUnitBodySyntax)
    guarded_items = [item for item in body_syntax.source_order
                     if item.phase is SourceUnitBodyPhase.GUARDED]
    assert len(guarded_items) == 1
    alt_phases = guarded_items[0].alternative_phases
    assert len(alt_phases) == 2
    assert alt_phases[0].item_phases == (SourceUnitBodyPhase.EXECUTION,)
    assert alt_phases[1].item_phases == (
        SourceUnitBodyPhase.EXECUTION,
        SourceUnitBodyPhase.CONTAINED_UNIT,
    )


def test_type_parameter_sequence_validates_each_guarded_fragment_and_delimiter():
    from alforce.hir.source_model import SourceFieldValueAlternative, validate_source_node_schema

    program = _parse_source(
        "program p\n"
        "type t(k,n)\ninteger, kind :: k\ninteger, len :: n=1\n"
        "integer(kind=k) :: x(n)\nend type\n"
        "type(t(4,2)) :: a\n"
        "print *, [t(4,n= &\n#if FLAG\n1+1 &\n#else\n2 &\n#endif\n"
        ")::a]\nend program\n",
        "/src/parameter-sequence.F90",
    )
    spec = next(node for node in program.nodes
                if node.kind is SourceNodeKind.TYPE_SPECIFICATION
                and node.node_id.structural_path[-1:] == ("type_spec",))
    field_index = next(index for index, field in enumerate(spec.fields)
                       if field.field_key == ("type_parameters",))
    field = spec.fields[field_index]
    (sequence,) = field.items
    left, first, comma, second, right = sequence.items

    def with_parameters(*items):
        updated = replace(field, items=(SourceSequenceValue(items),))
        return replace(spec, fields=(*spec.fields[:field_index], updated))

    validate_source_node_schema(spec)
    with pytest.raises(ValueError, match="punctuation is missing or out of order"):
        validate_source_node_schema(with_parameters(left, first, comma, right))
    with pytest.raises(ValueError, match="item is missing or out of order"):
        validate_source_node_schema(with_parameters(left, first, second, right))
    with pytest.raises(ValueError, match="type parameter list is incomplete"):
        validate_source_node_schema(with_parameters(left, first))

    arm_a, arm_b = second.value.alternatives
    origin = second.node_id.origin
    branch = SourceFieldValueChoice(second.node_id, origin, ("parameters",), spec.source_guard, (
        SourceFieldValueAlternative(arm_a.arm_id, arm_a.guard, origin, (),
                                    SourceSequenceValue((comma, second))),
        SourceFieldValueAlternative(arm_b.arm_id, arm_b.guard, origin, (),
                                    SourceSequenceValue(())),
    ))
    validate_source_node_schema(with_parameters(left, first, branch, right))

    first_arm, second_arm = branch.alternatives
    malformed = replace(branch, alternatives=(first_arm, replace(
        second_arm, value=SourceScalarValue("invalid fragment"),
    )))
    with pytest.raises(ValueError, match="choice must contain sequence fragments"):
        validate_source_node_schema(with_parameters(left, first, malformed, right))


def test_array_constructor_type_spec_rejects_inconsistent_scalar_and_selector_fields():
    from alforce.hir.source_model import validate_source_node_schema

    program = _parse_source(
        "program p\nprint *, [character(len=2) :: 'a']\nend program\n",
        "/src/selector-record.F90",
    )
    spec = next(node for node in program.nodes
                if node.kind is SourceNodeKind.TYPE_SPECIFICATION
                and node.node_id.structural_path[-1:] == ("type_spec",))
    category, kind, name, selector = spec.fields
    (length,) = selector.items
    assert length.selector is SourceTypeSelectorKind.CHARACTER_LENGTH
    validate_source_node_schema(spec)

    malformed = [
        ((category, kind, name, replace(selector, field_key=("unexpected",))),
         "invalid selector fields"),
        ((category, replace(kind, items=(SourceScalarValue(True),)), name, selector),
         "requires exact scalar fields"),
        ((replace(category, items=(SourceScalarValue("INTEGER"),)), kind, name, selector),
         "selector disagrees with its type category"),
        ((category, kind, name, replace(selector, items=(replace(
            length, source_guard=GuardArena().false(),
        ),))), "selector has invalid type or guard"),
        ((category, kind, kind, selector), "schema contains duplicate fields"),
    ]
    for bad_fields, message in malformed:
        with pytest.raises(ValueError, match=message):
            validate_source_node_schema(replace(spec, fields=bad_fields))


def test_native_literal_schema_rejects_invalid_kind_and_parenthesis_markers():
    from alforce.hir.source_model import validate_source_node_schema

    program = _parse_source(
        "program p\nprint *, 1_4, (2_4), 4_'a', (value)\nend program\n",
        "/src/parenthesized-record.F90",
    )
    nodes = [node for node in program.nodes if node.syntax_class is SourceSyntaxClass.LITERAL]
    plain = next(node for node in nodes if node.fields[-1].field_key == ("kind_syntax",))
    paren = next(node for node in nodes if node.fields[-1].field_key == ("parenthesized",))
    character = next(node for node in nodes
                     if node.fields[-1].field_key == ("character_kind_prefix",))
    identifier = next(
        node for node in program.nodes
        if node.syntax_class is SourceSyntaxClass.IDENTIFIER
        and node.fields[-1].field_key == ("parenthesized",)
    )
    kind = plain.fields[-1]
    prefixed = character.fields[-1]

    malformed = [
        (plain, (*plain.fields[:-1], replace(kind, items=())),
         "missing its typed source kind record"),
        (plain, (*plain.fields[:-1], replace(kind, items=prefixed.items)),
         "kind record is attached to the wrong field"),
        (paren, (*paren.fields[:-1], replace(paren.fields[-1], items=(SourceScalarValue(False),))),
         "parenthesized literal marker must be true"),
        (paren, (*paren.fields[:-2], replace(paren.fields[-2], items=()), paren.fields[-1]),
         "missing its typed source kind record"),
        (paren, (*paren.fields[:-2], replace(paren.fields[-2], items=prefixed.items), paren.fields[-1]),
         "kind record is attached to the wrong field"),
        (identifier, (*identifier.fields[:-1], replace(
            identifier.fields[-1], items=(SourceScalarValue(False),),
        )), "parenthesized expression marker must be true"),
    ]
    for node, bad_fields, message in malformed:
        validate_source_node_schema(node)
        with pytest.raises(ValueError, match=message):
            validate_source_node_schema(replace(node, fields=bad_fields))
