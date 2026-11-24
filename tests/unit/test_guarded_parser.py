from copy import deepcopy
from dataclasses import fields, is_dataclass
from pathlib import Path

from src.ast_nodes import DoLoop, IfBlock, Module, NodeType, Program, Subroutine, ast_node_to_dict
from src.hir.source_event_builder import (
    build_source_event_bundle,
    build_source_event_file,
    source_token_dag_from_data,
    token_dag_from_source_bundle,
    token_dag_from_source_file,
)
from src.hir.source_program_builder import (
    build_source_program,
    source_program_from_data,
    source_program_to_data,
)
from src.hir.source_model import (
    NoSourceDiagnostic, SourceChoice, SourceDummyArgument,
    SourceConditionalArmEvent,
    SourceFieldValueChoice, SourceGuardedOrdinal, SourceMappingValue,
    SourceScalarValue, SourceSequenceValue, SourceSyntaxDiagnostic,
    SourceUnitBodySyntax, source_field_value_choice_path,
)
from src.hir.semantic_values import GuardID
from src.parser.guarded import GuardedSyntaxChoice, parse_token_dag
from src.parser.guarded import GuardedParseError
from src.parser.expression_kernel import ExpressionKernel
from src.parser.production_cursor import CanonicalSourceInput
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker
from src.hir.guards import GuardArena, Proof


def test_guarded_parser_no_choice_statements_use_canonical_expression_kernel(monkeypatch):
    source = "program sample\nx = 1 + 2\nend program sample\n"
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/canonical-guarded.f90"))
    observed_inputs = []
    original_parse = ExpressionKernel.parse

    def observe_input(self, machine, cursor, *args, **kwargs):
        observed_inputs.append(cursor.current.input)
        return original_parse(self, machine, cursor, *args, **kwargs)

    monkeypatch.setattr(ExpressionKernel, "parse", observe_input)

    parsed = parse_token_dag(
        dag, source_path="/src/canonical-guarded.f90", free_format=True)

    assert isinstance(parsed.items[0], Program)
    assert observed_inputs
    assert all(type(token_input) is CanonicalSourceInput
               for token_input in observed_inputs)


def test_guarded_complete_units_parse_and_common_suffix_is_shared():
    source = (
        "#if FEATURE\n"
        "program left\nend program left\n"
        "#else\n"
        "program right\nend program right\n"
        "#endif\n"
        "subroutine shared\nend subroutine shared\n"
    )
    source_file = build_source_event_file(source, "/src/guarded-units.F90")
    dag = token_dag_from_source_file(source_file)

    parsed = parse_token_dag(dag, source_path="/src/guarded-units.F90",
                             free_format=True)

    assert len(parsed.items) == 2
    choice, shared = parsed.items
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [alternative.items[0].name for alternative in choice.alternatives] == [
        "left", "right"]
    assert isinstance(choice.alternatives[0].items[0], Program)
    assert isinstance(shared, Subroutine)
    assert shared.name.lower() == "shared"


def test_in_unit_declaration_choice_keeps_shared_execution_suffix_once():
    source = (
        "program sample\n"
        "#if FEATURE\ninteger :: amount\n"
        "#else\nreal :: amount\n#endif\n"
        "print *, amount\n"
        "end program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/in-unit-choice.F90"))
    parsed = parse_token_dag(dag, source_path="/src/in-unit-choice.F90",
                             free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    assert len(program.body) == 2
    choice, shared_print = program.body
    assert isinstance(choice, GuardedSyntaxChoice)
    assert len(choice.alternatives) == 2
    assert [len(arm.items) for arm in choice.alternatives] == [1, 1]
    assert type(choice.alternatives[0].items[0]).__name__ == "Declaration"
    assert type(choice.alternatives[1].items[0]).__name__ == "Declaration"
    assert type(shared_print).__name__ == "IoStatement"


def test_nested_independent_choices_parse_common_suffix_once(monkeypatch):
    from src.parser.parser import FortranParser

    source = (
        "program sample\n"
        "#if OUTER\n"
        "#if INNER\ninteger :: first\n"
        "#else\nreal :: first\n#endif\n"
        "#else\ninteger :: first\n#endif\n"
        "#if SECOND\ninteger :: second\n"
        "#else\nreal :: second\n#endif\n"
        "print *, first, second\n"
        "end program sample\n"
    )
    source_path = "/src/nested-independent-suffix.F90"
    dag = token_dag_from_source_file(
        build_source_event_file(source, source_path))
    calls = []
    parse_print = FortranParser._parse_print_stmt

    def count_print(self, io):
        calls.append(io)
        return parse_print(self, io)

    monkeypatch.setattr(FortranParser, "_parse_print_stmt", count_print)

    parsed = parse_token_dag(dag, source_path=source_path, free_format=True)

    assert len(calls) == 1
    program = parsed.items[0]
    assert isinstance(program, Program)
    choices = [item for item in program.body
               if isinstance(item, GuardedSyntaxChoice)]
    assert len(choices) == 2
    assert isinstance(choices[0].alternatives[0].items[0], GuardedSyntaxChoice)


def test_reused_continuation_key_keeps_contextual_arm_guards(tmp_path):
    source = (
        "      PROGRAM CGCOND\n"
        "      INTEGER V, W, U, NTH\n"
        "#ifdef F2C_COND_UNDEF\n"
        "#else\n"
        "      W = 11\n"
        "#endif\n"
        "#if F2C_COND_NUM > 1\n"
        "      U = 5\n"
        "#else\n"
        "#endif\n"
        "      END\n"
    )
    source_path = tmp_path / "reused-continuation-context.F"
    source_path.write_text(source)
    preproc = _build_preproc_file_record(
        {"id": "f0", "path": str(source_path), "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc)

    assert parsed["status"] == "ok", parsed.get("errors")


def test_top_level_guarded_choice_can_end_with_an_empty_arm():
    source = (
        "#ifndef OMIT_BRANCH_PROGRAM\n"
        "program branch_eof\n"
        "  print *, 31415\n"
        "end program branch_eof\n"
        "#else\n"
        "#endif\n"
    )
    path = "/src/guarded-empty-eof-arm.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))

    parsed = parse_token_dag(dag, source_path=path, free_format=True)

    assert len(parsed.items) == 1
    choice = parsed.items[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    assert len(choice.alternatives) == 2
    assert sorted(len(alternative.items) for alternative in choice.alternatives) == [0, 1]
    program = next(item for alternative in choice.alternatives
                   for item in alternative.items if isinstance(item, Program))
    assert program.name == "branch_eof"
    assert len(program.body) == 1


def test_divergent_top_level_context_is_allowed_only_at_eof(monkeypatch):
    from dataclasses import replace

    import pytest

    from src.parser.parser import FortranParser

    source = (
        "#if LEFT\n"
        "program left\nend program left\n"
        "#else\n"
        "program right\nend program right\n"
        "#endif\n"
    )
    original_checkpoint = FortranParser.continuation_checkpoint
    branch_context = 0

    def add_branch_local_context(parser):
        nonlocal branch_context
        checkpoint = original_checkpoint(parser)
        if getattr(parser, "_production_active_guard", None) is not None:
            branch_context += 1
            checkpoint = replace(
                checkpoint,
                param_values=(*checkpoint.param_values,
                              ("test_branch_context", branch_context)))
        return checkpoint

    monkeypatch.setattr(FortranParser, "continuation_checkpoint",
                        add_branch_local_context)

    eof_path = "/src/divergent-top-level-at-eof.F90"
    eof_dag = token_dag_from_source_file(
        build_source_event_file(source, eof_path))
    parsed = parse_token_dag(eof_dag, source_path=eof_path, free_format=True)
    assert len(parsed.items) == 1
    assert isinstance(parsed.items[0], GuardedSyntaxChoice)

    suffix_path = "/src/divergent-top-level-with-suffix.F90"
    suffix_source = source + "subroutine shared\nend subroutine shared\n"
    suffix_dag = token_dag_from_source_file(
        build_source_event_file(suffix_source, suffix_path))
    with pytest.raises(
            GuardedParseError,
            match="guarded alternatives leave different parser contexts"):
        parse_token_dag(suffix_dag, source_path=suffix_path, free_format=True)


def test_ast_serialization_accepts_guarded_choice_slots_dataclass():
    source = (
        "program sample\n"
        "integer :: x\n"
        "#if FEATURE\nx = 1\n"
        "#else\nx = 2\n#endif\n"
        "print *, x\n"
        "end program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/guarded-choice-serialization.F90"))
    program = parse_token_dag(
        dag, source_path="/src/guarded-choice-serialization.F90",
        free_format=True).items[0]

    serialized = ast_node_to_dict(program)

    guarded = next(item for item in serialized["body"]
                   if item["__type__"] == "GuardedSyntaxChoice")
    assert len(guarded["alternatives"]) == 2
    assert [arm["items"][0]["__type__"] for arm in guarded["alternatives"]] == [
        "Assignment", "Assignment"]


def test_in_unit_executable_choice_and_common_statement_are_structurally_shared():
    source = (
        "program sample\n"
        "integer :: amount\n"
        "#if FEATURE\namount = 1\n"
        "#else\namount = 2\n#endif\n"
        "print *, amount\n"
        "end program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/exec-choice.F90"))
    program = parse_token_dag(dag, source_path="/src/exec-choice.F90",
                              free_format=True).items[0]
    assert isinstance(program, Program)
    assert len(program.body) == 3
    choice = program.body[1]
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [type(arm.items[0]).__name__ for arm in choice.alternatives] == [
        "Assignment", "Assignment"]
    assert type(program.body[2]).__name__ == "IoStatement"


def test_adjacent_unit_choices_remain_separate_guarded_choices():
    source = (
        "program sample\n"
        "#if FEATURE_A\ninteger :: a\n#else\nreal :: a\n#endif\n"
        "#if FEATURE_B\ninteger :: b\n#else\nreal :: b\n#endif\n"
        "print *, a, b\nend program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/adjacent-choice.F90"))
    program = parse_token_dag(dag, source_path="/src/adjacent-choice.F90",
                              free_format=True).items[0]
    assert isinstance(program, Program)
    choices = [item for item in program.body if isinstance(item, GuardedSyntaxChoice)]
    assert len(choices) == 2
    assert choices[0].continuation_key != choices[1].continuation_key
    assert len(program.body) == 3


def test_divergent_type_contexts_are_retained_while_common_suffix_is_consumed():
    source = (
        "program sample\n"
        "#if FEATURE\n"
        "type :: item\ninteger :: field\nend type item\n"
        "#else\ninteger :: item\n#endif\n"
        "print *, item\n"
        "end program sample\n"
        "subroutine following\nend subroutine following\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/context-choice.F90"))
    parsed = parse_token_dag(dag, source_path="/src/context-choice.F90",
                             free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    assert len(parsed.items) == 2
    assert isinstance(parsed.items[1], Subroutine)
    assert parsed.items[1].name.lower() == "following"
    choice = program.body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    assert len(choice.alternatives) == 2
    assert all(arm.items for arm in choice.alternatives)
    # The physically shared PRINT is represented once even though the two
    # declaration arms leave different type-name registries.
    assert sum(type(item).__name__ == "IoStatement" for item in program.body) == 1


def test_context_dependent_suffix_is_guarded_at_its_ast_divergence():
    source = (
        "program sample\n"
        "integer :: x\n"
        "#if NAMELIST_ARM\nnamelist /group/ x\n"
        "#else\ninteger :: group\n#endif\n"
        "write (*, group) x\n"
        "print *, 1\nend program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/context-suffix.F90"))
    program = parse_token_dag(dag, source_path="/src/context-suffix.F90",
                              free_format=True).items[0]
    assert isinstance(program, Program)
    choice = program.body[1]
    assert isinstance(choice, GuardedSyntaxChoice)
    assert len(choice.alternatives) == 2
    guarded_writes = [item for arm in choice.alternatives for item in arm.items
                      if type(item).__name__ == "IoStatement"]
    assert len(guarded_writes) == 2
    assert {bool(getattr(item, "nml_group", "")) for item in guarded_writes} == {
        False, True}
    assert type(program.body[-1]).__name__ == "IoStatement"
    assert program.body[-1] is not guarded_writes[0]


def test_nested_and_empty_unit_choices_keep_branch_local_syntax():
    source = (
        "program sample\n"
        "#if OUTER\n"
        "#if INNER\ninteger :: value\n#else\n#endif\n"
        "#else\nreal :: value\n#endif\n"
        "print *, 1\nend program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/nested-choice.F90"))
    program = parse_token_dag(dag, source_path="/src/nested-choice.F90",
                              free_format=True).items[0]
    assert isinstance(program, Program)
    outer = program.body[0]
    assert isinstance(outer, GuardedSyntaxChoice)
    assert len(outer.alternatives) == 2
    nested = outer.alternatives[0].items[0]
    assert isinstance(nested, GuardedSyntaxChoice)
    assert len(nested.alternatives) == 2
    assert nested.alternatives[1].items == ()
    assert type(program.body[-1]).__name__ == "IoStatement"


def test_unit_choice_does_not_drop_following_top_level_unit():
    source = (
        "program sample\n#if FEATURE\ninteger :: value\n"
        "#else\nreal :: value\n#endif\n"
        "end program sample\n"
        "subroutine following\nend subroutine following\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/unit-following.F90"))
    parsed = parse_token_dag(dag, source_path="/src/unit-following.F90",
                             free_format=True)
    assert len(parsed.items) == 2
    assert isinstance(parsed.items[0], Program)
    assert isinstance(parsed.items[0].body[0], GuardedSyntaxChoice)
    assert isinstance(parsed.items[1], Subroutine)
    assert parsed.items[1].name.lower() == "following"


def test_syntax_error_arm_is_retained_with_its_guard_and_valid_sibling():
    source = (
        "program sample\n"
        "#if BROKEN\nif ( then\n"
        "#else\nprint *, 1\n#endif\n"
        "print *, 2\nend program sample\n"
    )
    path = "/src/error-arm.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    program = parse_token_dag(dag, source_path="/src/error-arm.F90",
                              free_format=True).items[0]
    assert isinstance(program, Program)
    choice = program.body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    broken = next(arm for arm in choice.alternatives
                  if isinstance(arm.diagnostic, SourceSyntaxDiagnostic))
    valid = next(arm for arm in choice.alternatives
                 if isinstance(arm.diagnostic, NoSourceDiagnostic))
    assert "Expected DELIMITER" in broken.diagnostic.message
    assert broken.diagnostic.origin.file_id.key == ("/src/error-arm.F90",)
    assert broken.diagnostic.origin.source_span.start_line == 3
    assert broken.diagnostic.origin.source_span.start_column == 1
    assert broken.items == ()
    assert len(valid.items) == 1
    assert type(valid.items[0]).__name__ == "IoStatement"
    assert broken.guard != valid.guard
    assert sum(type(item).__name__ == "IoStatement" for item in program.body) == 1
    source_program = build_source_program(
        parse_token_dag(dag, source_path=path, free_format=True), bundle, dag)
    restored = source_program_from_data(source_program_to_data(source_program))
    unit_node = next(node for node in restored.nodes
                     if node.syntax_class is not None
                     and node.syntax_class.value == "Program")
    choice_item = next(item for field in unit_node.fields for item in field.items
                       if isinstance(item, SourceUnitBodySyntax))
    guarded_choice = choice_item.source_order[0].child
    assert any(isinstance(arm.diagnostic, SourceSyntaxDiagnostic)
               for arm in guarded_choice.alternatives)


def test_choice_inside_nested_open_constructs_parses_via_unit_kernel():
    source = (
        "program sample\n"
        "if (.true.) then\n"
        "do i = 1, 2\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end do\nend if\nend program sample\n"
    )
    path = "/src/open-construct-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    assert len(parsed.items) == 1
    prog = parsed.items[0]
    assert isinstance(prog, Program)
    if_blk = prog.body[0]
    assert isinstance(if_blk, IfBlock)
    do_blk = if_blk.then_body[0]
    assert isinstance(do_blk, DoLoop)
    assert isinstance(do_blk.body[0], GuardedSyntaxChoice)
    assert len(do_blk.body[0].alternatives) == 2
    sp = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(sp)) == sp


def test_choice_inside_direct_do_body_keeps_arms_and_shared_continuation():
    source = (
        "program sample\n"
        "do i = 1, 2\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "print *, 3\n"
        "end do\nprint *, 4\nend program sample\n"
    )
    path = "/src/open-do-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    loop = program.body[0]
    assert type(loop).__name__ == "DoLoop"
    assert len(loop.body) == 2
    choice, shared_statement = loop.body
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [type(arm.items[0]).__name__ for arm in choice.alternatives] == [
        "IoStatement", "IoStatement"]
    assert type(shared_statement).__name__ == "IoStatement"
    assert sum(type(statement).__name__ == "IoStatement"
               for statement in loop.body) == 1
    assert type(program.body[1]).__name__ == "IoStatement"

    from src.hir.guards import GuardArena, Proof
    arena = GuardArena.from_snapshot(dag.guard_domain)
    guards = tuple(arm.guard for arm in choice.alternatives)
    assert arena.disjoint(*guards) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(*guards)) is Proof.YES

    source_program = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(source_program)) == source_program


def test_choice_inside_direct_if_then_body_shares_end_if_and_source_program():
    source = (
        "program sample\n"
        "if (.true.) then\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "print *, 3\n"
        "end if\nprint *, 4\nend program sample\n"
    )
    path = "/src/open-if-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = syntax.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    assert len(if_block.then_body) == 2
    choice, shared_then = if_block.then_body
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [type(arm.items[0]).__name__ for arm in choice.alternatives] == [
        "IoStatement", "IoStatement"]
    assert type(shared_then).__name__ == "IoStatement"
    assert sum(type(item).__name__ == "IoStatement"
               for item in if_block.then_body) == 1
    # The shared END IF closes this block once; the following statement stays
    # in the unit body rather than either guarded arm.
    assert len(program.body) == 2
    assert type(program.body[1]).__name__ == "IoStatement"

    from src.hir.guards import GuardArena, Proof
    arena = GuardArena.from_snapshot(dag.guard_domain)
    arm_guards = tuple(arm.guard for arm in choice.alternatives)
    assert arena.disjoint(*arm_guards) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(*arm_guards)) is Proof.YES

    source_program = build_source_program(syntax, bundle, dag)
    restored = source_program_from_data(source_program_to_data(source_program))
    node_map = {node.node_id: node for node in restored.nodes}
    root = restored.files[0].root_items[0]
    unit_node = node_map[root.node_id]
    unit_body = next(field.items[0] for field in unit_node.fields
                     if field.name.value == "unit_body")
    assert unit_body.source_order[0].phase.value == "execution"
    assert unit_body.source_order[1].phase.value == "execution"


def test_nested_and_adjacent_choices_in_direct_if_then_body():
    source = (
        "program sample\nif (.true.) then\n"
        "#if OUTER\n#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "#else\nprint *, 3\n#endif\n"
        "#if SECOND\nprint *, 4\n#else\nprint *, 5\n#endif\n"
        "print *, 6\nend if\nend program sample\n"
    )
    path = "/src/nested-open-if-choice.F90"
    dag = token_dag_from_source_file(
        build_source_event_file(source, path))
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    assert len(if_block.then_body) == 3
    outer, adjacent, shared = if_block.then_body
    assert isinstance(outer, GuardedSyntaxChoice)
    assert isinstance(adjacent, GuardedSyntaxChoice)
    assert isinstance(outer.alternatives[0].items[0], GuardedSyntaxChoice)
    assert type(shared).__name__ == "IoStatement"
    assert sum(type(item).__name__ == "IoStatement"
               for item in if_block.then_body) == 1


def test_malformed_direct_if_arm_keeps_diagnostic_and_valid_sibling():
    source = (
        "program sample\nif (.true.) then\n"
        "#if BROKEN\nif ( then\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend if\nend program sample\n"
    )
    path = "/src/malformed-open-if-choice.F90"
    dag = token_dag_from_source_file(
        build_source_event_file(source, path))
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    choice = if_block.then_body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    broken = next(arm for arm in choice.alternatives
                  if isinstance(arm.diagnostic, SourceSyntaxDiagnostic))
    valid = next(arm for arm in choice.alternatives
                 if isinstance(arm.diagnostic, NoSourceDiagnostic))
    assert broken.diagnostic.origin.file_id.key == (path,)
    assert broken.diagnostic.origin.source_span.start_line == 4
    assert broken.items == ()
    assert len(valid.items) == 1
    assert type(valid.items[0]).__name__ == "IoStatement"
    assert len(if_block.then_body) == 2
    assert type(if_block.then_body[1]).__name__ == "IoStatement"
    from src.hir.guards import GuardArena, Proof
    arena = GuardArena.from_snapshot(dag.guard_domain)
    assert arena.disjoint(broken.guard, valid.guard) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(broken.guard, valid.guard)) is Proof.YES


def test_direct_if_context_divergence_reports_choice_location_and_guards(monkeypatch):
    source = (
        "program sample\nif (.true.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend if\nend program sample\n"
    )
    path = "/src/divergent-if-context.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    from src.parser.parser import FortranParser
    parse_if_statement = FortranParser._parse_if_statement

    def diverge_arm_context(parser, statements):
        parse_if_statement(parser, statements)
        if statements and type(statements[-1]).__name__ == "IoStatement":
            # Inject a branch-local parser fact to exercise this reachable
            # refusal path without assigning that effect to Fortran syntax.
            parser._param_values["test_branch_context"] = statements[-1].line

    monkeypatch.setattr(FortranParser, "_parse_if_statement", diverge_arm_context)
    try:
        parse_token_dag(dag, source_path=path, free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError("context-divergent IF arms were merged")
    assert f"{path}:4:" in message
    assert "under guards" in message
    assert "context-preserving statements" in message


def test_module_contained_procedure_if_choice_parses_via_unit_kernel():
    source = (
        "module sample\ncontains\nsubroutine run()\n"
        "if (.true.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\nend subroutine run\nend module sample\n"
    )
    path = "/src/module-contained-if-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    assert len(parsed.items) == 1
    mod = parsed.items[0]
    assert isinstance(mod, Module) and len(mod.contains) == 1
    if_blk = mod.contains[0].body[0]
    assert isinstance(if_blk, IfBlock)
    assert isinstance(if_blk.then_body[0], GuardedSyntaxChoice)
    assert len(if_blk.then_body[0].alternatives) == 2
    sp = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(sp)) == sp


def test_main_program_contained_procedure_if_choice_parses_via_unit_kernel():
    source = (
        "program host\ncontains\nsubroutine run()\n"
        "if (.true.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\nend subroutine run\nend program host\n"
    )
    path = "/src/internal-procedure-if-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    assert len(parsed.items) == 1
    prog = parsed.items[0]
    assert isinstance(prog, Program) and len(prog.contains) == 1
    if_blk = prog.contains[0].body[0]
    assert isinstance(if_blk, IfBlock)
    assert isinstance(if_blk.then_body[0], GuardedSyntaxChoice)
    assert len(if_blk.then_body[0].alternatives) == 2
    sp = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(sp)) == sp


def test_guarded_parser_deep_nested_open_construct_choice_and_source_program():
    source = (
        "module m_deep\ncontains\nsubroutine s(n)\n"
        "integer :: n, i\n"
        "do i = 1, n\n"
        "if (i > 0) then\n"
        "#if DEEP\nprint *, i\n#else\nprint *, -i\n#endif\n"
        "end if\nend do\n"
        "end subroutine s\nend module m_deep\n"
    )
    path = "/src/deep-nested.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None, lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    mod = parsed.items[0]
    assert isinstance(mod, Module)
    do_blk = mod.contains[0].body[1]
    assert isinstance(do_blk, DoLoop)
    if_blk = do_blk.body[0]
    assert isinstance(if_blk, IfBlock)
    assert isinstance(if_blk.then_body[0], GuardedSyntaxChoice)
    sp = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(sp)) == sp


def test_choice_inside_direct_if_else_body_keeps_else_and_shared_suffix():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\nelse\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend if\nprint *, 4\nend program sample\n"
    )
    path = "/src/open-if-else-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = syntax.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    assert len(if_block.then_body) == 1
    assert type(if_block.then_body[0]).__name__ == "IoStatement"
    assert len(if_block.else_body) == 2
    choice, shared_else = if_block.else_body
    assert isinstance(choice, GuardedSyntaxChoice)
    assert [type(arm.items[0]).__name__ for arm in choice.alternatives] == [
        "IoStatement", "IoStatement"]
    assert type(shared_else).__name__ == "IoStatement"
    assert len(program.body) == 2
    assert type(program.body[1]).__name__ == "IoStatement"
    from src.hir.guards import GuardArena, Proof
    arena = GuardArena.from_snapshot(dag.guard_domain)
    guards = tuple(arm.guard for arm in choice.alternatives)
    assert arena.disjoint(*guards) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(*guards)) is Proof.YES

    source_program = build_source_program(syntax, bundle, dag)
    restored = source_program_from_data(source_program_to_data(source_program))
    assert restored == source_program


def test_nested_and_adjacent_choices_inside_direct_if_else_body():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\nelse\n"
        "#if OUTER\n#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "#else\nprint *, 3\n#endif\n"
        "#if SECOND\nprint *, 4\n#else\nprint *, 5\n#endif\n"
        "print *, 6\nend if\nend program sample\n"
    )
    path = "/src/nested-open-if-else-choice.F90"
    parsed = parse_token_dag(
        token_dag_from_source_file(build_source_event_file(source, path)),
        source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    assert len(if_block.else_body) == 3
    outer, adjacent, shared = if_block.else_body
    assert isinstance(outer, GuardedSyntaxChoice)
    assert isinstance(adjacent, GuardedSyntaxChoice)
    assert isinstance(outer.alternatives[0].items[0], GuardedSyntaxChoice)
    assert type(shared).__name__ == "IoStatement"


def test_malformed_direct_if_else_arm_keeps_diagnostic_and_valid_sibling():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\nelse\n"
        "#if BROKEN\nif ( then\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend if\nend program sample\n"
    )
    path = "/src/malformed-open-if-else-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    choice = if_block.else_body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    broken = next(arm for arm in choice.alternatives
                  if isinstance(arm.diagnostic, SourceSyntaxDiagnostic))
    valid = next(arm for arm in choice.alternatives
                 if isinstance(arm.diagnostic, NoSourceDiagnostic))
    assert broken.diagnostic.origin.file_id.key == (path,)
    assert broken.diagnostic.origin.source_span.start_line == 6
    assert broken.items == ()
    assert len(valid.items) == 1
    assert type(valid.items[0]).__name__ == "IoStatement"
    assert len(if_block.else_body) == 2
    assert type(if_block.else_body[1]).__name__ == "IoStatement"


def test_choice_inside_direct_if_elseif_body_resumes_shared_if_tail():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "print *, 3\n"
        "else if (.true.) then\nprint *, 4\n"
        "else\nprint *, 5\nend if\n"
        "print *, 6\nend program sample\n"
    )
    path = "/src/open-if-elseif-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = syntax.items[0]
    assert isinstance(program, Program)
    if_block = program.body[0]
    assert type(if_block).__name__ == "IfBlock"
    assert len(if_block.else_if_blocks) == 2
    first_elseif, second_elseif = if_block.else_if_blocks
    assert first_elseif.condition is not None
    assert len(first_elseif.then_body) == 2
    choice, shared = first_elseif.then_body
    assert isinstance(choice, GuardedSyntaxChoice)
    assert type(shared).__name__ == "IoStatement"
    assert len(second_elseif.then_body) == 1
    assert type(second_elseif.then_body[0]).__name__ == "IoStatement"
    assert len(if_block.else_body) == 1
    assert type(if_block.else_body[0]).__name__ == "IoStatement"
    assert len(program.body) == 2
    assert type(program.body[1]).__name__ == "IoStatement"

    from src.hir.guards import GuardArena, Proof
    arena = GuardArena.from_snapshot(dag.guard_domain)
    guards = tuple(arm.guard for arm in choice.alternatives)
    assert arena.disjoint(*guards) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(*guards)) is Proof.YES
    source_program = build_source_program(syntax, bundle, dag)
    assert source_program_from_data(source_program_to_data(source_program)) == source_program
    branch_literal_values = [
        field.items[0].value
        for node in source_program.nodes if node.syntax_class.value == "Literal"
        for field in node.fields if field.field_key == ("value",) and field.items
        and isinstance(field.items[0], SourceScalarValue)
        and type(field.items[0].value) is int
    ]
    assert branch_literal_values.count(1) == 1
    assert branch_literal_values.count(2) == 1
    assert branch_literal_values.count(3) == 1

    # Repeated collector wrappers around one exact slot are benign. A distinct
    # slot record that merely reuses the same projected AST object remains
    # ambiguous and must be rejected.
    import pytest
    from dataclasses import replace
    from src.parser.guarded import GuardedNativeExpressionSlot

    shared_slot = next(
        entry for entry in syntax.native_expression_slots
        if type(entry.slot.projected).__name__ == "Literal"
        and entry.slot.projected.value == 1
    )
    cloned_slot = replace(shared_slot.slot)
    distinct_wrapper = GuardedNativeExpressionSlot(
        cloned_slot, shared_slot.outer_guard, shared_slot.outer_arm_path)
    malformed_syntax = replace(
        syntax,
        native_expression_slots=(*syntax.native_expression_slots, distinct_wrapper))
    with pytest.raises(ValueError, match="multiple exact field slots"):
        build_source_program(malformed_syntax, bundle, dag)

    conflicting_wrapper = GuardedNativeExpressionSlot(
        shared_slot.slot, arena.false(), shared_slot.outer_arm_path)
    conflicting_syntax = replace(
        syntax,
        native_expression_slots=(*syntax.native_expression_slots,
                                conflicting_wrapper))
    with pytest.raises(ValueError, match="conflicting source provenance"):
        build_source_program(conflicting_syntax, bundle, dag)


def test_nested_and_adjacent_choices_inside_direct_if_elseif_body():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if OUTER\n#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "#else\nprint *, 3\n#endif\n"
        "#if SECOND\nprint *, 4\n#else\nprint *, 5\n#endif\n"
        "print *, 6\nelse\nprint *, 7\nend if\nend program sample\n"
    )
    path = "/src/nested-open-if-elseif-choice.F90"
    parsed = parse_token_dag(
        token_dag_from_source_file(build_source_event_file(source, path)),
        source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    first_elseif = program.body[0].else_if_blocks[0]
    assert len(first_elseif.then_body) == 3
    outer, adjacent, shared = first_elseif.then_body
    assert isinstance(outer, GuardedSyntaxChoice)
    assert isinstance(adjacent, GuardedSyntaxChoice)
    assert isinstance(outer.alternatives[0].items[0], GuardedSyntaxChoice)
    assert type(shared).__name__ == "IoStatement"


def test_malformed_direct_if_elseif_arm_keeps_diagnostic_and_valid_sibling():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if BROKEN\nif ( then\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend if\nend program sample\n"
    )
    path = "/src/malformed-open-if-elseif-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    assert isinstance(program, Program)
    first_elseif = program.body[0].else_if_blocks[0]
    choice = first_elseif.then_body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    broken = next(arm for arm in choice.alternatives
                  if isinstance(arm.diagnostic, SourceSyntaxDiagnostic))
    valid = next(arm for arm in choice.alternatives
                 if isinstance(arm.diagnostic, NoSourceDiagnostic))
    assert broken.diagnostic.origin.file_id.key == (path,)
    assert broken.diagnostic.origin.source_span.start_line == 6
    assert broken.items == ()
    assert len(valid.items) == 1
    assert type(valid.items[0]).__name__ == "IoStatement"
    assert len(first_elseif.then_body) == 2
    assert type(first_elseif.then_body[1]).__name__ == "IoStatement"


def test_elseif_context_divergence_reports_choice_location_and_guards(monkeypatch):
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\nend program sample\n"
    )
    path = "/src/divergent-if-elseif-context.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    from src.parser.parser import FortranParser
    parse_if_statement = FortranParser._parse_if_statement

    def diverge_arm_context(parser, statements):
        parse_if_statement(parser, statements)
        if statements and type(statements[-1]).__name__ == "IoStatement":
            parser._param_values["test_branch_context"] = statements[-1].line

    monkeypatch.setattr(FortranParser, "_parse_if_statement", diverge_arm_context)
    try:
        parse_token_dag(dag, source_path=path, free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError("context-divergent ELSEIF arms were merged")
    assert f"{path}:6:" in message
    assert "under guards" in message
    assert "context-preserving statements" in message


def test_nested_elseif_phase_error_reports_effective_inherited_guard():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if OUTER\nif (.true.) then\n"
        "#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\n#else\nprint *, 3\n#endif\n"
        "end if\nend program sample\n"
    )
    path = "/src/nested-elseif-phase-error.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))

    def nested_choices(items):
        for item in items:
            if isinstance(item, SourceChoice):
                yield item
                for alternative in item.alternatives:
                    yield from nested_choices(alternative.items)

    choices = tuple(nested_choices(dag.items))
    outer, inner = choices[:2]
    from src.hir.guards import GuardArena
    arena = GuardArena.from_snapshot(dag.guard_domain)
    expected = arena.and_(outer.alternatives[0].guard,
                          inner.alternatives[0].guard).expression_key
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    outer_syntax_choice = program.body[0].else_if_blocks[0].then_body[0]
    assert isinstance(outer_syntax_choice, GuardedSyntaxChoice)
    rejected_arm = outer_syntax_choice.alternatives[0]
    assert isinstance(rejected_arm.diagnostic, SourceSyntaxDiagnostic)
    assert "unsupported choice after the active ELSEIF body" in rejected_arm.diagnostic.message
    assert repr(expected) in rejected_arm.diagnostic.message


def test_nested_elseif_prefix_error_reports_effective_inherited_guard():
    source = (
        "program sample\nif (.true.) then\nprint *, 0\n"
        "else if (.false.) then\n"
        "#if OUTER\nelse if (.true.) then\n"
        "#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "#else\nprint *, 3\n#endif\n"
        "end if\nend program sample\n"
    )
    path = "/src/nested-elseif-prefix-error.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))

    def nested_choices(items):
        for item in items:
            if isinstance(item, SourceChoice):
                yield item
                for alternative in item.alternatives:
                    yield from nested_choices(alternative.items)

    choices = tuple(nested_choices(dag.items))
    outer, inner = choices[:2]
    from src.hir.guards import GuardArena
    arena = GuardArena.from_snapshot(dag.guard_domain)
    expected = arena.and_(outer.alternatives[0].guard,
                          inner.alternatives[0].guard).expression_key
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = parsed.items[0]
    outer_syntax_choice = program.body[0].else_if_blocks[0].then_body[0]
    assert isinstance(outer_syntax_choice, GuardedSyntaxChoice)
    rejected_arm = outer_syntax_choice.alternatives[0]
    assert isinstance(rejected_arm.diagnostic, SourceSyntaxDiagnostic)
    assert "unsupported choice outside the active ELSEIF body" in rejected_arm.diagnostic.message
    assert repr(expected) in rejected_arm.diagnostic.message


def test_nested_and_adjacent_choices_inside_do_keep_single_common_tail():
    source = (
        "program sample\ndo i = 1, 2\n"
        "#if OUTER\n#if INNER\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "#else\nprint *, 3\n#endif\n"
        "#if NEXT\nprint *, 4\n#else\nprint *, 5\n#endif\n"
        "print *, 6\nend do\nend program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/nested-do-choices.F90"))
    program = parse_token_dag(
        dag, source_path="/src/nested-do-choices.F90", free_format=True).items[0]
    loop = program.body[0]
    assert type(loop).__name__ == "DoLoop"
    outer, adjacent, common = loop.body
    assert isinstance(outer, GuardedSyntaxChoice)
    assert isinstance(outer.alternatives[0].items[0], GuardedSyntaxChoice)
    assert isinstance(adjacent, GuardedSyntaxChoice)
    assert type(common).__name__ == "IoStatement"
    assert sum(type(statement).__name__ == "IoStatement"
               for statement in loop.body) == 1


def test_malformed_do_arm_keeps_guarded_diagnostic_and_valid_sibling():
    source = (
        "program sample\ndo i = 1, 2\n"
        "#if BROKEN\nif ( then\n#else\nprint *, 2\n#endif\n"
        "print *, 3\nend do\nend program sample\n"
    )
    path = "/src/malformed-do-arm.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    loop = parsed.items[0].body[0]
    choice = loop.body[0]
    assert isinstance(choice, GuardedSyntaxChoice)
    broken, valid = choice.alternatives
    assert isinstance(broken.diagnostic, SourceSyntaxDiagnostic)
    assert broken.diagnostic.origin.file_id.key == (path,)
    assert broken.diagnostic.origin.source_span.start_line == 4
    assert "Expected DELIMITER" in broken.diagnostic.message
    assert isinstance(valid.diagnostic, NoSourceDiagnostic)
    assert type(valid.items[0]).__name__ == "IoStatement"
    assert type(loop.body[1]).__name__ == "IoStatement"


def test_prefix_parser_error_is_not_hidden_by_following_guarded_choice():
    source = (
        "program sample\nif (\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/prefix-error-choice.F90"))
    try:
        parse_token_dag(dag, source_path="/src/prefix-error-choice.F90",
                        free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError("prefix parser error was hidden by branch handling")
    assert "/src/prefix-error-choice.F90:" in message
    assert "under guard" in message
    assert "prefix before guarded choice" in message


def test_unit_body_choice_projects_and_roundtrips_through_source_program():
    source = (
        "program sample\n"
        "#if FEATURE\ninteger :: value\n#else\nreal :: value\n#endif\n"
        "print *, value\nend program sample\n"
    )
    path = "/src/unit-body-source-program.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    restored = source_program_from_data(source_program_to_data(program))
    root = restored.files[0].root_items[0]
    node_map = {node.node_id: node for node in restored.nodes}
    unit = node_map[root.node_id]
    body_field = next(field for field in unit.fields
                      if field.name.value == "unit_body")
    body = body_field.items[0]
    assert len(body.source_order) == 2
    assert type(body.source_order[0].child).__name__ == "SourceChoice"
    assert body.source_order[1].phase.value == "execution"


def test_unit_body_choice_preserves_per_arm_specification_execution_phase():
    source = (
        "program sample\n"
        "#if SPEC_ARM\ninteger :: value\n"
        "#else\nvalue = 1\n#endif\n"
        "print *, value\nend program sample\n"
    )
    path = "/src/mixed-phase-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    restored = source_program_from_data(source_program_to_data(program))
    node_map = {node.node_id: node for node in restored.nodes}
    root = restored.files[0].root_items[0]
    unit = node_map[root.node_id]
    body = next(field.items[0] for field in unit.fields
                if field.name.value == "unit_body")
    guarded = body.source_order[0]
    assert guarded.phase.value == "guarded"
    assert [tuple(phase.value for phase in arm.item_phases)
            for arm in guarded.alternative_phases] == [
                ("specification",), ("execution",)]


def test_sourceprogram_codec_rejects_tampered_guarded_body_phase():
    source = (
        "program p\n#if SPEC_ARM\ninteger :: value\n#else\n"
        "value = 1\n#endif\nend program p\n"
    )
    path = "/src/tampered-phase.f90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(syntax, bundle, dag)
    encoded = source_program_to_data(program)
    program_node = next(node for node in encoded["nodes"]
                        if node["syntax_class"]["value"] == "Program")
    body_field = next(field for field in program_node["fields"]
                      if field["field_key"] == ["body"])
    body = body_field["items"][0]
    alternative_phase = body["source_order"][0]["alternative_phases"][0]
    assert alternative_phase["item_phases"][0]["value"] == "specification"
    alternative_phase["item_phases"][0]["value"] = "execution"

    try:
        source_program_from_data(encoded)
    except ValueError as error:
        assert "phase does not match syntax item" in str(error)
    else:
        raise AssertionError("codec accepted a phase that contradicts syntax")


def test_subroutine_dummy_choice_preserves_slot_tokens_and_alt_return_offset():
    source = (
        "subroutine worker(*, &\n"
        "#if FEATURE\n left, &\n"
        "#else\n *, &\n"
        "#endif\n tail)\n"
        "end subroutine worker\n"
    )
    path = "/src/dummy-choice-subroutine.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    subroutine = parsed.items[0]
    assert isinstance(subroutine, Subroutine)
    assert len(subroutine.params) == 3
    assert subroutine.params[0] == {"type": "alt_return", "index": 1}
    choice = subroutine.params[1]
    assert isinstance(choice, SourceFieldValueChoice)
    assert subroutine.params[2] == {"type": "variable", "name": "TAIL"}
    arena = GuardArena.from_snapshot(dag.guard_domain)
    guards = tuple(arm.guard for arm in choice.alternatives)
    assert arena.disjoint(*guards) is Proof.YES
    assert arena.implies(arena.true(), arena.or_(*guards)) is Proof.YES

    named_arm = choice.alternatives[0]
    star_arm = choice.alternatives[1]
    assert isinstance(named_arm.value, SourceSequenceValue)
    assert isinstance(star_arm.value, SourceSequenceValue)
    named_dummy = named_arm.value.items[0]
    star_dummy = star_arm.value.items[0]
    assert isinstance(named_dummy, SourceDummyArgument)
    assert isinstance(star_dummy, SourceDummyArgument)
    assert named_dummy.node_id.origin == named_dummy.source_tokens[0].origin
    assert tuple(token.spelling for token in named_dummy.source_tokens) == ("left",)
    assert any(token.spelling == "*" for token in star_dummy.source_tokens)
    assert dict((entry.key, getattr(entry.value, "value", None))
                for entry in star_dummy.value.entries)["index"] == 2

    program = build_source_program(parsed, bundle, dag)
    subroutine_node = next(node for node in program.nodes
                           if node.syntax_class.value == "Subroutine")
    assert all(field.field_key != ("alternate_returns",)
               for field in subroutine_node.fields)
    params_field = next(field for field in subroutine_node.fields
                        if field.field_key == ("params",))
    assert isinstance(params_field.items[0], SourceDummyArgument)
    assert isinstance(params_field.items[1], SourceFieldValueChoice)
    assert isinstance(params_field.items[2], SourceDummyArgument)
    assert tuple(token.spelling for token in params_field.items[0].source_tokens) == ("*",)
    assert tuple(token.spelling for token in params_field.items[2].source_tokens) == ("tail",)
    encoded = source_program_to_data(program)
    decoded = source_program_from_data(encoded)
    assert decoded == program


def test_subroutine_alternate_return_max_is_not_persisted_as_unconditional_fact():
    source = (
        "subroutine mixed(before, &\n"
        "#if FEATURE\n *, &\n"
        "#else\n ordinary, &\n"
        "#endif\n tail)\n"
        "end subroutine mixed\n"
    )
    path = "/src/guarded-alternate-return-count.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    subroutine = parsed.items[0]
    assert isinstance(subroutine, Subroutine)
    # This legacy parser field is a max-count compatibility projection.
    assert subroutine.alternate_returns == 1

    program = build_source_program(parsed, bundle, dag)
    node = next(node for node in program.nodes
                if node.syntax_class.value == "Subroutine")
    assert all(field.field_key != ("alternate_returns",)
               for field in node.fields)
    params = next(field.items for field in node.fields
                  if field.field_key == ("params",))
    choice = next(item for item in params
                  if isinstance(item, SourceFieldValueChoice))

    def count_alternate_returns(value):
        if isinstance(value, SourceDummyArgument):
            return int(any(entry.key == "type"
                           and entry.value == SourceScalarValue("alt_return")
                           for entry in value.value.entries))
        if isinstance(value, SourceSequenceValue):
            return sum(count_alternate_returns(item) for item in value.items)
        if isinstance(value, SourceFieldValueChoice):
            raise AssertionError("count each field-choice arm separately")
        return 0

    assert sorted(count_alternate_returns(arm.value)
                  for arm in choice.alternatives) == [0, 1]
    assert source_program_from_data(source_program_to_data(program)) == program


def test_function_dummy_choice_preserves_common_header_slots_and_roundtrips():
    source = (
        "function calculate(before, &\n"
        "#if FEATURE\n left, &\n"
        "#else\n right, &\n"
        "#endif\n after)\n"
        "end function calculate\n"
    )
    path = "/src/dummy-choice-function.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    function = parsed.items[0]
    assert type(function).__name__ == "Function"
    assert function.params[0] == {"type": "variable", "name": "BEFORE"}
    assert isinstance(function.params[1], SourceFieldValueChoice)
    assert function.params[2] == {"type": "variable", "name": "AFTER"}
    program = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_function_dummy_choice_keeps_invalid_alternate_return_arm_local():
    source = (
        "function calculate(before, &\n"
        "#if INVALID\n *, &\n"
        "#else\n value, &\n"
        "#endif\n after)\n"
        "end function calculate\n"
    )
    path = "/src/dummy-choice-function-error.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    choice = parsed.items[0].params[1]
    assert isinstance(choice, SourceFieldValueChoice)
    malformed = next(arm for arm in choice.alternatives
                      if isinstance(arm.diagnostic, SourceSyntaxDiagnostic))
    valid = next(arm for arm in choice.alternatives
                 if isinstance(arm.diagnostic, NoSourceDiagnostic))
    assert malformed.guard in {arm.guard for arm in choice.alternatives}
    assert malformed.diagnostic.origin.file_id.key == (path,)
    assert malformed.diagnostic.origin.source_span.start_line == 3
    assert "unexpected token" in malformed.diagnostic.message
    assert isinstance(valid.value, SourceSequenceValue)
    assert isinstance(valid.value.items[0], SourceDummyArgument)
    program = build_source_program(parsed, bundle, dag)
    assert source_program_from_data(source_program_to_data(program)) == program


def test_shared_alternate_return_suffix_has_guarded_configuration_index():
    source = (
        "subroutine worker(*, &\n"
        "#if FEATURE\n *, &\n"
        "#else\n named, &\n"
        "#endif\n *)\n"
        "end subroutine worker\n"
    )
    path = "/src/dummy-choice-alt-return-suffix.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    subroutine = parsed.items[0]
    assert isinstance(subroutine, Subroutine)
    # The parser's compatibility dict keeps the maximum ordinal; SourceProgram
    # below carries the authoritative guard-dependent ordinal.
    assert subroutine.params[-1] == {"type": "alt_return", "index": 3}

    program = build_source_program(parsed, bundle, dag)
    node = next(node for node in program.nodes
                if node.syntax_class.value == "Subroutine")
    params = next(field.items for field in node.fields
                  if field.field_key == ("params",))
    suffix = params[-1]
    assert isinstance(suffix, SourceDummyArgument)
    index = next(entry.value for entry in suffix.value.entries
                 if entry.key == "index")
    assert isinstance(index, SourceGuardedOrdinal)
    assert index.base == 2
    assert len(index.increments) == 1
    term = index.increments[0]
    assert term.increment == 1
    choice = params[1]
    assert isinstance(choice, SourceFieldValueChoice)
    enabled, disabled = (alternative.guard
                         for alternative in choice.alternatives)
    arena = GuardArena.from_snapshot(program.guard_domain)

    def ordinal_under(guard):
        return index.base + sum(
            term.increment for term in index.increments
            if arena.implies(guard, term.guard) is Proof.YES)

    assert ordinal_under(enabled) == 3
    assert ordinal_under(disabled) == 2
    assert source_program_from_data(source_program_to_data(program)) == program

    encoded = source_program_to_data(program)

    def record(value, name):
        if isinstance(value, dict):
            if value.get("record") == name:
                return value
            for child in value.values():
                found = record(child, name)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = record(child, name)
                if found is not None:
                    return found
        return None

    def freeze_guard_part(value):
        if isinstance(value, list):
            return tuple(freeze_guard_part(item) for item in value)
        return value

    def thaw_guard_part(value):
        if isinstance(value, tuple):
            return [thaw_guard_part(item) for item in value]
        return value

    bad_key = deepcopy(encoded)
    guarded_ordinal = record(bad_key, "SourceGuardedOrdinal")
    assert guarded_ordinal is not None
    guarded_ordinal["increments"][0]["source_choice_key"] = ["missing-choice"]
    try:
        source_program_from_data(bad_key)
    except ValueError as error:
        assert "no unique preceding dummy choice" in str(error)
    else:
        raise AssertionError("codec accepted a guarded ordinal with no source choice")

    bad_increment = deepcopy(encoded)
    guarded_ordinal = record(bad_increment, "SourceGuardedOrdinal")
    assert guarded_ordinal is not None
    guarded_ordinal["increments"][0]["increment"] = 99
    try:
        source_program_from_data(bad_increment)
    except ValueError as error:
        assert "differs from preceding dummy choices" in str(error)
    else:
        raise AssertionError("codec accepted a tampered guarded ordinal increment")

    missing_increment = deepcopy(encoded)
    guarded_ordinal = record(missing_increment, "SourceGuardedOrdinal")
    assert guarded_ordinal is not None
    guarded_ordinal["increments"] = []
    try:
        source_program_from_data(missing_increment)
    except ValueError as error:
        assert "differs from preceding dummy choices" in str(error)
    else:
        raise AssertionError("codec accepted a missing guarded ordinal increment")

    bad_guard = deepcopy(encoded)
    guarded_ordinal = record(bad_guard, "SourceGuardedOrdinal")
    assert guarded_ordinal is not None
    guarded_ordinal["increments"][0]["guard"]["expression_key"] = ["bool", 1]
    try:
        source_program_from_data(bad_guard)
    except ValueError as error:
        assert "outside its source-choice arm" in str(error)
    else:
        raise AssertionError("codec accepted a guarded ordinal outside its choice arm")


def test_nested_dummy_choices_preserve_alternate_return_ordinals_in_source_program():
    source = (
        "subroutine worker(*, &\n"
        "#if FEATURE_A\n *, &\n#else\n name_a, &\n#endif\n"
        "#if FEATURE_B\n"
        "#if FEATURE_C\n *, &\n#else\n name_c, &\n#endif\n"
        " *, &\n#else\n name_b, &\n#endif\n"
        " *)\nend subroutine worker\n"
    )
    path = "/src/nested-dummy-alt-return.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(parsed, bundle, dag)
    restored = source_program_from_data(source_program_to_data(program))
    assert restored == program

    params = next(field.items for node in program.nodes
                  if node.syntax_class.value == "Subroutine"
                  for field in node.fields if field.field_key == ("params",))
    choices = tuple(value for item in params
                    for value in _test_field_choices(item))
    by_line = {choice.origin.source_span.start_line: choice
               for choice in choices}
    choice_a, choice_b, choice_c = by_line[2], by_line[7], by_line[8]
    arena = GuardArena.from_snapshot(program.guard_domain)
    event_guards = {
        event.payload.arm_id: event.guard
        for source_file in program.files for event in source_file.events
        if isinstance(event.payload, SourceConditionalArmEvent)
    }
    for choice in choices:
        assert all(arm.arm_id in event_guards for arm in choice.alternatives)
        assert all(arm.guard == event_guards[arm.arm_id]
                   for arm in choice.alternatives)
        assert choice.source_guard == arena.or_(
            *(event_guards[arm.arm_id] for arm in choice.alternatives))

    def arm_for(choice, selected):
        return next(arm.guard for arm in choice.alternatives
                    if bool(arm.source_tokens[0].spelling.strip() == "*") is selected)

    def selected_guard(a_on, b_on, c_on):
        guards = [arm_for(choice_a, a_on), arm_for(choice_b, b_on)]
        if b_on:
            guards.append(arm_for(choice_c, c_on))
        return arena.and_(*guards)

    def collect_dummies(value, guard, output):
        if isinstance(value, SourceDummyArgument):
            payload = {entry.key: entry.value for entry in value.value.entries}
            if payload.get("type") == SourceScalarValue("alt_return"):
                output.append((guard, payload["index"]))
        elif isinstance(value, SourceSequenceValue):
            for child in value.items:
                collect_dummies(child, guard, output)
        elif isinstance(value, SourceFieldValueChoice):
            for arm in value.alternatives:
                collect_dummies(arm.value, arena.and_(guard, arm.guard), output)

    dummy_indices = []
    for item in params:
        collect_dummies(item, arena.true(), dummy_indices)

    def value_under(index, guard):
        if isinstance(index, SourceScalarValue):
            return index.value
        assert isinstance(index, SourceGuardedOrdinal)
        return index.base + sum(
            term.increment for term in index.increments
            if arena.implies(guard, term.guard) is Proof.YES)

    for a_on in (False, True):
        for b_on in (False, True):
            for c_on in ((False, True) if b_on else (False,)):
                guard = selected_guard(a_on, b_on, c_on)
                active = [value_under(index, guard)
                          for item_guard, index in dummy_indices
                          if arena.implies(guard, item_guard) is Proof.YES]
                assert active == list(range(1, len(active) + 1))
    a_true_b_true = selected_guard(True, True, True)
    a_false_b_true = selected_guard(False, True, True)
    active_nested = [value_under(index, a_true_b_true)
                     for item_guard, index in dummy_indices
                     if arena.implies(a_true_b_true, item_guard) is Proof.YES]
    assert 3 in active_nested
    active_nested_without_a = [value_under(index, a_false_b_true)
                               for item_guard, index in dummy_indices
                               if arena.implies(a_false_b_true, item_guard) is Proof.YES]
    assert 2 in active_nested_without_a


def _test_field_choices(value):
    if isinstance(value, SourceFieldValueChoice):
        yield value
        for alternative in value.alternatives:
            yield from _test_field_choices(alternative.value)
    elif isinstance(value, SourceDummyArgument):
        yield from _test_field_choices(value.value)
    elif isinstance(value, SourceSequenceValue):
        for child in value.items:
            yield from _test_field_choices(child)
    elif isinstance(value, SourceMappingValue):
        for entry in value.entries:
            yield from _test_field_choices(entry.value)


def test_nested_source_choice_domain_is_parent_guard_not_first_arm():
    source = (
        "#if OUTER\n"
        "integer :: left\n"
        "#if INNER\n"
        "integer :: nested_left\n"
        "#else\n"
        "integer :: nested_right\n"
        "#endif\n"
        "#else\n"
        "integer :: right\n"
        "#endif\n"
    )
    path = "/src/nested-source-choice-domain.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)

    def choices(items):
        for item in items:
            if isinstance(item, SourceChoice):
                yield item
                for alternative in item.alternatives:
                    yield from choices(alternative.items)

    outer = next(choices(dag.items))
    inner = next(choice for alternative in outer.alternatives
                 for choice in choices(alternative.items))
    arena = GuardArena.from_snapshot(dag.guard_domain)
    outer_true = outer.alternatives[0]
    assert arena.equivalent(inner.source_guard, outer_true.guard) is Proof.YES
    assert arena.equivalent(
        inner.source_guard,
        arena.or_(*(alternative.guard for alternative in inner.alternatives)),
    ) is Proof.YES
    assert arena.implies(inner.alternatives[0].guard, outer_true.guard) is Proof.YES
    assert arena.implies(inner.alternatives[1].guard, outer_true.guard) is Proof.YES


def test_guarded_ordinal_adds_independent_dummy_choices_without_products():
    source = (
        "subroutine worker(*, &\n"
        "#if FEATURE_A\n *, &\n"
        "#else\n name_a, &\n"
        "#endif\n"
        "#if FEATURE_B\n *, &\n"
        "#else\n name_b, &\n"
        "#endif\n *)\n"
        "end subroutine worker\n"
    )
    path = "/src/independent-dummy-ordinal-choices.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(parsed, bundle, dag)
    node = next(node for node in program.nodes
                if node.syntax_class.value == "Subroutine")
    params = next(field.items for field in node.fields
                  if field.field_key == ("params",))
    suffix = params[-1]
    assert isinstance(suffix, SourceDummyArgument)
    index = next(entry.value for entry in suffix.value.entries
                 if entry.key == "index")
    assert isinstance(index, SourceGuardedOrdinal)
    assert index.base == 2
    assert len(index.increments) == 2
    assert len({term.source_choice_key for term in index.increments}) == 2

    arena = GuardArena.from_snapshot(program.guard_domain)
    choice_a, choice_b = (item for item in params
                          if isinstance(item, SourceFieldValueChoice))
    b_star = choice_b.alternatives[0].value.items[0]
    assert isinstance(b_star, SourceDummyArgument)
    b_index = next(entry.value for entry in b_star.value.entries
                   if entry.key == "index")
    assert isinstance(b_index, SourceGuardedOrdinal)
    assert b_index.base == 2
    assert len(b_index.increments) == 1
    for a_arm, expected_index in zip(choice_a.alternatives, (3, 2)):
        assert arena.implies(
            arena.and_(a_arm.guard, choice_b.alternatives[0].guard),
            b_star.source_guard) is Proof.YES
        assert b_index.base + sum(
            term.increment for term in b_index.increments
            if arena.implies(a_arm.guard, term.guard) is Proof.YES
        ) == expected_index
    choice_b_on_a, choice_b_off_a = choice_b, choice_b
    both_enabled = arena.and_(choice_a.alternatives[0].guard,
                              choice_b_on_a.alternatives[0].guard)
    only_a = arena.and_(choice_a.alternatives[0].guard,
                        choice_b_on_a.alternatives[1].guard)
    only_b = arena.and_(choice_a.alternatives[1].guard,
                        choice_b_off_a.alternatives[0].guard)
    neither = arena.and_(choice_a.alternatives[1].guard,
                         choice_b_off_a.alternatives[1].guard)

    def ordinal_under(guard):
        return index.base + sum(
            term.increment for term in index.increments
            if arena.implies(guard, term.guard) is Proof.YES)

    assert ordinal_under(both_enabled) == 4
    assert ordinal_under(only_a) == 3
    assert ordinal_under(only_b) == 3
    assert ordinal_under(neither) == 2
    assert source_program_from_data(source_program_to_data(program)) == program


def test_independent_dummy_choices_factor_linearly_through_source_program():
    def instances(value, kind):
        if isinstance(value, kind):
            yield value
        if is_dataclass(value):
            for field in fields(value):
                yield from instances(getattr(value, field.name), kind)
        elif isinstance(value, (tuple, list)):
            for item in value:
                yield from instances(item, kind)

    for count in range(1, 7):
        source = "subroutine worker(before, &\n" + "".join(
            f"#if FEATURE_{index}\n left_{index}, &\n"
            f"#else\n right_{index}, &\n#endif\n"
            for index in range(count)
        ) + "tail)\nend subroutine worker\n"
        path = f"/src/linear-dummy-choices-{count}.F90"
        bundle = build_source_event_bundle(
            source, path, lambda _path, _including: None,
            lambda _path: None)
        dag = token_dag_from_source_bundle(bundle)
        parsed = parse_token_dag(dag, source_path=path, free_format=True)
        program = build_source_program(parsed, bundle, dag)

        source_choices = tuple(instances(dag.items, SourceChoice))
        field_choices = tuple(instances(program, SourceFieldValueChoice))
        assert len(source_choices) == count
        assert len(field_choices) == count
        for choice_index, (source_choice, field_choice) in enumerate(
                zip(source_choices, field_choices)):
            assert tuple((arm.arm_id, arm.guard)
                         for arm in source_choice.alternatives) == tuple(
                (arm.arm_id, arm.guard) for arm in field_choice.alternatives)
            expected_names = (
                f"left_{choice_index},".upper(),
                f"right_{choice_index},".upper(),
            )
            assert tuple("".join(token.spelling for token in arm.items
                                 if hasattr(token, "spelling")).strip().upper()
                         for arm in source_choice.alternatives) == expected_names
        assert source_program_from_data(source_program_to_data(program)) == program


def test_fixed_form_dummy_choices_factor_linearly_with_guarded_ordinals():
    def instances(value, kind):
        if isinstance(value, kind):
            yield value
        if is_dataclass(value):
            for field in fields(value):
                yield from instances(getattr(value, field.name), kind)
        elif isinstance(value, (tuple, list)):
            for item in value:
                yield from instances(item, kind)

    for count in range(1, 7):
        source = "      SUBROUTINE WORKER(*,\n" + "".join(
            f"#if FEATURE_{index}\n     1 *,\n"
            f"#else\n     1 NAME_{index},\n#endif\n"
            for index in range(count)
        ) + "     1 *)\n      END SUBROUTINE WORKER\n"
        path = f"/src/linear-fixed-dummy-choices-{count}.F"
        bundle = build_source_event_bundle(
            source, path, lambda _path, _including: None,
            lambda _path: None)
        dag = token_dag_from_source_bundle(bundle)
        parsed = parse_token_dag(dag, source_path=path, free_format=False)
        program = build_source_program(parsed, bundle, dag)
        source_choices = tuple(instances(dag.items, SourceChoice))
        field_choices = tuple(instances(program, SourceFieldValueChoice))
        assert len(source_choices) == count
        assert len(field_choices) == count
        for source_choice, field_choice in zip(source_choices, field_choices):
            assert tuple((arm.arm_id, arm.guard)
                         for arm in source_choice.alternatives) == tuple(
                (arm.arm_id, arm.guard) for arm in field_choice.alternatives)

        node = next(node for node in program.nodes
                    if node.syntax_class.value == "Subroutine")
        params = next(field.items for field in node.fields
                      if field.field_key == ("params",))
        assert len(params) == count + 2
        arena = GuardArena.from_snapshot(program.guard_domain)
        for ordinal, choice in enumerate(params[1:-1]):
            assert isinstance(choice, SourceFieldValueChoice)
            star = choice.alternatives[0].value.items[0]
            assert isinstance(star, SourceDummyArgument)
            index = next(entry.value for entry in star.value.entries
                         if entry.key == "index")
            if ordinal == 0:
                assert index == SourceScalarValue(2)
            else:
                assert isinstance(index, SourceGuardedOrdinal)
                assert index.base == 2
                assert len(index.increments) == ordinal
                all_prior = tuple(params[prior].alternatives[0].guard
                                  for prior in range(1, ordinal + 1))
                guard = arena.and_(*all_prior)
                active_count = sum(
                    term.increment for term in index.increments
                    if arena.implies(guard, term.guard) is Proof.YES)
                assert index.base + active_count == ordinal + 2
        suffix = params[-1]
        assert isinstance(suffix, SourceDummyArgument)
        suffix_index = next(entry.value for entry in suffix.value.entries
                            if entry.key == "index")
        assert isinstance(suffix_index, SourceGuardedOrdinal)
        assert len(suffix_index.increments) == count
        all_enabled = arena.and_(
            *(choice.alternatives[0].guard for choice in params[1:-1]))
        all_disabled = arena.and_(
            *(choice.alternatives[1].guard for choice in params[1:-1]))
        assert suffix_index.base + sum(
            term.increment for term in suffix_index.increments
            if arena.implies(all_enabled, term.guard) is Proof.YES
        ) == count + 2
        assert suffix_index.base + sum(
            term.increment for term in suffix_index.increments
            if arena.implies(all_disabled, term.guard) is Proof.YES
        ) == 2
        for ordinal, choice in enumerate(params[1:-1]):
            star = choice.alternatives[0].value.items[0]
            assert isinstance(star, SourceDummyArgument)
            star_index = next(entry.value for entry in star.value.entries
                              if entry.key == "index")
            expected_all = ordinal + 2
            if ordinal == 0:
                assert star_index == SourceScalarValue(expected_all)
                continue
            assert isinstance(star_index, SourceGuardedOrdinal)
            active_prefix = arena.and_(
                *(prior.alternatives[0].guard
                  for prior in params[1:ordinal + 1]))
            inactive_prefix = arena.and_(
                *(prior.alternatives[1].guard
                  for prior in params[1:ordinal + 1]))
            assert star_index.base + sum(
                term.increment for term in star_index.increments
                if arena.implies(active_prefix, term.guard) is Proof.YES
            ) == expected_all
            assert star_index.base + sum(
                term.increment for term in star_index.increments
                if arena.implies(inactive_prefix, term.guard) is Proof.YES
            ) == 2
        assert source_program_from_data(source_program_to_data(program)) == program


def test_dummy_field_choice_matches_if_elif_else_and_macro_source_provenance():
    sources = (
        (
            "subroutine worker( &\n"
            "#if ABI_A\n left, &\n"
            "#elif ABI_B\n middle, &\n"
            "#else\n right, &\n"
            "#endif\n tail)\n"
            "end subroutine worker\n"
        ),
        (
            "#if ABI_A\n#define D left\n"
            "#else\n#define D right\n#endif\n"
            "subroutine worker(D)\nend subroutine worker\n"
        ),
    )
    for index, source in enumerate(sources):
        path = f"/src/dummy-source-provenance-{index}.F90"
        bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                           lambda _p: None)
        dag = token_dag_from_source_bundle(bundle)
        parsed = parse_token_dag(dag, source_path=path, free_format=True)
        program = build_source_program(parsed, bundle, dag)
        node = next(node for node in program.nodes
                    if node.syntax_class.value == "Subroutine")
        params = next(field.items for field in node.fields
                      if field.field_key == ("params",))
        field_choice = next(item for item in params
                            if isinstance(item, SourceFieldValueChoice))

        def dag_choices(items):
            for item in items:
                if isinstance(item, SourceChoice):
                    yield item
                    for alternative in item.alternatives:
                        yield from dag_choices(alternative.items)

        source_choice = next(choice for choice in dag_choices(dag.items)
                             if choice.continuation_key
                             == field_choice.continuation_key)
        assert field_choice.source_guard == source_choice.source_guard
        assert tuple((arm.arm_id, arm.guard) for arm in field_choice.alternatives) == tuple(
            (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
        assert source_program_from_data(source_program_to_data(program)) == program


def test_contained_subroutine_dummy_choice_is_not_routed_as_external():
    source = (
        "program host\n"
        "contains\n"
        "subroutine inner(before,\n"
        "#if FEATURE\n left,\n"
        "#else\n right,\n"
        "#endif\n after)\n"
        "end subroutine inner\n"
        "end program host\n"
    )
    path = "/src/contained-dummy-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)

    try:
        parse_token_dag(dag, source_path=path, free_format=True)
    except GuardedParseError as error:
        message = str(error)
        assert f"{path}:5:" in message
        assert "guard" in message
        assert "contained" in message or "open grammar production" in message
    else:
        raise AssertionError(
            "contained procedure dummy choice was accepted by the external route")


def test_sourceprogram_codec_rejects_tampered_dummy_slot_and_choice_identity():
    source = (
        "subroutine worker(before, &\n"
        "#if FEATURE\n left, &\n"
        "#else\n right, &\n"
        "#endif\n after)\n"
        "end subroutine worker\n"
    )
    path = "/src/tampered-dummy-choice.F90"
    bundle = build_source_event_bundle(source, path, lambda _p, _i: None,
                                       lambda _p: None)
    dag = token_dag_from_source_bundle(bundle)
    parsed = parse_token_dag(dag, source_path=path, free_format=True)
    program = build_source_program(parsed, bundle, dag)
    encoded = source_program_to_data(program)

    def record(value, name):
        if isinstance(value, dict):
            if value.get("record") == name:
                return value
            for child in value.values():
                found = record(child, name)
                if found is not None:
                    return found
        elif isinstance(value, list):
            for child in value:
                found = record(child, name)
                if found is not None:
                    return found
        return None

    def freeze_guard_part(value):
        if isinstance(value, list):
            return tuple(freeze_guard_part(item) for item in value)
        return value

    def thaw_guard_part(value):
        if isinstance(value, tuple):
            return [thaw_guard_part(item) for item in value]
        return value

    bad_slot = deepcopy(encoded)
    slot = record(bad_slot, "SourceDummyArgument")
    assert slot is not None
    slot["node_id"]["structural_path"] = ["other-slot", 0]
    try:
        source_program_from_data(bad_slot)
    except ValueError as error:
        assert "invalid slot identity" in str(error)
    else:
        raise AssertionError("codec accepted a tampered dummy slot identity")

    bad_choice = deepcopy(encoded)
    choice = record(bad_choice, "SourceFieldValueChoice")
    assert choice is not None
    choice["node_id"]["structural_path"] = ["other-choice"]
    try:
        source_program_from_data(bad_choice)
    except ValueError as error:
        assert "identity disagrees with its key" in str(error)
    else:
        raise AssertionError("codec accepted a tampered field-choice identity")

    bad_domain = deepcopy(encoded)
    domain_choice = record(bad_domain, "SourceFieldValueChoice")
    assert domain_choice is not None
    domain_choice["source_guard"]["expression_key"] = ["bool", 0]
    try:
        source_program_from_data(bad_domain)
    except ValueError as error:
        assert "identity disagrees with its key" in str(error)
    else:
        raise AssertionError("codec accepted an uncovered field-choice domain")

    narrowed_arm = deepcopy(encoded)
    choice = record(narrowed_arm, "SourceFieldValueChoice")
    assert choice is not None
    arena = GuardArena.from_snapshot(program.guard_domain)
    original_guards = tuple(
        GuardID(freeze_guard_part(arm["guard"]["expression_key"]))
        for arm in choice["alternatives"])
    unrelated = arena.atom(("codec-tamper", "narrow-arm"), (), ("yes",))
    shrunk = arena.and_(original_guards[0], unrelated)
    choice["alternatives"][0]["guard"]["expression_key"] = thaw_guard_part(
        shrunk.expression_key)
    narrowed_domain = arena.or_(shrunk, *original_guards[1:])
    choice["source_guard"]["expression_key"] = thaw_guard_part(
        narrowed_domain.expression_key)
    choice["node_id"]["structural_path"] = list(source_field_value_choice_path(
        tuple(choice["continuation_key"]), narrowed_domain))
    try:
        source_program_from_data(narrowed_arm)
    except ValueError as error:
        assert "differs from source conditional events" in str(error)
    else:
        raise AssertionError(
            "codec accepted arm guards shrunk together with their source domain")

    bad_missing_arm = deepcopy(encoded)
    missing_arm_choice = record(bad_missing_arm, "SourceFieldValueChoice")
    assert missing_arm_choice is not None
    del missing_arm_choice["alternatives"][-1]
    remaining_guard = missing_arm_choice["alternatives"][0]["guard"]
    missing_arm_choice["source_guard"] = deepcopy(remaining_guard)
    narrowed_guard = GuardID(freeze_guard_part(remaining_guard["expression_key"]))
    missing_arm_choice["node_id"]["structural_path"] = list(
        source_field_value_choice_path(
            tuple(missing_arm_choice["continuation_key"]), narrowed_guard))
    try:
        source_program_from_data(bad_missing_arm)
    except ValueError as error:
        assert "source conditional events" in str(error)
    else:
        raise AssertionError(
            "codec accepted a field choice missing a source conditional arm")

    diagnostic_with_value = deepcopy(encoded)
    choice = record(diagnostic_with_value, "SourceFieldValueChoice")
    assert choice is not None
    alternative = choice["alternatives"][0]
    alternative["diagnostic"] = {
        "record": "SourceSyntaxDiagnostic",
        "origin": deepcopy(alternative["origin"]),
        "message": "tampered diagnostic",
    }
    try:
        source_program_from_data(diagnostic_with_value)
    except ValueError as error:
        assert "must have NoSourceValue payload" in str(error)
    else:
        raise AssertionError("codec accepted a diagnostic arm with parsed payload")

    empty_value_without_diagnostic = deepcopy(encoded)
    choice = record(empty_value_without_diagnostic, "SourceFieldValueChoice")
    assert choice is not None
    choice["alternatives"][0]["value"] = {"record": "NoSourceValue"}
    try:
        source_program_from_data(empty_value_without_diagnostic)
    except ValueError as error:
        assert "must have parsed payload" in str(error)
    else:
        raise AssertionError("codec accepted an empty arm without a diagnostic")


def test_step2_dag_is_the_step3_parser_input_and_keeps_guarded_syntax(tmp_path):
    source_path = tmp_path / "pipeline-guarded.F90"
    source_path.write_text(
        "#if FEATURE\n"
        "program left\nend program left\n"
        "#else\n"
        "program right\nend program right\n"
        "#endif\n"
        "subroutine shared\nend subroutine shared\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "test-source", "path": str(source_path), "flags": {
            "fixed_format": False,
        }, "external_macro_candidate_sets": []},
        [str(tmp_path)], "gfortran")
    dag_data = preproc_file["source_token_dag"]
    dag = source_token_dag_from_data(dag_data)

    parsed = _parse_file_worker({
        "id": "test-source",
        "source_path": str(source_path),
        "format": "free",
        "status": "ok",
        # This deliberately disagrees with the authoritative DAG. It must not
        # influence the parsed syntax.
        "preprocessed_text": "program wrong\nend program wrong\n",
        "source_token_dag": dag_data,
        "source_event_bundle": preproc_file["source_event_bundle"],
    })

    assert "wrong" not in str(parsed)
    assert parsed["status"] == "ok"
    assert parsed["errors"] == []
    assert parsed["source_token_dag"] == dag_data
    assert parsed["source_program"]["record"] == "SourceProgram"
    syntax = parsed["guarded_syntax"]
    assert syntax == {"record": "SourceProgramSyntaxView", "source_program": "source_program",
                      "source": list(dag.source_id.key)}
    restored = source_program_from_data(parsed["source_program"])
    assert restored.guard_domain.max_atoms == dag.guard_domain.max_atoms
    roots = restored.files[0].root_items
    assert isinstance(roots[0], SourceChoice)
    by_id = {node.node_id: node for node in restored.nodes}
    left = by_id[roots[0].alternatives[0].items[0].node_id]
    shared = by_id[roots[1].node_id]
    assert next(field.items[0].value for field in left.fields if field.field_key == ("name",)).lower() == "left"
    assert next(field.items[0].value for field in shared.fields if field.field_key == ("name",)).lower() == "shared"


def test_fixed_form_continuation_keeps_write_err_label_value(tmp_path):
    source_path = tmp_path / "continued-dimension-err-label.f"
    source_path.write_text(
        "      program p\n"
        "      dimension\n"
        "     &nums(1)\n"
        "      write(6,*,err=10) 42\n"
        "   10 stop\n"
        "      end\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "continued-dimension", "path": str(source_path), "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc_file)

    assert parsed["status"] == "ok"
    write = next(
        statement for statement in parsed["units"][0]["body"]
        if statement.get("__type__") == "IoStatement")
    assert write["err_label"] == 10


def test_parenthesized_character_literal_keeps_native_source_schema(tmp_path):
    source_path = tmp_path / "parenthesized-character-literal.f90"
    source_path.write_text(
        "program p\n"
        "character*1 s\n"
        "s = ('P')\n"
        "write(6,'(a)') s\n"
        "end\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "parenthesized-character-literal", "path": str(source_path),
         "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc_file)

    assert parsed["status"] == "ok"
    assert parsed["errors"] == []
    source_program = source_program_from_data(parsed["source_program"])
    assert any(
        field.field_key == ("parenthesized",)
        and len(field.items) == 1
        and isinstance(field.items[0], SourceScalarValue)
        and field.items[0].value is True
        for node in source_program.nodes
        if node.syntax_class.value == "Literal"
        for field in node.fields
    )


def test_pause_ast_type_marker_is_checked_against_node_type(tmp_path):
    source_path = tmp_path / "pause-node-type.f90"
    source_path.write_text(
        "program p\n"
        "pause\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "pause-node-type", "path": str(source_path), "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc_file)

    assert parsed["status"] == "ok"
    assert parsed["errors"] == []
    source_program = source_program_from_data(parsed["source_program"])
    pause_node = next(
        node for node in source_program.nodes
        if node.syntax_class.value == "ASTNode"
        and any(field.field_key == ("node_type",)
                and len(field.items) == 1
                and isinstance(field.items[0], SourceScalarValue)
                and field.items[0].value == NodeType.PAUSE.value
                for field in node.fields)
    )
    assert pause_node


def test_parenthesized_binary_output_item_keeps_native_marker(tmp_path):
    source_path = tmp_path / "parenthesized-binary-implied-do.f90"
    source_path.write_text(
        "program p\n"
        "integer i\n"
        "write(*,*) (-(i+1),i=1,2)\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "parenthesized-binary-implied-do", "path": str(source_path),
         "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc_file)

    assert parsed["status"] == "ok"
    assert parsed["errors"] == []
    source_program = source_program_from_data(parsed["source_program"])
    assert any(
        field.field_key == ("parenthesized",)
        and len(field.items) == 1
        and isinstance(field.items[0], SourceScalarValue)
        and field.items[0].value is True
        for node in source_program.nodes
        if node.syntax_class.value == "BinaryOp"
        for field in node.fields
    )


def test_openmp_directive_source_span_precedes_following_do(tmp_path):
    source_path = tmp_path / "openmp-directive-origin.f90"
    source_path.write_text(
        "program p\n"
        "integer i,n\n"
        "n = 2\n"
        "!$omp parallel do\n"
        "do i=1,n\n"
        "end do\n"
        "print *, n\n"
        "end program p\n",
        encoding="utf-8",
    )
    preproc_file = _build_preproc_file_record(
        {"id": "openmp-directive-origin", "path": str(source_path),
         "flags": {}},
        [str(tmp_path)], "gfortran")

    parsed = _parse_file_worker(preproc_file)

    assert parsed["status"] == "ok"
    assert parsed["errors"] == []
    source_program = source_program_from_data(parsed["source_program"])
    directive = next(
        node for node in source_program.nodes
        if node.syntax_class.value == "OmpDirective")
    loop = next(
        node for node in source_program.nodes
        if node.syntax_class.value == "DoLoop")
    assert directive.origin.source_span.start_line == 4
    assert loop.origin.source_span.start_line == 5


def test_module_contains_procedures_support_branch_contains_and_subsequent_unit(tmp_path):
    from src.ast_nodes import Function

    source = (
        "module sample_mod\n"
        "contains\n"
        "  logical function first_fn(x)\n"
        "    real, intent(in) :: x\n"
        "#ifdef USE_IEEE\n"
        "    use, intrinsic :: ieee_arithmetic\n"
        "#elif USE_INTRINSIC\n"
        "    intrinsic :: isnan\n"
        "#endif\n"
        "#ifdef USE_IEEE\n"
        "    first_fn = ieee_is_nan(x)\n"
        "#elif USE_INTRINSIC\n"
        "    first_fn = isnan(x)\n"
        "#else\n"
        "    first_fn = helper(x)\n"
        "  contains\n"
        "    logical function helper(y)\n"
        "      real, intent(in) :: y\n"
        "      helper = (y /= y)\n"
        "    end function helper\n"
        "#endif\n"
        "  end function first_fn\n"
        "  logical function second_fn(x)\n"
        "    double precision, intent(in) :: x\n"
        "#ifdef USE_IEEE\n"
        "    second_fn = (x /= x)\n"
        "#else\n"
        "    second_fn = .false.\n"
        "#endif\n"
        "  end function second_fn\n"
        "end module sample_mod\n"
    )
    src_path = tmp_path / "mod_contains_choice.F90"
    src_path.write_text(source)
    dag = token_dag_from_source_file(build_source_event_file(source, str(src_path)))
    parsed = parse_token_dag(dag, source_path=str(src_path), free_format=True)

    assert len(parsed.items) == 1
    mod = parsed.items[0]
    assert [unit.name for unit in mod.contains] == ["first_fn", "second_fn"]
    first_choices = [item for item in mod.contains[0].body
                     if isinstance(item, GuardedSyntaxChoice)]
    assert len(first_choices) == 2
    assert len(first_choices[1].alternatives) == 3
    assert any(isinstance(node, Function) and node.name == "helper"
               for node in first_choices[1].alternatives[2].items)
    assert mod.contains[0].contains == []
    second_choices = [item for item in mod.contains[1].body
                      if isinstance(item, GuardedSyntaxChoice)]
    assert len(second_choices) == 1

    pre = _build_preproc_file_record({"id": str(src_path), "path": str(src_path)}, [], "gfortran")
    res = _parse_file_worker(pre)
    assert res["status"] == "ok"
    assert res["errors"] == []


def test_divergent_ifdef_converges_array_dimension_variable_info(tmp_path: Path) -> None:
    source = (
        "program divergent_dims\n"
        "#ifdef USE_ALT\n"
        "  integer, parameter :: n = 4\n"
        "  integer, parameter :: p1(4) = [10, 20, 30, 40]\n"
        "#else\n"
        "  integer, parameter :: n = 3\n"
        "  integer, parameter :: p1(3) = (/ 10, 20, 30 /)\n"
        "#endif\n"
        "  integer, parameter :: p_ido(4) = [(i * 2, i = 1, 4)]\n"
        "  integer, parameter :: p_mat(2, 2) = reshape([1, 2, 3, 4], [2, 2])\n"
        "  print *, n, p1, p_ido, p_mat\n"
        "end program divergent_dims\n"
    )
    src_path = tmp_path / "divergent_dims.F90"
    src_path.write_text(source, encoding="utf-8")
    pre = _build_preproc_file_record({"id": str(src_path), "path": str(src_path)}, [], "gfortran")
    res = _parse_file_worker(pre)
    assert res["status"] == "ok", res.get("errors")
    assert res["errors"] == []


def test_context_divergent_unit_resets_guard_for_trailing_units_with_same_macro(tmp_path: Path) -> None:
    prog_before_sub = (
        "program p_first\n"
        "#ifdef USE_ALT\n"
        "  integer, parameter :: m = 2\n"
        "#else\n"
        "  integer, parameter :: m = 1\n"
        "#endif\n"
        "  print *, m\n"
        "end program p_first\n\n"
        "subroutine s_after(x)\n"
        "#ifdef USE_ALT\n"
        "  real(8), intent(inout) :: x\n"
        "#else\n"
        "  real(4), intent(inout) :: x\n"
        "#endif\n"
        "  x = x + 1\n"
        "end subroutine s_after\n"
    )
    sub_before_prog = (
        "subroutine s_first(x)\n"
        "#ifdef USE_ALT\n"
        "  real(8), intent(inout) :: x\n"
        "#else\n"
        "  real(4), intent(inout) :: x\n"
        "#endif\n"
        "  x = x + 1\n"
        "end subroutine s_first\n\n"
        "program p_after\n"
        "#ifdef USE_ALT\n"
        "  integer, parameter :: m = 2\n"
        "#else\n"
        "  integer, parameter :: m = 1\n"
        "#endif\n"
        "  print *, m\n"
        "end program p_after\n"
    )
    for label, src in (("prog_before_sub", prog_before_sub), ("sub_before_prog", sub_before_prog)):
        src_path = tmp_path / f"{label}.F90"
        src_path.write_text(src, encoding="utf-8")
        pre = _build_preproc_file_record({"id": label, "path": str(src_path)}, [], "gfortran")
        res = _parse_file_worker(pre)
        assert res["status"] == "ok", (label, res.get("errors"))
        assert res["errors"] == [], (label, res["errors"])
        assert len(res["units"]) == 2
        for unit in res["units"]:
            assert any(
                isinstance(stmt, dict) and "choice_key" in stmt
                for stmt in unit["body"]
            ), (label, unit)


def test_guarded_parser_no_deepcopy_or_transitional_open_routes() -> None:
    """Enforce M3/M4: no deepcopy and no transitional _parse_open_if_choice/_parse_open_do_choice."""
    from pathlib import Path

    guarded_src = (Path(__file__).resolve().parents[2] / "src" / "parser" / "guarded.py").read_text(encoding="utf-8")
    assert "deepcopy" not in guarded_src
    assert "def _parse_open_if_choice" not in guarded_src
    assert "def _parse_open_do_choice" not in guarded_src


def test_parser_no_unused_semantic_caches() -> None:
    """Enforce M3.a: FortranParser and ParserContinuation have no _declared_type_names/_output_format_names."""
    from dataclasses import fields
    from src.lexer.lexer import Token, TokenKind
    from src.parser.parser import FortranParser, ParserContinuation

    parser = FortranParser([Token(TokenKind.EOF, "", 1, 1, "test.f90")], "test.f90")
    assert not hasattr(parser, "_declared_type_names")
    assert not hasattr(parser, "_output_format_names")
    cont_fields = {f.name for f in fields(ParserContinuation)}
    assert "declared_type_names" not in cont_fields
    assert "output_format_names" not in cont_fields
