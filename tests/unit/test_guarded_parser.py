from src.ast_nodes import Program, Subroutine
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
    NoSourceDiagnostic, SourceChoice, SourceSyntaxDiagnostic,
    SourceUnitBodySyntax,
)
from src.parser.guarded import GuardedSyntaxChoice, parse_token_dag
from src.parser.guarded import GuardedParseError
from src.steps.step2_preproc import _build_preproc_file_record
from src.steps.step3_parse import _parse_file_worker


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


def test_choice_inside_nested_open_constructs_gets_unsupported_diagnostic():
    source = (
        "program sample\n"
        "if (.true.) then\n"
        "do i = 1, 2\n"
        "#if FEATURE\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end do\nend if\nend program sample\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/open-construct-choice.F90"))
    try:
        parse_token_dag(dag, source_path="/src/open-construct-choice.F90",
                        free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError("choice inside open construct was silently selected")
    assert "/src/open-construct-choice.F90:" in message
    assert "under guard" in message
    assert "open construct" in message
    assert "IF" in message and "DO" in message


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


def test_module_contained_procedure_if_choice_is_explicitly_unsupported():
    source = (
        "module sample\ncontains\nsubroutine run()\n"
        "if (.true.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\nend subroutine run\nend module sample\n"
    )
    path = "/src/module-contained-if-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    try:
        parse_token_dag(dag, source_path=path, free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError(
            "module-contained IF choice bypassed the bounded parser route")
    assert f"{path}:6:" in message
    assert "under guard" in message
    assert "open construct" in message
    assert "IF" in message


def test_main_program_contained_procedure_if_choice_is_explicitly_unsupported():
    source = (
        "program host\ncontains\nsubroutine run()\n"
        "if (.true.) then\n"
        "#if LEFT\nprint *, 1\n#else\nprint *, 2\n#endif\n"
        "end if\nend subroutine run\nend program host\n"
    )
    path = "/src/internal-procedure-if-choice.F90"
    dag = token_dag_from_source_file(build_source_event_file(source, path))
    try:
        parse_token_dag(dag, source_path=path, free_format=True)
    except GuardedParseError as error:
        message = str(error)
    else:
        raise AssertionError(
            "internal procedure IF choice bypassed the bounded parser route")
    assert f"{path}:6:" in message
    assert "under guard" in message
    assert "open construct" in message
    assert "IF" in message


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
    assert parsed["status"] == "error"
    assert "R2 BoundProgram" in parsed["errors"][0]
    assert parsed["source_token_dag"] == dag_data
    assert parsed["source_program"]["record"] == "SourceProgram"
    syntax = parsed["guarded_syntax"]
    assert syntax["guard_domain"]["max_atoms"] == dag.guard_domain.max_atoms
    assert syntax["items"][0]["record"] == "GuardedSyntaxChoice"
    assert syntax["items"][0]["alternatives"][0]["items"][0]["name"].lower() == "left"
    assert syntax["items"][1]["name"].lower() == "shared"
