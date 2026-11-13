"""SourceProgram construction and closed AST registry checks."""

from dataclasses import fields, is_dataclass

import pytest

import src.ast_nodes as ast_nodes
from src.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from src.hir.source_model import (
    SOURCE_AST_DYNAMIC_FIELD_REGISTRY,
    SOURCE_AST_FIELD_REGISTRY,
    SourceChild,
    SourceChoice,
    SourceMappingValue,
    SourceScalarValue,
    SourceSequenceValue,
    SourceSyntaxClass,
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
    NoSourceValue,
)
from src.hir.source_program_builder import (
    build_source_program,
    source_program_from_data,
    source_program_to_data,
)
from src.parser.guarded import parse_token_dag
from src.hir.guards import GuardArena
from src.hir.source_program_builder import _native_syntax_values, _validate_syntax_value, _tokens
from src.parser.production_values import (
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
from src.lexer.lexer import TokenKind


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
                                   SourceSyntaxClass.MEMBERARRAYREF)} == set(discovered)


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
    from src.hir.source_program_builder import _syntax_fields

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
    }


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
        return name_field.items[0].value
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


def test_step3_publishes_typed_source_program_for_guarded_default_input(tmp_path):
    from src.steps.step2_preproc import _build_preproc_file_record
    from src.steps.step3_parse import _parse_file_worker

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

    assert result["status"] == "error"
    assert result["units"] == []
    assert result["source_model_required"] is True
    assert result["source_program"]["record"] == "SourceProgram"
    decoded = source_program_from_data(result["source_program"])
    assert isinstance(decoded.files[0].root_items[0], SourceChoice)
