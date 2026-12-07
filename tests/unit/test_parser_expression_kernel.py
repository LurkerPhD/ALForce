"""Native expression production transitions run on the production machine."""

import pytest

from alforce.ast_nodes import (
    ASTNode,
    Allocate,
    Assignment,
    ArrayRef,
    ArrayConstructor,
    BinaryOp,
    Declaration,
    FunctionCall,
    Identifier,
    ImpliedDo,
    Literal,
    MemberAccess,
    SubstringRef,
    UnaryOp,
)
from alforce.hir.guards import GuardArena
from alforce.hir.semantic_values import SourceID
from alforce.hir.source_model import GuardDomainSnapshot, SourceChoice, SourceTokenDAG, SourceToken
from alforce.hir.source_event_builder import build_source_event_bundle, token_dag_from_source_bundle
from alforce.lexer.lexer import FortranLexer, Token, TokenKind
from alforce.parser.expression_kernel import ExpressionKernel
from alforce.parser._expr_mixin import _ExprHost, _ExprMixin
from alforce.parser.parser import FortranParser
from alforce.parser.guarded import parse_token_dag
from alforce.steps.step3_parse import parse_file
from alforce.parser.production_cursor import (
    AstOnlyTokenInput, BranchCursor, CanonicalSourceInput,
    CanonicalLexicalToken, CanonicalTokenAlternative, CanonicalTokenChoice,
    ProductionCursor, ReadToken,
)
from alforce.parser.production_values import (
    ExpressionProductionResult,
    NativeSyntaxProgram,
    NamedKindSuffix,
    NumericCharacterKindPrefix,
    NumericKindSuffix,
    SelectorProductionResult,
    SelectorResultKind,
    SyntaxActualArgumentSequence,
    SyntaxAbsent,
    SyntaxNameSyntax,
    SyntaxChoice,
    SyntaxSequence,
    SyntaxScalar,
    SyntaxNode,
    SyntaxTokenValue,
    syntax_field,
)
from alforce.parser.source_cursor_adapter import build_canonical_source_input
from alforce.parser.production_machine import (
    ActivationAnchor,
    FrameTable,
    MachineScopeRef,
    MachineStackTable,
    ParserScopeKind,
    ParserScopeTable,
    ProductionMachine,
    activation_for_cursor,
)


def _run_expression(text: str):
    source_path = "expression-kernel.f90"
    tokens = FortranLexer(text, source_path, free_format=True).tokenize()
    cursor = BranchCursor(ProductionCursor(
        AstOnlyTokenInput(tokens, source_path)))
    scope = MachineScopeRef(None, source_path, 0)
    scopes = ParserScopeTable(scope)
    lexical_scope = scopes.intern(
        None, ParserScopeKind.FILE,
        ActivationAnchor(None, ("file", source_path)))
    frames = FrameTable(scope)
    stacks = MachineStackTable(scope, frames)
    machine = ProductionMachine(frames, stacks, GuardArena())
    completed = ExpressionKernel().parse(
        machine, cursor, lexical_scope, machine.guards.true())
    assert len(completed) == 1
    return machine, completed[0]


def _parse_expression(text: str) -> ASTNode | None:
    machine, completed = _run_expression(text)
    return machine.project_completed_result(completed)


def _remove_canonical_statement_layout(input_value: CanonicalSourceInput) -> CanonicalSourceInput:
    items = []
    for item in input_value.items:
        if isinstance(item, ReadToken) and item.kind in (TokenKind.EOL, TokenKind.EOF):
            continue
        if isinstance(item, CanonicalTokenChoice):
            alternatives = tuple(CanonicalTokenAlternative(
                arm.arm_id, arm.guard, _remove_canonical_statement_layout(arm.input))
                for arm in item.alternatives)
            item = CanonicalTokenChoice(item.source_choice, alternatives)
        items.append(item)
    return CanonicalSourceInput(
        input_value.owner, input_value.source_items, tuple(items),
        input_value.inherited_arm_path,
    )


def test_native_program_freezes_ordered_source_scoped_root_values() -> None:
    guard_domain = GuardDomainSnapshot(8, (), (), (), ())
    program = NativeSyntaxProgram(
        SourceID(("source", "unit.f90")),
        "unit.f90",
        guard_domain,
        (SyntaxScalar("first"), SyntaxScalar("second")),
    )

    assert tuple(item.value for item in program.items) == ("first", "second")


def test_digit_character_kind_prefix_keeps_typed_source_syntax() -> None:
    _, completed = _run_expression("1_'ab'")

    assert type(completed.result) is ExpressionProductionResult
    expression = completed.result.expression
    assert type(expression) is SyntaxNode
    kind_prefix = syntax_field(expression, "character_kind_prefix")
    assert type(kind_prefix) is NumericCharacterKindPrefix
    assert kind_prefix.token.value == "1"


def test_native_expression_machine_obeys_binary_operator_precedence() -> None:
    expression = _parse_expression("1 + 2 * 3")

    assert isinstance(expression, BinaryOp)
    assert expression.op == "+"
    assert isinstance(expression.left, Literal)
    assert expression.left.value == 1
    assert isinstance(expression.right, BinaryOp)
    assert expression.right.op == "*"


def test_native_expression_machine_keeps_exponentiation_inside_unary_minus() -> None:
    expression = _parse_expression("-2 ** 3")

    assert isinstance(expression, UnaryOp)
    assert expression.op == "-"
    assert isinstance(expression.operand, BinaryOp)
    assert expression.operand.op == "**"


def test_defined_unary_operator_consumes_component_before_exponentiation() -> None:
    expression = _parse_expression(".twice. x%v ** 2")

    assert isinstance(expression, BinaryOp)
    assert expression.op == "**"
    assert isinstance(expression.left, UnaryOp)
    assert expression.left.op == ".TWICE."
    assert isinstance(expression.left.operand, MemberAccess)
    assert expression.left.operand.member == "v"


def test_native_expression_machine_marks_parenthesized_primary() -> None:
    expression = _parse_expression("(x)")

    assert expression.name == "x"
    assert expression.__dict__["parenthesized"] is True


def test_native_expression_machine_parses_member_suffix() -> None:
    expression = _parse_expression("object%field")

    assert isinstance(expression, MemberAccess)
    assert isinstance(expression.target, ASTNode)
    assert expression.member == "field"


def test_native_member_array_reference_keeps_exact_target_member_and_indices() -> None:
    _, completed = _run_expression("object%values(index)")

    assert type(completed.result) is ExpressionProductionResult
    expression = completed.result.expression
    assert type(expression) is SyntaxNode
    assert expression.syntax_class.value == "MemberArrayRef"
    target = syntax_field(expression, "target")
    member = syntax_field(expression, "member")
    indices = syntax_field(expression, "indices")
    keyword_args = syntax_field(expression, "keyword_args")
    assert type(target) is SyntaxNode
    assert type(member) is SyntaxNameSyntax
    assert member.token.value == "values"
    assert type(indices) is SyntaxSequence and len(indices.items) == 1
    assert type(keyword_args) is SyntaxAbsent


def test_native_member_binding_keeps_keyword_actual_syntax() -> None:
    _, completed = _run_expression("object%binding(dummy=value)")

    assert type(completed.result) is ExpressionProductionResult
    expression = completed.result.expression
    assert type(expression) is SyntaxNode
    assert expression.syntax_class.value == "MemberArrayRef"
    indices = syntax_field(expression, "indices")
    keyword_args = syntax_field(expression, "keyword_args")
    assert type(indices) is SyntaxSequence and indices.items == ()
    assert type(keyword_args) is SyntaxActualArgumentSequence
    assert len(keyword_args.items) == 1
    assert isinstance(keyword_args.items[0].keyword, SyntaxNameSyntax)
    assert keyword_args.items[0].keyword.token.value == "dummy"


def test_member_array_ref_projects_to_legacy_ast_shape() -> None:
    machine, completed = _run_expression("object%binding(index=value)")

    projected = machine.project_completed_result(completed)
    assert isinstance(projected, dict)
    assert projected["__type__"] == "MemberArrayRef"
    assert isinstance(projected["target"], Identifier)
    assert projected["target"].name == "object"
    assert projected["member"] == "binding"
    assert len(projected["indices"]) == 1
    assert isinstance(projected["indices"][0], Identifier)
    assert projected["indices"][0].name == "value"
    assert projected["keyword_args"] == [["index", 0]]


def test_member_binding_projects_positional_and_keyword_actual_values() -> None:
    machine, completed = _run_expression("object%binding(first, second=value)")

    projected = machine.project_completed_result(completed)
    assert [argument.name for argument in projected["indices"]] == ["first", "value"]
    assert projected["keyword_args"] == [["second", 1]]


def test_ordinary_expression_wrapper_accepts_member_array_projection() -> None:
    source_path = "expression-wrapper.f90"
    tokens = FortranLexer("object%values(index)", source_path, free_format=True).tokenize()
    parser = FortranParser(tokens, source_path)

    result = parser.parse_expression()

    assert isinstance(result, dict)
    assert result["__type__"] == "MemberArrayRef"
    assert result["member"] == "values"


def test_ordinary_expression_wrapper_accepts_canonical_source_input() -> None:
    source_path = "/src/canonical-expression.f90"
    bundle = build_source_event_bundle(
        "x + 2\n", source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)

    result = parser.parse_expression()

    assert isinstance(result, BinaryOp)
    assert isinstance(result.left, Identifier)
    assert result.left.name == "x"
    native = parser._last_native_expression_result
    assert type(native) is ExpressionProductionResult
    assert parser._native_expression_results == [native]
    slot = parser._native_expression_slots[0]
    assert slot.projected is result
    assert slot.native_result is native
    assert isinstance(slot.activation, ActivationAnchor)
    assert slot.active_guard == parser._expression_machine_context()[3]
    assert slot.source_paths
    assert type(native.expression) is SyntaxNode
    name = syntax_field(native.expression, "left")
    assert type(name) is SyntaxNode
    name_syntax = syntax_field(name, "name")
    assert name_syntax.token.source_slices
    assert all(type(part.token) is SourceToken for part in name_syntax.token.source_slices)

    assert parser.parse_expression() is None
    assert parser._native_expression_results == [native]
    assert parser._native_expression_slots == [slot]
    assert parser._last_native_expression_result is None


def test_canonical_expression_choice_returns_typed_guarded_alternatives() -> None:
    source_path = "/src/choice-expression.f90"
    bundle = build_source_event_bundle(
        "#if FEATURE\n2\n#else\n3\n#endif\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)

    result = parser.parse_expression()

    assert type(result) is SyntaxChoice
    native = parser._last_native_expression_result
    assert type(native) is ExpressionProductionResult
    assert parser._native_expression_results == [native]
    assert type(native.expression) is SyntaxChoice
    assert len(native.expression.alternatives) == 2
    assert all(type(arm.value) is SyntaxNode for arm in native.expression.alternatives)
    slot = parser._native_expression_slots[0]
    assert slot.projected is result
    assert slot.native_result is native
    assert len(slot.source_paths) == 2
    assert len({path[-1].arm_id for path in slot.source_paths}) == 2
    assert slot.cursor.returns is not None


def test_canonical_activation_distinguishes_repeated_source_occurrences() -> None:
    source_path = "/src/repeated-expression.f90"
    bundle = build_source_event_bundle(
        "x + 1\nx + 1\n", source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    positions = [
        position for position, item in enumerate(canonical.items)
        if isinstance(item, ReadToken) and item.value == "x"
    ]

    assert len(positions) == 2
    first = activation_for_cursor(ProductionCursor(canonical, positions[0]))
    second = activation_for_cursor(ProductionCursor(canonical, positions[1]))
    assert first != second


def test_canonical_choice_wrapper_resumes_after_branch_eol() -> None:
    source_path = "/src/choice-continuation.f90"
    bundle = build_source_event_bundle(
        "#if FEATURE\n2\n#else\n3\n#endif\nx\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)

    result = parser.parse_expression()

    assert type(result) is SyntaxChoice
    assert parser._production_branch_cursor is not None
    while parser.peek().kind is TokenKind.EOL:
        parser.advance()
    assert parser.peek().value == "x"


def test_canonical_parser_dispatches_choice_after_pending_assignment_operator() -> None:
    source_path = "/src/open-assignment-choice.f90"
    source = (
        "program p\n"
        "integer :: x\n"
        "x = &\n"
        "#if FEATURE\n2_wp\n#else\n3_4\n#endif\n"
        "end program p\n"
    )
    bundle = build_source_event_bundle(
        source, source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    compatibility_tokens = []
    for item in canonical.items:
        if isinstance(item, ReadToken):
            assert isinstance(item.token, CanonicalLexicalToken)
            token = item.token
            compatibility_tokens.append(Token(
                token.kind, token.value, token.line, token.col, token.source_file))
        else:
            assert isinstance(item, CanonicalTokenChoice)
            compatibility_tokens.append(Token(
                TokenKind.EOF, "", 0, 0, source_path))
    parser = FortranParser(compatibility_tokens, source_path)
    parser._production_cursor = ProductionCursor(canonical)

    units = parser.parse()

    assert len(units) == 1
    assert parser.peek().kind is TokenKind.EOF
    assert len(parser._native_expression_slots) == 1
    native = parser._native_expression_slots[0].native_result
    assert type(native.expression) is SyntaxChoice
    kind_syntax = tuple(
        syntax_field(arm.value, "kind_syntax")
        for arm in native.expression.alternatives)
    assert type(kind_syntax[0]) is NamedKindSuffix
    assert kind_syntax[0].name.token.value == "wp"
    assert type(kind_syntax[1]) is NumericKindSuffix
    assert kind_syntax[1].token.value == "4"


def test_canonical_nested_choice_cursor_resumes_return_chain() -> None:
    source_path = "/src/nested-choice-continuation.f90"
    bundle = build_source_event_bundle(
        "#if OUTER\n#if INNER\n2\n#else\n3\n#endif\n"
        "#else\n4\n#endif\nx\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    branch = BranchCursor(ProductionCursor(canonical))
    outer = branch.peek()
    assert isinstance(outer, CanonicalTokenChoice)
    branch = branch.select(outer.alternatives[0])
    inner = branch.peek()
    assert isinstance(inner, CanonicalTokenChoice)
    branch = branch.select(inner.alternatives[0])

    for _ in range(8):
        item = branch.peek()
        if isinstance(item, ReadToken) and item.value == "x":
            break
        assert isinstance(item, ReadToken)
        _, branch = branch.advance()
    else:
        raise AssertionError("nested branch return chain did not reach common suffix")


def test_expression_kernel_joins_choice_at_child_port_before_common_suffix() -> None:
    source_path = "/src/expression-choice-suffix.f90"
    bundle = build_source_event_bundle(
        "1 +\n#if FEATURE\n3\n#else\n4\n#endif\n+ 5\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    source_input = build_canonical_source_input(dag, source_path, dag.normalization)

    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(
        _remove_canonical_statement_layout(source_input))
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()
    completed = ExpressionKernel().parse(
        machine, cursor, lexical_scope, active_guard)

    assert len(completed) == 1
    native = completed[0].result
    assert type(native) is ExpressionProductionResult
    root = native.expression
    assert type(root) is SyntaxNode
    assert syntax_field(root, "op").value == "+"
    left = syntax_field(root, "left")
    assert type(left) is SyntaxNode
    assert syntax_field(left, "op").value == "+"
    choice = syntax_field(left, "right")
    assert type(choice) is SyntaxChoice
    assert tuple(syntax_field(arm.value, "value").value
                 for arm in choice.alternatives) == (3, 4)
    assert syntax_field(syntax_field(root, "right"), "value").value == 5


def test_expression_kernel_joins_nested_choices_before_common_suffix() -> None:
    source_path = "/src/nested-expression-choice-suffix.f90"
    bundle = build_source_event_bundle(
        "1 +\n#if OUTER\n#if INNER\n2\n#else\n3\n#endif\n"
        "#else\n4\n#endif\n+ 5\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    source_input = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(
        _remove_canonical_statement_layout(source_input))
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()

    completed = ExpressionKernel().parse(
        machine, cursor, lexical_scope, active_guard)

    assert len(completed) == 1
    native = completed[0].result
    assert type(native) is ExpressionProductionResult
    root = native.expression
    assert type(root) is SyntaxNode
    left = syntax_field(root, "left")
    assert type(left) is SyntaxNode
    outer_choice = syntax_field(left, "right")
    assert type(outer_choice) is SyntaxChoice
    inner_choice = outer_choice.alternatives[0].value
    assert type(inner_choice) is SyntaxChoice
    assert tuple(syntax_field(arm.value, "value").value
                 for arm in inner_choice.alternatives) == (2, 3)
    assert syntax_field(outer_choice.alternatives[1].value, "value").value == 4
    assert syntax_field(syntax_field(root, "right"), "value").value == 5


def test_type_kind_selector_uses_current_expression_kernel_cursor() -> None:
    def parse_type_kind(spec: str):
        tokens = FortranLexer(spec, "type-kind.f90", free_format=True).tokenize()
        parser = FortranParser(tokens, "type-kind.f90")
        base = parser.advance().value.upper()
        return parser._parse_type_kind(base)

    assert not hasattr(FortranParser, "_reparse_selector")
    assert parse_type_kind("REAL(KIND=8)") == (8, "", "", None)
    inquiry_kind, inquiry_name, inquiry, inquiry_expr = parse_type_kind(
        "REAL(KIND(1.D0))")
    assert (inquiry_kind, inquiry_name, inquiry) == (0, "", "KIND")
    assert isinstance(inquiry_expr, FunctionCall)
    kind, name, inquiry, expr = parse_type_kind("INTEGER(KIND=LEN(z)+1)")
    assert (kind, name, inquiry) == (0, "", "")
    assert isinstance(expr, BinaryOp)
    assert isinstance(expr.left, FunctionCall)
    assert expr.left.name == "len"

    cached_tokens = FortranLexer(
        "INTEGER(KIND=wp)", "type-kind-cache.f90", free_format=True).tokenize()
    cached_parser = FortranParser(cached_tokens, "type-kind-cache.f90")
    cached_base = cached_parser.advance().value.upper()
    cached_parser._param_values["wp"] = 8
    assert cached_parser._parse_type_kind(cached_base) == (0, "wp", "", None)

    source_path = "/src/type-kind.f90"
    bundle = build_source_event_bundle(
        "REAL(KIND=8)\n", source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)
    base = parser.advance().value.upper()
    assert parser._parse_type_kind(base) == (8, "", "", None)


def test_native_type_kind_frame_returns_unfolded_canonical_selector() -> None:
    source_path = "/src/type-kind-native.f90"
    bundle = build_source_event_bundle(
        "REAL(KIND=wp)\n", source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)
    base = parser.advance().value.upper()

    result = parser._parse_type_kind_native(base)

    assert type(result) is SelectorProductionResult
    assert type(result.expression) is SyntaxNode
    assert parser.peek().kind is TokenKind.EOL
    slot = parser._native_type_selector_slots[-1]
    assert slot.native_result is result
    assert slot.activation.source_id == dag.source_id
    assert slot.projected == (0, "", "", parser._native_type_selector_slots[-1].projected[3])
    syntax_tokens = [item for item in result.syntax.items
                     if type(item) is SyntaxTokenValue]
    assert tuple(token.value for token in syntax_tokens) == ("(", "KIND", "=", ")")
    assert all(token.source_slices for token in syntax_tokens)


def test_type_kind_selector_slots_follow_parser_checkpoint_rollback() -> None:
    parser = FortranParser(
        FortranLexer("REAL(KIND=8)", "type-kind-rollback.f90",
                     free_format=True).tokenize(),
        "type-kind-rollback.f90")
    base = parser.advance().value.upper()
    checkpoint = parser.continuation_checkpoint()

    parser._parse_type_kind(base)

    assert len(parser._native_type_selector_slots) == 1
    parser.restore_continuation(checkpoint)
    assert parser._native_type_selector_slots == []

    parser._parse_type_kind(base)
    assert len(parser._native_type_selector_slots) == 1
    parser.pos = checkpoint.token_position
    assert parser._native_type_selector_slots == []


def test_guarded_type_kind_selector_choice_joins_with_source_arms() -> None:
    source_path = "/src/guarded-type-kind.f90"
    source = (
        "program p\n"
        "real(kind= &\n"
        "#if FEATURE\n8 &\n#else\n4 &\n#endif\n"
        ") :: x\n"
        "end program p\n"
    )
    bundle = build_source_event_bundle(
        source, source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)

    syntax = parse_token_dag(dag, source_path=source_path, free_format=True)

    assert len(syntax.native_type_selector_slots) == 1
    slot = syntax.native_type_selector_slots[0].slot
    assert slot.field_key == "kind_selector"
    choice = slot.native_result.expression
    assert type(choice) is SyntaxChoice
    source_choice, = (item for item in dag.items if isinstance(item, SourceChoice))
    assert choice.continuation_key == source_choice.continuation_key
    assert choice.source_guard == source_choice.source_guard
    assert tuple((arm.arm_id, arm.guard) for arm in choice.alternatives) == tuple(
        (arm.arm_id, arm.guard) for arm in source_choice.alternatives)
    assert slot.source_paths == ((),)


@pytest.mark.parametrize("value, token", [("*", "*"), (":", ":"), ("", ")")])
def test_plain_constructor_reports_invalid_type_parameter_location(value, token):
    source = f"program p\nprint *, [t({value})::a]\nend program\n"
    result = parse_file(source, "/src/invalid-type-parameter.f90", True)

    assert result["status"] == "error"
    assert any(f"at line 2, col 13: '{token}'" in error
               for error in result["errors"])


def test_type_kind_lookahead_choice_keeps_correlated_arm_paths() -> None:
    source_path = "/src/type-kind-lookahead-choice.f90"
    source = (
        "program p\n"
        "real(kind &\n"
        "#if FEATURE\n= &\n#else\n= &\n#endif\n"
        "8) :: x\n"
        "end program p\n"
    )
    bundle = build_source_event_bundle(
        source, source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)

    syntax = parse_token_dag(dag, source_path=source_path, free_format=True)

    assert len(syntax.native_type_selector_slots) == 1
    slot = syntax.native_type_selector_slots[0].slot
    assert type(slot.native_result.syntax) is SyntaxSequence
    syntax_items = slot.native_result.syntax.items
    syntax_choice = next(item for item in syntax_items
                         if type(item) is SyntaxChoice)
    assert {arm.arm_id for arm in syntax_choice.alternatives} == {
        path[-1].arm_id for path in slot.source_paths
    }
    assert all(len(path) == 1 for path in slot.source_paths)
    assert all(
        arm.guard == next(path[-1].guard for path in slot.source_paths
                          if path[-1].arm_id == arm.arm_id)
        for arm in syntax_choice.alternatives
    )
    equals_tokens = tuple(arm.value for arm in syntax_choice.alternatives)
    assert all(type(token) is SyntaxTokenValue and token.value == "="
               for token in equals_tokens)
    assert len({token.source_slices[0].token.origin.source_span.start_line
                for token in equals_tokens}) == 2


def test_len_value_kernel_preserves_expression_without_parameter_folding() -> None:
    source_path = "length-value-kernel.f90"
    parser = FortranParser(
        FortranLexer("N + 2", source_path, free_format=True).tokenize(),
        source_path,
    )
    parser._param_values["n"] = 9
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()
    completed = ExpressionKernel().parse_len_value(
        machine, cursor, lexical_scope, active_guard)

    assert len(completed) == 1
    result = completed[0].result
    assert type(result) is SelectorProductionResult
    assert result.selector is SelectorResultKind.LENGTH_VALUE
    assert type(result.expression) is SyntaxNode
    compatibility = FortranParser(
        FortranLexer("N + 2", source_path, free_format=True).tokenize(),
        source_path,
    )
    compatibility._param_values["n"] = 9
    length, name, inquiry, expression = compatibility._parse_len_value()
    assert (length, name, inquiry) == (0, "", False)
    assert isinstance(expression, BinaryOp)


def test_len_value_wrapper_keeps_assumed_and_deferred_markers() -> None:
    assumed = FortranParser(
        FortranLexer("*", "length-star.f90", free_format=True).tokenize(),
        "length-star.f90",
    )
    deferred = FortranParser(
        FortranLexer(":", "length-colon.f90", free_format=True).tokenize(),
        "length-colon.f90",
    )

    assert assumed._parse_len_value() == (-1, "", False, None)
    assert deferred._parse_len_value() == (-2, "", False, None)


def test_len_value_kernel_joins_canonical_expression_arms() -> None:
    source_path = "/src/length-value-choice.f90"
    bundle = build_source_event_bundle(
        "#if FEATURE\n4 &\n#else\n8 &\n#endif\n+ 1\n",
        source_path, lambda *_: None, lambda *_: None,
    )
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(canonical)
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()

    completed = ExpressionKernel().parse_len_value(
        machine, cursor, lexical_scope, active_guard)

    assert len(completed) == 1
    result = completed[0].result
    assert type(result) is SelectorProductionResult
    assert result.selector is SelectorResultKind.LENGTH_VALUE
    assert type(result.expression) is SyntaxChoice
    assert len(result.expression.alternatives) == 2
    assert len({arm.arm_id for arm in result.expression.alternatives}) == 2
    assert completed[0].cursor.peek().kind is TokenKind.EOL


def test_failed_implied_do_probe_rolls_back_expression_collectors() -> None:
    source_path = "implied-do-rollback.f90"
    tokens = FortranLexer("(1.0, 2.0) + 3", source_path,
                          free_format=True).tokenize()
    parser = FortranParser(tokens, source_path)

    assert parser._try_parse_implied_do() is None
    assert parser.pos == 0
    assert parser._native_expression_results == []
    assert parser._native_expression_slots == []


def test_implied_do_wrapper_returns_multiple_body_items_and_nested_control() -> None:
    source = "(a, b, i=1, n)"
    path = "implied-do-wrapper.f90"
    parser = FortranParser(
        FortranLexer(source, path, free_format=True).tokenize(), path)
    result = parser._try_parse_implied_do()

    assert isinstance(result, ImpliedDo)
    assert isinstance(result.body, list)
    assert [item.name for item in result.body if isinstance(item, Identifier)] == ["a", "b"]
    assert result.var == "i"
    assert parser.peek().kind is TokenKind.EOL

    nested = FortranParser(
        FortranLexer("((a, i=1, n), j=1, m)", path, free_format=True).tokenize(),
        path)
    nested_result = nested._try_parse_implied_do()
    assert isinstance(nested_result, ImpliedDo)
    assert isinstance(nested_result.body, ImpliedDo)
    assert nested_result.body.var == "i"
    assert nested_result.var == "j"


def test_native_expression_machine_retains_call_keyword_actuals() -> None:
    expression = _parse_expression("factory(input, Name=other)")

    assert isinstance(expression, FunctionCall)
    assert expression.name == "factory"
    assert len(expression.args) == 2
    assert expression.keyword_args == [["Name", 1]]


def test_native_expression_machine_combines_split_primary_name_tokens() -> None:
    expression = _parse_expression("foo bar")

    assert expression.name == "foobar"


def test_native_expression_machine_records_parenthesized_actual_syntax() -> None:
    expression = _parse_expression("factory((input), Name=other)")

    assert isinstance(expression, FunctionCall)
    assert expression.paren_args == [0]


def test_native_expression_machine_parses_postfix_substring_bounds() -> None:
    expression = _parse_expression("'text'(2:3)")

    assert isinstance(expression, SubstringRef)
    assert isinstance(expression.target, Literal)
    assert expression.start.value == 2
    assert expression.end.value == 3


def test_parser_accepts_substring_of_multidimensional_array_element() -> None:
    source_path = "array-element-substring-assignment.f90"
    source = (
        "program p\n"
        "character(5) :: msg(2,2)\n"
        "msg(1,1)(1:) = ' '\n"
        "end program p\n"
    )
    parser = FortranParser(
        FortranLexer(source, source_path, free_format=True).tokenize(),
        source_path)

    programs = parser.parse()

    assert parser.errors == []
    assert len(programs) == 1
    assignment = programs[0].body[1]
    assert isinstance(assignment, Assignment)
    assert isinstance(assignment.target, SubstringRef)
    assert isinstance(assignment.target.target, ArrayRef)
    assert len(assignment.target.target.indices) == 2
    assert assignment.target.start.value == 1
    assert assignment.target.end is None


def test_native_expression_machine_parses_array_range_reference() -> None:
    expression = _parse_expression("items(2:5)")

    assert isinstance(expression, ArrayRef)
    assert expression.name == "items"
    assert expression.indices[0][0].value == 2
    assert expression.indices[0][1].value == 5


def test_native_expression_machine_parses_array_range_stride_and_dimensions() -> None:
    expression = _parse_expression("items(2:8:2, 7)")

    assert isinstance(expression, ArrayRef)
    assert len(expression.indices) == 2
    assert [bound.value for bound in expression.indices[0]] == [2, 8, 2]
    assert expression.indices[1].value == 7


def test_native_expression_machine_preserves_open_array_range_bounds() -> None:
    expression = _parse_expression("items(:)")

    assert isinstance(expression, ArrayRef)
    assert expression.indices == [[None, None]]


def test_expression_list_kernel_preserves_keyword_parenthesis_and_range_items() -> None:
    source_path = "expression-list-wrapper.f90"
    tokens = FortranLexer(
        "first, Name=(other), 1:4:2", source_path, free_format=True).tokenize()
    parser = FortranParser(tokens, source_path)
    checkpoint = parser.continuation_checkpoint()
    keywords: list[tuple[str, int]] = []
    parens: list[int] = []

    values = parser._parse_expression_list(keywords=keywords, parens=parens)

    assert isinstance(values[0], Identifier) and values[0].name == "first"
    assert isinstance(values[1], Identifier) and values[1].name == "other"
    assert [bound.value for bound in values[2]] == [1, 4, 2]
    assert keywords == [("Name", 1)]
    assert parens == [1]
    slot = parser._native_expression_list_slots[-1]
    assert slot.projected is values
    assert type(slot.native_result) is SyntaxActualArgumentSequence
    assert len(slot.native_result.items) == 3
    assert parser.peek().kind is TokenKind.EOL
    parser.restore_continuation(checkpoint)
    assert parser._native_expression_list_slots == []


def test_expression_list_projection_failure_does_not_publish_cursor_or_outputs() -> None:
    source_path = "/src/expression-list-choice.f90"
    bundle = build_source_event_bundle(
        "1,\n#if FEATURE\n2\n#else\n3\n#endif\n",
        source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = build_canonical_source_input(dag, source_path, dag.normalization)
    parser = FortranParser([], source_path)
    parser._production_cursor = ProductionCursor(
        _remove_canonical_statement_layout(canonical))
    initial_cursor = parser._production_cursor
    keywords: list[tuple[str, int]] = [("prior", 0)]
    parens: list[int] = [7]

    with pytest.raises(ValueError, match="guarded syntax choice"):
        parser._parse_expression_list(keywords=keywords, parens=parens)

    assert parser._production_cursor == initial_cursor
    assert keywords == [("prior", 0)]
    assert parens == [7]
    assert parser._native_expression_list_slots == []


def test_call_component_designator_uses_expression_list_kernel() -> None:
    from alforce.parser.expression_kernel import ExpressionKernel

    source_path = "expression-list-call.f90"
    parser = FortranParser(
        FortranLexer("a, k=b)", source_path,
                     free_format=True).tokenize(), source_path)
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()
    results = ExpressionKernel().parse_expression_list(
        machine, cursor, lexical_scope, active_guard, allow_keywords=True)
    assert len(results) == 1
    args, kw_args, _paren_args, _by_val = machine.project_completed_result(results[0])
    assert len(args) == 2
    assert [tuple(x) for x in kw_args] == [("k", 1)]


def test_indexed_assignment_target_uses_expression_list_kernel() -> None:
    from alforce.parser.expression_kernel import ExpressionKernel

    source_path = "expression-list-indexed-target.f90"
    parser = FortranParser(
        FortranLexer("1:4:2)", source_path, free_format=True).tokenize(), source_path)
    machine, cursor, lexical_scope, active_guard = parser._expression_machine_context()
    results = ExpressionKernel().parse_expression_list(
        machine, cursor, lexical_scope, active_guard)
    assert len(results) == 1
    seq = machine.project_completed_result(results[0])
    indices = seq[0]
    assert len(indices) == 1
    assert [bound.value for bound in indices[0]] == [1, 4, 2]


def test_expression_list_slot_rejects_wrong_ast_owner_or_field() -> None:
    source_path = "expression-list-owner-validation.f90"
    parser = FortranParser(
        FortranLexer("i", source_path, free_format=True).tokenize(), source_path)
    values = parser._parse_expression_list()

    with pytest.raises(ValueError, match="registered ports"):
        parser._bind_native_expression_list_slot(
            values, Identifier(name="i"), "indices")
    with pytest.raises(ValueError, match="registered ports"):
        parser._bind_native_expression_list_slot(
            values, ArrayRef(name="a", indices=values), "args")

    owner = ArrayRef(name="a", indices=values)
    parser._bind_native_expression_list_slot(values, owner, "indices")
    slot = parser._native_expression_list_slots[-1]
    assert slot.owner is owner
    assert slot.field_key == "indices"


def test_expression_list_implied_do_probe_failure_keeps_expression_and_suffix() -> None:
    source_path = "expression-list-implied-do-probe.f90"
    parser = FortranParser(
        FortranLexer("(a+b)*c, d", source_path, free_format=True).tokenize(),
        source_path)

    values = parser._parse_expression_list(implied_do=True)

    assert len(values) == 2
    assert isinstance(values[0], BinaryOp)
    assert values[0].op == "*"
    assert isinstance(values[0].left, BinaryOp)
    assert values[0].left.op == "+"
    assert isinstance(values[1], Identifier) and values[1].name == "d"
    assert parser.peek().kind is TokenKind.EOL
    assert parser._native_expression_list_slots[-1].native_result.items[0].expression is not None


def test_native_expression_machine_parses_bracket_array_constructor() -> None:
    expression = _parse_expression("[1, 2]")

    assert isinstance(expression, ArrayConstructor)
    assert [value.value for value in expression.values] == [1, 2]


def test_native_expression_machine_parses_slash_array_constructor() -> None:
    expression = _parse_expression("(/1, 2/)")

    assert isinstance(expression, ArrayConstructor)
    assert [value.value for value in expression.values] == [1, 2]



@pytest.mark.parametrize("spelling,expected_value,kind", [
    ("1.9_8", "1.9_8", 8),
    ("1.0e0_4", "1.0e0_4", 4),
])
def test_real_literal_projection_preserves_numeric_kind_spelling(
    spelling: str, expected_value: str, kind: int,
) -> None:
    literal = _parse_expression(spelling)
    assert isinstance(literal, Literal)
    assert literal.value == expected_value
    assert literal.kind == kind

def test_array_constructor_type_spec_is_a_native_declaration_value() -> None:
    _, completed = _run_expression("[integer(kind=8) :: 1, 2]")

    assert type(completed.result) is ExpressionProductionResult
    expression = completed.result.expression
    assert type(expression) is SyntaxNode
    type_spec = syntax_field(expression, "type_spec")
    assert type(type_spec) is SyntaxNode
    assert type_spec.syntax_class.value == "Declaration"
    assert syntax_field(type_spec, "var_type").value == "INTEGER"
    assert syntax_field(type_spec, "kind").value == 8
    assert syntax_field(expression, "values").items


def test_array_constructor_type_spec_projects_to_declaration() -> None:
    expression = _parse_expression("[integer(kind=8) :: 1, 2]")

    assert isinstance(expression, ArrayConstructor)
    assert isinstance(expression.type_spec, Declaration)
    assert expression.type_spec.var_type == "INTEGER"
    assert expression.type_spec.kind == 8



def test_array_constructor_type_spec_retains_source_file() -> None:
    source_path = "/src/array-constructor-source.f90"
    result = parse_file(
        "program p\nprint *, [character(1) :: 'a']\nend program\n",
        source_path, True,
    )
    assert result["status"] == "ok"
    type_spec = result["units"][0]["body"][0]["io_list"][0]["type_spec"]
    assert type_spec["source_file"] == source_path

def test_array_constructor_parses_single_body_implied_do() -> None:
    expression = _parse_expression("[(i, i=1, n)]")

    assert isinstance(expression, ArrayConstructor)
    assert len(expression.values) == 1
    implied_do = expression.values[0]
    assert isinstance(implied_do, ImpliedDo)
    assert implied_do.var == "i"
    assert isinstance(implied_do.body, Identifier)
    assert implied_do.body.name == "i"


def test_array_constructor_parses_implied_do_step() -> None:
    expression = _parse_expression("[(i, i=1, n, 2)]")

    assert isinstance(expression, ArrayConstructor)
    implied_do = expression.values[0]
    assert isinstance(implied_do, ImpliedDo)
    assert isinstance(implied_do.step, Literal)
    assert implied_do.step.value == 2


def test_array_constructor_parses_multiple_implied_do_body_items() -> None:
    expression = _parse_expression("[(a, b, i=1, n)]")

    assert isinstance(expression, ArrayConstructor)
    implied_do = expression.values[0]
    assert isinstance(implied_do, ImpliedDo)
    assert isinstance(implied_do.body, list)
    assert [item.name for item in implied_do.body] == ["a", "b"]


def test_array_constructor_parses_nested_implied_do_items() -> None:
    expression = _parse_expression("[((i, i=1, n), j=1, m)]")

    assert isinstance(expression, ArrayConstructor)
    outer = expression.values[0]
    assert isinstance(outer, ImpliedDo)
    assert isinstance(outer.body, ImpliedDo)
    assert outer.body.var == "i"
    assert outer.var == "j"


def test_array_constructor_keeps_complex_primary_out_of_implied_do_path() -> None:
    expression = _parse_expression("[(1.0, 2.0)]")

    assert isinstance(expression, ArrayConstructor)
    assert len(expression.values) == 1
    assert isinstance(expression.values[0], Literal)
    assert expression.values[0].lit_type == "COMPLEX"


def test_failed_implied_do_lookahead_preserves_complex_suffix_cursor() -> None:
    machine, completed = _run_expression("[(1.0, 2.0)] + 3")

    assert type(completed.result) is ExpressionProductionResult
    expression = machine.project_completed_result(completed)
    assert isinstance(expression, BinaryOp)
    assert isinstance(expression.left, ArrayConstructor)
    assert isinstance(expression.left.values[0], Literal)
    assert expression.left.values[0].lit_type == "COMPLEX"
    assert isinstance(expression.right, Literal)
    assert expression.right.value == 3
    assert completed.syntax_writes == ()
    assert completed.cursor.peek() is not None
    assert completed.cursor.peek().kind is TokenKind.EOL


def test_native_literal_machine_preserves_numeric_kind_suffix() -> None:
    expression = _parse_expression("3_8")

    assert isinstance(expression, Literal)
    assert expression.value == 3
    assert expression.kind == 8


def test_native_literal_machine_preserves_named_character_kind_prefix() -> None:
    expression = _parse_expression("wp_'text'")

    assert isinstance(expression, Literal)
    assert expression.value == "'text'"
    assert expression.kind_name == "wp"


def test_native_complex_primary_projects_its_two_values_as_a_tuple() -> None:
    expression = _parse_expression("(1.0, 2.0)")

    assert isinstance(expression, Literal)
    assert expression.lit_type == "COMPLEX"
    assert isinstance(expression.value, tuple)
    assert all(isinstance(value, Literal) for value in expression.value)
    assert tuple(value.value for value in expression.value) == ("1.0", "2.0")


def test_character_length_selector_uses_kernel_and_preserves_unfolded_expression() -> None:
    source = (
        "program p\n"
        "character(len=n+2,kind=ck) :: x\n"
        "end program p\n"
    )
    path = "character-length-kernel.f90"
    parser = FortranParser(
        FortranLexer(source, path, free_format=True).tokenize(), path)
    parser._param_values["n"] = 9

    programs = parser.parse()
    declaration = next(
        item for item in programs[0].body if isinstance(item, Declaration))
    assert declaration.length == 0
    assert isinstance(declaration.length_expr, BinaryOp)
    assert declaration.length_expr.op == "+"
    assert declaration.kind_name == "ck"

    slot = next(
        item for item in parser._native_type_selector_slots
        if item.native_result.selector is SelectorResultKind.CHARACTER_LENGTH)
    assert slot.owner is declaration
    assert slot.field_key == "length_selector"
    assert slot.projected == (0, "", False, declaration.length_expr)
    assert type(slot.native_result.syntax) is SyntaxSequence
    assert slot.native_result.syntax.items


def test_character_length_kernel_preserves_positional_star_and_deferred_forms() -> None:
    def parse_declaration(spec: str) -> tuple[FortranParser, Declaration]:
        source = f"program p\ncharacter{spec} :: x\nend program p\n"
        path = "character-length-forms.f90"
        parser = FortranParser(
            FortranLexer(source, path, free_format=True).tokenize(), path)
        program = parser.parse()[0]
        declaration = next(
            item for item in program.body if isinstance(item, Declaration))
        return parser, declaration

    _, positional = parse_declaration("(10)")
    assert positional.length == 10

    _, named = parse_declaration("*(n)")
    assert named.length == 0
    assert named.length_name == "n"

    _, star = parse_declaration("*(*)")
    assert star.length == -1

    _, deferred = parse_declaration("(len=:)")
    assert deferred.length == 0
    assert deferred.length_deferred

    _, assumed = parse_declaration("(len=*)")
    assert assumed.length == -1

    _, named_kind = parse_declaration("(kind=4,len=10)")
    assert named_kind.kind == 4
    assert named_kind.length == 10
    _, inquiry = parse_declaration("(len=len(s))")
    assert inquiry.length == 0
    assert inquiry.length_name == "s"
    assert inquiry.length_inquiry


def test_character_length_preserves_positional_kind_and_allocate_default() -> None:
    decl_source = "program p\ncharacter(10, ck) :: s\nend program p\n"
    decl_parser = FortranParser(
        FortranLexer(decl_source, "char-positional-kind.f90", free_format=True).tokenize(),
        "char-positional-kind.f90",
    )
    decl = next(
        item for item in decl_parser.parse()[0].body if isinstance(item, Declaration))
    assert decl.length == 10
    assert decl.length_specified
    assert decl.length_name == ""
    assert decl.length_expr is None
    assert decl.kind_name == "ck"

    alloc_source = (
        "program p\n"
        "allocate(character(kind=ck) :: a)\n"
        "allocate(character(10, ck) :: b)\n"
        "allocate(character(*) :: c)\n"
        "allocate(character(0) :: d)\n"
        "end program p\n"
    )
    alloc_parser = FortranParser(
        FortranLexer(alloc_source, "allocate-char-default.f90", free_format=True).tokenize(),
        "allocate-char-default.f90",
    )
    allocs = [
        item for item in alloc_parser.parse()[0].body if isinstance(item, Allocate)]
    assert [
        (item.allocations[0]["char_len"].value, item.allocations[0]["char_len"].lit_type)
        for item in allocs
    ] == [(1, "INTEGER"), (10, "INTEGER"), (0, "INTEGER"), (0, "INTEGER")]


def test_parenthesized_len_call_remains_length_expression() -> None:
    source = (
        "program p\n"
        "character(kind=ck, len=(len(str))) :: s\n"
        "character*((len(str))) :: t\n"
        "character(kind=ck, len=len(str)) :: plain\n"
        "end program p\n"
    )
    parser = FortranParser(
        FortranLexer(source, "char-paren-len.f90", free_format=True).tokenize(),
        "char-paren-len.f90",
    )
    decls = [item for item in parser.parse()[0].body if isinstance(item, Declaration)]
    paren_len_decl, star_paren_len_decl, plain_len_decl = decls

    assert paren_len_decl.length == 0
    assert paren_len_decl.length_inquiry is False
    assert paren_len_decl.length_name == ""
    assert isinstance(paren_len_decl.length_expr, FunctionCall)
    assert paren_len_decl.length_expr.name.lower() == "len"

    assert star_paren_len_decl.length == 0
    assert star_paren_len_decl.length_inquiry is False
    assert star_paren_len_decl.length_name == ""
    assert isinstance(star_paren_len_decl.length_expr, FunctionCall)

    assert plain_len_decl.length == 0
    assert plain_len_decl.length_inquiry is True
    assert plain_len_decl.length_name == "str"
    assert plain_len_decl.length_expr is None


def test_array_constructor_type_spec_projects_character_and_kind_selectors() -> None:
    def parse_spec(text: str) -> Declaration:
        parser = FortranParser(
            FortranLexer(text, "ac-spec.f90", free_format=True).tokenize(),
            "ac-spec.f90",
        )
        ctor = parser.parse_expression()
        assert isinstance(ctor, ArrayConstructor)
        assert isinstance(ctor.type_spec, Declaration)
        return ctor.type_spec

    named_len = parse_spec("[character(len=ii) :: 'a']")
    assert named_len.length == 0
    assert named_len.length_specified is True
    assert named_len.length_name == "ii"
    assert named_len.length_inquiry is False
    assert named_len.length_expr is None

    int_len = parse_spec("[character(1) :: 'a']")
    assert int_len.length == 1
    assert int_len.length_specified is True
    assert int_len.length_name == ""
    assert int_len.length_expr is None

    inquiry_len = parse_spec("[character(len=len(s)) :: 'a']")
    assert inquiry_len.length == 0
    assert inquiry_len.length_specified is True
    assert inquiry_len.length_name == "s"
    assert inquiry_len.length_inquiry is True
    assert inquiry_len.length_expr is None

    paren_len = parse_spec("[character(kind=ck, len=(len(s))) :: 'a']")
    assert paren_len.kind_name == "ck"
    assert paren_len.length == 0
    assert paren_len.length_specified is True
    assert paren_len.length_inquiry is False
    assert isinstance(paren_len.length_expr, FunctionCall)

    star_len = parse_spec("[character(*) :: 'a']")
    assert star_len.length == -1

    deferred_len = parse_spec("[character(:) :: 'a']")
    assert deferred_len.length == 0
    assert deferred_len.length_deferred is True

    pos_kind = parse_spec("[integer(4) :: 1]")
    assert pos_kind.kind == 4
    assert pos_kind.kind_name == ""
    assert pos_kind.kind_expr is None


@pytest.mark.parametrize(
    ("method_name", "args"),
    [
        ("peek", ()),
        ("advance", ()),
        ("expect", (TokenKind.IDENTIFIER,)),
        ("match", (TokenKind.IDENTIFIER,)),
        ("_peek_next_kind", ()),
        ("_try_parse_implied_do", ()),
        ("_make_member_array_ref", (Identifier(name="record"), "field", [])),
        ("_parse_type_kind", ("INTEGER",)),
        ("_parse_character_length", ("CHARACTER",)),
    ],
)
def test_expression_host_rejects_unimplemented_operations(method_name, args) -> None:
    operation = getattr(_ExprHost(), method_name)

    with pytest.raises(NotImplementedError):
        operation(*args)


def test_closed_expression_component_has_no_legacy_grammar_helpers() -> None:
    legacy_helpers = (
        (FortranParser, (
            "_fold_kind_inquiry",
            "_parse_implied_do_body_item",
            "_parse_implied_do_control",
            "_parse_kind_selector",
            "_parse_len_call_arg",
            "_reparse_selector",
        )),
        (_ExprMixin, (
            "_array_constructor_type_spec_end",
            "_logical_literal",
            "_maybe_substring_suffix",
            "_parse_actual_arg",
            "_parse_expression_primary",
            "_parse_member_suffix",
            "_parse_multi_dim_range",
            "_parse_paren_call_or_ref",
            "_parse_primary_name",
            "_parse_slash_array_constructor",
            "_parse_type_spec_tokens",
            "_try_array_constructor_type_spec",
            "_try_consume_keyword_arg",
            "_try_kind_prefixed_char_literal",
        )),
    )
    for owner, methods in legacy_helpers:
        retained = tuple(name for name in methods if hasattr(owner, name))
        assert not retained, f"{owner.__name__} retains legacy grammar helpers {retained!r}"


def test_expression_projection_handles_depth_over_python_recursion_limit() -> None:
    operand_count = 1101
    chunks = [
        " + ".join("1" for _ in range(min(30, operand_count - start)))
        for start in range(0, operand_count, 30)
    ]
    expression = " + &\n  & ".join(chunks)
    source_path = "deep-expression-projection.f90"
    parser = FortranParser(
        FortranLexer(expression, source_path, free_format=True).tokenize(),
        source_path,
    )

    result = parser.parse_expression()

    pending = [result]
    binary_count = 0
    literal_count = 0
    while pending:
        node = pending.pop()
        if isinstance(node, BinaryOp):
            binary_count += 1
            pending.extend((node.left, node.right))
        elif isinstance(node, Literal):
            literal_count += 1
    assert binary_count == operand_count - 1
    assert literal_count == operand_count
    assert parser.peek().kind in (TokenKind.EOL, TokenKind.EOF)


@pytest.mark.parametrize(
    ("spec", "expected_length", "expected_deferred"),
    [("(*)", -1, False), ("(:)", 0, True)],
)
def test_character_length_kernel_preserves_positional_marker_forms(
        spec: str, expected_length: int, expected_deferred: bool) -> None:
    source = f"program p\ncharacter{spec} :: x\nend program p\n"
    path = "character-length-positional-marker.f90"
    parser = FortranParser(
        FortranLexer(source, path, free_format=True).tokenize(), path)
    program = parser.parse()[0]
    declaration = next(
        item for item in program.body if isinstance(item, Declaration))

    assert parser.errors == []
    assert declaration.length == expected_length
    assert declaration.length_deferred is expected_deferred


def test_character_length_legacy_entry_wrappers_use_the_same_kernel() -> None:
    paren_tokens = FortranLexer(
        "(len=n+2)", "character-length-wrapper.f90", free_format=True).tokenize()
    paren_parser = FortranParser(paren_tokens, "character-length-wrapper.f90")
    paren = paren_parser._parse_paren_length()
    assert paren is not None
    assert paren[0] == 0
    assert isinstance(paren[3], BinaryOp)
    assert paren_parser.peek().kind is TokenKind.EOL

    star_tokens = FortranLexer(
        "*(n)", "character-length-wrapper.f90", free_format=True).tokenize()
    star_parser = FortranParser(star_tokens, "character-length-wrapper.f90")
    star = star_parser._parse_star_length()
    assert star is not None
    assert star[0] == 0
    assert star[1] == "n"
    assert star_parser.peek().kind is TokenKind.EOL


def test_typed_character_function_star_suffix_uses_native_return_owner_slot() -> None:
    source = "character*(n) function f()\nf='x'\nend function f\n"
    path = "character-length-function.f90"
    parser = FortranParser(
        FortranLexer(source, path, free_format=True).tokenize(), path)
    function = parser.parse()[0]

    slot = next(
        item for item in parser._native_type_selector_slots
        if item.native_result.selector is SelectorResultKind.CHARACTER_LENGTH)
    assert slot.owner is function
    assert slot.field_key == "return_length_selector"
    assert slot.projected[0] == 0
    assert slot.projected[1] == "n"


def test_variable_character_length_slot_binds_exact_variable_info_owner() -> None:
    source = "program p\ncharacter a*10, b*(n+2)\nend program p\n"
    path = "variable-character-length.f90"
    parser = FortranParser(
        FortranLexer(source, path, free_format=True).tokenize(), path)
    declaration = parser.parse()[0].body[0]
    first, second = declaration.variables
    slots = [slot for slot in parser._native_type_selector_slots
             if slot.native_result.selector is SelectorResultKind.CHARACTER_LENGTH]

    assert len(slots) == 2
    assert slots[0].owner is first
    assert slots[1].owner is second
    assert all(slot.field_key == "length_selector" for slot in slots)
    assert first.char_len == 10
    assert second.char_len == 0
    assert type(slots[1].native_result.expression) is SyntaxSequence
    assert type(slots[1].native_result.expression.items[0]) is SyntaxNode


def test_guarded_character_length_expression_remains_native_in_selector_slot() -> None:
    source = (
        "program p\n"
        "#if A\n#define N 4\n#else\n#define N 8\n#endif\n"
        "character(len=N+1) :: x\n"
        "end program p\n"
    )
    path = "/src/guarded-character-length.f90"
    bundle = build_source_event_bundle(
        source, path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    syntax = parse_token_dag(dag, source_path=path, free_format=True)

    slot = next(
        item.slot for item in syntax.native_type_selector_slots
        if item.slot.native_result.selector is SelectorResultKind.CHARACTER_LENGTH)
    assert slot.owner is not None
    assert slot.field_key == "length_selector"
    assert type(slot.native_result.expression) is SyntaxSequence
    expression = slot.native_result.expression.items[0]
    assert type(expression) is SyntaxChoice
    assert len(expression.alternatives) == 2
    arm_values = tuple(
        syntax_field(syntax_field(arm.value, "left"), "value").value
        for arm in expression.alternatives)
    suffix_values = tuple(
        syntax_field(syntax_field(arm.value, "right"), "value").value
        for arm in expression.alternatives)
    assert arm_values == (4, 8)
    assert suffix_values == (1, 1)


@pytest.mark.parametrize(
    ("source", "owner_name", "field_key"),
    [
        ("program p\nreal(kind=8) :: x\nend program p\n",
         "Declaration", "kind_selector"),
        ("character*(n) function f()\nf='x'\nend function f\n",
         "Function", "return_length_selector"),
        ("interface\nreal(kind=8) function f()\nend function f\nend interface\n",
         "InterfaceBlock", "proc_return_kind_selector"),
    ],
)
def test_selector_owner_matrix_rolls_back_plain_continuation(
        source: str, owner_name: str, field_key: str) -> None:
    source_path = f"selector-owner-{owner_name}.f90"
    parser = FortranParser(
        FortranLexer(source, source_path, free_format=True).tokenize(), source_path)
    checkpoint = parser.continuation_checkpoint()

    parser.parse()

    assert len(parser._native_type_selector_slots) == 1
    slot = parser._native_type_selector_slots[0]
    assert type(slot.owner).__name__ == owner_name
    assert slot.field_key == field_key
    parser.restore_continuation(checkpoint)
    assert parser._native_type_selector_slots == []


@pytest.mark.parametrize(
    ("source", "owner_name", "field_key", "arm_count"),
    [
        ("program p\n#if FEATURE\nreal(kind=8) :: x\n#else\n"
         "real(kind=4) :: x\n#endif\nend program p\n",
         "Declaration", "kind_selector", 2),
        ("#if FEATURE\ncharacter*(3) function f()\nf='x'\nend function f\n"
         "#else\ncharacter*(5) function f()\nf='x'\nend function f\n#endif\n",
         "Function", "return_length_selector", 2),
        ("interface\nreal(kind= &\n#if FEATURE\n8 &\n#else\n4 &\n#endif\n"
         ") function f()\nend function f\nend interface\n",
         "InterfaceBlock", "proc_return_kind_selector", 1),
    ],
)
def test_selector_owner_matrix_retains_guarded_alternatives(
        source: str, owner_name: str, field_key: str, arm_count: int) -> None:
    source_path = f"guarded-selector-owner-{owner_name}.F90"
    bundle = build_source_event_bundle(
        source, source_path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)

    syntax = parse_token_dag(dag, source_path=source_path, free_format=True)

    slots = [item.slot for item in syntax.native_type_selector_slots]
    assert len(slots) == arm_count
    assert all(type(slot.owner).__name__ == owner_name for slot in slots)
    assert all(slot.field_key == field_key for slot in slots)
    if arm_count == 2:
        assert all(len(item.outer_arm_path) == 1
                   for item in syntax.native_type_selector_slots)
        assert len({item.outer_arm_path[0].arm_id
                    for item in syntax.native_type_selector_slots}) == 2
    else:
        assert type(slots[0].native_result.expression) is SyntaxChoice


def test_failed_interface_selector_head_rolls_back_unowned_slot() -> None:
    source_path = "interface-selector-rollback.f90"
    source = (
        "interface\n"
        "real(kind=8) function\n"
        "end function\n"
        "end interface\n"
    )
    parser = FortranParser(
        FortranLexer(source, source_path, free_format=True).tokenize(), source_path)

    parser.parse()

    assert parser._native_type_selector_slots == []


def test_ordinary_scanner_lookahead_follows_active_branch_return() -> None:
    path = "/src/scanner-choice-suffix.f90"
    bundle = build_source_event_bundle(
        "#if A\nKIND\n#else\nKIND\n#endif\n(\n",
        path, lambda *_: None, lambda *_: None)
    dag: SourceTokenDAG = token_dag_from_source_bundle(bundle)
    canonical = _remove_canonical_statement_layout(
        build_canonical_source_input(dag, path, dag.normalization))
    parser = FortranParser([], path)
    parser._production_cursor = ProductionCursor(canonical)
    item = parser._production_cursor.peek()
    assert isinstance(item, CanonicalTokenChoice)
    branch = BranchCursor(parser._production_cursor).select(item.alternatives[0])
    parser._production_branch_cursor = branch
    parser._production_cursor = branch.current

    assert parser.peek().value.upper() == "KIND"
    assert parser._peek_next_kind() is TokenKind.DELIMITER
    assert parser._peek_next_value() == "("
    assert parser._spec_has_paren()


def test_member_section_retains_omitted_bounds_and_a_negative_stride():
    result = _parse_expression("obj%values(i:, :hi:-2)")
    assert result["__type__"] == "MemberArrayRef"
    assert result["target"].name == "obj" and result["member"] == "values"
    first, second = result["indices"]
    assert first[0].name == "i" and first[1] is None
    lower, upper, stride = second
    assert lower is None and upper.name == "hi"
    assert stride.op == "-" and stride.operand.value == 2


@pytest.mark.parametrize(("selector", "lower", "upper"), [
    (":last", None, "last"),
    ("first:", "first", None),
])
def test_substring_of_member_element_preserves_each_omitted_endpoint(selector, lower, upper):
    result = _parse_expression(f"obj%text(i)({selector})")
    assert isinstance(result, SubstringRef)
    member = result.target
    assert member["target"].name == "obj" and member["member"] == "text"
    assert [i.name for i in member["indices"]] == ["i"]
    assert (getattr(result.start, "name", None), getattr(result.end, "name", None)) == (lower, upper)


def test_defined_binary_operator_binds_outside_intrinsic_addition():
    result = _parse_expression("2 .combine. 3 + 4")
    assert isinstance(result, BinaryOp) and result.op == ".COMBINE."
    assert result.left.value == 2
    assert result.right.op == "+" and (result.right.left.value, result.right.right.value) == (3, 4)


def test_logical_operator_precedence_from_unary_operand_through_equivalence():
    result = _parse_expression(".not. a .and. b .or. c .eqv. d")
    assert result.op == ".EQV." and result.right.name == "d"
    disjunction = result.left
    assert disjunction.op == ".OR." and disjunction.right.name == "c"
    conjunction = disjunction.left
    assert conjunction.op == ".AND." and conjunction.right.name == "b"
    assert conjunction.left.op == ".NOT." and conjunction.left.operand.name == "a"


@pytest.mark.parametrize(("text", "value", "raw"), [
    ("B'001'", 1, "0b001"),
    ("O'17'", 15, "0o17"),
    ("z'00Af'", 175, "0x00Af"),
])
def test_boz_literal_projection_preserves_base_and_written_digits(text, value, raw):
    literal = _parse_expression(text)
    assert isinstance(literal, Literal) and literal.lit_type == "INTEGER"
    assert (literal.value, literal.raw) == (value, raw)


def test_empty_typed_array_constructor_preserves_element_type():
    constructor = _parse_expression("[integer ::]")
    assert isinstance(constructor, ArrayConstructor)
    assert constructor.values == []
    assert constructor.type_spec.var_type == "INTEGER"
    assert not constructor.type_spec.variables
