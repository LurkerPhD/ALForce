from pathlib import Path
from typing import get_args

import pytest

from src.hir.source_event_builder import (
    _IncludeBoundary,
    build_source_event_file,
    build_source_event_bundle,
    source_event_bundle_from_data,
    external_macro_candidates_from_operation_sets,
    external_macro_candidate_sets_from_operation_sets,
    source_event_bundle_to_data,
    source_event_file_to_data,
    source_token_dag_from_data,
    source_token_dag_to_data,
    source_text_from_event_file_data,
    token_dag_from_source_file,
    token_dag_from_source_bundle,
)
from src.hir.source_model import (
    MacroCandidateSourceKind,
    SourceConditionalArmEvent,
    SourceConditionalEndEvent,
    SourceIncludeEvent,
    SourceIncludeKind,
    SourceMacroDefinitionValue,
    SourceMacroDefineEvent,
    SourceMacroEnvironmentEvent,
    SourceMacroUndefEvent,
    SourceTextEvent,
    SourceToken,
    SourceChoice,
    SourceEventPayload,
    SOURCE_EVENT_PAYLOAD_REGISTRY,
    validate_source_event_registry,
)
from src.hir.semantic_values import GuardID, SourceID
from src.hir.guards import GuardArena, Proof
from src.hir.guards import guard_domain_from_data
from src.hir.source_normalization import _join_fixed_format
from src.lexer.lexer import FortranLexer
from src.steps.step3_parse import parse_file


def test_macro_define_and_undef_advance_source_epoch():
    source = "#define VALUE 1\nx = VALUE\n#undef VALUE\nx = VALUE\n"

    result = build_source_event_file(source, "/src/main.F90")
    define = next(e for e in result.events
                  if isinstance(e.payload, SourceMacroDefineEvent))
    undef = next(e for e in result.events
                 if isinstance(e.payload, SourceMacroUndefEvent))
    text_events = [e for e in result.events
                   if isinstance(e.payload, SourceTextEvent)]
    body_events = [e for e in text_events
                   if any(token.spelling.strip() == "x"
                          for token in e.payload.tokens)]

    assert define.payload.name == "VALUE"
    assert undef.payload.name == "VALUE"
    assert len(body_events) == 2
    assert body_events[0].macro_epoch != body_events[1].macro_epoch
    assert [token.spelling for token in body_events[0].payload.tokens
            if token.spelling.strip()][0] == "x"
    assert [token.spelling for token in body_events[1].payload.tokens
            if token.spelling.strip()][-1] == "VALUE"


def test_external_syntax_macro_candidates_are_preserved_as_a_set():
    source_id = SourceID(("external-source", "hash"))
    arena = GuardArena()
    operation_sets = (("-DDECL=integer",), ("-DDECL=real",))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, operation_sets, arena)
    result = build_source_event_file(
        "DECL\n", "/src/external.F90", guard_arena=arena,
        external_macro_candidates=candidates)
    environment = next(event.payload for event in result.events
                       if isinstance(event.payload, SourceMacroEnvironmentEvent))

    assert environment.candidates == candidates
    assert {candidate.replacement_tokens for candidate in environment.candidates} == {
        ("integer",), ("real",)}
    assert len(environment.candidate_sets) == 2
    validate_source_event_registry(
        SOURCE_EVENT_PAYLOAD_REGISTRY,
        set(get_args(SourceEventPayload)))


def test_source_event_registry_rejects_a_new_unregistered_payload():
    with pytest.raises(ValueError, match="unregistered=.*SourceMacroDefineEvent"):
        validate_source_event_registry(frozenset(), {SourceMacroDefineEvent})


def test_both_conditional_arms_are_retained_with_distinct_guards():
    source = "#if FLAG\nx = 1\n#else\nx = 2\n#endif\ny = 3\n"

    result = build_source_event_file(source, "/src/arms.F90")
    arms = [e for e in result.events
            if isinstance(e.payload, SourceConditionalArmEvent)]
    ends = [e for e in result.events
            if isinstance(e.payload, SourceConditionalEndEvent)]
    texts = [e for e in result.events
             if isinstance(e.payload, SourceTextEvent)]

    assert [e.payload.kind.value for e in arms] == ["if", "else"]
    assert arms[0].payload.arm_id.conditional_origin == arms[1].payload.arm_id.conditional_origin
    assert arms[0].guard != arms[1].guard
    assert len(ends) == 1
    assert len(texts) == 6
    after_end = [e for e in texts
                 if any(token.spelling.strip() == "y"
                        for token in e.payload.tokens)]
    assert after_end[0].guard.expression_key == ("bool", 1)


def test_repeated_include_events_keep_callsite_identity():
    source = '#include "part.inc"\n#include "part.inc"\n'
    included = "/src/part.inc"

    result = build_source_event_file(
        source, "/src/main.F90", include_resolver=lambda _name: included)
    includes = [e for e in result.events
                if isinstance(e.payload, SourceIncludeEvent)]

    assert len(includes) == 2
    assert includes[0].payload.included_file == includes[1].payload.included_file
    assert includes[0].payload.expansion_id != includes[1].payload.expansion_id
    assert includes[0].origin != includes[1].origin


def test_recursive_include_expands_each_call_with_macro_epoch_propagation(tmp_path):
    root = tmp_path / "main.F90"
    child = tmp_path / "part.inc"
    child.write_text("#define VALUE 1\ninteger included\n")
    root_text = '#include "part.inc"\n#include "part.inc"\nx=VALUE\n'

    def resolve(name: str, including: str) -> str | None:
        candidate = Path(including).parent / name
        return str(candidate) if candidate.is_file() else None

    def load(path: str) -> str | None:
        return Path(path).read_text()

    bundle = build_source_event_bundle(root_text, str(root), resolve, load)
    root_file, child_file = bundle.files
    includes = [event.payload for event in root_file.events
                if isinstance(event.payload, SourceIncludeEvent)]
    child_defines = [event for event in child_file.events
                     if isinstance(event.payload, SourceMacroDefineEvent)]
    child_expansions = {event.origin.expansion_id for event in child_defines}
    root_use = next(event for event in root_file.events
                    if isinstance(event.payload, SourceTextEvent)
                    and any(token.spelling.strip() == "x"
                            for token in event.payload.tokens))
    dag = token_dag_from_source_bundle(bundle).items
    included_tokens = [item.spelling for item in dag
                       if getattr(item, "spelling", "").strip() == "included"]

    assert len(includes) == 2
    assert len(child_expansions) == 2
    assert includes[0].expansion_id != includes[1].expansion_id
    assert root_use.macro_epoch == bundle.macro_epochs[-1].epoch_id
    assert root_use.macro_epoch.event_origin.expansion_id == includes[1].expansion_id
    assert len(included_tokens) == 2


def test_macro_replacement_preserves_external_value_identity():
    arena = GuardArena()
    source = "#if FEATURE\nfirst\n#endif\n#define F FEATURE\n#if F\nsecond\n#endif\n"
    bundle = build_source_event_bundle(
        source, "/src/macro-value.F90", lambda _name, _including: None,
        lambda _path: None, guard_arena=arena)
    arms = [event for event in bundle.files[0].events
            if isinstance(event.payload, SourceConditionalArmEvent)]

    assert arms[0].guard == arms[1].guard


def test_token_dag_expands_guarded_macro_definitions_as_local_choices():
    source = (
        "#if ABI_A\n#define TYPE integer\n#else\n#define TYPE real\n#endif\n"
        "TYPE :: value\n"
    )
    bundle = build_source_event_bundle(
        source, "/src/macro-choice.F90", lambda _name, _including: None,
        lambda _path: None)
    dag = token_dag_from_source_bundle(bundle).items
    declaration_choices = [
        (index, choice) for index, choice in enumerate(dag)
        if isinstance(choice, SourceChoice)
        and {"".join(item.spelling for item in alternative.items
                     if isinstance(item, SourceToken)).strip()
             for alternative in choice.alternatives} == {"integer", "real"}
    ]

    assert len(declaration_choices) == 1
    choice_index, declaration_choice = declaration_choices[0]
    alternative_spellings = [
        "".join(item.spelling for item in alternative.items
                if isinstance(item, SourceToken)).strip()
        for alternative in declaration_choice.alternatives
    ]
    assert alternative_spellings == ["integer", "real"]
    common_suffix = [item.spelling.strip() for item in dag[choice_index + 1:]
                     if isinstance(item, SourceToken) and item.spelling.strip()]
    assert common_suffix[:2] == ["::", "value"]


def test_function_macro_expansion_preserves_actual_tokens():
    source = "#define ID(x) x\nvalue = ID(FEATURE)\n"
    bundle = build_source_event_bundle(
        source, "/src/function-macro.F90", lambda _name, _including: None,
        lambda _path: None)
    dag = token_dag_from_source_bundle(bundle).items
    spellings = [item.spelling for item in dag if isinstance(item, SourceToken)]

    assert "ID" not in spellings
    assert "FEATURE" in spellings
    assert spellings.count("value") == 1
    assert spellings.count("=") == 1


def test_function_macro_stringification_and_token_paste_are_single_rescanned_tokens():
    source = (
        "#define STR(x) # x\n"
        "#define CAT(a,b) a ## b\n"
        "text = STR(alpha + beta)\n"
        "joined = CAT(fo,o)\n"
        "left = CAT(,x)\n"
        "right = CAT(x,)\n"
    )
    result = token_dag_from_source_bundle(build_source_event_bundle(
        source, "/src/stringify-paste.F90", lambda _name, _including: None,
        lambda _path: None))

    spellings = [item.spelling for item in result.items
                 if isinstance(item, SourceToken)]
    assert '"alpha + beta"' in spellings
    assert "foo" in spellings
    assert spellings.count("x") == 2
    assert "STR" not in spellings
    assert "CAT" not in spellings
    assert result.diagnostics == ()


def test_compile_macro_candidates_remain_incomplete_and_preserve_unknown_domain():
    arena = GuardArena()
    source_id = SourceID(("source", "candidate-test"))
    candidates = external_macro_candidates_from_operation_sets(
        source_id,
        (("-DDECL=integer",), ("-DDECL=real",)),
        arena,
        source_kind=MacroCandidateSourceKind.COMPILE_COMMANDS,
        source_path="/build/compile_commands.json",
        source_digest="compile-db-sha256",
        candidate_universe_complete=False,
    )
    candidate_sets = external_macro_candidate_sets_from_operation_sets(
        source_id,
        (("-DDECL=integer",), ("-DDECL=real",), ()),
        arena,
        source_kind=MacroCandidateSourceKind.COMPILE_COMMANDS,
        source_path="/build/compile_commands.json",
        source_digest="compile-db-sha256",
        candidate_universe_complete=False,
    )
    bundle = build_source_event_bundle(
        "DECL :: value\n", "/src/external-choice.F90",
        lambda _name, _including: None, lambda _path: None,
        candidates, arena,
        external_macro_candidate_sets=candidate_sets,
    )
    dag_result = token_dag_from_source_bundle(bundle)
    dag = dag_result.items
    choices = [item for item in dag if isinstance(item, SourceChoice)]
    spellings = [
        "".join(token.spelling for token in alternative.items
                if isinstance(token, SourceToken)).strip()
        for choice in choices for alternative in choice.alternatives
    ]

    assert len(candidates) == 2
    assert all(candidate.source_kind is MacroCandidateSourceKind.COMPILE_COMMANDS
               and candidate.source_path == "/build/compile_commands.json"
               and candidate.source_digest == "compile-db-sha256"
               and not candidate.candidate_universe_complete
               for candidate in candidates)
    assert {candidate.candidate_set_operations for candidate in candidates} == {
        ("-DDECL=integer",), ("-DDECL=real",)}
    assert all(candidate.candidate_set_id for candidate in candidates)
    environment = next(
        event.payload for event in bundle.files[0].events
        if isinstance(event.payload, SourceMacroEnvironmentEvent))
    assert len(environment.candidate_sets) == 3
    assert {candidate_set.operations for candidate_set in environment.candidate_sets} == {
        ("-DDECL=integer",), ("-DDECL=real",), ()}
    assert all(candidate_set.source_path == "/build/compile_commands.json"
               and candidate_set.source_digest == "compile-db-sha256"
               and not candidate_set.candidate_universe_complete
               for candidate_set in environment.candidate_sets)
    candidate_set_by_id = {
        candidate_set.candidate_set_id: candidate_set
        for candidate_set in environment.candidate_sets
    }
    assert all(
        candidate.selector_guard
        == candidate_set_by_id[candidate.candidate_set_id].selector_guard
        for candidate in candidates)
    assert sum(len(choice.alternatives) for choice in choices) == 3
    assert set(spellings) == {"integer", "real", "DECL"}
    assert [diagnostic.code for diagnostic in dag_result.diagnostics] == [
        "SOURCE_MACRO_CANDIDATES_INCOMPLETE"]


def test_missing_empty_candidate_input_is_diagnosed_only_at_syntax_macro_position():
    incomplete = build_source_event_bundle(
        "DECL :: value\nname = DECL\n", "/src/missing-candidates.F90",
        lambda _name, _including: None, lambda _path: None,
        external_macro_candidates=(),
        external_macro_candidate_universe_complete=False,
    )
    diagnostics = token_dag_from_source_bundle(incomplete).diagnostics

    assert [(diagnostic.code, diagnostic.macro_name) for diagnostic in diagnostics] == [
        ("SOURCE_MACRO_CANDIDATE_INPUT_MISSING", "DECL")]
    assert diagnostics[0].origin.source_span.start_line == 1


def test_fortran_statement_keywords_are_not_missing_syntax_macros():
    source = """module m
implicit none
integer :: x
public :: x
interface
  subroutine s()
    import :: x
  end subroutine s
end interface
end module m
"""
    bundle = build_source_event_bundle(
        source, "/src/access-import-statements.F90",
        lambda _name, _including: None, lambda _path: None)

    assert token_dag_from_source_bundle(bundle).diagnostics == ()


def test_complete_empty_candidate_universe_is_distinct_from_missing_input():
    complete_empty = build_source_event_bundle(
        "DECL :: value\n", "/src/complete-empty-candidates.F90",
        lambda _name, _including: None, lambda _path: None,
        external_macro_candidates=(),
        external_macro_candidate_universe_complete=True,
    )

    result = token_dag_from_source_bundle(complete_empty)
    environment = next(
        event.payload for event in complete_empty.files[0].events
        if isinstance(event.payload, SourceMacroEnvironmentEvent))
    assert result.diagnostics == ()
    assert len(environment.candidate_sets) == 1
    assert environment.candidate_sets[0].operations == ()


def test_complete_candidate_selectors_cover_the_macro_domain_without_unknown_arm():
    arena = GuardArena()
    source_id = SourceID(("source", "complete-configurations"))
    operation_sets = (("-DDECL=integer",), ("-DDECL=real",))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=True)
    candidate_sets = external_macro_candidate_sets_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=True)
    bundle = build_source_event_bundle(
        "DECL :: value\n", "/src/complete-configurations.F90",
        lambda _name, _including: None, lambda _path: None,
        candidates, arena, True, candidate_sets)
    result = token_dag_from_source_bundle(bundle)

    choices = [item for item in result.items
               if isinstance(item, SourceChoice)
               and item.continuation_key[0] == "macro-expansion"]
    assert result.diagnostics == ()
    assert len(choices) == 1
    assert len(choices[0].alternatives) == 2
    assert all("DECL" not in [
        item.spelling for item in alternative.items
        if isinstance(item, SourceToken)]
        for alternative in choices[0].alternatives)
    dag_arena = GuardArena.from_snapshot(result.guard_domain)
    selector_guards = tuple(candidate_set.selector_guard
                            for candidate_set in candidate_sets)
    assert dag_arena.disjoint(*selector_guards) is Proof.YES
    assert dag_arena.implies(
        dag_arena.true(), dag_arena.or_(*selector_guards)) is Proof.YES


def test_guard_domain_survives_bundle_handoff_and_serialization_roundtrip():
    arena = GuardArena()
    source_id = SourceID(("source", "guard-domain-roundtrip"))
    operation_sets = (("-DDECL=integer",), ("-DDECL=real",))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=False)
    candidate_sets = external_macro_candidate_sets_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=False)
    unknown = arena.unknown(("source", "external-value"),
                            ("epoch", "root"), "FEATURE")
    bundle = build_source_event_bundle(
        "#if FEATURE\nDECL :: value\n#endif\n", "/src/guard-roundtrip.F90",
        lambda _name, _including: None, lambda _path: None,
        candidates, arena, False, candidate_sets)
    dag = token_dag_from_source_bundle(bundle)
    data = source_event_bundle_to_data(bundle)
    restored_snapshot = source_event_bundle_from_data(data).guard_domain
    restored_arena = GuardArena.from_snapshot(restored_snapshot)
    selector_guards = tuple(candidate_set.selector_guard
                            for candidate_set in candidate_sets)

    assert restored_snapshot == bundle.guard_domain
    assert restored_arena.disjoint(*selector_guards) is Proof.YES
    root_environment_origin = bundle.files[0].events[0].origin
    macro_epoch_key = (repr(root_environment_origin),)
    assert restored_arena.implies(
        restored_arena.macro_nonzero(macro_epoch_key, "FEATURE"),
        restored_arena.macro_defined(macro_epoch_key, "FEATURE")) is Proof.YES
    dag_arena = GuardArena.from_snapshot(dag.guard_domain)
    assert dag_arena.disjoint(*selector_guards) is Proof.YES
    assert dag_arena.implies(
        dag_arena.macro_nonzero(macro_epoch_key, "FEATURE"),
        dag_arena.macro_defined(macro_epoch_key, "FEATURE")) is Proof.YES
    assert unknown.expression_key[1] in bundle.guard_domain.unknowns
    assert restored_arena.satisfiable(unknown) is Proof.UNKNOWN


def test_recursive_include_does_not_pop_parent_conditional(tmp_path):
    root = tmp_path / "main.F90"
    child = tmp_path / "part.inc"
    child.write_text("#endif\ninteger child\n")
    source = '#if FEATURE\n#include "part.inc"\ninteger parent\n#endif\n'

    bundle = build_source_event_bundle(
        source, str(root),
        lambda name, including: str(Path(including).parent / name),
        lambda path: Path(path).read_text(),
    )
    root_file = bundle.files[0]
    parent_text = next(event for event in root_file.events
                       if isinstance(event.payload, SourceTextEvent)
                       and any(token.spelling.strip() == "integer"
                               for token in event.payload.tokens))

    assert parent_text.guard != GuardArena.true()
    assert [diag.code for diag in bundle.diagnostics].count(
        "SOURCE_CONDITIONAL_UNMATCHED_DIRECTIVE") == 1


def test_unterminated_include_conditional_restores_parent_stack(tmp_path):
    root = tmp_path / "main.F90"
    child = tmp_path / "part.inc"
    child.write_text("#if INNER\ninteger child\n")
    source = '#if OUTER\n#include "part.inc"\ninteger parent\n#endif\n'

    bundle = build_source_event_bundle(
        source, str(root),
        lambda name, including: str(Path(including).parent / name),
        lambda path: Path(path).read_text(),
    )
    root_file = bundle.files[0]
    parent_text = next(event for event in root_file.events
                       if isinstance(event.payload, SourceTextEvent)
                       and any(token.spelling.strip() == "integer"
                               for token in event.payload.tokens))

    assert parent_text.guard != GuardArena.true()
    assert [diag.code for diag in bundle.diagnostics].count(
        "SOURCE_CONDITIONAL_UNTERMINATED") == 1


def test_macro_definitions_in_sibling_arms_remain_guarded_after_merge():
    bundle = build_source_event_bundle(
        "#if FEATURE\n#define VALUE 1\n#else\n#define VALUE 2\n#endif\nx=VALUE\n",
        "/src/macro-arms.F90",
        lambda _name, _including: None,
        lambda _path: None,
    )
    final = bundle.macro_epochs[-1]
    value_slot = next(slot for slot in final.updates if slot.name == "VALUE")
    replacement_values = {
        binding.value.replacement[0].spelling for binding in value_slot.bindings
        if isinstance(binding.value, SourceMacroDefinitionValue)
    }

    assert replacement_values == {"1", "2"}
    assert len(value_slot.bindings) == 2


def test_fixed_format_cpp_directive_is_not_fortran_continuation():
    source = "      PROGRAM P\n#if FLAG\n      INTEGER X\n#endif\n"

    result = build_source_event_file(source, "/src/fixed.F")
    arms = [e for e in result.events
            if isinstance(e.payload, SourceConditionalArmEvent)]
    texts = [e for e in result.events
             if isinstance(e.payload, SourceTextEvent)]

    assert len(arms) == 1
    code_lines = [e for e in texts if e.payload.tokens[0].spelling.startswith("      ")]
    assert [token.spelling for token in code_lines[0].payload.tokens
            if token.spelling.strip()][-2:] == ["PROGRAM", "P"]
    assert [token.spelling for token in code_lines[1].payload.tokens
            if token.spelling.strip()][-2:] == ["INTEGER", "X"]


def test_parser_input_is_reconstructed_only_from_typed_source_events():
    source = "      PROGRAM P\n      END\n"
    event_file = build_source_event_file(source, "/src/plain.F")

    assert source_text_from_event_file_data(
        source_event_file_to_data(event_file)) == source


def test_parser_consumes_both_valid_conditional_arms_from_event_stream():
    original = "program p\n#if FLAG\nx=1\n#else\nx=2\n#endif\nend\n"
    event_file = build_source_event_file(original, "/src/c.F90")
    source = source_text_from_event_file_data(source_event_file_to_data(event_file))
    parsed = parse_file(source, "/src/c.F90", free_format=True)

    assert source == original
    assert parsed["status"] == "ok"
    assert "#if FLAG" in repr(parsed["units"])
    assert "#else" in repr(parsed["units"])
    assert "#endif" in repr(parsed["units"])
    assert "1" in repr(parsed["units"])
    assert "2" in repr(parsed["units"])


def test_token_dag_forks_only_inside_condition_and_shares_common_suffix():
    source = "program p\n#if FLAG\nx=1\n#else\nx=2\n#endif\ny=3\nend\n"
    event_file = build_source_event_file(source, "/src/merge.F90")

    dag = token_dag_from_source_file(event_file).items
    choices = [item for item in dag if isinstance(item, SourceChoice)]
    before = [item.spelling for item in dag[:4]]
    after = [item.spelling for item in dag[5:]]

    assert len(choices) == 1
    assert len(choices[0].alternatives) == 2
    assert "1" in [getattr(item, "spelling", "") for item in choices[0].alternatives[0].items]
    assert "2" in [getattr(item, "spelling", "") for item in choices[0].alternatives[1].items]
    assert "program" in "".join(before).lower()
    assert "y" in "".join(after)


def test_normalized_token_dag_guards_continuation_arms_and_shares_suffix():
    source = (
        "value = &\n"
        "#if FLAG\n"
        "  first\n"
        "#else\n"
        "  second\n"
        "#endif\n"
        "after = 3\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/continued-choice.F90"))

    choices = [item for item in dag.items
               if isinstance(item, SourceChoice)
               and item.continuation_key[0] == "after-conditional"]
    assert len(choices) == 1
    choice = choices[0]
    alternatives = [
        "".join(item.spelling for item in arm.items
                if isinstance(item, SourceToken))
        for arm in choice.alternatives
    ]
    assert alternatives == ["first\n", "second\n"]
    choice_index = dag.items.index(choice)
    shared_prefix = "".join(item.spelling for item in dag.items[:choice_index]
                            if isinstance(item, SourceToken))
    assert shared_prefix == "value = "
    proof_arena = GuardArena.from_snapshot(dag.guard_domain)
    guards = [arm.guard for arm in choice.alternatives]
    assert proof_arena.disjoint(guards[0], guards[1]) is Proof.YES
    assert proof_arena.implies(
        proof_arena.true(), proof_arena.or_(*guards)) is Proof.YES

    shared_suffix = [item.spelling for item in dag.items
                     if isinstance(item, SourceToken)
                     and "after" in item.spelling]
    assert shared_suffix == ["after"]
    assert all(not any(isinstance(item, SourceToken)
                       and "after" in item.spelling
                       for item in arm.items)
               for arm in choice.alternatives)


def test_normalized_continued_identifier_is_one_token_with_both_origins():
    source = "SOME&\n&NAME\n"
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/split-name.F90"))
    tokens = [item for item in dag.items
              if isinstance(item, SourceToken) and item.spelling.strip()]
    normalized = "".join(item.spelling for item in dag.items
                         if isinstance(item, SourceToken))
    original_lex = [
        (token.kind, token.value)
        for token in FortranLexer(source, free_format=True).tokenize()
        if token.kind.name not in {"EOL", "EOF"}
    ]
    normalized_lex = [
        (token.kind, token.value)
        for token in FortranLexer(normalized, free_format=True).tokenize()
        if token.kind.name not in {"EOL", "EOF"}
    ]

    assert [token.spelling for token in tokens] == ["SOMENAME"]
    assert original_lex == normalized_lex
    assert {origin.source_span.start_line
            for origin in tokens[0].contributing_origins} == {1, 2}


def test_nested_continuation_choices_reconverge_before_shared_suffix():
    source = (
        "value = &\n"
        "#if OUTER\n"
        "#if INNER\n"
        "  first&\n"
        "#else\n"
        "  second&\n"
        "#endif\n"
        "  tail\n"
        "#else\n"
        "  other\n"
        "#endif\n"
        "after = 3\n"
    )
    dag = token_dag_from_source_file(
        build_source_event_file(source, "/src/nested-continuation.F90"))
    choices = [item for item in dag.items
               if isinstance(item, SourceChoice)
               and item.continuation_key[0] == "after-conditional"]
    assert len(choices) == 1
    outer_choice = choices[0]
    inner_choices = [item for item in outer_choice.alternatives[0].items
                     if isinstance(item, SourceChoice)]
    assert len(inner_choices) == 1
    proof_arena = GuardArena.from_snapshot(dag.guard_domain)
    outer_guards = [arm.guard for arm in outer_choice.alternatives]
    assert proof_arena.disjoint(outer_guards[0], outer_guards[1]) is Proof.YES
    assert proof_arena.implies(
        proof_arena.true(), proof_arena.or_(*outer_guards)) is Proof.YES
    inner_guards = [arm.guard for arm in inner_choices[0].alternatives]
    assert proof_arena.disjoint(inner_guards[0], inner_guards[1]) is Proof.YES
    assert proof_arena.implies(
        outer_guards[0], proof_arena.or_(*inner_guards)) is Proof.YES
    inner_texts = [
        "".join(item.spelling for item in arm.items
                if isinstance(item, SourceToken))
        for arm in inner_choices[0].alternatives
    ]
    assert inner_texts == ["firsttail", "secondtail"]
    prefix = "".join(item.spelling for item in dag.items[:dag.items.index(outer_choice)]
                     if isinstance(item, SourceToken))
    assert prefix == "value = "
    assert "other\n" in "".join(
        item.spelling for item in outer_choice.alternatives[1].items
        if isinstance(item, SourceToken))
    assert [item.spelling for item in dag.items
            if isinstance(item, SourceToken) and item.spelling == "after"] == ["after"]


def test_source_dag_uses_content_form_detection_and_explicit_override():
    source = "C fixed comment\n      VALUE = 1 +\n     1 2\n"
    source_file = build_source_event_file(source, "/src/fixed-content.F90")
    detected = token_dag_from_source_file(source_file)
    detected_text = "".join(item.spelling for item in detected.items
                            if isinstance(item, SourceToken))
    forced_free = token_dag_from_source_file(source_file, fixed_form=False)
    forced_free_text = "".join(item.spelling for item in forced_free.items
                                if isinstance(item, SourceToken))

    assert "VALUE = 1 + 2" in detected_text
    assert "C fixed comment" in forced_free_text


def test_source_dag_preserves_fixed_compiler_preprocessor_mode():
    source = (
        "      S = 'AB\n"
        "     1CD'\n"
        "      H = 6HABC\n"
        "     1DEF\n"
    )
    source_file = build_source_event_file(source, "/src/ifort-fixed.F")
    file_dag = token_dag_from_source_file(
        source_file, fixed_form=True, fc="ifort", fpp=False)
    bundle = build_source_event_bundle(
        source, "/src/ifort-fixed.F", lambda _name, _including: None,
        lambda _path: None)
    bundle_dag = token_dag_from_source_bundle(
        bundle, fixed_form=True, fc="ifort", fpp=False)
    file_text = "".join(item.spelling for item in file_dag.items
                        if isinstance(item, SourceToken))
    bundle_text = "".join(item.spelling for item in bundle_dag.items
                          if isinstance(item, SourceToken))
    expected = "".join(_join_fixed_format(
        source.splitlines(keepends=True), fc="ifort", fpp=False))
    default = "".join(_join_fixed_format(
        source.splitlines(keepends=True), fc="gfortran", fpp=True))

    assert file_text == expected
    assert bundle_text == expected
    assert "      H = 6HABCDEF\n" in file_text
    assert file_text != default


def test_source_dag_source_form_directives_switch_subsequent_lines():
    source = (
        "!DIR$ FREE\n"
        "VALUE = &\n"
        "  1\n"
        "!DIR$ FIXED\n"
        "      OTHER = 1 +\n"
        "     1 2\n"
    )
    source_file = build_source_event_file(source, "/src/form-switch.F")
    dag = token_dag_from_source_file(source_file)
    normalized = "".join(item.spelling for item in dag.items
                         if isinstance(item, SourceToken))

    assert "VALUE = 1" in normalized
    assert "OTHER = 1 + 2" in normalized
    assert "DIR$" not in normalized


def test_guarded_source_form_switch_does_not_leak_to_other_arm():
    source = (
        "#if SWITCH\n"
        "!DIR$ FREE\n"
        "VALUE = &\n"
        "  1\n"
        "#else\n"
        "      OTHER = 1 +\n"
        "     1 2\n"
        "#endif\n"
    )
    source_file = build_source_event_file(source, "/src/guarded-form-switch.F")
    dag = token_dag_from_source_file(source_file)
    arena = GuardArena.from_snapshot(dag.guard_domain)

    def expanded_texts(items, guard):
        paths = [(guard, "")]
        for item in items:
            if isinstance(item, SourceToken):
                paths = [(path_guard, text + item.spelling)
                         for path_guard, text in paths]
            elif isinstance(item, SourceChoice):
                expanded = []
                for path_guard, text in paths:
                    for alternative in item.alternatives:
                        branch_guard = arena.and_(path_guard, alternative.guard)
                        if arena.satisfiable(branch_guard) is Proof.NO:
                            continue
                        expanded.extend(
                            (leaf_guard, text + leaf_text)
                            for leaf_guard, leaf_text in expanded_texts(
                                alternative.items, branch_guard))
                paths = expanded
        return paths

    valid_texts = {
        text for guard, text in expanded_texts(dag.items, arena.true())
        if arena.satisfiable(guard) is Proof.YES and text.strip()
    }
    assert valid_texts == {
        "VALUE = 1\n", "      OTHER = 1 + 2\n"}


def test_non_source_form_dir_control_does_not_switch_normalizer():
    source = (
        "!DIR$ IGNORE_TKR\n"
        "      VALUE = 1 +\n"
        "     1 2\n"
    )
    source_file = build_source_event_file(source, "/src/non-form-control.F")
    dag = token_dag_from_source_file(source_file)
    normalized = "".join(item.spelling for item in dag.items
                         if isinstance(item, SourceToken))

    assert "VALUE = 1 + 2" in normalized
    assert "IGNORE_TKR" not in normalized


def test_bundle_include_restores_fixed_parent_form_and_keeps_repeat_identity():
    child_path = "/src/form-child.inc"
    child_text = "!DIR$ FREE\nCHILD = &\n  1"
    source = (
        "      INCLUDE 'form-child.inc'\n"
        "      PARENT1 = 1 +\n"
        "     1 2\n"
        "      INCLUDE 'form-child.inc'\n"
        "      PARENT2 = 3 +\n"
        "     1 4\n"
    )
    bundle = build_source_event_bundle(
        source, "/src/fixed-parent.F",
        lambda name, _including: child_path if name == "form-child.inc" else None,
        lambda path: child_text if path == child_path else None,
    )
    include_events = [event.payload for event in bundle.files[0].events
                      if isinstance(event.payload, SourceIncludeEvent)]
    dag = token_dag_from_source_bundle(bundle)
    emitted = "".join(item.spelling for item in dag.items
                      if isinstance(item, SourceToken))

    assert len(include_events) == 2
    assert all(event.kind is SourceIncludeKind.FORTRAN
               for event in include_events)
    assert include_events[0].expansion_id != include_events[1].expansion_id
    assert emitted.count("CHILD = 1") == 2
    assert "PARENT1 = 1 + 2" in emitted
    assert "PARENT2 = 3 + 4" in emitted
    assert "DIR$" not in emitted


def test_fixed_continuation_eol_origin_survives_comment_directive_and_include():
    child_path = "/src/fixed-continuation.inc"
    source = (
        "      X = 1 +\n"
        "C comment before included continuation\n"
        '#include "fixed-continuation.inc"\n'
        "#if AFTER_INCLUDE\n"
        "      Y = 2\n"
        "#endif\n"
    )
    bundle = build_source_event_bundle(
        source, "/src/fixed-continuation-parent.F",
        lambda name, _including: (
            child_path if name == "fixed-continuation.inc" else None),
        lambda path: "     1 2\n" if path == child_path else None,
    )
    dag = token_dag_from_source_bundle(bundle)

    def source_tokens(items):
        for item in items:
            if isinstance(item, SourceToken):
                yield item
            elif isinstance(item, SourceChoice):
                for alternative in item.alternatives:
                    yield from source_tokens(alternative.items)

    tokens = tuple(source_tokens(dag.items))
    assert "X = 1 + 2" in "".join(token.spelling for token in tokens)
    assert "DIR$" not in "".join(token.spelling for token in tokens)
    logical_eol = next(token for token in tokens if token.spelling == "\n")
    assert logical_eol.origin.file_id.key == (child_path,)
    assert logical_eol.origin.source_span.start_line == 1
    y_token = next(token for token in tokens if token.spelling == "Y")
    assert y_token.origin.source_span.start_line == 5


def test_nested_include_restores_each_enclosing_source_form():
    child_path = "/src/nested-free-child.inc"
    grandchild_path = "/src/nested-fixed-grandchild.inc"
    source = (
        "      INCLUDE 'nested-free-child.inc'\n"
        "      PARENT = 4 +\n"
        "     1 5\n"
    )
    child_text = (
        "!DIR$ FREE\n"
        '#include "nested-fixed-grandchild.inc"\n'
        "CHILD = &\n"
        "  3\n"
    )
    grandchild_text = (
        "!DIR$ FIXED\n"
        "      GRAND = 1 +\n"
        "     1 2"
    )
    include_paths = {
        "nested-free-child.inc": child_path,
        "nested-fixed-grandchild.inc": grandchild_path,
    }
    bundle = build_source_event_bundle(
        source, "/src/nested-fixed-parent.F",
        lambda name, _including: include_paths.get(name),
        lambda path: {
            child_path: child_text,
            grandchild_path: grandchild_text,
        }.get(path),
    )

    dag = token_dag_from_source_bundle(bundle)
    emitted = "".join(item.spelling for item in dag.items
                       if isinstance(item, SourceToken))

    assert "GRAND = 1 + 2" in emitted
    assert "CHILD = 3" in emitted
    assert "PARENT = 4 + 5" in emitted
    assert "DIR$" not in emitted

    def assert_no_internal_boundaries(items):
        for item in items:
            assert not isinstance(item, _IncludeBoundary)
            if isinstance(item, SourceChoice):
                for alternative in item.alternatives:
                    assert_no_internal_boundaries(alternative.items)

    assert_no_internal_boundaries(dag.items)


def test_bundle_cpp_include_restores_free_parent_form_and_final_line_boundary():
    child_path = "/src/fixed-child.inc"
    child_text = "!DIR$ FIXED\n      CHILD = 1"
    source = '#include "fixed-child.inc"\nAFTER = 2\n'
    bundle = build_source_event_bundle(
        source, "/src/free-parent.F90",
        lambda name, _including: child_path if name == "fixed-child.inc" else None,
        lambda path: child_text if path == child_path else None,
    )
    include_event = next(event.payload for event in bundle.files[0].events
                         if isinstance(event.payload, SourceIncludeEvent))
    dag = token_dag_from_source_bundle(bundle)
    emitted = "".join(item.spelling for item in dag.items
                      if isinstance(item, SourceToken))

    assert include_event.kind is SourceIncludeKind.CPP
    assert "CHILD = 1" in emitted
    assert "AFTER = 2" in emitted
    assert "DIR$" not in emitted


def test_fortran_include_end_continuation_survives_restored_parent_form():
    child_path = "/src/free-continuation-child.inc"
    child_text = "!DIR$ FREE\nVALUE = &"
    source = "      INCLUDE 'free-continuation-child.inc'\n      1\n"
    bundle = build_source_event_bundle(
        source, "/src/fixed-continuation-parent.F",
        lambda name, _including: (
            child_path if name == "free-continuation-child.inc" else None),
        lambda path: child_text if path == child_path else None,
    )

    dag = token_dag_from_source_bundle(bundle)
    emitted = "".join(item.spelling for item in dag.items
                       if isinstance(item, SourceToken))
    source_tokens = [item for item in dag.items if isinstance(item, SourceToken)]
    child_file_id = next(source_file.file_id for source_file in bundle.files
                         if source_file.file_id.key[0] == child_path)
    parent_file_id = bundle.files[0].file_id

    # F2018 6.4 disallows continuation at the Fortran INCLUDE boundary;
    # Flang's prescanner accepts it as a compiler extension and suppresses
    # the final included newline. This path preserves that behavior.
    assert " ".join(emitted.split()) == "VALUE = 1"
    value_token = next(item for item in source_tokens if item.spelling == "VALUE")
    one_token = next(item for item in source_tokens if item.spelling == "1")
    assert value_token.origin.file_id == child_file_id
    assert one_token.origin.file_id == parent_file_id


def test_cpp_include_preserves_free_continuation_textual_replacement():
    child_path = "/src/continued-child.inc"
    child_text = "  1"
    source = 'VALUE = &\n#include "continued-child.inc"\nAFTER = 2\n'
    bundle = build_source_event_bundle(
        source, "/src/free-include-parent.F90",
        lambda name, _including: child_path if name == "continued-child.inc" else None,
        lambda path: child_text if path == child_path else None,
    )
    dag = token_dag_from_source_bundle(bundle)
    emitted = "".join(item.spelling for item in dag.items
                      if isinstance(item, SourceToken))

    assert "VALUE = 1" in emitted
    assert "AFTER = 2" in emitted
    assert "VALUE = 1AFTER" not in emitted


def test_guarded_include_restores_form_only_in_its_branch():
    child_path = "/src/guarded-free-child.inc"
    source = (
        "#if SWITCH\n"
        "      INCLUDE 'guarded-free-child.inc'\n"
        "      AFTER = 1 +\n"
        "     1 1\n"
        "#else\n"
        "      OTHER = 2 +\n"
        "     1 3\n"
        "#endif\n"
    )
    arena = GuardArena()
    source_id = SourceID(("source", "guarded-include-form"))
    operation_sets = (("-DSWITCH=1",), ("-USWITCH",))
    candidates = external_macro_candidates_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=True)
    candidate_sets = external_macro_candidate_sets_from_operation_sets(
        source_id, operation_sets, arena, candidate_universe_complete=True)
    bundle = build_source_event_bundle(
        source, "/src/guarded-include-parent.F",
        lambda name, _including: (
            child_path if name == "guarded-free-child.inc" else None),
        lambda path: "!DIR$ FREE\nCHILD = &\n  1" if path == child_path else None,
        candidates, arena, True, candidate_sets,
    )
    dag = token_dag_from_source_bundle(bundle)
    proof = GuardArena.from_snapshot(dag.guard_domain)

    def expanded_texts(items, guard):
        paths = [(guard, "")]
        for item in items:
            if isinstance(item, SourceToken):
                paths = [(path_guard, text + item.spelling)
                         for path_guard, text in paths]
            elif isinstance(item, SourceChoice):
                expanded = []
                for path_guard, text in paths:
                    for alternative in item.alternatives:
                        branch_guard = proof.and_(path_guard, alternative.guard)
                        if proof.satisfiable(branch_guard) is Proof.NO:
                            continue
                        expanded.extend(
                            (leaf_guard, text + leaf_text)
                            for leaf_guard, leaf_text in expanded_texts(
                                alternative.items, branch_guard))
                paths = expanded
        return paths

    paths = expanded_texts(dag.items, proof.true())
    valid_texts = {text for guard, text in paths
                   if proof.satisfiable(guard) is Proof.YES and text.strip()}
    assert valid_texts == {
        "CHILD = 1\n      AFTER = 1 + 1\n",
        "      OTHER = 2 + 3\n",
    }

    choices = [item for item in dag.items
               if isinstance(item, SourceChoice)
               and item.continuation_key[0] == "after-conditional"]
    assert choices
    selector_guards = tuple(candidate_set.selector_guard
                            for candidate_set in candidate_sets)
    assert proof.disjoint(*selector_guards) is Proof.YES
    assert proof.implies(proof.true(), proof.or_(*selector_guards)) is Proof.YES


def test_include_event_kind_survives_bundle_serialization():
    paths = {"cpp.inc": "/src/cpp.inc", "fortran.inc": "/src/fortran.inc"}
    bundle = build_source_event_bundle(
        '#include "cpp.inc"\nINCLUDE \'fortran.inc\'\n',
        "/src/include-kinds.F90",
        lambda name, _including: paths.get(name),
        lambda _path: "integer child\n",
    )
    serialized = source_event_bundle_to_data(bundle)
    root_events = serialized["files"][0]["events"]
    encoded_kinds = [event["payload"]["kind"] for event in root_events
                     if event["payload"].get("record") == "SourceIncludeEvent"]
    kinds = [event.payload.kind for event in bundle.files[0].events
             if isinstance(event.payload, SourceIncludeEvent)]

    assert kinds == [SourceIncludeKind.CPP, SourceIncludeKind.FORTRAN]
    assert encoded_kinds == [{"record": "SourceIncludeKind", "value": kind.value} for kind in kinds]


def test_source_event_bundle_typed_codec_round_trips_recursive_events():
    included = "/src/codec.inc"
    bundle = build_source_event_bundle(
        '#if FEATURE\n#include "codec.inc"\n#endif\n',
        "/src/codec.F90",
        lambda name, _including: included if name == "codec.inc" else None,
        lambda path: "integer included\n" if path == included else None,
    )

    restored = source_event_bundle_from_data(source_event_bundle_to_data(bundle))

    assert restored == bundle
    assert len(restored.files) == 2
    assert restored.guard_domain == bundle.guard_domain


def test_source_token_dag_round_trip_preserves_guard_domain_and_choices():
    source = "#if FEATURE\ninteger left\n#else\nreal right\n#endif\n"
    source_file = build_source_event_file(source, "/src/dag-roundtrip.F90")
    dag = token_dag_from_source_file(source_file)

    restored = source_token_dag_from_data(source_token_dag_to_data(dag))

    assert restored == dag
    assert restored.guard_domain == dag.guard_domain
    assert any(isinstance(item, SourceChoice) for item in restored.items)


def test_source_token_dag_decoder_rejects_unregistered_or_malformed_records():
    unknown = {"$record": "ArbitraryRecord", "value": 1}
    with pytest.raises(ValueError, match="unregistered"):
        source_token_dag_from_data(unknown)

    malformed = source_token_dag_to_data(token_dag_from_source_file(
        build_source_event_file("program p\nend program p\n", "/src/malformed.F90")))
    domain = malformed["checkpoint"]["records"][malformed["guard_domain"]["index"]]
    domain["unexpected"] = "not allowed"
    with pytest.raises(ValueError, match="extra=.*unexpected"):
        source_token_dag_from_data(malformed)


def test_token_dag_preserves_continuation_guard_after_conditional_without_else(tmp_path):
    source = (
        "subroutine sample(x)\n"
        "  real :: x\n"
        "#ifdef FEATURE_A\n"
        "  use mod_a\n"
        "#elif defined(FEATURE_B)\n"
        "  use mod_b\n"
        "#endif\n"
        "#ifdef FEATURE_A\n"
        "  x = 1.0\n"
        "#elif defined(FEATURE_B)\n"
        "  x = 2.0\n"
        "#else\n"
        "  x = 3.0\n"
        "#endif\n"
        "end subroutine sample\n"
    )
    src_path = tmp_path / "seq_cond.F90"
    src_path.write_text(source)
    dag = token_dag_from_source_file(build_source_event_file(source, str(src_path)))
    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(choices) == 2
    arena = GuardArena.from_snapshot(dag.guard_domain)
    second_guards = [arm.guard for arm in choices[1].alternatives]
    assert len(second_guards) == 3
    assert all(arena.satisfiable(guard) is Proof.YES for guard in second_guards)
    assert arena.implies(arena.true(), arena.or_(*second_guards)) is Proof.YES

    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker

    pre = _build_preproc_file_record({"id": str(src_path), "path": str(src_path)}, [], "gfortran")
    res = _parse_file_worker(pre)
    assert res["status"] == "ok"
    assert res["errors"] == []


def test_fixed_form_one_arm_omp_choices_do_not_taint_subsequent_guards(tmp_path):
    source = (
        "      SUBROUTINE SAMPLE(N, X, Y)\n"
        "#if defined(_OPENMP)\n"
        "      USE OMP_LIB\n"
        "#endif\n"
        "      INTEGER N\n"
        "      REAL X(N), Y(N)\n"
        "#if defined(_OPENMP)\n"
        "!$OMP PARALLEL PRIVATE(I)\n"
        "!$OMP$ SHARED(N, X, Y)\n"
        "!$OMP MASTER\n"
        "#endif\n"
        "      DO 10 I = 1, N\n"
        "#if defined(_OPENMP) && _OPENMP >= 201307\n"
        "         Y(I) = X(I) + 1.0\n"
        "#else\n"
        "         Y(I) = X(I) + 2.0\n"
        "#endif\n"
        "   10 CONTINUE\n"
        "#if defined(_OPENMP)\n"
        "!$OMP END MASTER\n"
        "!$OMP END PARALLEL\n"
        "#endif\n"
        "      END\n"
    )
    src_path = tmp_path / "fixed_omp_seq.F"
    src_path.write_text(source)
    dag = token_dag_from_source_file(
        build_source_event_file(source, str(src_path)), fixed_form=True)
    choices = [item for item in dag.items if isinstance(item, SourceChoice)]
    assert len(choices) == 4
    arena = GuardArena.from_snapshot(dag.guard_domain)
    third_guards = [arm.guard for arm in choices[2].alternatives]
    assert len(third_guards) == 2
    assert all(arena.satisfiable(guard) is not Proof.NO for guard in third_guards)

    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker

    pre = _build_preproc_file_record({"id": str(src_path), "path": str(src_path)}, [], "gfortran")
    res = _parse_file_worker(pre)
    assert res["status"] == "ok", res.get("errors")
    assert res["errors"] == []
