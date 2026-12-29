"""Native step kernel for the expression and primary productions.

The machine owns cursor movement, source branching, and the explicit frame
stack.  This module owns only grammar transitions and frozen syntax values.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, cast

from alforce.hir.guards import Proof
from alforce.hir.semantic_values import GuardID
from alforce.hir.source_model import SourceChoice, SourceSyntaxClass, SourceToken
from alforce.lexer.lexer import TokenKind, is_defined_operator
from alforce.parser.errors import ParseError
from alforce.parser.production_cursor import (
    AstOnlyTokenInput, BranchCursor, CanonicalSourceInput, CanonicalTokenChoice,
    ProductionCursor, ReadToken,
)
from alforce.parser.production_machine import (
    CallProductionEffect,
    _cursor_return_depth,
    CallSiteID,
    ContinueProductionEffect,
    CharacterLengthFrame,
    CharacterLengthPhase,
    ExpressionFrame,
    ExpressionPhase,
    ExpressionListFrame,
    ExpressionListPhase,
    TypeSpecFrame,
    TypeSpecPhase,
    TypeParameterKeywordFrame,
    TypeParameterKeywordPhase,
    LengthValueFrame,
    LengthValuePhase,
    LiteralFrame,
    LiteralPhase,
    TypeKindFrame,
    TypeKindPhase,
    LookaheadID,
    MachineWorkItem,
    PrimaryFrame,
    PrimaryPhase,
    ProductionFrame,
    ProductionEffect,
    ProductionID,
    ProductionMachine,
    ParserScopeRef,
    ProductionPortValue,
    ReadTokenEffect,
    ReturnPortID,
    ReturnValueEffect,
    ScanLookaheadEffect,
    SubstringPhase,
    SyntaxTokenValue,
)
from alforce.parser.production_values import (
    ActualArgumentProductionResult,
    ExpressionProductionResult,
    NamedCharacterKindPrefix,
    NamedKindSuffix,
    NoKindSuffix,
    NumericCharacterKindPrefix,
    NumericKindSuffix,
    SyntaxAbsent,
    SyntaxActualArgumentSequence,
    SyntaxBuildValue,
    SyntaxField,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxArm,
    SyntaxChoice,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTypeParameter,
    SyntaxTypeParameterKeyword,
    SyntaxMissingTypeParameterValue,
    SelectorProductionResult,
    SelectorResultKind,
)


_PRECEDENCE = {
    "**": 10,
    "*": 9,
    "/": 9,
    "+": 8,
    "-": 8,
    "//": 7,
    ".EQ.": 6,
    ".NE.": 6,
    ".LT.": 6,
    ".LE.": 6,
    ".GT.": 6,
    ".GE.": 6,
    "==": 6,
    "/=": 6,
    "<=": 6,
    ">=": 6,
    "<": 6,
    ">": 6,
    ".NOT.": 5,
    ".AND.": 4,
    ".OR.": 3,
    ".EQV.": 2,
    ".NEQV.": 2,
    "=": 1,
}
_LOGICAL_OPERATORS = frozenset({".AND.", ".OR.", ".EQV.", ".NEQV."})
_COMPARISON_OPERATORS = frozenset({
    ".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
    "==", "/=", "<=", ">=", "<", ">",
})


_PLAIN_LITERAL_KINDS: frozenset[TokenKind] = frozenset((
    TokenKind.INTEGER_LIT,
    TokenKind.REAL_LIT,
    TokenKind.DOUBLE_LIT,
    TokenKind.STRING_LIT,
    TokenKind.HEX_LIT,
    TokenKind.OCTAL_LIT,
    TokenKind.BINARY_LIT,
    TokenKind.HOLLERITH,
))


class ExpressionKernel:
    """Step the current registered expression/primary frame."""

    __slots__ = ()

    def _dispatch_literal(
        self, _machine: ProductionMachine, item: MachineWorkItem, frame: LiteralFrame,
    ) -> ProductionEffect:
        return self._step_literal(item, frame)

    def _dispatch_type_param_kw(
        self, _machine: ProductionMachine, item: MachineWorkItem, frame: TypeParameterKeywordFrame,
    ) -> ProductionEffect:
        return self._step_type_parameter_keyword(item, frame)

    def step(self, machine: ProductionMachine, item: MachineWorkItem) -> ProductionEffect:
        if item.stack is None:
            raise ValueError("expression kernel cannot step a completed root")
        frame = machine.stack_table.record(item.stack).frame
        handler = _EXPR_DISPATCH.get(type(frame))
        if handler is None:
            raise TypeError("expression kernel received an unregistered frame")
        return handler(self, machine, item, frame)

    def parse(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stop_at_logical: bool = False,
        min_precedence: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        """Run one expression root through the same step path used by guarded input."""
        root = machine.start_expression(
            cursor, lexical_scope, active_guard,
            stop_at_logical=stop_at_logical,
            min_precedence=min_precedence,
        )
        completed = machine._drive((root,), lambda item: self.step(machine, item))
        return self._join_expression_choices(machine, cursor, completed)

    def parse_primary(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stop_at_logical: bool = False,
        min_precedence: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        """Run one primary production through the registered machine path."""
        root = machine.start_primary(
            cursor, lexical_scope, active_guard,
            stop_at_logical=stop_at_logical,
            min_precedence=min_precedence,
        )
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_implied_do(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        """Probe an implied-do using the primary grammar's typed phases."""
        root = machine.start_primary(
            cursor, lexical_scope, active_guard, allow_implied_do=True)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_literal(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        """Run the separately registered literal leaf production."""
        root = machine.start_literal(cursor, lexical_scope, active_guard)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_type_kind(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        base_type: str,
    ) -> tuple[MachineWorkItem, ...]:
        """Run the type-kind suffix grammar through its registered frame."""
        root = machine.start_type_kind(
            cursor, lexical_scope, active_guard, base_type)
        completed = machine._drive((root,), lambda item: self.step(machine, item))
        return _join_selector_choices(
            cursor, completed, active_guard, SelectorResultKind.TYPE_KIND)

    def parse_len_value(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        """Run the CHARACTER length-value production through the same machine."""
        root = machine.start_len_value(cursor, lexical_scope, active_guard)
        completed = machine._drive((root,), lambda item: self.step(machine, item))
        return _join_selector_choices(
            cursor, completed, active_guard, SelectorResultKind.LENGTH_VALUE)

    def parse_character_length(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        """Run CHARACTER's star/parenthesized selector through the kernel."""
        root = machine.start_character_length(cursor, lexical_scope, active_guard)
        completed = machine._drive((root,), lambda item: self.step(machine, item))
        return _join_selector_choices(
            cursor, completed, active_guard, SelectorResultKind.CHARACTER_LENGTH)

    def parse_expression_list(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        allow_implied_do: bool = False,
        allow_keywords: bool = False,
        keyword_offset: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        """Run a list of expression/actual items through typed iterative frames."""
        root = machine.start_expression_list(
            cursor, lexical_scope, active_guard,
            allow_implied_do=allow_implied_do,
            allow_keywords=allow_keywords,
            keyword_offset=keyword_offset)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def _step_len_value(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: LengthValueFrame,
    ) -> ProductionEffect:
        derived_parameter = frame.identity.call_site is CallSiteID.DERIVED_TYPE_PARAMETER_VALUE
        if frame.phase is LengthValuePhase.ENTER:
            if frame.marker is not None:
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, frame.marker)):
                    marker = frame.marker
                    if derived_parameter:
                        return ReturnValueEffect(marker)
                    return ReturnValueEffect(SelectorProductionResult(
                        SelectorResultKind.LENGTH_VALUE,
                        SyntaxSequence((marker,)), SyntaxAbsent()))
                return ReadTokenEffect(consume=True)
            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation is None:
                if derived_parameter:
                    return ReturnValueEffect(SyntaxAbsent())
                return ReturnValueEffect(SelectorProductionResult(
                    SelectorResultKind.LENGTH_VALUE,
                    SyntaxAbsent(), SyntaxAbsent()))
            if derived_parameter and observation.value in (")", ","):
                if not observation.is_canonical:
                    raise ParseError("Derived type parameter list contains an empty item", observation)
                return ReturnValueEffect(SyntaxMissingTypeParameterValue(
                    SyntaxTokenValue.from_read_token(observation)))
            if ((observation.kind is TokenKind.OPERATOR and observation.value == "*")
                    or (observation.kind is TokenKind.DELIMITER and observation.value == ":")):
                if derived_parameter and not observation.is_canonical:
                    raise ParseError(
                        "Invalid array-constructor type parameter", observation)
                marker = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(marker=marker))
            return _call_expression(
                machine, item, frame.evolve(phase=LengthValuePhase.WAIT_EXPRESSION),
                observation,
                CallSiteID.CHARACTER_LENGTH_VALUE, False, 0)

        if frame.phase is LengthValuePhase.WAIT_EXPRESSION:
            if item.last_return is None:
                return ReadTokenEffect(consume=False)
            if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                raise ValueError("length expression returned through the wrong port")
            expression = _syntax_return(item.last_return.value)
            if derived_parameter:
                return ReturnValueEffect(expression)
            return ReturnValueEffect(SelectorProductionResult(
                SelectorResultKind.LENGTH_VALUE, expression, expression))
        raise NotImplementedError(f"length-value phase {frame.phase.value} is not migrated")

    def _step_type_parameter_keyword(
        self, item: MachineWorkItem, frame: TypeParameterKeywordFrame,
    ) -> ProductionEffect:
        observation = item.cursor.peek()
        if frame.phase is TypeParameterKeywordPhase.ENTER:
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if not isinstance(observation, ReadToken):
                raise ValueError("derived type parameter list is incomplete")
            if observation.value in (")", ","):
                if not observation.is_canonical:
                    raise ParseError("Derived type parameter list contains an empty item", observation)
                return ReturnValueEffect(SyntaxSequence(()))
            if observation.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS), None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                if lookahead.value is True:
                    return ContinueProductionEffect(frame.evolve( phase=TypeParameterKeywordPhase.NAME,
                        name=SyntaxNameSyntax(SyntaxTokenValue.from_read_token(observation))))
            return ReturnValueEffect(SyntaxSequence(()))
        if frame.phase is TypeParameterKeywordPhase.NAME:
            if frame.name is None:
                raise ValueError("type parameter keyword lost its name")
            if item.last_token is None or not _read_matches_syntax_token(item.last_token, frame.name.token):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeParameterKeywordPhase.EQUALS))
        if frame.phase is TypeParameterKeywordPhase.EQUALS:
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if not isinstance(observation, ReadToken) or observation.value != "=":
                raise ValueError("type parameter keyword has no equals token")
            return ContinueProductionEffect(frame.evolve( phase=TypeParameterKeywordPhase.FINISH,
                equals=SyntaxTokenValue.from_read_token(observation)))
        if frame.name is None or frame.equals is None:
            raise ValueError("type parameter keyword is incomplete")
        if item.last_token is None or not _read_matches_syntax_token(item.last_token, frame.equals):
            return ReadTokenEffect(consume=True)
        return ReturnValueEffect(SyntaxSequence((SyntaxTypeParameterKeyword(frame.name, frame.equals),)))

    def _step_type_spec(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: TypeSpecFrame,
    ) -> ProductionEffect:
        """Read the R702 type-spec prefix used by an array constructor."""
        observation = item.cursor.peek()
        if frame.phase in (TypeSpecPhase.PARAM_OPEN, TypeSpecPhase.PARAM_WAIT_COMMA,
                           TypeSpecPhase.PARAM_WAIT_CLOSE):
            token = frame.parameter_items[-1]
            if (not isinstance(token, SyntaxTokenValue) or item.last_token is None
                    or not _read_matches_syntax_token(item.last_token, token)):
                if not isinstance(observation, ReadToken):
                    raise ValueError("type parameter punctuation was not consumed")
                return ReadTokenEffect(consume=True)
            phase = (TypeSpecPhase.ENTER if frame.phase is TypeSpecPhase.PARAM_WAIT_CLOSE
                     else TypeSpecPhase.PARAM_ITEM)
            return ContinueProductionEffect(frame.evolve(phase=phase))
        if frame.phase is TypeSpecPhase.PARAM_ITEM:
            identity = machine.child_identity_at_cursor(
                item, ProductionID.PARSE_TYPE_PARAMETER_KEYWORD,
                CallSiteID.DERIVED_TYPE_PARAMETER_KEYWORD)
            return CallProductionEffect(
                TypeParameterKeywordFrame(identity, TypeParameterKeywordPhase.ENTER),
                identity.return_port, frame.evolve(phase=TypeSpecPhase.PARAM_WAIT_KEYWORD))
        if frame.phase is TypeSpecPhase.PARAM_WAIT_KEYWORD:
            if item.last_return is None or item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                raise ValueError("type parameter keyword returned through the wrong port")
            clause = _syntax_return(item.last_return.value)
            if isinstance(clause, SyntaxSequence):
                if len(clause.items) > 1:
                    raise ValueError("type parameter keyword has too many elements")
                clause = clause.items[0] if clause.items else SyntaxAbsent()
            if not isinstance(clause, (SyntaxTypeParameterKeyword, SyntaxAbsent, SyntaxChoice)):
                raise TypeError("type parameter keyword returned invalid syntax")
            return ContinueProductionEffect(frame.evolve( phase=TypeSpecPhase.PARAM_VALUE_READY, parameter_clause=clause))
        if frame.phase is TypeSpecPhase.PARAM_VALUE_READY:
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if not isinstance(observation, ReadToken):
                raise ValueError("type parameter value is missing")
            identity = machine.child_identity(
                item, ProductionID.PARSE_LEN_VALUE,
                CallSiteID.DERIVED_TYPE_PARAMETER_VALUE, observation)
            return CallProductionEffect(
                LengthValueFrame(identity, LengthValuePhase.ENTER), identity.return_port,
                frame.evolve(phase=TypeSpecPhase.PARAM_WAIT_EXPRESSION))
        if frame.phase is TypeSpecPhase.PARAM_WAIT_EXPRESSION:
            if item.last_return is None or item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                raise ValueError("type parameter expression returned through the wrong port")
            value = _syntax_return(item.last_return.value)
            if isinstance(value, SyntaxAbsent):
                raise ValueError("type parameter expression is missing")
            keyword = frame.parameter_clause
            if not isinstance(keyword, (SyntaxTypeParameterKeyword, SyntaxAbsent, SyntaxChoice)):
                raise ValueError("type parameter keyword clause is missing")
            return ContinueProductionEffect(frame.evolve( phase=TypeSpecPhase.PARAM_SEPARATOR,
                parameter_items=(*frame.parameter_items, SyntaxTypeParameter(keyword, value)),
                parameter_clause=None, parameter_keyword=None, parameter_equals=None))
        if frame.phase is TypeSpecPhase.PARAM_SEPARATOR:
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if not isinstance(observation, ReadToken) or observation.value not in (",", ")"):
                raise ValueError("type parameter requires a comma or closing parenthesis")
            return ContinueProductionEffect(frame.evolve( phase=(TypeSpecPhase.PARAM_WAIT_COMMA if observation.value == ","
                              else TypeSpecPhase.PARAM_WAIT_CLOSE),
                parameter_items=(*frame.parameter_items,
                                 SyntaxTokenValue.from_read_token(observation))))
        if frame.phase is TypeSpecPhase.WAIT_SELECTOR:
            if item.last_return is None:
                return ReadTokenEffect(consume=False)
            if (item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE
                    or type(item.last_return.value) is not SelectorProductionResult):
                raise ValueError("array type selector returned through the wrong port")
            return ContinueProductionEffect(frame.evolve( phase=TypeSpecPhase.ENTER, selector=item.last_return.value))
        tokens = frame.base_tokens
        if item.last_token is not None:
            token = SyntaxTokenValue.from_read_token(item.last_token)
            if (token.value == ":" and tokens
                    and tokens[-1].value == ":"):
                type_tokens = tokens[:-1]
                if not type_tokens:
                    return ReturnValueEffect(SyntaxAbsent())
                return ReturnValueEffect(_array_constructor_type_spec(
                    type_tokens, frame.selector, frame.parameter_items))
            if token.value == "::":
                if not tokens:
                    return ReturnValueEffect(SyntaxAbsent())
                return ReturnValueEffect(_array_constructor_type_spec(
                    tokens, frame.selector, frame.parameter_items))
            tokens = (*tokens, token)
            return ContinueProductionEffect(frame.evolve(base_tokens=tokens))

        if isinstance(observation, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if observation is None or observation.kind is TokenKind.EOF:
            return ReturnValueEffect(SyntaxAbsent())
        intrinsic_names = {"INTEGER", "REAL", "COMPLEX", "LOGICAL", "CHARACTER",
                           "DOUBLE", "TYPE", "CLASS"}
        is_derived_prefix = (
            len(tokens) == 1 and tokens[0].value.upper() not in intrinsic_names
            or len(tokens) == 3 and tokens[0].value.upper() in ("TYPE", "CLASS")
            and tokens[1].value == "(" and tokens[2].value.isidentifier())
        if (not frame.parameter_items and is_derived_prefix
                and observation.kind is TokenKind.DELIMITER and observation.value == "("):
            return ContinueProductionEffect(frame.evolve( phase=TypeSpecPhase.PARAM_OPEN,
                parameter_items=(SyntaxTokenValue.from_read_token(observation),)))
        if (frame.selector is None and len(tokens) == 1
                and tokens[0].value.upper() in
                ("INTEGER", "REAL", "COMPLEX", "LOGICAL", "CHARACTER")
                and ((observation.kind is TokenKind.DELIMITER and observation.value == "(")
                     or (observation.kind is TokenKind.OPERATOR and observation.value == "*"))):
            base = tokens[0].value.upper()
            if base == "CHARACTER":
                identity = machine.child_identity(
                    item, ProductionID.PARSE_CHARACTER_LENGTH,
                    CallSiteID.TYPE_CHARACTER_LENGTH, observation)
                child: ProductionFrame = CharacterLengthFrame(
                    identity, CharacterLengthPhase.ENTER)
            else:
                identity = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND,
                    CallSiteID.TYPE_KIND_SELECTOR, observation)
                child = TypeKindFrame(identity, TypeKindPhase.ENTER, base)
            return CallProductionEffect(
                child, identity.return_port,
                frame.evolve(phase=TypeSpecPhase.WAIT_SELECTOR))
        depth = sum(token.value == "(" for token in tokens) - sum(
            token.value == ")" for token in tokens)
        if observation.kind is TokenKind.DELIMITER:
            if observation.value == "]" and depth == 0:
                return ReturnValueEffect(SyntaxAbsent())
            if observation.value == "," and depth == 0:
                return ReturnValueEffect(SyntaxAbsent())
        return ReadTokenEffect(consume=True)

    def _step_character_length(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: CharacterLengthFrame,
    ) -> ProductionEffect:
        observation = item.cursor.peek()
        if frame.phase is CharacterLengthPhase.ENTER:
            if frame.opening is None and frame.star is None and item.cursor.returns is None:
                inp = item.cursor.current.input
                pos = item.cursor.current.position
                t0 = _peek_raw_at(inp, pos)
                if t0 is not None and type(t0) is not CanonicalTokenChoice:
                    if t0.kind is TokenKind.OPERATOR and t0.value == "*":
                        t1 = _peek_raw_at(inp, pos + 1)
                        if t1 is not None and type(t1) is not CanonicalTokenChoice:
                            if t1.kind in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                                r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                return ReturnValueEffect(
                                    SelectorProductionResult(
                                        SelectorResultKind.CHARACTER_LENGTH,
                                        SyntaxSequence((s0, s1)),
                                        SyntaxSequence((s1, _SYNTAX_ABSENT)),
                                    ),
                                    cursor=item.cursor.at_position(pos + 2),
                                )
                            if t1.kind is TokenKind.DELIMITER and t1.value == "(":
                                t2 = _peek_raw_at(inp, pos + 2)
                                t3 = _peek_raw_at(inp, pos + 3)
                                if (t2 is not None and type(t2) is not CanonicalTokenChoice
                                        and t2.kind is TokenKind.OPERATOR and t2.value == "*"
                                        and t3 is not None and type(t3) is not CanonicalTokenChoice
                                        and t3.kind is TokenKind.DELIMITER and t3.value == ")"):
                                    r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                    r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                    r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                    r3 = t3 if type(t3) is ReadToken else _peek_at(inp, pos + 3)
                                    s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                    s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                    s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                    s3 = SyntaxTokenValue.from_read_token(cast(ReadToken, r3))
                                    return ReturnValueEffect(
                                        SelectorProductionResult(
                                            SelectorResultKind.CHARACTER_LENGTH,
                                            SyntaxSequence((s0, s1, SyntaxSequence((s2,)), s3)),
                                            SyntaxSequence((_SYNTAX_ABSENT, _SYNTAX_ABSENT)),
                                        ),
                                        cursor=item.cursor.at_position(pos + 4),
                                    )
                    elif t0.kind is TokenKind.DELIMITER and t0.value == "(":
                        t1 = _peek_raw_at(inp, pos + 1)
                        if t1 is not None and type(t1) is not CanonicalTokenChoice:
                            t2 = _peek_raw_at(inp, pos + 2)
                            if (t2 is not None and type(t2) is not CanonicalTokenChoice
                                    and t2.kind is TokenKind.DELIMITER and t2.value == ")"):
                                if (t1.kind is TokenKind.OPERATOR and t1.value == "*") or (t1.kind is TokenKind.DELIMITER and t1.value == ":"):
                                    r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                    r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                    r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                    s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                    s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                    s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                    return ReturnValueEffect(
                                        SelectorProductionResult(
                                            SelectorResultKind.CHARACTER_LENGTH,
                                            SyntaxSequence((s0, SyntaxSequence((s1,)), s2)),
                                            SyntaxSequence((_SYNTAX_ABSENT, _SYNTAX_ABSENT)),
                                        ),
                                        cursor=item.cursor.at_position(pos + 3),
                                    )
                                if ((t1.kind is TokenKind.INTEGER_LIT and "_" not in t1.value)
                                        or (t1.kind is TokenKind.IDENTIFIER and t1.value.upper() not in ("LEN", "KIND") and not t1.value.endswith("_"))):
                                    r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                    r1 = cast(ReadToken, t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1))
                                    r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                    s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                    s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                    if t1.kind is TokenKind.INTEGER_LIT:
                                        len_expr: SyntaxNode = _literal(r1)
                                    else:
                                        s1 = SyntaxTokenValue.from_read_token(r1)
                                        len_expr = _node(
                                            SourceSyntaxClass.IDENTIFIER,
                                            (SyntaxField("name", _combined_name((s1,))),),
                                            tokens=(s1,),
                                        )
                                    return ReturnValueEffect(
                                        SelectorProductionResult(
                                            SelectorResultKind.CHARACTER_LENGTH,
                                            SyntaxSequence((s0, len_expr, s2)),
                                            SyntaxSequence((len_expr, _SYNTAX_ABSENT)),
                                        ),
                                        cursor=item.cursor.at_position(pos + 3),
                                    )
                            elif (t1.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                                  and t1.value.upper() == "LEN"
                                  and t2 is not None and type(t2) is not CanonicalTokenChoice
                                  and t2.kind is TokenKind.OPERATOR and t2.value == "="):
                                t3 = _peek_raw_at(inp, pos + 3)
                                t4 = _peek_raw_at(inp, pos + 4)
                                if (t3 is not None and type(t3) is not CanonicalTokenChoice
                                        and t4 is not None and type(t4) is not CanonicalTokenChoice
                                        and t4.kind is TokenKind.DELIMITER and t4.value == ")"):
                                    if (t3.kind is TokenKind.OPERATOR and t3.value == "*") or (t3.kind is TokenKind.DELIMITER and t3.value == ":"):
                                        r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                        r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                        r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                        r3 = t3 if type(t3) is ReadToken else _peek_at(inp, pos + 3)
                                        r4 = t4 if type(t4) is ReadToken else _peek_at(inp, pos + 4)
                                        s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                        s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                        s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                        s3 = SyntaxTokenValue.from_read_token(cast(ReadToken, r3))
                                        s4 = SyntaxTokenValue.from_read_token(cast(ReadToken, r4))
                                        return ReturnValueEffect(
                                            SelectorProductionResult(
                                                SelectorResultKind.CHARACTER_LENGTH,
                                                SyntaxSequence((s0, s1, s2, SyntaxSequence((s3,)), s4)),
                                                SyntaxSequence((_SYNTAX_ABSENT, _SYNTAX_ABSENT)),
                                            ),
                                            cursor=item.cursor.at_position(pos + 5),
                                        )
                                    if ((t3.kind is TokenKind.INTEGER_LIT and "_" not in t3.value)
                                            or (t3.kind is TokenKind.IDENTIFIER and not t3.value.endswith("_"))):
                                        r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                        r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                        r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                        r3 = cast(ReadToken, t3 if type(t3) is ReadToken else _peek_at(inp, pos + 3))
                                        r4 = t4 if type(t4) is ReadToken else _peek_at(inp, pos + 4)
                                        s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                        s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                        s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                        s4 = SyntaxTokenValue.from_read_token(cast(ReadToken, r4))
                                        if t3.kind is TokenKind.INTEGER_LIT:
                                            len_expr = _literal(r3)
                                        else:
                                            s3 = SyntaxTokenValue.from_read_token(r3)
                                            len_expr = _node(
                                                SourceSyntaxClass.IDENTIFIER,
                                                (SyntaxField("name", _combined_name((s3,))),),
                                                tokens=(s3,),
                                            )
                                        return ReturnValueEffect(
                                            SelectorProductionResult(
                                                SelectorResultKind.CHARACTER_LENGTH,
                                                SyntaxSequence((s0, s1, s2, len_expr, s4)),
                                                SyntaxSequence((len_expr, _SYNTAX_ABSENT)),
                                            ),
                                            cursor=item.cursor.at_position(pos + 5),
                                        )
            if frame.opening is not None:
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, frame.opening)):
                    return ContinueProductionEffect(
                        frame.evolve(phase=CharacterLengthPhase.PAREN_ITEM))
                return ReadTokenEffect(consume=True)
            if frame.star is not None:
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, frame.star)):
                    return ContinueProductionEffect(
                        frame.evolve(phase=CharacterLengthPhase.STAR_SUFFIX))
                return ReadTokenEffect(consume=True)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "*"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( star=token, syntax_items=(token,)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( opening=token, syntax_items=(token,)))
            return _return_character_length(frame)

        if frame.phase is CharacterLengthPhase.STAR_SUFFIX:
            if type(frame.length_value) is SyntaxTokenValue:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, cast(SyntaxTokenValue, frame.length_value))):
                    return _return_character_length(frame)
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind in (
                        TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( length_value=token,
                    syntax_items=(*frame.syntax_items, token)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.ENTER,
                    opening=token, star_parens=True,
                    syntax_items=(*frame.syntax_items, token)))
            return _return_character_length(frame)

        if frame.phase is CharacterLengthPhase.PAREN_ITEM:
            if frame.closing is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.closing)):
                    return _return_character_length(frame)
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation is None:
                return _return_character_length(frame)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.WAIT_CLOSE,
                    closing=token, syntax_items=(*frame.syntax_items, token)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.WAIT_COMMA,
                    comma=token, syntax_items=(*frame.syntax_items, token)))
            if (isinstance(observation, ReadToken)
                    and observation.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS),
                                 None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                category = observation.value.upper()
                if lookahead.value is True and category in ("LEN", "KIND"):
                    name = SyntaxNameSyntax(SyntaxTokenValue.from_read_token(observation))
                    return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.WAIT_KEYWORD,
                        keyword=name, category=category))
            if frame.length_value is not None and frame.kind_value is None:
                return _call_expression(
                    machine, item,
                    frame.evolve(
                        phase=CharacterLengthPhase.WAIT_VALUE,
                        category="KIND",
                    ),
                    cast(ReadToken, observation), CallSiteID.SELECTOR_EXPRESSION,
                    False, 0)
            return _call_len_value(
                machine, item,
                frame.evolve(category="POSITIONAL"),
                cast(ReadToken, observation))

        if frame.phase is CharacterLengthPhase.WAIT_KEYWORD:
            if frame.keyword is None:
                raise ValueError("character selector keyword state lost its name")
            if frame.keyword.token is None:
                raise ValueError("character selector keyword lost its source token")
            if (item.last_token is not None and _read_matches_syntax_token(
                    item.last_token, frame.keyword.token)):
                return ContinueProductionEffect(
                    frame.evolve(phase=CharacterLengthPhase.WAIT_EQUALS))
            return ReadTokenEffect(consume=True)

        if frame.phase is CharacterLengthPhase.WAIT_EQUALS:
            if frame.keyword is None or frame.keyword.token is None:
                raise ValueError("character selector equals state lost its keyword")
            if frame.equals is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.equals)):
                    return ContinueProductionEffect(
                        frame.evolve(phase=CharacterLengthPhase.WAIT_VALUE))
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation is None:
                return _return_character_length(frame)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "="):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( equals=token,
                    syntax_items=(*frame.syntax_items, frame.keyword.token, token)))
            return _return_character_length(frame)

        if frame.phase is CharacterLengthPhase.WAIT_VALUE:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                    raise ValueError("character selector value returned through the wrong port")
                value = item.last_return.value
                if type(value) is SelectorProductionResult:
                    selector_result = cast(SelectorProductionResult, value)
                    if selector_result.selector is not SelectorResultKind.LENGTH_VALUE:
                        raise ValueError("character length child returned another selector kind")
                    child_expression = selector_result.expression
                    child_syntax = selector_result.syntax
                elif type(value) is ExpressionProductionResult:
                    child_expression = cast(ExpressionProductionResult, value).expression
                    child_syntax = child_expression
                else:
                    child_expression = _syntax_return(value)
                    child_syntax = child_expression
                updated = frame.evolve(
                    phase=CharacterLengthPhase.PAREN_AFTER_VALUE,
                    length_value=(child_expression if frame.category in ("LEN", "POSITIONAL")
                                  else frame.length_value),
                    kind_value=(child_expression if frame.category == "KIND"
                                else frame.kind_value),
                    syntax_items=(*frame.syntax_items, child_syntax),
                    category=None, keyword=None, equals=None,
                )
                return ContinueProductionEffect(updated)
            if frame.marker is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.marker)):
                    updated = frame.evolve( phase=CharacterLengthPhase.PAREN_AFTER_VALUE,
                        syntax_items=(*frame.syntax_items, frame.marker),
                        kind_value=SyntaxAbsent() if frame.category == "KIND"
                        else frame.kind_value,
                        category=None, keyword=None, equals=None, marker=None)
                    return ContinueProductionEffect(updated)
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation is None:
                return _return_character_length(frame)
            if (frame.category == "KIND" and isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR and observation.value == "*"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(marker=token))
            if frame.category == "KIND":
                return _call_expression(
                    machine, item, frame.evolve(phase=CharacterLengthPhase.WAIT_VALUE),
                    cast(ReadToken, observation), CallSiteID.SELECTOR_EXPRESSION,
                    False, 0)
            return _call_len_value(machine, item, frame, cast(ReadToken, observation))

        if frame.phase is CharacterLengthPhase.PAREN_AFTER_VALUE:
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.WAIT_COMMA,
                    comma=token, syntax_items=(*frame.syntax_items, token)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.WAIT_CLOSE,
                    closing=token, syntax_items=(*frame.syntax_items, token)))
            return _return_character_length(frame)

        if frame.phase is CharacterLengthPhase.WAIT_COMMA:
            if frame.comma is None:
                raise ValueError("character selector comma state lost its token")
            if (item.last_token is not None and _read_matches_syntax_token(
                    item.last_token, frame.comma)):
                return ContinueProductionEffect(frame.evolve( phase=CharacterLengthPhase.PAREN_ITEM, comma=None))
            return ReadTokenEffect(consume=True)

        if frame.phase is CharacterLengthPhase.WAIT_CLOSE:
            if frame.closing is None:
                raise ValueError("character selector close state lost its token")
            if (item.last_token is not None and _read_matches_syntax_token(
                    item.last_token, frame.closing)):
                return _return_character_length(frame)
            return ReadTokenEffect(consume=True)
        raise NotImplementedError(
            f"character-length phase {frame.phase.value} is not migrated")

    def _step_expression_list(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ExpressionListFrame,
    ) -> ProductionEffect:
        observation = item.cursor.peek()

        def call_item(
            continuation: ExpressionListFrame,
            token: ReadToken,
            *,
            implied_do: bool = False,
        ) -> CallProductionEffect:
            identity = machine.child_identity(
                item, ProductionID.PARSE_EXPRESSION,
                CallSiteID.EXPRESSION_LIST_ITEM, token)
            child = ExpressionFrame(
                identity, ExpressionPhase.ENTER, False, 0,
                allow_implied_do=implied_do)
            return CallProductionEffect(child, identity.return_port, continuation)

        def append_item(
            current: ExpressionListFrame,
            expression: SyntaxBuildValue,
        ) -> ContinueProductionEffect:
            actual = ActualArgumentProductionResult(
                expression,
                current.pending_keyword if current.pending_keyword is not None else SyntaxAbsent(),
                current.parenthesized,
                current.pending_by_val if current.pending_by_val is not None else SyntaxAbsent(),
            )
            return ContinueProductionEffect(current.evolve(
                phase=ExpressionListPhase.SEPARATOR,
                items=(*current.items, actual), pending_keyword=None,
                expression=None, parenthesized=False, lower=None,
                range_upper=None, range_step=None, range_colon=None,
                range_step_colon=None, just_comma=False,
                pending_by_val=None, by_val_depth=0,
            ))

        def _starts_by_val(tok: ReadToken, cur: BranchCursor) -> bool:
            uv = tok.value.upper()
            if uv == "%VAL":
                _, c1 = cur.advance()
                t1 = c1.peek()
                return isinstance(t1, ReadToken) and t1.kind is TokenKind.DELIMITER and t1.value == "("
            if tok.value == "%":
                _, c1 = cur.advance()
                t1 = c1.peek()
                if isinstance(t1, ReadToken) and t1.value.upper() == "VAL":
                    _, c2 = c1.advance()
                    t2 = c2.peek()
                    return isinstance(t2, ReadToken) and t2.kind is TokenKind.DELIMITER and t2.value == "("
            return False

        if frame.phase in (ExpressionListPhase.ENTER, ExpressionListPhase.KEYWORD):
            if frame.pending_by_val is not None and frame.by_val_depth == 0:
                if (item.last_token is not None and item.last_token != observation
                        and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == "("):
                    if isinstance(observation, ReadToken):
                        return call_item(frame.evolve(
                            phase=ExpressionListPhase.WAIT_ITEM,
                            by_val_depth=1,
                            parenthesized=(observation.kind is TokenKind.DELIMITER
                                           and observation.value == "("),
                        ), observation)
                    return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
                if isinstance(observation, ReadToken) and (
                        observation.value.upper() in ("%VAL", "%", "VAL")
                        or (observation.kind is TokenKind.DELIMITER and observation.value == "(")):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if (isinstance(observation, CanonicalTokenChoice)
                    and frame.choice_path_depth >= 0
                    and len(item.source_paths[0]) <= frame.choice_path_depth
                    and not frame.items):
                return ReadTokenEffect(consume=False)
            if (frame.stop_at_return_depth >= 0
                    and _cursor_return_depth(item.cursor) <= frame.stop_at_return_depth):
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if observation is None:
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if isinstance(observation, CanonicalTokenChoice):
                # A source choice between list items is closed by its own
                # bounded segment so its arms rejoin before the next item.
                identity = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_EXPRESSION_LIST,
                    CallSiteID.EXPRESSION_LIST_ITEM)
                segment = ExpressionListFrame(
                    identity, ExpressionListPhase.ENTER,
                    frame.allow_implied_do, frame.allow_keywords,
                    frame.keyword_offset,
                    stop_at_return_depth=_cursor_return_depth(item.cursor),
                    choice_path_depth=len(item.source_paths[0]))
                return CallProductionEffect(
                    segment, identity.return_port,
                    frame.evolve(phase=ExpressionListPhase.WAIT_CHOICE_SEGMENT))
            if observation.kind in (TokenKind.EOF, TokenKind.EOL):
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if observation.kind is TokenKind.DELIMITER and observation.value in (")", "]", "/)"):
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if observation.kind is TokenKind.DELIMITER and observation.value == ",":
                return ReadTokenEffect(consume=True)
            if observation.kind is TokenKind.DELIMITER and observation.value == ":":
                return ContinueProductionEffect(frame.evolve( phase=ExpressionListPhase.WAIT_RANGE_UPPER,
                    lower=SyntaxAbsent(), range_colon=SyntaxTokenValue.from_read_token(observation),
                    pending_keyword=SyntaxAbsent(), parenthesized=False,
                ))
            if (frame.allow_implied_do and observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                return call_item(frame.evolve( phase=ExpressionListPhase.WAIT_ITEM,
                    pending_keyword=SyntaxAbsent(), parenthesized=False,
                ), observation, implied_do=True)
            if frame.allow_keywords and observation.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS), None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                if lookahead.value is True:
                    return ContinueProductionEffect(frame.evolve( phase=ExpressionListPhase.WAIT_KEYWORD_EQUALS,
                        pending_keyword=SyntaxNameSyntax(
                            SyntaxTokenValue.from_read_token(observation))))
            if isinstance(observation, ReadToken) and _starts_by_val(observation, item.cursor):
                return ContinueProductionEffect(frame.evolve(
                    pending_by_val=SyntaxTokenValue.from_read_token(observation),
                    pending_keyword=SyntaxAbsent(),
                    by_val_depth=0,
                ))
            if (observation.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                    TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                    TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT, TokenKind.HOLLERITH,
                    TokenKind.HEX_LIT, TokenKind.OCTAL_LIT, TokenKind.BINARY_LIT)
                    or (observation.kind is TokenKind.OPERATOR and observation.value != "*")
                    or observation.kind is TokenKind.DELIMITER
                    and observation.value in ("(/", "[", "(")):
                return call_item(frame.evolve( phase=ExpressionListPhase.WAIT_ITEM,
                    pending_keyword=SyntaxAbsent(),
                    parenthesized=(observation.kind is TokenKind.DELIMITER
                                   and observation.value == "("),
                ), observation)
            return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))

        if frame.phase is ExpressionListPhase.WAIT_KEYWORD_EQUALS:
            if not isinstance(frame.pending_keyword, SyntaxNameSyntax):
                raise ValueError("expression-list keyword lost its source name")
            if (item.last_token is None or not _read_matches_syntax_token(
                    item.last_token, frame.pending_keyword.token)):
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                        observation, frame.pending_keyword.token):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR and observation.value == "="):
                return ContinueProductionEffect(frame.evolve( phase=ExpressionListPhase.WAIT_KEYWORD_VALUE,
                ))
            return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))

        if frame.phase is ExpressionListPhase.WAIT_KEYWORD_VALUE:
            if frame.pending_by_val is not None and frame.by_val_depth == 0:
                if (item.last_token is not None and item.last_token != observation
                        and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == "("):
                    if isinstance(observation, ReadToken):
                        return call_item(frame.evolve(
                            phase=ExpressionListPhase.WAIT_ITEM,
                            by_val_depth=1,
                            parenthesized=(observation.kind is TokenKind.DELIMITER
                                           and observation.value == "("),
                        ), observation)
                    return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
                if isinstance(observation, ReadToken) and (
                        observation.value.upper() in ("%VAL", "%", "VAL")
                        or (observation.kind is TokenKind.DELIMITER and observation.value == "(")):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR and observation.value == "="):
                return ReadTokenEffect(consume=True)
            if isinstance(observation, ReadToken) and _starts_by_val(observation, item.cursor):
                return ContinueProductionEffect(frame.evolve(
                    pending_by_val=SyntaxTokenValue.from_read_token(observation),
                    by_val_depth=0,
                ))
            if isinstance(observation, ReadToken):
                return call_item(frame.evolve( phase=ExpressionListPhase.WAIT_ITEM,
                    parenthesized=(observation.kind is TokenKind.DELIMITER
                                   and observation.value == "("),
                ), observation)
            return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))

        if frame.phase is ExpressionListPhase.WAIT_ITEM:
            if frame.by_val_depth == 2 and frame.expression is not None:
                if isinstance(observation, ReadToken) and observation.kind is TokenKind.DELIMITER and observation.value == ")":
                    return ReadTokenEffect(consume=True)
                return append_item(frame, frame.expression)
            if item.last_return is None:
                if isinstance(observation, ReadToken):
                    return call_item(frame, observation)
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                raise ValueError("expression-list item returned through the wrong port")
            value = _syntax_return(item.last_return.value)
            if type(value) is SyntaxAbsent:
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if frame.by_val_depth == 1:
                if isinstance(observation, ReadToken) and observation.kind is TokenKind.DELIMITER and observation.value == ")":
                    return ContinueProductionEffect(frame.evolve(
                        expression=value, by_val_depth=2,
                    ))
                return append_item(frame, value)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"):
                return ContinueProductionEffect(frame.evolve( phase=ExpressionListPhase.WAIT_RANGE_UPPER,
                    lower=value, range_colon=SyntaxTokenValue.from_read_token(observation),
                ))
            return append_item(frame, value)

        if frame.phase is ExpressionListPhase.WAIT_RANGE_UPPER:
            if (frame.range_colon is not None
                    and (item.last_token is None or not _read_matches_syntax_token(
                        item.last_token, frame.range_colon))):
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                        observation, frame.range_colon):
                    return ReadTokenEffect(consume=True)
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("range upper bound returned through the wrong port")
                upper = _syntax_return(item.last_return.value)
                current = frame.evolve(range_upper=upper)
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == ":"):
                    return ContinueProductionEffect(current.evolve(
                        phase=ExpressionListPhase.WAIT_RANGE_STEP,
                        range_step_colon=SyntaxTokenValue.from_read_token(observation),
                    ))
                return append_item(current, SyntaxSequence((
                    current.lower if current.lower is not None else SyntaxAbsent(), upper)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value in (",", ")", "]")):
                return append_item(frame, SyntaxSequence((
                    frame.lower if frame.lower is not None else SyntaxAbsent(), SyntaxAbsent())))
            if isinstance(observation, ReadToken):
                return call_item(frame, observation)
            return append_item(frame, SyntaxSequence((
                frame.lower if frame.lower is not None else SyntaxAbsent(), SyntaxAbsent())))

        if frame.phase is ExpressionListPhase.WAIT_RANGE_STEP:
            if (frame.range_step_colon is not None
                    and (item.last_token is None or not _read_matches_syntax_token(
                        item.last_token, frame.range_step_colon))):
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                        observation, frame.range_step_colon):
                    return ReadTokenEffect(consume=True)
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("range stride returned through the wrong port")
                step = _syntax_return(item.last_return.value)
                return append_item(frame, SyntaxSequence((
                    frame.lower if frame.lower is not None else SyntaxAbsent(), frame.range_upper if frame.range_upper is not None else SyntaxAbsent(), step)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value in (",", ")", "]")):
                return append_item(frame, SyntaxSequence((
                    frame.lower if frame.lower is not None else SyntaxAbsent(), frame.range_upper if frame.range_upper is not None else SyntaxAbsent(),
                    SyntaxAbsent())))
            if isinstance(observation, ReadToken):
                return call_item(frame, observation)
            return append_item(frame, SyntaxSequence((
                frame.lower if frame.lower is not None else SyntaxAbsent(), frame.range_upper if frame.range_upper is not None else SyntaxAbsent(),
                SyntaxAbsent())))

        if frame.phase is ExpressionListPhase.WAIT_CHOICE_SEGMENT:
            if item.last_return is None:
                raise ValueError("expression-list choice segment returned no value")
            if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                raise ValueError("expression-list segment returned through the wrong port")
            segment_value = item.last_return.value
            if type(segment_value) is not SyntaxActualArgumentSequence:
                raise ValueError("expression-list segment returned a non-actual value")
            comma_next = (isinstance(observation, ReadToken)
                          and observation.kind is TokenKind.DELIMITER
                          and observation.value == ",")
            return ContinueProductionEffect(frame.evolve(
                phase=(ExpressionListPhase.SEPARATOR if comma_next
                       else ExpressionListPhase.ENTER),
                items=(*frame.items, *segment_value.items)))

        if frame.phase is ExpressionListPhase.SEPARATOR:
            if (frame.stop_at_return_depth >= 0
                    and _cursor_return_depth(item.cursor) <= frame.stop_at_return_depth):
                return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))
            if isinstance(observation, ReadToken) and observation.kind is TokenKind.DELIMITER \
                    and observation.value == ",":
                return ContinueProductionEffect(frame.evolve( phase=ExpressionListPhase.ENTER, just_comma=True,
                ))
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return ReturnValueEffect(SyntaxActualArgumentSequence(frame.items))

        raise NotImplementedError(f"expression-list phase {frame.phase.value} is not migrated")

    def _step_type_kind(
        self, machine: ProductionMachine, item: MachineWorkItem,
        frame: TypeKindFrame,
    ) -> ProductionEffect:
        observation = item.cursor.peek()
        if frame.phase is TypeKindPhase.ENTER:
            if frame.opening is None and frame.star is None and item.cursor.returns is None:
                inp = item.cursor.current.input
                pos = item.cursor.current.position
                t0 = _peek_raw_at(inp, pos)
                if t0 is not None and type(t0) is not CanonicalTokenChoice:
                    if t0.kind is TokenKind.OPERATOR and t0.value == "*":
                        t1 = _peek_raw_at(inp, pos + 1)
                        if (t1 is not None and type(t1) is not CanonicalTokenChoice
                                and t1.kind is TokenKind.INTEGER_LIT):
                            r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                            r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                            s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                            s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                            return ReturnValueEffect(
                                SelectorProductionResult(
                                    SelectorResultKind.TYPE_KIND,
                                    SyntaxSequence((s0, s1)),
                                    s1,
                                ),
                                cursor=item.cursor.at_position(pos + 2),
                            )
                    elif t0.kind is TokenKind.DELIMITER and t0.value == "(":
                        t1 = _peek_raw_at(inp, pos + 1)
                        if t1 is not None and type(t1) is not CanonicalTokenChoice:
                            t2 = _peek_raw_at(inp, pos + 2)
                            if (t2 is not None and type(t2) is not CanonicalTokenChoice
                                    and t2.kind is TokenKind.DELIMITER and t2.value == ")"
                                    and ((t1.kind is TokenKind.INTEGER_LIT and "_" not in t1.value)
                                         or (t1.kind is TokenKind.IDENTIFIER
                                             and t1.value.casefold() != "kind"
                                             and not t1.value.endswith("_")))):
                                r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                r1 = cast(ReadToken, t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1))
                                r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                if t1.kind is TokenKind.INTEGER_LIT:
                                    k_expr: SyntaxNode = _literal(r1)
                                else:
                                    s1 = SyntaxTokenValue.from_read_token(r1)
                                    k_expr = _node(
                                        SourceSyntaxClass.IDENTIFIER,
                                        (SyntaxField("name", _combined_name((s1,))),),
                                        tokens=(s1,),
                                    )
                                return ReturnValueEffect(
                                    SelectorProductionResult(
                                        SelectorResultKind.TYPE_KIND,
                                        SyntaxSequence((s0, s2)),
                                        k_expr,
                                    ),
                                    cursor=item.cursor.at_position(pos + 3),
                                )
                            if (t1.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                                    and t1.value.casefold() == "kind"
                                    and t2 is not None and type(t2) is not CanonicalTokenChoice
                                    and t2.kind is TokenKind.OPERATOR and t2.value == "="):
                                t3 = _peek_raw_at(inp, pos + 3)
                                t4 = _peek_raw_at(inp, pos + 4)
                                if (t3 is not None and type(t3) is not CanonicalTokenChoice
                                        and t4 is not None and type(t4) is not CanonicalTokenChoice
                                        and t4.kind is TokenKind.DELIMITER and t4.value == ")"
                                        and ((t3.kind is TokenKind.INTEGER_LIT and "_" not in t3.value)
                                             or (t3.kind is TokenKind.IDENTIFIER and not t3.value.endswith("_")))):
                                    r0 = t0 if type(t0) is ReadToken else _peek_at(inp, pos)
                                    r1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos + 1)
                                    r2 = t2 if type(t2) is ReadToken else _peek_at(inp, pos + 2)
                                    r3 = cast(ReadToken, t3 if type(t3) is ReadToken else _peek_at(inp, pos + 3))
                                    r4 = t4 if type(t4) is ReadToken else _peek_at(inp, pos + 4)
                                    s0 = SyntaxTokenValue.from_read_token(cast(ReadToken, r0))
                                    s1 = SyntaxTokenValue.from_read_token(cast(ReadToken, r1))
                                    s2 = SyntaxTokenValue.from_read_token(cast(ReadToken, r2))
                                    s4 = SyntaxTokenValue.from_read_token(cast(ReadToken, r4))
                                    if t3.kind is TokenKind.INTEGER_LIT:
                                        k_expr = _literal(r3)
                                    else:
                                        s3 = SyntaxTokenValue.from_read_token(r3)
                                        k_expr = _node(
                                            SourceSyntaxClass.IDENTIFIER,
                                            (SyntaxField("name", _combined_name((s3,))),),
                                            tokens=(s3,),
                                        )
                                    return ReturnValueEffect(
                                        SelectorProductionResult(
                                            SelectorResultKind.TYPE_KIND,
                                            SyntaxSequence((s0, s1, s2, s4)),
                                            k_expr,
                                        ),
                                        cursor=item.cursor.at_position(pos + 5),
                                    )
            if frame.opening is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.opening)):
                    return ContinueProductionEffect(
                        frame.evolve(phase=TypeKindPhase.WAIT_OPEN))
                return ReadTokenEffect(consume=True)
            if frame.star is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.star)):
                    return ContinueProductionEffect(
                        frame.evolve(phase=TypeKindPhase.WAIT_STAR_VALUE))
                return ReadTokenEffect(consume=True)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( opening=token,
                    syntax_items=(token,)))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "*"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( star=token,
                    syntax_items=(token,)))
            return self._return_type_kind(frame, SyntaxAbsent())

        if frame.phase is TypeKindPhase.WAIT_OPEN:
            if frame.opening is None:
                raise ValueError("type-kind opening delimiter was not consumed")
            if (isinstance(observation, ReadToken)
                    and observation.value.casefold() == "kind"
                    and observation.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS),
                                 None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                if lookahead.value is not True:
                    return self._call_type_kind_selector(machine, item, frame)
                name = SyntaxNameSyntax(SyntaxTokenValue.from_read_token(observation))
                token = name.token
                return ContinueProductionEffect(frame.evolve( phase=TypeKindPhase.WAIT_KEYWORD, keyword=name,
                    syntax_items=(*frame.syntax_items, token)))
            return self._call_type_kind_selector(machine, item, frame)

        if frame.phase is TypeKindPhase.WAIT_KEYWORD:
            if frame.keyword is None:
                raise ValueError("type-kind keyword state has no keyword")
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and _read_matches_syntax_token(observation, frame.keyword.token)):
                return ReadTokenEffect(consume=True)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "="):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( phase=TypeKindPhase.WAIT_EQUALS, equals=token,
                    syntax_items=(*frame.syntax_items, token)))
            return self._return_type_kind(frame, SyntaxAbsent())

        if frame.phase is TypeKindPhase.WAIT_EQUALS:
            if frame.equals is None:
                raise ValueError("type-kind equals state has no source token")
            if (item.last_token is not None and _read_matches_syntax_token(
                    item.last_token, frame.equals)):
                return ContinueProductionEffect(frame.evolve( phase=TypeKindPhase.SELECTOR))
            return ReadTokenEffect(consume=True)

        if frame.phase in (TypeKindPhase.SELECTOR, TypeKindPhase.WAIT_SELECTOR_VALUE):
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                    raise ValueError("type-kind expression returned through the wrong port")
                value = _syntax_return(item.last_return.value)
                return ContinueProductionEffect(frame.evolve( phase=TypeKindPhase.WAIT_CLOSE, expression=value))
            return self._call_type_kind_selector(machine, item, frame)

        if frame.phase is TypeKindPhase.WAIT_CLOSE:
            if frame.closing is not None:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.closing)):
                    return self._return_type_kind(
                        frame, frame.expression if frame.expression is not None
                        else SyntaxAbsent())
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                token = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve( closing=token,
                    syntax_items=(*frame.syntax_items, token)))
            return self._return_type_kind(
                frame.evolve(phase=TypeKindPhase.RETURN),
                frame.expression if frame.expression is not None else SyntaxAbsent())

        if frame.phase is TypeKindPhase.WAIT_STAR_VALUE:
            if type(frame.expression) is SyntaxTokenValue:
                if (item.last_token is not None and _read_matches_syntax_token(
                        item.last_token, frame.expression)):
                    return self._return_type_kind(frame, frame.expression)
                return ReadTokenEffect(consume=True)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.INTEGER_LIT):
                token = SyntaxTokenValue.from_read_token(observation)
                updated = frame.evolve(expression=token,
                                  syntax_items=(*frame.syntax_items, token))
                return ContinueProductionEffect(updated)
            return self._return_type_kind(frame, SyntaxAbsent())

        if frame.phase is TypeKindPhase.RETURN:
            return self._return_type_kind(
                frame, frame.expression if frame.expression is not None else SyntaxAbsent())
        raise NotImplementedError(f"type-kind phase {frame.phase.value} is not migrated")

    @staticmethod
    def _return_type_kind(
        frame: TypeKindFrame, expression: SyntaxBuildValue,
    ) -> ReturnValueEffect:
        return ReturnValueEffect(SelectorProductionResult(
            SelectorResultKind.TYPE_KIND,
            SyntaxSequence(frame.syntax_items),
            expression,
        ))

    @staticmethod
    def _call_type_kind_selector(
        machine: ProductionMachine, item: MachineWorkItem, frame: TypeKindFrame,
    ) -> ProductionEffect:
        observation = item.cursor.peek()
        if isinstance(observation, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if not isinstance(observation, ReadToken):
            return ReturnValueEffect(SelectorProductionResult(
                SelectorResultKind.TYPE_KIND,
                SyntaxSequence(frame.syntax_items), SyntaxAbsent()))
        identity = machine.child_identity(
            item, ProductionID.PARSE_EXPRESSION, CallSiteID.TYPE_KIND_SELECTOR,
            observation)
        child = ExpressionFrame(
            identity, ExpressionPhase.ENTER, False, 0)
        continuation = frame.evolve(phase=TypeKindPhase.SELECTOR)
        return CallProductionEffect(child, identity.return_port, continuation)

    @staticmethod
    def _join_expression_choices(
        machine: ProductionMachine,
        cursor: BranchCursor,
        completed: tuple[MachineWorkItem, ...],
    ) -> tuple[MachineWorkItem, ...]:
        if len(completed) <= 1:
            return completed
        source_choices = _canonical_choices(cursor.current.input)
        for source_choice in source_choices:
            values: dict[object, tuple[GuardID, SyntaxBuildValue]] = {}
            compatible = True
            continuations = []
            for item in completed:
                if type(item.result) is not ExpressionProductionResult:
                    compatible = False
                    break
                normalized = item.cursor._normalized()
                continuation = (normalized.returns.cursor if normalized.returns
                                else normalized.current)
                continuations.append(continuation)
                entries = tuple(path[-1] for path in item.source_paths if path)
                matches = tuple(entry for entry in entries if any(
                    entry.arm_id == arm.arm_id for arm in source_choice.alternatives))
                if len(matches) != 1:
                    compatible = False
                    break
                entry = matches[0]
                expression_result = cast(ExpressionProductionResult, item.result)
                values[entry.arm_id] = (
                    entry.guard, expression_result.expression)
            present_arms = tuple(
                arm for arm in source_choice.alternatives if arm.arm_id in values)
            if (not compatible or not present_arms
                    or len(values) != len(present_arms)
                    or any(values[arm.arm_id][0] != arm.guard
                           for arm in present_arms)
                    or any(machine.guards.satisfiable(machine.guards.and_(
                               source_choice.source_guard, arm.guard)) is not Proof.NO
                           for arm in source_choice.alternatives
                           if arm.arm_id not in values)
                    or len(continuations) != len(completed)
                    or any(value != continuations[0] for value in continuations[1:])
                    or any(item.syntax_writes != completed[0].syntax_writes
                           or item.diagnostics != completed[0].diagnostics
                           for item in completed[1:])):
                continue
            arms = tuple(SyntaxArm(
                source_arm.arm_id,
                source_arm.guard,
                values[source_arm.arm_id][1],
            ) for source_arm in present_arms)
            choice = SyntaxChoice(
                source_choice.continuation_key,
                source_choice.source_guard,
                arms,
            )
            representative = completed[0]
            normalized_cursor = representative.cursor._normalized()
            joined = representative._clone(
                cursor=normalized_cursor,
                active_guard=source_choice.source_guard,
                source_paths=tuple(path for item in completed
                                   for path in item.source_paths),
                last_token=None,
                last_return=None,
                completed=True,
                result=ExpressionProductionResult(choice),
            )
            return (joined,)
        return completed

    def _step_literal(self, item: MachineWorkItem, frame: LiteralFrame) -> ProductionEffect:
        if frame.phase is LiteralPhase.ENTER:
            consumed = item.last_token
            if consumed is not None and item.cursor.peek() != consumed:
                if (consumed.kind is TokenKind.OPERATOR
                        and consumed.value.upper().startswith((".TRUE.", ".FALSE."))):
                    return ReturnValueEffect(_logical_literal(consumed))
                if consumed.kind in (
                        TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
                        TokenKind.STRING_LIT, TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
                        TokenKind.BINARY_LIT, TokenKind.HOLLERITH):
                    return ReturnValueEffect(_literal(consumed))
                return ReturnValueEffect(SyntaxAbsent())

            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            lookahead = next((result for result in item.lookahead_results
                              if result.lookahead is LookaheadID.NEXT_TOKEN_KIND), None)
            if (observation.kind in (TokenKind.IDENTIFIER, TokenKind.INTEGER_LIT)
                    and observation.value.endswith("_")):
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NEXT_TOKEN_KIND)
                if lookahead.value is TokenKind.STRING_LIT:
                    return ContinueProductionEffect(frame.evolve(
                        phase=LiteralPhase.WAIT_PREFIX,
                        prefix=SyntaxTokenValue.from_read_token(observation),
                    ))
                if observation.kind is TokenKind.IDENTIFIER:
                    return ReturnValueEffect(SyntaxAbsent())
            if (observation.kind is TokenKind.OPERATOR
                    and observation.value.upper().startswith((".TRUE.", ".FALSE."))):
                return ReadTokenEffect(consume=True)
            if observation.kind in (
                    TokenKind.INTEGER_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
                    TokenKind.STRING_LIT, TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
                    TokenKind.BINARY_LIT, TokenKind.HOLLERITH):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is LiteralPhase.WAIT_PREFIX:
            if frame.prefix is None:
                raise ValueError("character literal lost its kind prefix")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.prefix)):
                return ContinueProductionEffect(frame.evolve( phase=LiteralPhase.WAIT_CHARACTER))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and _read_matches_syntax_token(observation, frame.prefix)):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is LiteralPhase.WAIT_CHARACTER:
            if frame.prefix is None:
                raise ValueError("character literal lost its kind prefix")
            consumed = item.last_token
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.STRING_LIT):
                return ReturnValueEffect(_character_prefix_literal(frame.prefix, consumed))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.STRING_LIT):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        raise NotImplementedError(f"literal phase {frame.phase.value} is not migrated")

    def _step_expression(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ExpressionFrame,
    ) -> ProductionEffect:
        def finish_member_range(
            current: ExpressionFrame,
            upper: SyntaxBuildValue,
            step: SyntaxBuildValue | None = None,
        ) -> ContinueProductionEffect:
            lower = current.member_range_lower
            if lower is None:
                raise ValueError("member section subscript lost its lower bound")
            bounds = (lower, upper) if step is None else (lower, upper, step)
            return ContinueProductionEffect(current.evolve(
                phase=ExpressionPhase.WAIT_MEMBER_SEPARATOR,
                member_indices=current.member_indices + (SyntaxSequence(bounds),),
                member_range_lower=None,
                member_range_upper=None,
                member_range_colon=None,
                member_range_step_colon=None,
            ))

        if frame.phase is ExpressionPhase.ENTER:
            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation is None:
                return self._return_expression(frame, SyntaxAbsent())
            atom = _try_read_simple_atom(item.cursor)
            if atom is None:
                return self._call_primary(machine, item, frame, observation)
            left, cur = atom
            while True:
                nxt = cur.peek()
                if nxt is None:
                    return self._return_expression(frame, left, cursor=cur)
                if isinstance(nxt, CanonicalTokenChoice):
                    return ContinueProductionEffect(
                        frame.evolve(phase=ExpressionPhase.OPERATOR, left=left),
                        cursor=cur,
                    )
                if nxt.kind is TokenKind.DELIMITER and nxt.value in ("%", ".", "("):
                    return ContinueProductionEffect(
                        frame.evolve(phase=ExpressionPhase.OPERATOR, left=left),
                        cursor=cur,
                    )
                if nxt.kind is not TokenKind.OPERATOR:
                    return self._return_expression(frame, left, cursor=cur)
                op = nxt.value.upper()
                prec = _precedence(op)
                if (prec < frame.min_precedence or prec == 0
                        or (frame.stop_at_logical and op in _LOGICAL_OPERATORS)):
                    return self._return_expression(frame, left, cursor=cur)
                _, after_op = cur.advance()
                rhs_atom = _try_read_simple_atom(after_op)
                op_tok = SyntaxTokenValue.from_read_token(nxt)
                if rhs_atom is None:
                    return ContinueProductionEffect(
                        frame.evolve(
                            phase=ExpressionPhase.WAIT_RHS,
                            left=left,
                            operator=op_tok,
                            right_min_precedence=prec if op == "**" else prec + 1,
                            right_stops_at_comparison=op in _COMPARISON_OPERATORS,
                        ),
                        cursor=after_op,
                    )
                rhs, after_rhs = rhs_atom
                la = after_rhs.peek()
                can_fold = False
                if la is None:
                    can_fold = True
                elif not isinstance(la, CanonicalTokenChoice) and not (
                        la.kind is TokenKind.DELIMITER and la.value in ("%", ".", "(")):
                    if la.kind is not TokenKind.OPERATOR:
                        can_fold = True
                    else:
                        la_op = la.value.upper()
                        la_prec = _precedence(la_op)
                        if (la_prec <= prec
                                and (op != "**" or la_prec < prec)
                                and not (op in _COMPARISON_OPERATORS
                                         and la_op in _COMPARISON_OPERATORS)):
                            can_fold = True
                if can_fold:
                    left = _node(
                        SourceSyntaxClass.BINARYOP,
                        (SyntaxField("op", SyntaxScalar(op)),
                         SyntaxField("left", left),
                         SyntaxField("right", rhs)),
                        left, rhs, tokens=(op_tok,),
                    )
                    cur = after_rhs
                    continue
                return ContinueProductionEffect(
                    frame.evolve(
                        phase=ExpressionPhase.WAIT_RHS,
                        left=left,
                        operator=op_tok,
                        right_min_precedence=prec if op == "**" else prec + 1,
                        right_stops_at_comparison=op in _COMPARISON_OPERATORS,
                    ),
                    cursor=after_op,
                )

        if frame.phase is ExpressionPhase.WAIT_PRIMARY:
            if item.last_return is None:
                raise ValueError("expression primary return port is missing")
            if item.last_return.return_port is not ReturnPortID.EXPRESSION_PRIMARY:
                raise ValueError("expression resumed through the wrong primary port")
            if type(item.last_return.value) is SyntaxAbsent:
                return self._return_expression(frame, item.last_return.value)
            continuation = frame.evolve( phase=ExpressionPhase.OPERATOR,
                left=_syntax_return(item.last_return.value))
            return ContinueProductionEffect(continuation)

        if frame.phase is ExpressionPhase.OPERATOR:
            token = item.last_token
            if token is not None and item.cursor.peek() != token:
                if (token.kind is TokenKind.DELIMITER
                        and token.value in ("%", ".")):
                    return ContinueProductionEffect(frame.evolve(
                        phase=ExpressionPhase.WAIT_MEMBER,
                        suffix=SyntaxTokenValue.from_read_token(token),
                    ))
                op = token.value.upper()
                precedence = _precedence(op)
                if precedence == 0:
                    return self._return_expression(
                        frame, frame.left if frame.left is not None else SyntaxAbsent())
                continuation = frame.evolve(
                    phase=ExpressionPhase.WAIT_RHS,
                    operator=SyntaxTokenValue.from_read_token(token),
                    right_min_precedence=precedence if op == "**" else precedence + 1,
                    right_stops_at_comparison=op in _COMPARISON_OPERATORS,
                )
                return ContinueProductionEffect(continuation)

            observation = item.cursor.peek()
            if observation is None:
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind is TokenKind.DELIMITER and observation.value in ("%", "."):
                _, after_delim = item.cursor.advance()
                return ContinueProductionEffect(
                    frame.evolve(
                        phase=ExpressionPhase.WAIT_MEMBER,
                        suffix=SyntaxTokenValue.from_read_token(observation),
                    ),
                    cursor=after_delim,
                )
            if (observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_SUBSTRING,
                    substring_phase=SubstringPhase.OPEN,
                    substring_open=SyntaxTokenValue.from_read_token(observation),
                ))
            if observation.kind is not TokenKind.OPERATOR:
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            op = observation.value.upper()
            precedence = _precedence(op)
            if precedence < frame.min_precedence or precedence == 0:
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            if frame.stop_at_logical and op in _LOGICAL_OPERATORS:
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            _, after_op = item.cursor.advance()
            return ContinueProductionEffect(
                frame.evolve(
                    phase=ExpressionPhase.WAIT_RHS,
                    operator=SyntaxTokenValue.from_read_token(observation),
                    right_min_precedence=precedence if op == "**" else precedence + 1,
                    right_stops_at_comparison=op in _COMPARISON_OPERATORS,
                ),
                cursor=after_op,
            )

        if frame.phase is ExpressionPhase.WAIT_MEMBER:
            if frame.left is None or frame.suffix is None:
                raise ValueError("member suffix continuation is incomplete")
            if frame.member_name is not None:
                if (item.last_token is None
                        or not _read_matches_syntax_token(
                            item.last_token, frame.member_name)):
                    observation = item.cursor.peek()
                    if (isinstance(observation, ReadToken)
                            and _read_matches_syntax_token(
                                observation, frame.member_name)):
                        return ReadTokenEffect(consume=True)
                    return self._return_expression(frame, frame.left)
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == "("):
                    opening = SyntaxTokenValue.from_read_token(observation)
                    return ContinueProductionEffect(frame.evolve(
                        phase=ExpressionPhase.WAIT_MEMBER_ARGUMENT,
                        member_open=opening,
                        member_punctuation=(opening,),
                    ))
                member = _member_access(frame.left, frame.suffix, frame.member_name)
                return ContinueProductionEffect(frame.evolve( phase=ExpressionPhase.OPERATOR, left=member,
                    suffix=None, member_name=None,
                ))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                continuation = frame.evolve(
                    member_name=SyntaxTokenValue.from_read_token(observation),
                )
                return ContinueProductionEffect(continuation)
            return self._return_expression(frame, frame.left)

        if frame.phase is ExpressionPhase.WAIT_MEMBER_ARGUMENT:
            if frame.left is None or frame.member_name is None or frame.member_open is None:
                raise ValueError("member argument list lost its target or delimiters")
            observation = item.cursor.peek()
            if not frame.member_punctuation:
                raise ValueError("member argument list lost its current delimiter")
            if (item.last_token is None
                    or not _read_matches_syntax_token(
                        item.last_token, frame.member_punctuation[-1])):
                if (isinstance(observation, ReadToken)
                        and _read_matches_syntax_token(
                            observation, frame.member_punctuation[-1])):
                    return ReadTokenEffect(consume=True)
            if observation is None:
                return self._return_expression(frame, frame.left)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind is TokenKind.DELIMITER and observation.value == ")":
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_CLOSE,
                    member_close=SyntaxTokenValue.from_read_token(observation),
                    member_punctuation=frame.member_punctuation + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            if (observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"):
                colon = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_RANGE_UPPER,
                    member_range_lower=SyntaxAbsent(),
                    member_range_colon=colon,
                    member_punctuation=frame.member_punctuation + (colon,),
                ))
            if observation.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NAME_FOLLOWED_BY_EQUALS), None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                if lookahead.value is True:
                    return ContinueProductionEffect(frame.evolve(
                        phase=ExpressionPhase.WAIT_MEMBER_KEYWORD_EQUALS,
                        member_pending_keyword=SyntaxNameSyntax(
                            SyntaxTokenValue.from_read_token(observation)),
                    ))
            return _call_expression(
                machine, item, frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_EXPRESSION,
                    member_pending_keyword=SyntaxAbsent(),
                    member_parenthesized=(observation.kind is TokenKind.DELIMITER
                                          and observation.value == "("),
                ),
                observation, CallSiteID.EXPRESSION_MEMBER, False, 0,
            )

        if frame.phase is ExpressionPhase.WAIT_MEMBER_KEYWORD_EQUALS:
            if not isinstance(frame.member_pending_keyword, SyntaxNameSyntax):
                raise ValueError("member keyword association lost its name")
            keyword = frame.member_pending_keyword.token
            if item.last_token is None or not _read_matches_syntax_token(item.last_token, keyword):
                observation = item.cursor.peek()
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(observation, keyword):
                    return ReadTokenEffect(consume=True)
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "="):
                equals = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_EXPRESSION,
                    member_punctuation=frame.member_punctuation + (keyword, equals),
                    member_parenthesized=False,
                    member_equal_pending=True,
                ))
            return self._return_expression(
                frame, frame.left if frame.left is not None else SyntaxAbsent())

        if frame.phase is ExpressionPhase.WAIT_MEMBER_EXPRESSION:
            if frame.member_equal_pending:
                expected_equal = frame.member_punctuation[-1]
                if (item.last_token is None
                        or not _read_matches_syntax_token(item.last_token, expected_equal)):
                    observation = item.cursor.peek()
                    if (isinstance(observation, ReadToken)
                            and _read_matches_syntax_token(observation, expected_equal)):
                        return ReadTokenEffect(consume=True)
                    return self._return_expression(
                        frame, frame.left if frame.left is not None else SyntaxAbsent())
                frame = frame.evolve(member_equal_pending=False)
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.MEMBER_SUFFIX:
                    raise ValueError("member argument returned through the wrong port")
                value = _syntax_return(item.last_return.value)
                keyword_arg = frame.member_pending_keyword
                actual = ActualArgumentProductionResult(
                    value, keyword_arg if keyword_arg is not None else SyntaxAbsent(),
                    frame.member_parenthesized,
                )
                if isinstance(keyword_arg, SyntaxNameSyntax):
                    arguments = frame.member_arguments + (actual,)
                    indices = frame.member_indices
                else:
                    arguments = frame.member_arguments
                    indices = frame.member_indices + (value,)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_SEPARATOR,
                    member_arguments=arguments,
                    member_indices=indices,
                    member_pending_keyword=None,
                    member_parenthesized=False,
                ))
            observation = item.cursor.peek()
            if observation is None or isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_MEMBER, False, 0,
            )

        if frame.phase is ExpressionPhase.WAIT_MEMBER_SEPARATOR:
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"):
                if not frame.member_indices:
                    raise ValueError("member section subscript has no lower expression")
                colon = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_RANGE_UPPER,
                    member_indices=frame.member_indices[:-1],
                    member_range_lower=frame.member_indices[-1],
                    member_range_colon=colon,
                    member_punctuation=frame.member_punctuation + (colon,),
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                comma = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_ARGUMENT,
                    member_punctuation=frame.member_punctuation + (comma,),
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_CLOSE,
                    member_close=SyntaxTokenValue.from_read_token(observation),
                    member_punctuation=frame.member_punctuation + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            return self._return_expression(
                frame, frame.left if frame.left is not None else SyntaxAbsent())

        if frame.phase is ExpressionPhase.WAIT_MEMBER_RANGE_UPPER:
            range_colon = frame.member_range_colon
            if range_colon is None:
                raise ValueError("member section subscript lost its colon")
            if (item.last_token is None
                    or not _read_matches_syntax_token(item.last_token, range_colon)):
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and _read_matches_syntax_token(observation, range_colon)):
                    return ReadTokenEffect(consume=True)
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.MEMBER_SUFFIX:
                    raise ValueError("member section upper bound returned through the wrong port")
                upper = _syntax_return(item.last_return.value)
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == ":"):
                    step_colon = SyntaxTokenValue.from_read_token(observation)
                    return ContinueProductionEffect(frame.evolve(
                        phase=ExpressionPhase.WAIT_MEMBER_RANGE_STEP,
                        member_range_upper=upper,
                        member_range_step_colon=step_colon,
                        member_punctuation=frame.member_punctuation + (step_colon,),
                    ))
                return finish_member_range(frame, upper)
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value in (",", ")")):
                return finish_member_range(frame, SyntaxAbsent())
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"):
                step_colon = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=ExpressionPhase.WAIT_MEMBER_RANGE_STEP,
                    member_range_upper=SyntaxAbsent(),
                    member_range_step_colon=step_colon,
                    member_punctuation=frame.member_punctuation + (step_colon,),
                ))
            if observation is None or isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_MEMBER, False, 0,
            )

        if frame.phase is ExpressionPhase.WAIT_MEMBER_RANGE_STEP:
            member_stride_colon = frame.member_range_step_colon
            range_upper = frame.member_range_upper
            if member_stride_colon is None or range_upper is None:
                raise ValueError("member section stride lost its range")
            if (item.last_token is None
                    or not _read_matches_syntax_token(item.last_token, member_stride_colon)):
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and _read_matches_syntax_token(observation, member_stride_colon)):
                    return ReadTokenEffect(consume=True)
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.MEMBER_SUFFIX:
                    raise ValueError("member section stride returned through the wrong port")
                return finish_member_range(
                    frame, range_upper, _syntax_return(item.last_return.value))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value in (",", ")")):
                return finish_member_range(frame, range_upper, SyntaxAbsent())
            if observation is None or isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_MEMBER, False, 0,
            )

        if frame.phase is ExpressionPhase.WAIT_MEMBER_CLOSE:
            if (frame.left is None or frame.suffix is None or frame.member_name is None
                    or frame.member_close is None):
                raise ValueError("member suffix close lost its source fields")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.member_close)):
                keyword_args = (SyntaxActualArgumentSequence(frame.member_arguments)
                                if frame.member_arguments else SyntaxAbsent())
                node = _node(
                    SourceSyntaxClass.MEMBERARRAYREF,
                    (SyntaxField("target", frame.left),
                     SyntaxField("member", SyntaxNameSyntax(frame.member_name)),
                     SyntaxField("indices", SyntaxSequence(frame.member_indices)),
                     SyntaxField("keyword_args", keyword_args)),
                    frame.left, *frame.member_indices,
                    *(actual.expression for actual in frame.member_arguments),
                    tokens=(frame.suffix, frame.member_name, *frame.member_punctuation),
                )
                return ContinueProductionEffect(frame.evolve( phase=ExpressionPhase.OPERATOR, left=node,
                    suffix=None, member_name=None, member_open=None, member_close=None,
                    member_punctuation=(), member_pending_keyword=None,
                    member_arguments=(), member_indices=(),
                    member_range_lower=None, member_range_upper=None,
                    member_range_colon=None, member_range_step_colon=None,
                ))
            return ReadTokenEffect(consume=True)

        if frame.phase is ExpressionPhase.WAIT_SUBSTRING:
            if frame.left is None or frame.substring_phase is None:
                raise ValueError("substring suffix continuation is incomplete")
            if frame.substring_phase is SubstringPhase.OPEN:
                if frame.substring_open is None:
                    raise ValueError("substring suffix lost its opening delimiter")
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, frame.substring_open)):
                    return ContinueProductionEffect(frame.evolve( substring_phase=SubstringPhase.START))
                return ReadTokenEffect(consume=True)

            if frame.substring_phase is SubstringPhase.START:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.SUBSTRING_SUFFIX:
                        raise ValueError("substring start returned through the wrong port")
                    return ContinueProductionEffect(frame.evolve( substring_start=_syntax_return(item.last_return.value),
                        substring_phase=SubstringPhase.COLON,
                    ))
                observation = item.cursor.peek()
                if observation is None:
                    return ReturnValueEffect(SyntaxAbsent())
                if isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                if observation.kind is TokenKind.DELIMITER and observation.value == ":":
                    return ContinueProductionEffect(frame.evolve( substring_start=SyntaxAbsent(),
                        substring_phase=SubstringPhase.COLON,
                    ))
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.EXPRESSION_SUBSTRING, False, 0,
                )

            if frame.substring_phase is SubstringPhase.COLON:
                if frame.substring_colon is None:
                    observation = item.cursor.peek()
                    if (isinstance(observation, ReadToken)
                            and observation.kind is TokenKind.DELIMITER
                            and observation.value == ":"):
                        return ContinueProductionEffect(frame.evolve(
                            substring_colon=SyntaxTokenValue.from_read_token(observation),
                        ))
                    return ReturnValueEffect(SyntaxAbsent())
                if (item.last_token is not None
                        and _read_matches_syntax_token(
                            item.last_token, frame.substring_colon)):
                    return ContinueProductionEffect(frame.evolve( substring_phase=SubstringPhase.END))
                return ReadTokenEffect(consume=True)

            if frame.substring_phase is SubstringPhase.END:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.SUBSTRING_SUFFIX:
                        raise ValueError("substring end returned through the wrong port")
                    return ContinueProductionEffect(frame.evolve( substring_end=_syntax_return(item.last_return.value),
                        substring_phase=SubstringPhase.CLOSE,
                    ))
                observation = item.cursor.peek()
                if observation is None:
                    return ReturnValueEffect(SyntaxAbsent())
                if isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                if observation.kind is TokenKind.DELIMITER and observation.value == ")":
                    return ContinueProductionEffect(frame.evolve( substring_end=SyntaxAbsent(),
                        substring_phase=SubstringPhase.CLOSE,
                        substring_close=SyntaxTokenValue.from_read_token(observation),
                    ))
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.EXPRESSION_SUBSTRING, False, 0,
                )

            if frame.substring_phase is SubstringPhase.CLOSE:
                if frame.substring_close is None:
                    observation = item.cursor.peek()
                    if (isinstance(observation, ReadToken)
                            and observation.kind is TokenKind.DELIMITER
                            and observation.value == ")"):
                        return ContinueProductionEffect(frame.evolve(
                            substring_close=SyntaxTokenValue.from_read_token(observation),
                        ))
                    return ReturnValueEffect(SyntaxAbsent())
                if (item.last_token is not None
                        and _read_matches_syntax_token(
                            item.last_token, frame.substring_close)):
                    if frame.substring_open is None or frame.substring_colon is None:
                        raise ValueError("substring node lost its source punctuation")
                    start = (frame.substring_start if frame.substring_start is not None
                             else SyntaxAbsent())
                    end = (frame.substring_end if frame.substring_end is not None
                           else SyntaxAbsent())
                    node = _node(
                        SourceSyntaxClass.SUBSTRINGREF,
                        (SyntaxField("target", frame.left),
                         SyntaxField("start", start),
                         SyntaxField("end", end)),
                        frame.left, start, end,
                        tokens=(frame.substring_open, frame.substring_colon,
                                frame.substring_close),
                    )
                    return ContinueProductionEffect(frame.evolve(
                        phase=ExpressionPhase.OPERATOR,
                        left=node,
                        substring_phase=None,
                        substring_open=None,
                        substring_colon=None,
                        substring_close=None,
                        substring_start=None,
                        substring_end=None,
                    ))
                return ReadTokenEffect(consume=True)

        if frame.phase is ExpressionPhase.WAIT_RHS:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.EXPRESSION_RHS:
                    raise ValueError("expression resumed through the wrong RHS port")
                if frame.left is None or frame.operator is None:
                    raise ValueError("binary expression continuation is incomplete")
                right = _syntax_return(item.last_return.value)
                node = _node(
                    SourceSyntaxClass.BINARYOP,
                    (SyntaxField("op", SyntaxScalar(frame.operator.value.upper())),
                     SyntaxField("left", frame.left),
                     SyntaxField("right", right)),
                    frame.left, right, tokens=(frame.operator,),
                )
                return ContinueProductionEffect(frame.evolve( phase=ExpressionPhase.OPERATOR,
                    left=node, operator=None, right_min_precedence=0,
                    right_stops_at_comparison=False,
                ))
            observation = item.cursor.peek()
            if observation is None:
                return self._return_expression(
                    frame, frame.left if frame.left is not None else SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_RHS,
                frame.right_stops_at_comparison,
                frame.right_min_precedence,
            )

        if frame.phase is ExpressionPhase.RETURN:
            return self._return_expression(
                frame, frame.left if frame.left is not None else SyntaxAbsent())
        raise NotImplementedError(f"expression phase {frame.phase.value} is not migrated")

    def _step_primary(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: PrimaryFrame,
    ) -> ProductionEffect:
        if frame.phase is PrimaryPhase.ENTER:
            consumed = item.last_token
            if consumed is not None and item.cursor.peek() != consumed:
                return self._primary_from_token(machine, item, frame, consumed)
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind in _PLAIN_LITERAL_KINDS:
                if (observation.kind is TokenKind.INTEGER_LIT
                        and observation.value.endswith("_")):
                    return _call_literal(machine, item, frame, observation)
                return ReadTokenEffect(consume=True)
            if (observation.kind is TokenKind.OPERATOR
                    and observation.value.upper().startswith((".TRUE.", ".FALSE."))):
                return ReadTokenEffect(consume=True)
            if (observation.kind is TokenKind.IDENTIFIER
                    and observation.value.endswith("_")):
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.NEXT_TOKEN_KIND), None)
                if not frame.literal_prefix_checked and lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.NEXT_TOKEN_KIND)
                if lookahead is not None and lookahead.value is TokenKind.STRING_LIT:
                    return _call_literal(machine, item, frame, observation)
                if not frame.literal_prefix_checked:
                    return ContinueProductionEffect(frame.evolve( literal_prefix_checked=True))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_LITERAL:
            if item.last_return is None:
                raise ValueError("literal child returned no typed result")
            if item.last_return.return_port is not ReturnPortID.EXPRESSION_PRIMARY:
                raise ValueError("literal child returned through the wrong primary port")
            return ReturnValueEffect(_syntax_return(item.last_return.value))

        if frame.phase is PrimaryPhase.WAIT_PAREN_EXPRESSION:
            if frame.expression is None:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.PAREN_EXPRESSION:
                        raise ValueError("parenthesized expression returned on the wrong port")
                    return ContinueProductionEffect(frame.evolve( expression=_syntax_return(item.last_return.value)))
                observation = item.cursor.peek()
                if observation is None:
                    return ReturnValueEffect(SyntaxAbsent())
                # Delegate a leading source choice to the expression production:
                # the branch belongs to the parenthesized content, so its child
                # frame is anchored at the choice position and stays shared
                # across sibling arms instead of being duplicated per arm token.
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.PRIMARY_PAREN_CONTENT,
                    frame.stop_at_logical, 0,
                )
            consumed = item.last_token
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.DELIMITER
                    and consumed.value == ")"):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.RETURN,
                    expression=_parenthesized(
                        frame.expression, frame.introducer, frame.closing)))
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.DELIMITER
                    and consumed.value == ","):
                if _inside_array_constructor_item(machine, item):
                    return ContinueProductionEffect(frame.evolve(
                        phase=PrimaryPhase.WAIT_IMPLIED_DO_CONTROL,
                        separator=SyntaxTokenValue.from_read_token(consumed),
                        implied_do_tokens=(SyntaxTokenValue.from_read_token(consumed),),
                        implied_do_separator_consumed=False,
                        implied_do_body=(frame.expression if frame.expression is not None
                                         else SyntaxAbsent(),),
                    ))
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_COMPLEX_IMAGINARY))
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(frame.expression)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind is TokenKind.DELIMITER and observation.value == ")":
                if frame.closing is None:
                    return ContinueProductionEffect(frame.evolve( closing=SyntaxTokenValue.from_read_token(observation)))
                return ReadTokenEffect(consume=True)
            if observation.kind is TokenKind.DELIMITER and observation.value == ",":
                if _inside_array_constructor_item(machine, item):
                    return ContinueProductionEffect(frame.evolve(
                        phase=PrimaryPhase.WAIT_IMPLIED_DO_CONTROL,
                        separator=SyntaxTokenValue.from_read_token(observation),
                        implied_do_tokens=(SyntaxTokenValue.from_read_token(observation),),
                        implied_do_separator_consumed=False,
                        implied_do_body=(frame.expression if frame.expression is not None
                                         else SyntaxAbsent(),),
                    ))
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_COMPLEX_IMAGINARY,
                    separator=SyntaxTokenValue.from_read_token(observation),
                ))
            return ReturnValueEffect(frame.expression)

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_CONTROL:
            if frame.separator is None:
                raise ValueError("implied-do parser lost its control separator")
            if not frame.implied_do_separator_consumed:
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, frame.separator)):
                    return ContinueProductionEffect(frame.evolve( implied_do_separator_consumed=True))
                observation = item.cursor.peek()
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                        observation, frame.separator):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxAbsent())
            lookahead = next((result for result in item.lookahead_results
                              if result.lookahead is LookaheadID.IMPLIED_DO_CONTROL), None)
            if lookahead is None:
                return ScanLookaheadEffect(LookaheadID.IMPLIED_DO_CONTROL)
            if lookahead.value is not True:
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_BODY_ITEM,
                    separator=None,
                    implied_do_separator_consumed=False,
                ))
            observation = item.cursor.peek()
            if (not isinstance(observation, ReadToken)
                    or observation.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                return ReturnValueEffect(SyntaxAbsent())
            return ContinueProductionEffect(frame.evolve(
                phase=PrimaryPhase.WAIT_IMPLIED_DO_EQUALS,
                implied_do_var=SyntaxNameSyntax(
                    SyntaxTokenValue.from_read_token(observation)),
                separator=None,
                implied_do_separator_consumed=False,
            ))

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_BODY_ITEM:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("implied-do body item returned through the wrong port")
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_BODY_SEPARATOR,
                    implied_do_body=frame.implied_do_body + (
                        _syntax_return(item.last_return.value),),
                ))
            observation = item.cursor.peek()
            if observation is None or isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.IMPLIED_DO_BODY_ITEM, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_BODY_SEPARATOR:
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                comma = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_CONTROL,
                    separator=comma,
                    implied_do_tokens=frame.implied_do_tokens + (comma,),
                    implied_do_separator_consumed=False,
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"
                    and len(frame.implied_do_body) == 2):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_COMPLEX_CLOSE,
                    closing=SyntaxTokenValue.from_read_token(observation),
                ))
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_COMPLEX_CLOSE:
            if frame.closing is None or frame.introducer is None or not frame.implied_do_tokens:
                raise ValueError("complex list fallback lost its source delimiters")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.closing)):
                return ReturnValueEffect(_complex_literal(
                    frame.implied_do_body[0], frame.implied_do_body[1],
                    frame.introducer, frame.implied_do_tokens[0], frame.closing,
                ))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_EQUALS:
            if frame.implied_do_var is None:
                raise ValueError("implied-do control lost its variable name")
            name = frame.implied_do_var.token
            consumed = item.last_token
            if consumed is None or not _read_matches_syntax_token(consumed, name):
                observation = item.cursor.peek()
                if isinstance(observation, ReadToken) and _read_matches_syntax_token(observation, name):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxAbsent())
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "="):
                equals = SyntaxTokenValue.from_read_token(observation)
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_START,
                    implied_do_tokens=frame.implied_do_tokens + (equals,),
                    implied_do_equals_pending=True,
                ))
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_START:
            if frame.implied_do_equals_pending:
                expected_equals = frame.implied_do_tokens[-1]
                if (item.last_token is None
                        or not _read_matches_syntax_token(item.last_token, expected_equals)):
                    observation = item.cursor.peek()
                    if (isinstance(observation, ReadToken)
                            and _read_matches_syntax_token(observation, expected_equals)):
                        return ReadTokenEffect(consume=True)
                    return ReturnValueEffect(SyntaxAbsent())
                return ContinueProductionEffect(frame.evolve( implied_do_equals_pending=False))
            if frame.implied_do_start is None:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                        raise ValueError("implied-do start returned through the wrong port")
                    return ContinueProductionEffect(frame.evolve( implied_do_start=_syntax_return(item.last_return.value),
                        phase=PrimaryPhase.WAIT_IMPLIED_DO_START_SEPARATOR,
                    ))
                observation = item.cursor.peek()
                if observation is None or isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.IMPLIED_DO_CONTROL, False, 0,
                )

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_START_SEPARATOR:
            if frame.implied_do_start is None:
                raise ValueError("implied-do start separator lacks a start value")
            if frame.separator is None:
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == ","):
                    return ContinueProductionEffect(frame.evolve(
                        separator=SyntaxTokenValue.from_read_token(observation),
                        implied_do_tokens=frame.implied_do_tokens + (
                            SyntaxTokenValue.from_read_token(observation),),
                    ))
                return ReturnValueEffect(SyntaxAbsent())
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.separator)):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_IMPLIED_DO_END,
                ))
            observation = item.cursor.peek()
            if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                    observation, frame.separator):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_END:
            if frame.implied_do_end is None:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                        raise ValueError("implied-do end returned through the wrong port")
                    return ContinueProductionEffect(frame.evolve( implied_do_end=_syntax_return(item.last_return.value),
                    ))
                observation = item.cursor.peek()
                if observation is None or isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.IMPLIED_DO_CONTROL, False, 0,
                )
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_STEP,
                    separator=SyntaxTokenValue.from_read_token(observation),
                    implied_do_step_started=False,
                    implied_do_separator_consumed=False,
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_CLOSE,
                    closing=SyntaxTokenValue.from_read_token(observation),
                ))
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_STEP:
            if not frame.implied_do_step_started:
                if frame.separator is None:
                    raise ValueError("implied-do step lost its separator")
                if not frame.implied_do_separator_consumed:
                    if (item.last_token is not None
                            and _read_matches_syntax_token(item.last_token, frame.separator)):
                        return ContinueProductionEffect(frame.evolve( implied_do_separator_consumed=True))
                    observation = item.cursor.peek()
                    if isinstance(observation, ReadToken) and _read_matches_syntax_token(
                            observation, frame.separator):
                        return ReadTokenEffect(consume=True)
                    return ReturnValueEffect(SyntaxAbsent())
                return ContinueProductionEffect(frame.evolve(
                    implied_do_step_started=True,
                    implied_do_tokens=frame.implied_do_tokens + (frame.separator,),
                ))
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                    raise ValueError("implied-do step returned through the wrong port")
                return ContinueProductionEffect(frame.evolve(
                    implied_do_step=_syntax_return(item.last_return.value),
                    phase=PrimaryPhase.WAIT_IMPLIED_DO_CLOSE,
                ))
            observation = item.cursor.peek()
            if observation is None or isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.IMPLIED_DO_CONTROL, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_IMPLIED_DO_CLOSE:
            if frame.introducer is None or frame.implied_do_var is None \
                    or frame.implied_do_start is None or frame.implied_do_end is None:
                raise ValueError("implied-do close lost its control syntax")
            if frame.closing is None:
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == ")"):
                    return ContinueProductionEffect(frame.evolve( closing=SyntaxTokenValue.from_read_token(observation)))
                return ReturnValueEffect(SyntaxAbsent())
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.closing)):
                step = frame.implied_do_step if frame.implied_do_step is not None else SyntaxAbsent()
                return ReturnValueEffect(_node(
                    SourceSyntaxClass.IMPLIEDDO,
                    (SyntaxField("body", frame.implied_do_body[0]
                                 if len(frame.implied_do_body) == 1
                                 else SyntaxSequence(frame.implied_do_body)),
                     SyntaxField("var", frame.implied_do_var),
                     SyntaxField("start", frame.implied_do_start),
                     SyntaxField("end", frame.implied_do_end),
                     SyntaxField("step", step)),
                    *(frame.implied_do_body),
                    frame.implied_do_start,
                    frame.implied_do_end, step,
                    tokens=(frame.introducer, frame.implied_do_var.token,
                            *frame.implied_do_tokens, frame.closing),
                ))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_COMPLEX_IMAGINARY:
            if frame.separator is None:
                raise ValueError("complex primary lost its comma token")
            consumed = item.last_token
            if (consumed is None or item.cursor.peek() == consumed):
                observation = item.cursor.peek()
                if isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                if (type(observation) is ReadToken
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == ","):
                    return ReadTokenEffect(consume=True)
            if frame.imaginary is None:
                if item.last_return is not None:
                    if item.last_return.return_port is not ReturnPortID.COMPLEX_IMAGINARY:
                        raise ValueError("complex imaginary expression returned on wrong port")
                    return ContinueProductionEffect(frame.evolve( imaginary=_syntax_return(item.last_return.value)))
                observation = item.cursor.peek()
                if observation is None:
                    return ReturnValueEffect(SyntaxAbsent())
                if isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.PRIMARY_COMPLEX_IMAGINARY,
                    frame.stop_at_logical, 0,
                )
            consumed = item.last_token
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.DELIMITER
                    and consumed.value == ")"):
                if frame.expression is None:
                    raise ValueError("complex primary lost its real expression")
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.RETURN,
                    expression=_complex_literal(
                        frame.expression, frame.imaginary,
                        frame.introducer, frame.separator, frame.closing),
                ))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                if frame.closing is None:
                    return ContinueProductionEffect(frame.evolve( closing=SyntaxTokenValue.from_read_token(observation)))
                return ReadTokenEffect(consume=True)
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_PRIMARY_NAME:
            if not frame.name_parts:
                raise ValueError("primary name continuation has no lexical parts")
            if frame.name_consumed < len(frame.name_parts):
                expected = frame.name_parts[frame.name_consumed]
                if (item.last_token is not None
                        and _read_matches_syntax_token(item.last_token, expected)):
                    return ContinueProductionEffect(frame.evolve( name_consumed=frame.name_consumed + 1))
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and _read_matches_syntax_token(observation, expected)):
                    return ReadTokenEffect(consume=True)
                return ReturnValueEffect(SyntaxAbsent())

            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind in (
                        TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT)):
                return ContinueProductionEffect(frame.evolve(
                    name_parts=frame.name_parts + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            primary_name = _combined_name(frame.name_parts)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == "("):
                _, after_open = item.cursor.advance()
                return ContinueProductionEffect(
                    frame.evolve(
                        phase=PrimaryPhase.WAIT_CALL_ARGUMENT,
                        call_name=primary_name,
                        call_open=SyntaxTokenValue.from_read_token(observation),
                        call_parenthesized=False,
                        call_parenthesized_checked=False,
                    ),
                    cursor=after_open,
                )
            return ReturnValueEffect(_node(
                SourceSyntaxClass.IDENTIFIER,
                (SyntaxField("name", primary_name),),
                tokens=frame.name_parts,
            ))

        if frame.phase is PrimaryPhase.WAIT_ARRAY_VALUE:
            if not frame.array_constructor or frame.array_close_spelling is None:
                raise ValueError("array constructor lost its delimiter contract")
            if not frame.array_type_checked:
                lookahead = next((result for result in item.lookahead_results
                                  if result.lookahead is LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC), None)
                if lookahead is None:
                    return ScanLookaheadEffect(LookaheadID.ARRAY_CONSTRUCTOR_TYPE_SPEC)
                if lookahead.value is True:
                    return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_ARRAY_TYPE_SPEC,
                        array_type_checked=True,
                    ))
                return ContinueProductionEffect(frame.evolve(array_type_checked=True))
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("array value returned through the wrong list port")
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_ARRAY_SEPARATOR,
                    array_values=frame.array_values + (
                        _syntax_return(item.last_return.value),),
                ))
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (observation.kind is TokenKind.DELIMITER
                    and observation.value == frame.array_close_spelling):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_ARRAY_CLOSE,
                    array_close=SyntaxTokenValue.from_read_token(observation),
                ))
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.ARRAY_CONSTRUCTOR_ITEM, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_ARRAY_TYPE_SPEC:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.SELECTOR_VALUE:
                    raise ValueError("array type-spec returned through the wrong port")
                type_spec = _syntax_return(item.last_return.value)
                if type(type_spec) is SyntaxAbsent:
                    return ReturnValueEffect(SyntaxAbsent())
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_ARRAY_VALUE,
                    array_type_tokens=(), array_type_spec=type_spec,
                ))
            observation = item.cursor.peek()
            if not isinstance(observation, ReadToken):
                return ReadTokenEffect(consume=False)
            identity = machine.child_identity(
                item, ProductionID.PARSE_TYPE_SPEC_TOKENS,
                CallSiteID.ARRAY_CONSTRUCTOR_TYPE, observation)
            child = TypeSpecFrame(identity, TypeSpecPhase.ENTER)
            return CallProductionEffect(
                child, identity.return_port,
                frame.evolve(phase=PrimaryPhase.WAIT_ARRAY_TYPE_SPEC))

        if frame.phase is PrimaryPhase.WAIT_ARRAY_SEPARATOR:
            consumed = item.last_token
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.DELIMITER
                    and consumed.value == ","):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_ARRAY_VALUE))
            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                return ReadTokenEffect(consume=True)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == frame.array_close_spelling):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_ARRAY_CLOSE,
                    array_close=SyntaxTokenValue.from_read_token(observation),
                ))
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_ARRAY_CLOSE:
            if frame.array_open is None or frame.array_close is None:
                raise ValueError("array constructor lost a delimiter token")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.array_close)):
                node = _node(
                    SourceSyntaxClass.ARRAYCONSTRUCTOR,
                    (SyntaxField("values", SyntaxSequence(frame.array_values)),
                     SyntaxField("type_spec", frame.array_type_spec
                                  if frame.array_type_spec is not None
                                  else SyntaxAbsent())),
                    *frame.array_values,
                    leading_tokens=(frame.array_open,),
                    tokens=(frame.array_close,),
                )
                return ReturnValueEffect(node)
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_CALL_OPEN:
            if frame.call_name is None:
                raise ValueError("call primary lost its name syntax")
            if frame.call_open is None:
                observation = item.cursor.peek()
                if (isinstance(observation, ReadToken)
                        and observation.kind is TokenKind.DELIMITER
                        and observation.value == "("):
                    return ContinueProductionEffect(frame.evolve(
                        call_open=SyntaxTokenValue.from_read_token(observation),
                    ))
                return ReturnValueEffect(SyntaxAbsent())
            if item.last_token is not None and _read_matches_syntax_token(
                    item.last_token, frame.call_open):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_ARGUMENT,
                    call_parenthesized=False,
                    call_parenthesized_checked=False))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_CALL_ARGUMENT:
            if frame.call_name is None or frame.call_open is None:
                raise ValueError("call argument list lost its name or opening delimiter")
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind is TokenKind.DELIMITER and observation.value == ")":
                _, after_close = item.cursor.advance()
                return _finish_call_primary(
                    frame.call_name,
                    frame.call_open,
                    SyntaxTokenValue.from_read_token(observation),
                    array_ref=frame.array_ref,
                    array_dimensions=frame.array_dimensions,
                    array_punctuation=frame.array_punctuation,
                    actuals=frame.actuals,
                    cursor=after_close,
                )
            if observation.kind is TokenKind.DELIMITER and observation.value == ":":
                colon = SyntaxTokenValue.from_read_token(observation)
                _, after_colon = item.cursor.advance()
                return ContinueProductionEffect(
                    frame.evolve(
                        phase=PrimaryPhase.WAIT_CALL_RANGE_END,
                        array_ref=True,
                        array_dimensions=frame.array_dimensions + tuple(
                            actual.expression for actual in frame.actuals),
                        actuals=(),
                        range_start=SyntaxAbsent(),
                        range_colon=colon,
                        array_punctuation=frame.array_punctuation + (colon,),
                    ),
                    cursor=after_colon,
                )
            lookahead = next((result for result in item.lookahead_results
                              if result.lookahead.name == "NAME_FOLLOWED_BY_EQUALS"), None)
            if lookahead is None:
                if observation.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    _, after_name = item.cursor.advance()
                    nxt = after_name.peek()
                    if isinstance(nxt, CanonicalTokenChoice):
                        return ScanLookaheadEffect(LookaheadID.NAME_FOLLOWED_BY_EQUALS)
                    if nxt is not None and nxt.kind is TokenKind.OPERATOR and nxt.value == "=":
                        _, after_eq = after_name.advance()
                        return ContinueProductionEffect(
                            frame.evolve(
                                phase=PrimaryPhase.WAIT_CALL_EXPRESSION,
                                call_keyword=SyntaxNameSyntax(
                                    SyntaxTokenValue.from_read_token(observation)),
                                call_parenthesized=False,
                                call_parenthesized_checked=False,
                            ),
                            cursor=after_eq,
                        )
                    return _call_expression(
                        machine,
                        item,
                        frame.evolve(
                            phase=PrimaryPhase.WAIT_CALL_EXPRESSION,
                            call_keyword=SyntaxAbsent(),
                            call_parenthesized=False,
                            call_parenthesized_checked=True,
                        ),
                        observation,
                        CallSiteID.ARGUMENT_EXPRESSION,
                        False,
                        0,
                    )
                return _call_expression(
                    machine,
                    item,
                    frame.evolve(
                        phase=PrimaryPhase.WAIT_CALL_EXPRESSION,
                        call_keyword=SyntaxAbsent(),
                        call_parenthesized=(
                            observation.kind is TokenKind.DELIMITER
                            and observation.value == "("),
                        call_parenthesized_checked=True,
                    ),
                    observation,
                    CallSiteID.ARGUMENT_EXPRESSION,
                    False,
                    0,
                )
            if lookahead.value is True:
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_KEYWORD_NAME,
                    call_keyword=SyntaxNameSyntax(
                        SyntaxTokenValue.from_read_token(observation)),
                ))
            return _call_expression(
                machine,
                item,
                frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_EXPRESSION,
                    call_keyword=SyntaxAbsent(),
                    call_parenthesized=(
                        observation.kind is TokenKind.DELIMITER
                        and observation.value == "("),
                    call_parenthesized_checked=True,
                ),
                observation,
                CallSiteID.ARGUMENT_EXPRESSION,
                False,
                0,
            )

        if frame.phase is PrimaryPhase.WAIT_CALL_KEYWORD_NAME:
            if not isinstance(frame.call_keyword, SyntaxNameSyntax):
                raise ValueError("keyword argument lost its name syntax")
            if (item.last_token is not None
                    and _read_matches_syntax_token(
                        item.last_token, frame.call_keyword.token)):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_KEYWORD_EQUALS))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and _read_matches_syntax_token(
                        observation, frame.call_keyword.token)):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_CALL_KEYWORD_EQUALS:
            consumed = item.last_token
            if (consumed is not None and consumed.kind is TokenKind.OPERATOR
                    and consumed.value == "=" and item.cursor.peek() != consumed):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_EXPRESSION))
            observation = item.cursor.peek()
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.OPERATOR
                    and observation.value == "="):
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_CALL_EXPRESSION:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("call actual returned through the wrong list port")
                expression = _syntax_return(item.last_return.value)
                keyword = frame.call_keyword
                if keyword is None:
                    raise ValueError("call actual did not retain keyword presence")
                actual = ActualArgumentProductionResult(
                    expression, keyword, frame.call_parenthesized)
                new_actuals = frame.actuals + (actual,)
                nxt = item.cursor.peek()
                if not frame.array_ref and isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER:
                    if nxt.value == ")" and frame.call_name is not None and frame.call_open is not None:
                        _, after_close = item.cursor.advance()
                        return _finish_call_primary(
                            frame.call_name,
                            frame.call_open,
                            SyntaxTokenValue.from_read_token(nxt),
                            array_ref=False,
                            array_dimensions=frame.array_dimensions,
                            array_punctuation=frame.array_punctuation,
                            actuals=new_actuals,
                            cursor=after_close,
                        )
                    if nxt.value == ",":
                        _, after_comma = item.cursor.advance()
                        return ContinueProductionEffect(
                            frame.evolve(
                                phase=PrimaryPhase.WAIT_CALL_ARGUMENT,
                                actuals=new_actuals,
                                call_keyword=None,
                                call_parenthesized=False,
                                call_parenthesized_checked=False,
                            ),
                            cursor=after_comma,
                        )
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_SEPARATOR,
                    actuals=new_actuals,
                    call_keyword=None,
                    call_parenthesized=False,
                    call_parenthesized_checked=False,
                ))
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            caller = (
                frame if frame.call_parenthesized_checked else frame.evolve(
                    call_parenthesized=(
                        observation.kind is TokenKind.DELIMITER
                        and observation.value == "("),
                    call_parenthesized_checked=True,
                )
            )
            return _call_expression(
                machine, item, caller, observation,
                CallSiteID.ARGUMENT_EXPRESSION, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_CALL_SEPARATOR:
            consumed = item.last_token
            if (consumed is not None and item.cursor.peek() != consumed
                    and consumed.kind is TokenKind.DELIMITER
                    and consumed.value == ","):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_ARGUMENT))
            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"):
                if not frame.actuals or isinstance(frame.actuals[-1].keyword, SyntaxNameSyntax):
                    return ReturnValueEffect(SyntaxAbsent())
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_COLON,
                    array_ref=True,
                    array_dimensions=frame.array_dimensions + tuple(
                        actual.expression for actual in frame.actuals[:-1]),
                    range_start=frame.actuals[-1].expression,
                    actuals=(),
                    range_colon=SyntaxTokenValue.from_read_token(observation),
                    array_punctuation=frame.array_punctuation + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                if frame.array_ref:
                    if not frame.actuals:
                        return ReturnValueEffect(SyntaxAbsent())
                    return ContinueProductionEffect(frame.evolve(
                        phase=PrimaryPhase.WAIT_CALL_RANGE_COMMA,
                        separator=SyntaxTokenValue.from_read_token(observation),
                        array_dimensions=frame.array_dimensions + (
                            frame.actuals[-1].expression,),
                        actuals=frame.actuals[:-1],
                    ))
                _, after_comma = item.cursor.advance()
                return ContinueProductionEffect(
                    frame.evolve(phase=PrimaryPhase.WAIT_CALL_ARGUMENT),
                    cursor=after_comma,
                )
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"
                    and frame.call_name is not None
                    and frame.call_open is not None):
                _, after_close = item.cursor.advance()
                dims = (
                    frame.array_dimensions + (frame.actuals[-1].expression,)
                    if frame.array_ref and frame.actuals else frame.array_dimensions
                )
                actuals = frame.actuals[:-1] if frame.array_ref and frame.actuals else frame.actuals
                return _finish_call_primary(
                    frame.call_name,
                    frame.call_open,
                    SyntaxTokenValue.from_read_token(observation),
                    array_ref=frame.array_ref,
                    array_dimensions=dims,
                    array_punctuation=frame.array_punctuation,
                    actuals=actuals,
                    cursor=after_close,
                )
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_COLON:
            if frame.range_colon is None:
                raise ValueError("array range lost its colon")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.range_colon)):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_RANGE_END))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_END:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("array range bound returned through the wrong list port")
                following = item.cursor.peek()
                if (isinstance(following, ReadToken)
                        and following.kind is TokenKind.DELIMITER
                        and following.value == ":"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=PrimaryPhase.WAIT_CALL_RANGE_STEP,
                        range_end=_syntax_return(item.last_return.value),
                        range_step_colon=SyntaxTokenValue.from_read_token(following),
                        array_punctuation=frame.array_punctuation + (
                            SyntaxTokenValue.from_read_token(following),),
                    ))
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_DELIMITER,
                    range_end=_syntax_return(item.last_return.value),
                ))
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (observation.kind is TokenKind.DELIMITER
                    and observation.value in (",", ")")):
                return ContinueProductionEffect(frame.evolve( range_end=SyntaxAbsent(),
                    phase=PrimaryPhase.WAIT_CALL_RANGE_DELIMITER,
                    closing=(SyntaxTokenValue.from_read_token(observation)
                             if observation.value == ")" else None),
                ))
            if observation.kind is TokenKind.DELIMITER and observation.value == ":":
                return ContinueProductionEffect(frame.evolve( range_end=SyntaxAbsent(),
                    phase=PrimaryPhase.WAIT_CALL_RANGE_STEP,
                    range_step_colon=SyntaxTokenValue.from_read_token(observation),
                    array_punctuation=frame.array_punctuation + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_LIST_ITEM, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_STEP:
            if frame.range_step_colon is None:
                raise ValueError("array range stride lost its colon")
            if (item.last_token is not None
                    and _read_matches_syntax_token(
                        item.last_token, frame.range_step_colon)):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_RANGE_STEP_EXPRESSION))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_STEP_EXPRESSION:
            if item.last_return is not None:
                if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                    raise ValueError("array range stride returned through the wrong list port")
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_DELIMITER,
                    range_step=_syntax_return(item.last_return.value),
                ))
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if observation.kind is TokenKind.DELIMITER and observation.value in (",", ")"):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_DELIMITER,
                    range_step=SyntaxAbsent(),
                ))
            return _call_expression(
                machine, item, frame, observation,
                CallSiteID.EXPRESSION_LIST_ITEM, False, 0,
            )

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_DELIMITER:
            observation = item.cursor.peek()
            if isinstance(observation, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ":"
                    and frame.range_step_colon is None):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_STEP,
                    range_step_colon=SyntaxTokenValue.from_read_token(observation),
                    array_punctuation=frame.array_punctuation + (
                        SyntaxTokenValue.from_read_token(observation),),
                ))
            start = frame.range_start if frame.range_start is not None else SyntaxAbsent()
            end = frame.range_end if frame.range_end is not None else SyntaxAbsent()
            parts: tuple[SyntaxBuildValue, ...] = (start, end)
            if frame.range_step_colon is not None:
                parts += (frame.range_step if frame.range_step is not None
                          else SyntaxAbsent(),)
            dimension = SyntaxSequence(parts)
            updated_dimensions = frame.array_dimensions + (dimension,)
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ","):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_RANGE_COMMA,
                    separator=SyntaxTokenValue.from_read_token(observation),
                    array_dimensions=updated_dimensions,
                    range_start=None,
                    range_end=None,
                    range_step=None,
                    range_colon=None,
                    range_step_colon=None,
                ))
            if (isinstance(observation, ReadToken)
                    and observation.kind is TokenKind.DELIMITER
                    and observation.value == ")"):
                return ContinueProductionEffect(frame.evolve(
                    phase=PrimaryPhase.WAIT_CALL_CLOSE,
                    closing=SyntaxTokenValue.from_read_token(observation),
                    array_dimensions=updated_dimensions,
                    range_start=None,
                    range_end=None,
                    range_step=None,
                    range_colon=None,
                    range_step_colon=None,
                ))
            return ReturnValueEffect(SyntaxAbsent())

        if frame.phase is PrimaryPhase.WAIT_CALL_RANGE_COMMA:
            if frame.separator is None:
                raise ValueError("array range list lost its comma token")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.separator)):
                return ContinueProductionEffect(frame.evolve( phase=PrimaryPhase.WAIT_CALL_ARGUMENT,
                    separator=None,
                ))
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_CALL_CLOSE:
            if frame.call_name is None or frame.call_open is None or frame.closing is None:
                raise ValueError("call close continuation is incomplete")
            if (item.last_token is not None
                    and _read_matches_syntax_token(item.last_token, frame.closing)):
                if frame.array_ref:
                    dimensions = SyntaxSequence(frame.array_dimensions)
                    node = _node(
                        SourceSyntaxClass.ARRAYREF,
                        (SyntaxField("name", frame.call_name),
                         SyntaxField("indices", dimensions)),
                        *frame.array_dimensions,
                        leading_tokens=(frame.call_name.token, frame.call_open),
                        tokens=(*frame.array_punctuation, frame.closing),
                    )
                    return ReturnValueEffect(node)
                args = SyntaxActualArgumentSequence(frame.actuals)
                keyword_tokens = tuple(
                    actual.keyword.token for actual in frame.actuals
                    if isinstance(actual.keyword, SyntaxNameSyntax))
                node = _node(
                    SourceSyntaxClass.FUNCTIONCALL,
                    (SyntaxField("name", frame.call_name),
                     SyntaxField("args", args)),
                    *(actual.expression for actual in frame.actuals),
                    leading_tokens=(frame.call_name.token, frame.call_open),
                    tokens=(frame.closing, *keyword_tokens),
                )
                return ReturnValueEffect(node)
            return ReadTokenEffect(consume=True)

        if frame.phase is PrimaryPhase.WAIT_UNARY_OPERAND:
            if item.last_return is None:
                observation = item.cursor.peek()
                if observation is None:
                    return ReturnValueEffect(SyntaxAbsent())
                if isinstance(observation, CanonicalTokenChoice):
                    return ReadTokenEffect(consume=False)
                if frame.introducer is None:
                    raise ValueError("unary primary lost its operator token")
                unary = frame.introducer.value.upper()
                if is_defined_operator(unary):
                    return _call_expression(
                        machine, item, frame, observation,
                        CallSiteID.PRIMARY_UNARY_OPERAND,
                        stop_at_logical=False,
                        min_precedence=_precedence("**") + 1,
                    )
                minimum = _precedence("**") if unary in ("+", "-") else _precedence(".NOT.")
                return _call_expression(
                    machine, item, frame, observation,
                    CallSiteID.PRIMARY_UNARY_OPERAND,
                    stop_at_logical=False, min_precedence=minimum,
                )
            if frame.introducer is None:
                raise ValueError("unary primary lost its operator token")
            if item.last_return.return_port is not ReturnPortID.UNARY_OPERAND:
                raise ValueError("unary operand returned on the wrong port")
            operand = _syntax_return(item.last_return.value)
            if is_defined_operator(frame.introducer.value.upper()):
                operator = frame.introducer.value.upper()
            else:
                operator = frame.introducer.value
            result = _node(
                SourceSyntaxClass.UNARYOP,
                (SyntaxField("op", SyntaxScalar(operator)),
                 SyntaxField("operand", operand)),
                operand, leading_tokens=(frame.introducer,),
            )
            return ReturnValueEffect(result)

        if frame.phase is PrimaryPhase.RETURN:
            return ReturnValueEffect(
                frame.expression if frame.expression is not None else SyntaxAbsent())
        raise NotImplementedError(f"primary phase {frame.phase.value} is not migrated")

    def _primary_from_token(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: PrimaryFrame,
        token: ReadToken,
    ) -> ProductionEffect:
        if token.kind in _PLAIN_LITERAL_KINDS:
            return ReturnValueEffect(_literal(token))
        if (token.kind is TokenKind.OPERATOR
                and token.value.upper().startswith((".TRUE.", ".FALSE."))):
            return ReturnValueEffect(_logical_literal(token))
        syntax_token = SyntaxTokenValue.from_read_token(token)
        if (token.kind is TokenKind.DELIMITER
                and token.value in ("[", "(/")):
            return ContinueProductionEffect(frame.evolve(
                phase=PrimaryPhase.WAIT_ARRAY_VALUE,
                array_constructor=True,
                array_close_spelling="]" if token.value == "[" else "/)",
                array_open=syntax_token,
            ))
        if token.kind is TokenKind.DELIMITER and token.value == "(":
            continuation = frame.evolve( phase=PrimaryPhase.WAIT_PAREN_EXPRESSION,
                introducer=syntax_token,
            )
            observation = item.cursor.peek()
            if observation is None:
                return ReturnValueEffect(SyntaxAbsent())
            if isinstance(observation, CanonicalTokenChoice):
                return ContinueProductionEffect(continuation)
            return _call_expression(
                machine, item, continuation, observation,
                CallSiteID.PRIMARY_PAREN_CONTENT,
                frame.stop_at_logical, 0,
            )
        if token.kind is TokenKind.OPERATOR and token.value in ("+", "-"):
            return self._call_unary(machine, item, frame, token, "numeric")
        if token.kind is TokenKind.OPERATOR and token.value.upper() == ".NOT.":
            return self._call_unary(machine, item, frame, token, "expression")
        if token.kind is TokenKind.OPERATOR and is_defined_operator(token.value):
            return self._call_unary(machine, item, frame, token, "primary")
        if token.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return ContinueProductionEffect(frame.evolve(
                phase=PrimaryPhase.WAIT_PRIMARY_NAME,
                name_parts=(syntax_token,),
                name_consumed=1,
            ))
        return ReturnValueEffect(SyntaxAbsent())

    def _call_unary(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: PrimaryFrame,
        token: ReadToken,
        operand_kind: str,
    ) -> ProductionEffect:
        continuation = frame.evolve(
            phase=PrimaryPhase.WAIT_UNARY_OPERAND,
            introducer=SyntaxTokenValue.from_read_token(token),
        )
        observation = item.cursor.peek()
        if observation is None:
            return ReturnValueEffect(SyntaxAbsent())
        if isinstance(observation, CanonicalTokenChoice):
            return ContinueProductionEffect(continuation)
        if operand_kind == "primary":
            return _call_expression(
                machine, item, continuation, observation,
                CallSiteID.PRIMARY_UNARY_OPERAND,
                stop_at_logical=False, min_precedence=_precedence("**") + 1,
            )
        minimum = _precedence("**") if operand_kind == "numeric" else _precedence(".NOT.")
        return _call_expression(
            machine, item, continuation, observation,
            CallSiteID.PRIMARY_UNARY_OPERAND,
            stop_at_logical=False, min_precedence=minimum,
        )

    @staticmethod
    def _return_expression(
        frame: ExpressionFrame,
        value: SyntaxBuildValue,
        *,
        cursor: BranchCursor | None = None,
    ) -> ReturnValueEffect:
        if frame.identity.return_port is ReturnPortID.ROOT_RESULT:
            return ReturnValueEffect(ExpressionProductionResult(value), cursor=cursor)
        return ReturnValueEffect(value, cursor=cursor)

    @staticmethod
    def _call_primary(
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ExpressionFrame,
        token: ReadToken,
    ) -> CallProductionEffect:
        identity = machine.child_identity(
            item, ProductionID.PARSE_PRIMARY, CallSiteID.EXPRESSION_PRIMARY, token)
        child = PrimaryFrame(
            identity, PrimaryPhase.ENTER,
            frame.stop_at_logical, frame.min_precedence,
            allow_implied_do=frame.allow_implied_do)
        continuation = frame.evolve(phase=ExpressionPhase.WAIT_PRIMARY)
        return CallProductionEffect(child, identity.return_port, continuation)


def _finish_call_primary(
    call_name: SyntaxNameSyntax,
    call_open: SyntaxTokenValue,
    closing: SyntaxTokenValue,
    *,
    array_ref: bool,
    array_dimensions: tuple[SyntaxBuildValue, ...],
    array_punctuation: tuple[SyntaxTokenValue, ...],
    actuals: tuple[ActualArgumentProductionResult, ...],
    cursor: BranchCursor | None = None,
) -> ReturnValueEffect:
    if array_ref:
        dimensions = SyntaxSequence(array_dimensions)
        node = _node(
            SourceSyntaxClass.ARRAYREF,
            (SyntaxField("name", call_name),
             SyntaxField("indices", dimensions)),
            *array_dimensions,
            leading_tokens=(call_name.token, call_open),
            tokens=(*array_punctuation, closing),
        )
        return ReturnValueEffect(node, cursor=cursor)
    args = SyntaxActualArgumentSequence(actuals)
    keyword_tokens = tuple(
        actual.keyword.token for actual in actuals
        if isinstance(actual.keyword, SyntaxNameSyntax))
    node = _node(
        SourceSyntaxClass.FUNCTIONCALL,
        (SyntaxField("name", call_name),
         SyntaxField("args", args)),
        *(actual.expression for actual in actuals),
        leading_tokens=(call_name.token, call_open),
        tokens=(closing, *keyword_tokens),
    )
    return ReturnValueEffect(node, cursor=cursor)


def _peek_raw_at(inp: Any, pos: int) -> Any:
    if type(inp) is AstOnlyTokenInput:
        tokens = inp.tokens
        return tokens[pos] if pos < len(tokens) else None
    items = inp.items
    return items[pos] if pos < len(items) else None


def _peek_at(inp: Any, pos: int) -> ReadToken | CanonicalTokenChoice | None:
    if type(inp) is CanonicalSourceInput:
        items = inp.items
        return items[pos] if pos < len(items) else None
    ast_inp = cast(AstOnlyTokenInput, inp)
    tokens = ast_inp.tokens
    if pos >= len(tokens):
        return None
    rt = ast_inp._read_tokens
    if pos < len(rt):
        cached = rt[pos]
        if cached is not None and cached.token is tokens[pos]:
            return cached
    return ast_inp.read_token_at(pos)


def _read_simple_expr_at(
    inp: Any,
    pos: int,
    min_precedence: int = 0,
    stop_at_logical: bool = False,
    depth: int = 0,
) -> tuple[SyntaxNode, int] | None:
    if depth >= 16:
        return None
    atom = _read_simple_atom_at(inp, pos, depth=depth)
    if atom is None:
        return None
    left, pos = atom
    while True:
        nxt = _peek_raw_at(inp, pos)
        if nxt is None:
            return (left, pos)
        if type(nxt) is CanonicalTokenChoice:
            return None
        if nxt.kind is TokenKind.DELIMITER and nxt.value in ("%", ".", "("):
            return None
        if nxt.kind is not TokenKind.OPERATOR:
            return (left, pos)
        op = nxt.value.upper()
        prec = _precedence(op)
        if (prec < min_precedence or prec == 0
                or (stop_at_logical and op in _LOGICAL_OPERATORS)):
            return (left, pos)
        right_min = prec if op == "**" else prec + 1
        rhs_res = _read_simple_expr_at(
            inp, pos + 1, min_precedence=right_min,
            stop_at_logical=stop_at_logical, depth=depth + 1,
        )
        if rhs_res is None:
            return None
        rhs, after_rhs_pos = rhs_res
        if op in _COMPARISON_OPERATORS:
            la = _peek_raw_at(inp, after_rhs_pos)
            if la is not None and type(la) is not CanonicalTokenChoice and la.kind is TokenKind.OPERATOR and la.value.upper() in _COMPARISON_OPERATORS:
                return None
        if not left.source_tokens and not rhs.source_tokens and (type(nxt) is not ReadToken or not nxt.source_slices):
            left = SyntaxNode._fast(
                SourceSyntaxClass.BINARYOP,
                (SyntaxField._fast("op", SyntaxScalar(op)),
                 SyntaxField._fast("left", left),
                 SyntaxField._fast("right", rhs)),
                (),
            )
        else:
            op_tok = SyntaxTokenValue.from_read_token(nxt)
            left = _node(
                SourceSyntaxClass.BINARYOP,
                (SyntaxField._fast("op", SyntaxScalar(op)),
                 SyntaxField._fast("left", left),
                 SyntaxField._fast("right", rhs)),
                left, rhs, tokens=(op_tok,),
            )
        pos = after_rhs_pos


def _read_simple_atom_at(
    inp: Any,
    pos: int,
    depth: int = 0,
) -> tuple[SyntaxNode, int] | None:
    obs = _peek_raw_at(inp, pos)
    if obs is None or type(obs) is CanonicalTokenChoice:
        return None
    kind = obs.kind
    if kind in _PLAIN_LITERAL_KINDS:
        if kind is TokenKind.INTEGER_LIT and obs.value.endswith("_"):
            return None
        if type(obs) is not ReadToken and (
                kind not in (TokenKind.INTEGER_LIT, TokenKind.STRING_LIT, TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT)
                or (kind is not TokenKind.STRING_LIT and "_" in obs.value)):
            obs = _peek_at(inp, pos)
            if obs is None or type(obs) is CanonicalTokenChoice:
                return None
        return (_literal(obs), pos + 1)
    if kind is TokenKind.OPERATOR:
        uval = obs.value.upper()
        if uval.startswith((".TRUE.", ".FALSE.")):
            if type(obs) is not ReadToken:
                obs = _peek_at(inp, pos)
                if obs is None or type(obs) is CanonicalTokenChoice:
                    return None
            return (_logical_literal(obs), pos + 1)
        if uval in ("+", "-", ".NOT.") and depth < 10:
            minimum = _precedence("**") if uval in ("+", "-") else _precedence(".NOT.")
            op_res = _read_simple_expr_at(
                inp, pos + 1, min_precedence=minimum,
                stop_at_logical=False, depth=depth + 1,
            )
            if op_res is None:
                return None
            operand, next_pos = op_res
            op_str = uval if is_defined_operator(uval) else obs.value
            if not operand.source_tokens and (type(obs) is not ReadToken or not obs.source_slices):
                return (
                    SyntaxNode._fast(
                        SourceSyntaxClass.UNARYOP,
                        (SyntaxField._fast("op", SyntaxScalar(op_str)),
                         SyntaxField._fast("operand", operand)),
                        (),
                    ),
                    next_pos,
                )
            return (
                _node(
                    SourceSyntaxClass.UNARYOP,
                    (SyntaxField._fast("op", SyntaxScalar(op_str)),
                     SyntaxField._fast("operand", operand)),
                    operand,
                    leading_tokens=(SyntaxTokenValue.from_read_token(obs),),
                ),
                next_pos,
            )
        return None
    if kind is TokenKind.DELIMITER and obs.value == "(" and depth < 10:
        inner_res = _read_simple_expr_at(
            inp, pos + 1, min_precedence=2, stop_at_logical=False, depth=depth + 1,
        )
        if inner_res is None:
            return None
        inner_node, close_pos = inner_res
        close_tok = _peek_raw_at(inp, close_pos)
        if (close_tok is None or type(close_tok) is CanonicalTokenChoice
                or close_tok.kind is not TokenKind.DELIMITER or close_tok.value != ")"):
            return None
        if not inner_node.source_tokens and (type(obs) is not ReadToken or not obs.source_slices) and (type(close_tok) is not ReadToken or not close_tok.source_slices):
            wrapped = _parenthesized(inner_node, None, None)
        else:
            if type(obs) is not ReadToken:
                obs = _peek_at(inp, pos)
            if type(close_tok) is not ReadToken:
                close_tok = _peek_at(inp, close_pos)
            wrapped = _parenthesized(
                inner_node,
                SyntaxTokenValue.from_read_token(cast(ReadToken, obs)),
                SyntaxTokenValue.from_read_token(cast(ReadToken, close_tok)),
            )
        if type(wrapped) is not SyntaxNode:
            return None
        return (wrapped, close_pos + 1)
    if kind is TokenKind.DELIMITER and obs.value in ("[", "(/") and depth < 10:
        close_delim = "]" if obs.value == "[" else "/)"
        elem_pos = pos + 1
        tok = _peek_raw_at(inp, elem_pos)
        if tok is None or type(tok) is CanonicalTokenChoice:
            return None
        if tok.kind is TokenKind.DELIMITER and tok.value == close_delim:
            if (type(obs) is not ReadToken or not obs.source_slices) and (type(tok) is not ReadToken or not tok.source_slices):
                return (
                    SyntaxNode._fast(
                        SourceSyntaxClass.ARRAYCONSTRUCTOR,
                        (SyntaxField._fast("values", SyntaxSequence(())),
                         SyntaxField._fast("type_spec", _SYNTAX_ABSENT)),
                        (),
                    ),
                    elem_pos + 1,
                )
            return (
                _node(
                    SourceSyntaxClass.ARRAYCONSTRUCTOR,
                    (SyntaxField._fast("values", SyntaxSequence(())),
                     SyntaxField._fast("type_spec", _SYNTAX_ABSENT)),
                    leading_tokens=(SyntaxTokenValue.from_read_token(obs),),
                    tokens=(SyntaxTokenValue.from_read_token(tok),),
                ),
                elem_pos + 1,
            )
        elems: list[SyntaxNode] = []
        while True:
            elem_tok = _peek_raw_at(inp, elem_pos)
            if (elem_tok is None or type(elem_tok) is CanonicalTokenChoice
                    or (elem_tok.kind is TokenKind.DELIMITER and elem_tok.value == "(")):
                return None
            elem_res = _read_simple_expr_at(inp, elem_pos, min_precedence=2, depth=depth + 1)
            if elem_res is None:
                return None
            elem_node, elem_pos = elem_res
            elems.append(elem_node)
            sep = _peek_raw_at(inp, elem_pos)
            if sep is None or type(sep) is CanonicalTokenChoice:
                return None
            if sep.kind is TokenKind.DELIMITER and sep.value == ",":
                elem_pos += 1
                continue
            if sep.kind is TokenKind.DELIMITER and sep.value == close_delim:
                if (type(obs) is not ReadToken or not obs.source_slices) and (type(sep) is not ReadToken or not sep.source_slices) and all(not e.source_tokens for e in elems):
                    return (
                        SyntaxNode._fast(
                            SourceSyntaxClass.ARRAYCONSTRUCTOR,
                            (SyntaxField._fast("values", SyntaxSequence(tuple(elems))),
                             SyntaxField._fast("type_spec", _SYNTAX_ABSENT)),
                            (),
                        ),
                        elem_pos + 1,
                    )
                return (
                    _node(
                        SourceSyntaxClass.ARRAYCONSTRUCTOR,
                        (SyntaxField._fast("values", SyntaxSequence(tuple(elems))),
                         SyntaxField._fast("type_spec", _SYNTAX_ABSENT)),
                        *elems,
                        leading_tokens=(SyntaxTokenValue.from_read_token(obs),),
                        tokens=(SyntaxTokenValue.from_read_token(sep),),
                    ),
                    elem_pos + 1,
                )
            return None
    if kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
        if kind is TokenKind.IDENTIFIER and obs.value.endswith("_"):
            return None
        next_pos = pos + 1
        nxt = _peek_raw_at(inp, next_pos)
        if type(nxt) is CanonicalTokenChoice:
            return None
        if nxt is not None and nxt.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
            return None
        if nxt is None or not (nxt.kind is TokenKind.DELIMITER and nxt.value == "("):
            if (nxt is not None and (
                    (nxt.kind is TokenKind.DELIMITER and nxt.value == ".")
                    or (nxt.kind is TokenKind.OPERATOR and nxt.value == "."))):
                return None
            if type(obs) is not ReadToken or not obs.source_slices:
                cur_node: SyntaxNode = SyntaxNode._fast(
                    SourceSyntaxClass.IDENTIFIER,
                    (SyntaxField._fast(
                        "name",
                        SyntaxScalar(obs.value.lower() if kind is TokenKind.KEYWORD else obs.value),
                    ),),
                    (),
                )
            else:
                slices = obs.source_slices
                if len(slices) == 1:
                    fast_id_toks: tuple[SourceToken, ...] = (slices[0].token,)
                else:
                    fast_id_toks = tuple(dict.fromkeys(part.token for part in slices))
                cur_node = SyntaxNode._fast(
                    SourceSyntaxClass.IDENTIFIER,
                    (SyntaxField._fast("name", _combined_name((SyntaxTokenValue.from_read_token(obs),))),),
                    fast_id_toks,
                )
            cur_pos = next_pos
            while True:
                pct = _peek_raw_at(inp, cur_pos)
                if (pct is None or type(pct) is CanonicalTokenChoice
                        or pct.value != "%"
                        or pct.kind not in (TokenKind.OPERATOR, TokenKind.DELIMITER)):
                    break
                mem = _peek_raw_at(inp, cur_pos + 1)
                if (mem is None or type(mem) is CanonicalTokenChoice
                        or mem.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                    return None
                after_mem = _peek_raw_at(inp, cur_pos + 2)
                if (after_mem is not None and type(after_mem) is not CanonicalTokenChoice
                        and after_mem.kind is TokenKind.DELIMITER and after_mem.value == "("):
                    return None
                if (not cur_node.source_tokens
                        and (type(pct) is not ReadToken or not pct.source_slices)
                        and (type(mem) is not ReadToken or not mem.source_slices)):
                    cur_node = SyntaxNode._fast(
                        SourceSyntaxClass.MEMBERACCESS,
                        (SyntaxField._fast("target", cur_node),
                         SyntaxField._fast("member", SyntaxScalar(mem.value.lower()))),
                        (),
                    )
                else:
                    if type(pct) is not ReadToken:
                        pct = _peek_at(inp, cur_pos)
                    if type(mem) is not ReadToken:
                        mem = _peek_at(inp, cur_pos + 1)
                    cur_node = _member_access(
                        cur_node,
                        SyntaxTokenValue.from_read_token(cast(ReadToken, pct)),
                        SyntaxTokenValue.from_read_token(cast(ReadToken, mem)),
                    )
                cur_pos += 2
            return (cur_node, cur_pos)
        if type(obs) is not ReadToken:
            if nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                if depth >= 10:
                    return None
                arg_pos = next_pos + 1
                name_val = SyntaxScalar(obs.value.lower() if kind is TokenKind.KEYWORD else obs.value)
                tok = _peek_raw_at(inp, arg_pos)
                if tok is None or type(tok) is CanonicalTokenChoice:
                    return None
                if tok.kind is TokenKind.DELIMITER and tok.value == ")":
                    return (
                        SyntaxNode._fast(
                            SourceSyntaxClass.FUNCTIONCALL,
                            (SyntaxField._fast("name", name_val),
                             SyntaxField._fast("args", SyntaxActualArgumentSequence(()))),
                            (),
                        ),
                        arg_pos + 1,
                    )
                actuals_ast: list[ActualArgumentProductionResult] = []
                array_dims_ast: list[SyntaxBuildValue] = []
                is_array_ref_ast = False
                has_kw_ast = False
                while True:
                    arg_tok = _peek_raw_at(inp, arg_pos)
                    if (arg_tok is None or type(arg_tok) is CanonicalTokenChoice
                            or (arg_tok.kind is TokenKind.DELIMITER and arg_tok.value == "(")):
                        return None
                    if arg_tok.kind is TokenKind.DELIMITER and arg_tok.value == ":":
                        if has_kw_ast:
                            return None
                        if not is_array_ref_ast:
                            is_array_ref_ast = True
                            array_dims_ast.extend(a.expression for a in actuals_ast)
                            actuals_ast.clear()
                        r_start: SyntaxBuildValue = _SYNTAX_ABSENT
                        arg_pos += 1
                        hi_tok = _peek_raw_at(inp, arg_pos)
                        if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                            return None
                        if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")", ":"):
                            r_end: SyntaxBuildValue = _SYNTAX_ABSENT
                        else:
                            hi_res = _read_simple_expr_at(inp, arg_pos, min_precedence=2, depth=depth + 1)
                            if hi_res is None:
                                return None
                            r_end, arg_pos = hi_res
                            hi_tok = _peek_raw_at(inp, arg_pos)
                            if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                                return None
                        if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value == ":":
                            arg_pos += 1
                            st_tok = _peek_raw_at(inp, arg_pos)
                            if st_tok is None or type(st_tok) is CanonicalTokenChoice:
                                return None
                            if st_tok.kind is TokenKind.DELIMITER and st_tok.value in (",", ")"):
                                r_step: SyntaxBuildValue = _SYNTAX_ABSENT
                            else:
                                st_res = _read_simple_expr_at(inp, arg_pos, min_precedence=2, depth=depth + 1)
                                if st_res is None:
                                    return None
                                r_step, arg_pos = st_res
                            array_dims_ast.append(SyntaxSequence((r_start, r_end, r_step)))
                        else:
                            array_dims_ast.append(SyntaxSequence((r_start, r_end)))
                        sep = _peek_raw_at(inp, arg_pos)
                        if sep is None or type(sep) is CanonicalTokenChoice:
                            return None
                        if sep.kind is TokenKind.DELIMITER and sep.value == ",":
                            arg_pos += 1
                            continue
                        if sep.kind is TokenKind.DELIMITER and sep.value == ")":
                            return (
                                SyntaxNode._fast(
                                    SourceSyntaxClass.ARRAYREF,
                                    (SyntaxField._fast("name", name_val),
                                     SyntaxField._fast("indices", SyntaxSequence(tuple(array_dims_ast)))),
                                    (),
                                ),
                                arg_pos + 1,
                            )
                        return None
                    kw_name_ast: SyntaxNameSyntax | SyntaxAbsent = _SYNTAX_ABSENT
                    expr_pos = arg_pos
                    if arg_tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        eq_tok = _peek_raw_at(inp, arg_pos + 1)
                        if (eq_tok is not None and type(eq_tok) is not CanonicalTokenChoice
                                and eq_tok.kind is TokenKind.OPERATOR and eq_tok.value == "="):
                            if is_array_ref_ast:
                                return None
                            val_tok = _peek_raw_at(inp, arg_pos + 2)
                            if (val_tok is None or type(val_tok) is CanonicalTokenChoice
                                    or (val_tok.kind is TokenKind.DELIMITER and val_tok.value == "(")):
                                return None
                            rt_arg = _peek_at(inp, arg_pos)
                            assert isinstance(rt_arg, ReadToken)
                            kw_name_ast = _combined_name((SyntaxTokenValue.from_read_token(rt_arg),))
                            has_kw_ast = True
                            expr_pos = arg_pos + 2
                    arg_res = _read_simple_expr_at(inp, expr_pos, min_precedence=2, depth=depth + 1)
                    if arg_res is None:
                        return None
                    arg_expr, arg_pos = arg_res
                    sep = _peek_raw_at(inp, arg_pos)
                    if sep is None or type(sep) is CanonicalTokenChoice:
                        return None
                    if sep.kind is TokenKind.DELIMITER and sep.value == ":":
                        if has_kw_ast:
                            return None
                        if not is_array_ref_ast:
                            is_array_ref_ast = True
                            array_dims_ast.extend(a.expression for a in actuals_ast)
                            actuals_ast.clear()
                        r_start = arg_expr
                        arg_pos += 1
                        hi_tok = _peek_raw_at(inp, arg_pos)
                        if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                            return None
                        if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")", ":"):
                            r_end = _SYNTAX_ABSENT
                        else:
                            hi_res = _read_simple_expr_at(inp, arg_pos, min_precedence=2, depth=depth + 1)
                            if hi_res is None:
                                return None
                            r_end, arg_pos = hi_res
                            hi_tok = _peek_raw_at(inp, arg_pos)
                            if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                                return None
                        if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value == ":":
                            arg_pos += 1
                            st_tok = _peek_raw_at(inp, arg_pos)
                            if st_tok is None or type(st_tok) is CanonicalTokenChoice:
                                return None
                            if st_tok.kind is TokenKind.DELIMITER and st_tok.value in (",", ")"):
                                r_step = _SYNTAX_ABSENT
                            else:
                                st_res = _read_simple_expr_at(inp, arg_pos, min_precedence=2, depth=depth + 1)
                                if st_res is None:
                                    return None
                                r_step, arg_pos = st_res
                            array_dims_ast.append(SyntaxSequence((r_start, r_end, r_step)))
                        else:
                            array_dims_ast.append(SyntaxSequence((r_start, r_end)))
                        sep = _peek_raw_at(inp, arg_pos)
                        if sep is None or type(sep) is CanonicalTokenChoice:
                            return None
                    elif is_array_ref_ast:
                        array_dims_ast.append(arg_expr)
                    else:
                        actuals_ast.append(ActualArgumentProductionResult(arg_expr, kw_name_ast, False))
                    if sep.kind is TokenKind.DELIMITER and sep.value == ",":
                        arg_pos += 1
                        continue
                    if sep.kind is TokenKind.DELIMITER and sep.value == ")":
                        if is_array_ref_ast:
                            return (
                                SyntaxNode._fast(
                                    SourceSyntaxClass.ARRAYREF,
                                    (SyntaxField._fast("name", name_val),
                                     SyntaxField._fast("indices", SyntaxSequence(tuple(array_dims_ast)))),
                                    (),
                                ),
                                arg_pos + 1,
                            )
                        return (
                            SyntaxNode._fast(
                                SourceSyntaxClass.FUNCTIONCALL,
                                (SyntaxField._fast("name", name_val),
                                 SyntaxField._fast("args", SyntaxActualArgumentSequence(tuple(actuals_ast)))),
                                (),
                            ),
                            arg_pos + 1,
                        )
                    return None
            return None
        if type(nxt) is not ReadToken:
            nxt = _peek_at(inp, next_pos)
            if nxt is None or type(nxt) is CanonicalTokenChoice:
                return None
        tok_val = SyntaxTokenValue.from_read_token(obs)
        if nxt is not None and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
            if depth >= 10:
                return None
            arg_pos = next_pos + 1
            call_name = _combined_name((tok_val,))
            call_open = SyntaxTokenValue.from_read_token(nxt)
            tok = _peek_at(inp, arg_pos)
            if tok is None or isinstance(tok, CanonicalTokenChoice):
                return None
            if tok.kind is TokenKind.DELIMITER and tok.value == ")":
                return (
                    _node(
                        SourceSyntaxClass.FUNCTIONCALL,
                        (SyntaxField._fast("name", call_name),
                         SyntaxField._fast("args", SyntaxActualArgumentSequence(()))),
                        leading_tokens=(call_name.token, call_open),
                        tokens=(SyntaxTokenValue.from_read_token(tok),),
                    ),
                    arg_pos + 1,
                )
            actuals: list[ActualArgumentProductionResult] = []
            kw_tokens: list[SyntaxTokenValue] = []
            while True:
                arg_tok = _peek_at(inp, arg_pos)
                if (arg_tok is None or isinstance(arg_tok, CanonicalTokenChoice)
                        or (arg_tok.kind is TokenKind.DELIMITER and arg_tok.value == "(")):
                    return None
                kw_name: SyntaxNameSyntax | SyntaxAbsent = _SYNTAX_ABSENT
                expr_pos = arg_pos
                if arg_tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    eq_tok = _peek_at(inp, arg_pos + 1)
                    if type(eq_tok) is ReadToken and eq_tok.kind is TokenKind.OPERATOR and eq_tok.value == "=":
                        val_tok = _peek_at(inp, arg_pos + 2)
                        if (val_tok is None or isinstance(val_tok, CanonicalTokenChoice)
                                or (val_tok.kind is TokenKind.DELIMITER and val_tok.value == "(")):
                            return None
                        kw_name = _combined_name((SyntaxTokenValue.from_read_token(arg_tok),))
                        kw_tokens.append(kw_name.token)
                        expr_pos = arg_pos + 2
                arg_res = _read_simple_expr_at(inp, expr_pos, min_precedence=2, depth=depth + 1)
                if arg_res is None:
                    return None
                arg_expr, arg_pos = arg_res
                actuals.append(ActualArgumentProductionResult(arg_expr, kw_name, False))
                sep = _peek_at(inp, arg_pos)
                if sep is None or isinstance(sep, CanonicalTokenChoice):
                    return None
                if sep.kind is TokenKind.DELIMITER and sep.value == ",":
                    arg_pos += 1
                    continue
                if sep.kind is TokenKind.DELIMITER and sep.value == ")":
                    return (
                        _node(
                            SourceSyntaxClass.FUNCTIONCALL,
                            (SyntaxField._fast("name", call_name),
                             SyntaxField._fast("args", SyntaxActualArgumentSequence(tuple(actuals)))),
                            *(a.expression for a in actuals),
                            leading_tokens=(call_name.token, call_open),
                            tokens=(SyntaxTokenValue.from_read_token(sep), *kw_tokens),
                        ),
                        arg_pos + 1,
                    )
                return None
        slices = obs.source_slices
        if not slices:
            id_toks: tuple[SourceToken, ...] = ()
        elif len(slices) == 1:
            id_toks = (slices[0].token,)
        else:
            id_toks = tuple(dict.fromkeys(part.token for part in slices))
        return (
            SyntaxNode._fast(
                SourceSyntaxClass.IDENTIFIER,
                (SyntaxField._fast("name", _combined_name((tok_val,))),),
                id_toks,
            ),
            next_pos,
        )
    return None


def _try_read_simple_expr(
    cur: BranchCursor,
    *,
    min_precedence: int = 0,
    stop_at_logical: bool = False,
    depth: int = 0,
) -> tuple[SyntaxNode, BranchCursor] | None:
    if cur.returns is not None:
        return None
    inp = cur.current.input
    res = _read_simple_expr_at(
        inp, cur.current.position,
        min_precedence=min_precedence, stop_at_logical=stop_at_logical, depth=depth,
    )
    if res is None:
        return None
    node, end_pos = res
    return (node, BranchCursor._fast(ProductionCursor._fast(inp, end_pos), None))


def _try_read_simple_atom(
    cur: BranchCursor,
    *,
    depth: int = 0,
) -> tuple[SyntaxNode, BranchCursor] | None:
    if cur.returns is not None:
        return None
    inp = cur.current.input
    res = _read_simple_atom_at(inp, cur.current.position, depth=depth)
    if res is None:
        return None
    node, end_pos = res
    return (node, BranchCursor._fast(ProductionCursor._fast(inp, end_pos), None))


def _call_expression(
    machine: ProductionMachine,
    item: MachineWorkItem,
    caller: ProductionFrame,
    token: ReadToken | CanonicalTokenChoice,
    call_site: CallSiteID,
    stop_at_logical: bool,
    min_precedence: int,
    *,
    allow_implied_do: bool = False,
    cursor: BranchCursor | None = None,
) -> CallProductionEffect:
    if isinstance(token, CanonicalTokenChoice):
        identity = machine.child_identity_at_cursor(
            item, ProductionID.PARSE_EXPRESSION, call_site, cursor=cursor)
    else:
        identity = machine.child_identity(
            item, ProductionID.PARSE_EXPRESSION, call_site, token, cursor=cursor)
    child = ExpressionFrame(
        identity, ExpressionPhase.ENTER, stop_at_logical, min_precedence,
        allow_implied_do=allow_implied_do)
    return CallProductionEffect(child, identity.return_port, caller, cursor=cursor)


def _call_len_value(
    machine: ProductionMachine,
    item: MachineWorkItem,
    caller: CharacterLengthFrame,
    token: ReadToken,
) -> CallProductionEffect:
    identity = machine.child_identity(
        item, ProductionID.PARSE_LEN_VALUE,
        CallSiteID.CHARACTER_LENGTH_VALUE, token)
    child = LengthValueFrame(identity, LengthValuePhase.ENTER)
    continuation = caller.evolve(phase=CharacterLengthPhase.WAIT_VALUE)
    return CallProductionEffect(child, identity.return_port, continuation)


def _return_character_length(frame: CharacterLengthFrame) -> ReturnValueEffect:
    expression = SyntaxSequence((
        frame.length_value if frame.length_value is not None else SyntaxAbsent(),
        frame.kind_value if frame.kind_value is not None else SyntaxAbsent(),
    ))
    return ReturnValueEffect(SelectorProductionResult(
        SelectorResultKind.CHARACTER_LENGTH,
        SyntaxSequence(frame.syntax_items), expression,
    ))


def _call_primary(
    machine: ProductionMachine,
    item: MachineWorkItem,
    caller: PrimaryFrame,
    token: ReadToken,
    stop_at_logical: bool,
    min_precedence: int,
) -> CallProductionEffect:
    identity = machine.child_identity(
        item, ProductionID.PARSE_PRIMARY, CallSiteID.EXPRESSION_PRIMARY, token)
    child = PrimaryFrame(
        identity, PrimaryPhase.ENTER, stop_at_logical, min_precedence)
    return CallProductionEffect(child, identity.return_port, caller)


def _call_literal(
    machine: ProductionMachine,
    item: MachineWorkItem,
    caller: PrimaryFrame,
    token: ReadToken,
) -> CallProductionEffect:
    identity = machine.child_identity(
        item, ProductionID.PARSE_LITERAL, CallSiteID.PRIMARY_LITERAL, token)
    child = LiteralFrame(identity, LiteralPhase.ENTER)
    continuation = caller.evolve(phase=PrimaryPhase.WAIT_LITERAL)
    return CallProductionEffect(child, identity.return_port, continuation)


def _precedence(operator: str) -> int:
    return _PRECEDENCE.get(operator.upper(), 1 if is_defined_operator(operator) else 0)


def _read_matches_syntax_token(
    read: ReadToken,
    syntax: SyntaxTokenValue,
) -> bool:
    return (
        read.kind is syntax.kind
        and read.value == syntax.value
        and read.lexeme == syntax.lexeme
        and read.source_id == syntax.source_id
        and read.line == syntax.line
        and read.col == syntax.col
        and read.source_slices == syntax.source_slices
    )


def _type_kind_keyword_equals(item: MachineWorkItem) -> bool:
    """Bounded same-input lookahead distinguishes KIND= from KIND(expr)."""
    branch = BranchCursor(
        item.cursor.current.fork(item.cursor.current.position + 1),
        item.cursor.returns,
    )
    following = branch.peek()
    return (isinstance(following, ReadToken)
            and following.kind is TokenKind.OPERATOR
            and following.value == "=")


def _combined_name(parts: tuple[SyntaxTokenValue, ...]) -> SyntaxNameSyntax:
    if not parts:
        raise ValueError("primary name cannot have an empty token sequence")
    if len(parts) == 1:
        p0 = parts[0]
        if p0.kind is TokenKind.IDENTIFIER:
            return SyntaxNameSyntax(p0)
        return SyntaxNameSyntax(SyntaxTokenValue(
            TokenKind.IDENTIFIER,
            p0.value.lower() if p0.kind is TokenKind.KEYWORD else p0.value,
            p0.lexeme, p0.line, p0.col, p0.source_file, p0.source_id, p0.source_slices,
        ))
    source_id = parts[0].source_id
    if any(part.source_id != source_id for part in parts):
        raise ValueError("primary name token parts cross source identities")
    slices = tuple(source_slice for part in parts for source_slice in part.source_slices)
    value = "".join(
        part.value.lower() if part.kind is TokenKind.KEYWORD else part.value
        for part in parts)
    lexeme = "".join(part.lexeme for part in parts)
    return SyntaxNameSyntax(SyntaxTokenValue(
        TokenKind.IDENTIFIER, value, lexeme,
        parts[0].line, parts[0].col, parts[0].source_file,
        source_id, slices,
    ))


def _syntax_return(value: ProductionPortValue) -> SyntaxBuildValue:
    if type(value) in (
            ExpressionProductionResult, ActualArgumentProductionResult,
            SelectorProductionResult):
        raise TypeError("expression child returned a non-syntax production result")
    return cast(SyntaxBuildValue, value)


def _node(
    syntax_class: SourceSyntaxClass,
    fields: tuple[SyntaxField, ...],
    *children: SyntaxBuildValue,
    tokens: tuple[SyntaxTokenValue, ...] = (),
    leading_tokens: tuple[SyntaxTokenValue, ...] = (),
) -> SyntaxNode:
    if not leading_tokens and not tokens:
        has_tokens = False
        for child in children:
            ct = type(child)
            if ct is SyntaxNode:
                if cast(SyntaxNode, child).source_tokens:
                    has_tokens = True
                    break
            elif ct is SyntaxSequence:
                for sub in cast(SyntaxSequence, child).items:
                    st = type(sub)
                    if st is SyntaxScalar or st is SyntaxAbsent:
                        continue
                    if st is SyntaxNode and not cast(SyntaxNode, sub).source_tokens:
                        continue
                    has_tokens = True
                    break
                if has_tokens:
                    break
            elif ct is SyntaxActualArgumentSequence:
                for act in cast(SyntaxActualArgumentSequence, child).items:
                    if (type(act.keyword) is not SyntaxAbsent
                            or type(act.expression) is not SyntaxNode
                            or cast(SyntaxNode, act.expression).source_tokens):
                        has_tokens = True
                        break
                if has_tokens:
                    break
        if not has_tokens:
            return SyntaxNode._fast(syntax_class, fields, ())
    source_tokens: list[SourceToken] = []
    seen_ids: set[int] = set()
    for token in leading_tokens:
        for part in token.source_slices:
            tid = id(part.token)
            if tid not in seen_ids:
                seen_ids.add(tid)
                source_tokens.append(part.token)
    pending = list(reversed(children))
    while pending:
        child = pending.pop()
        if type(child) is SyntaxNode:
            for source_token in child.source_tokens:
                token_id = id(source_token)
                if token_id not in seen_ids:
                    seen_ids.add(token_id)
                    source_tokens.append(source_token)
        elif type(child) is SyntaxSequence:
            pending.extend(reversed(child.items))
        elif type(child) is SyntaxActualArgumentSequence:
            for actual in reversed(child.items):
                pending.append(actual.expression)
                if isinstance(actual.keyword, SyntaxNameSyntax):
                    for source_slice in actual.keyword.token.source_slices:
                        token_id = id(source_slice.token)
                        if token_id not in seen_ids:
                            seen_ids.add(token_id)
                            source_tokens.append(source_slice.token)
    for token in tokens:
        for part in token.source_slices:
            token_id = id(part.token)
            if token_id not in seen_ids:
                seen_ids.add(token_id)
                source_tokens.append(part.token)
    return SyntaxNode._fast(syntax_class, fields, tuple(source_tokens))


def _member_access(
    target: SyntaxBuildValue,
    suffix: SyntaxTokenValue,
    member_token: SyntaxTokenValue,
) -> SyntaxNode:
    return _node(
        SourceSyntaxClass.MEMBERACCESS,
        (SyntaxField("target", target),
         SyntaxField("member", SyntaxScalar(member_token.value.lower()))),
        target,
        tokens=(suffix, member_token),
    )


def _array_constructor_type_spec(
    tokens: tuple[SyntaxTokenValue, ...],
    selector: SelectorProductionResult | SyntaxChoice | None,
    parameter_items: tuple[SyntaxBuildValue, ...] = (),
) -> SyntaxNode:
    """Build the intrinsic/derived type-spec value preceding an ac-spec."""
    if not tokens:
        raise ValueError("array constructor type-spec is empty")
    words = tuple(token.value for token in tokens)
    base = words[0].upper()
    if base == "DOUBLE" and len(words) > 1 and words[1].upper() in (
            "PRECISION", "COMPLEX"):
        base = f"DOUBLE {words[1].upper()}"
    elif base in ("TYPE", "CLASS") and len(words) > 3:
        if words[1] == "(" and words[2].isidentifier():
            base = f"TYPE({words[2].lower()})"
    elif base not in {
            "INTEGER", "REAL", "COMPLEX", "LOGICAL", "CHARACTER",
            "DOUBLE PRECISION", "DOUBLE COMPLEX"}:
        base = f"TYPE({base.lower()})"

    kind: int = 0
    kind_name = ""
    for index, token in enumerate(tokens):
        if token.value.lower() == "kind" and index + 2 < len(tokens):
            selector_token = tokens[index + 2]
            if selector_token.value.isdecimal():
                kind = int(selector_token.value)
            else:
                kind_name = selector_token.value.lower()
            break
    if (isinstance(selector, SelectorProductionResult)
            and isinstance(selector.syntax, SyntaxSequence)
            and any(isinstance(part, SyntaxTokenValue) and part.value.casefold() == "kind"
                    for part in selector.syntax.items)):
        kind_value = selector.expression
        if (selector.selector is SelectorResultKind.CHARACTER_LENGTH
                and isinstance(kind_value, SyntaxSequence)
                and len(kind_value.items) == 2):
            kind_value = kind_value.items[1]
        if isinstance(kind_value, SyntaxNode):
            if kind_value.syntax_class is SourceSyntaxClass.LITERAL:
                literal = next((field.value for field in kind_value.fields
                                if field.key == "value"), None)
                if isinstance(literal, SyntaxScalar) and type(literal.value) is int:
                    kind = literal.value
            elif kind_value.syntax_class is SourceSyntaxClass.IDENTIFIER:
                name = next((field.value for field in kind_value.fields
                             if field.key == "name"), None)
                if isinstance(name, SyntaxNameSyntax):
                    kind_name = name.token.value.lower()
    fields: tuple[SyntaxField, ...] = (
        SyntaxField("var_type", SyntaxScalar(base)),
        SyntaxField("kind", SyntaxScalar(kind)),
        SyntaxField("kind_name", SyntaxScalar(kind_name)),
    )
    if base.startswith("TYPE(") and base.endswith(")"):
        name_token = tokens[2] if tokens[0].value.upper() in ("TYPE", "CLASS") else tokens[0]
        fields = (*fields, SyntaxField("derived_name", SyntaxNameSyntax(name_token)))
        if parameter_items:
            fields = (*fields, SyntaxField("type_parameters", SyntaxSequence(parameter_items)))
    if isinstance(selector, SelectorProductionResult):
        key = ("length_selector" if selector.selector is SelectorResultKind.CHARACTER_LENGTH
               else "kind_selector")
        fields = (*fields, SyntaxField(key, selector))
    elif selector is not None:
        raise ValueError("array type-spec selector must retain its typed production result")
    decl_node = _node(SourceSyntaxClass.DECLARATION, fields, tokens=tokens)
    return SyntaxNode(
        decl_node.syntax_class,
        decl_node.fields,
        decl_node.source_tokens,
        tokens[0].source_file,
    )


def _inside_array_constructor_item(
    machine: ProductionMachine,
    item: MachineWorkItem,
) -> bool:
    current = item.stack
    while current is not None:
        record = machine.stack_table.record(current)
        frame = record.frame
        if isinstance(frame, PrimaryFrame) and frame.allow_implied_do:
            return True
        if (frame.identity.production is ProductionID.PARSE_EXPRESSION
                and frame.identity.call_site is CallSiteID.ARRAY_CONSTRUCTOR_ITEM):
            return True
        current = record.parent
    return False


def _canonical_choices(source_input: object) -> tuple[SourceChoice, ...]:
    if type(source_input) is not CanonicalSourceInput:
        return ()
    canonical_input = cast(CanonicalSourceInput, source_input)
    found: list[SourceChoice] = []
    pending = list(reversed(canonical_input.items))
    while pending:
        item = pending.pop()
        if type(item) is CanonicalTokenChoice:
            found.append(item.source_choice)
            for alternative in reversed(item.alternatives):
                pending.extend(reversed(alternative.input.items))
    return tuple(found)


def _join_selector_choices(
    cursor: BranchCursor,
    completed: tuple[MachineWorkItem, ...],
    active_guard: GuardID,
    selector_kind: SelectorResultKind,
) -> tuple[MachineWorkItem, ...]:
    """Join guarded selector productions at their exact canonical choice."""
    if len(completed) <= 1:
        return completed
    for source_choice in _canonical_choices(cursor.current.input):
        values: dict[object, tuple[GuardID, SyntaxBuildValue]] = {}
        syntax_values: dict[object, SyntaxBuildValue] = {}
        expression_values: dict[object, SyntaxBuildValue] = {}
        continuations = []
        compatible = True
        for item in completed:
            if type(item.result) is not SelectorProductionResult:
                compatible = False
                break
            result = cast(SelectorProductionResult, item.result)
            if result.selector is not selector_kind:
                compatible = False
                break
            normalized = item.cursor._normalized()
            continuations.append((normalized.current, normalized.returns))
            arm_entries = tuple(
                entry for path in item.source_paths for entry in path
                if any(entry.arm_id == arm.arm_id
                       for arm in source_choice.alternatives))
            matches_by_id = {entry.arm_id: entry for entry in arm_entries}
            matches = tuple(matches_by_id.values())
            if len(matches) != 1:
                compatible = False
                break
            entry = matches[0]
            values[entry.arm_id] = (entry.guard, result.expression)
            syntax_values[entry.arm_id] = result.syntax
            expression_values[entry.arm_id] = result.expression
        if (not compatible
                or len(values) != len(source_choice.alternatives)
                or len(continuations) != len(completed)
                or any(value != continuations[0] for value in continuations[1:])):
            continue
        def join_field(field_values: dict[object, SyntaxBuildValue]) -> SyntaxBuildValue:
            ordered = tuple(field_values[arm.arm_id]
                            for arm in source_choice.alternatives)
            if all(value == ordered[0] for value in ordered[1:]):
                return ordered[0]
            return SyntaxChoice(
                source_choice.continuation_key,
                source_choice.source_guard,
                tuple(SyntaxArm(arm.arm_id, arm.guard, field_values[arm.arm_id])
                      for arm in source_choice.alternatives),
            )
        syntax_ordered = tuple(
            syntax_values[arm.arm_id] for arm in source_choice.alternatives)
        if all(type(value) is SyntaxSequence for value in syntax_ordered):
            sequences = tuple(cast(SyntaxSequence, value).items
                              for value in syntax_ordered)
            if all(len(sequence) == len(sequences[0])
                   for sequence in sequences[1:]):
                syntax_items: list[SyntaxBuildValue] = []
                for index in range(len(sequences[0])):
                    values_at_index = tuple(sequence[index]
                                            for sequence in sequences)
                    if all(value == values_at_index[0]
                           for value in values_at_index[1:]):
                        syntax_items.append(values_at_index[0])
                    else:
                        syntax_items.append(SyntaxChoice(
                            source_choice.continuation_key,
                            source_choice.source_guard,
                            tuple(SyntaxArm(
                                arm.arm_id, arm.guard, value)
                                for arm, value in zip(
                                    source_choice.alternatives,
                                    values_at_index)),
                        ))
                syntax: SyntaxBuildValue = SyntaxSequence(tuple(syntax_items))
            else:
                syntax = join_field(syntax_values)
        else:
            syntax = join_field(syntax_values)
        ordered_expressions = tuple(
            expression_values[arm.arm_id] for arm in source_choice.alternatives)
        expression: SyntaxBuildValue
        if (selector_kind is SelectorResultKind.CHARACTER_LENGTH
                and all(type(value) is SyntaxSequence
                        and len(cast(SyntaxSequence, value).items) == 2
                        for value in ordered_expressions)):
            expression_sequences = tuple(
                cast(SyntaxSequence, value).items for value in ordered_expressions)
            expression = SyntaxSequence(tuple(
                join_field({arm.arm_id: sequence[index]
                            for arm, sequence in zip(
                                source_choice.alternatives,
                                expression_sequences, strict=True)})
                for index in range(2)))
        else:
            expression = join_field(expression_values)
        representative = completed[0]
        result = SelectorProductionResult(
            selector_kind, syntax, expression)
        paths = tuple(path for item in completed for path in item.source_paths)
        return (representative._clone(
            cursor=BranchCursor(*continuations[0]),
            active_guard=active_guard,
            source_paths=paths,
            result=result,
            completed=True,
        ),)
    return completed


def _parenthesized(
    value: SyntaxBuildValue,
    introducer: SyntaxTokenValue | None,
    closing: SyntaxTokenValue | None,
) -> SyntaxBuildValue:
    if type(value) is not SyntaxNode:
        return value
    fields = list(value.fields)
    marker_index = next((index for index, field in enumerate(fields)
                         if field.key == "parenthesized"), None)
    marker = SyntaxField("parenthesized", SyntaxScalar(True))
    if marker_index is None:
        fields.append(marker)
    else:
        fields[marker_index] = marker
    source_tokens = list(value.source_tokens)
    seen_ids = {id(token) for token in source_tokens}
    for token in (introducer, closing):
        if token is not None:
            for part in token.source_slices:
                token_id = id(part.token)
                if token_id not in seen_ids:
                    seen_ids.add(token_id)
                    source_tokens.append(part.token)
    return SyntaxNode(
        value.syntax_class,
        tuple(fields),
        tuple(source_tokens),
        value.projection_source_file,
    )


def _complex_literal(
    left: SyntaxBuildValue,
    right: SyntaxBuildValue,
    introducer: SyntaxTokenValue | None,
    separator: SyntaxTokenValue | None,
    closing: SyntaxTokenValue | None,
) -> SyntaxNode:
    literal_type = "COMPLEX"
    for value in (left, right):
        if type(value) is SyntaxNode:
            for field in value.fields:
                if (field.key == "lit_type" and type(field.value) is SyntaxScalar
                        and field.value.value == "DOUBLE"):
                    literal_type = "DOUBLE_COMPLEX"
    value = SyntaxSequence((left, right))
    return _node(
        SourceSyntaxClass.LITERAL,
        (SyntaxField("value", value),
         SyntaxField("lit_type", SyntaxScalar(literal_type)),
         SyntaxField("kind_syntax", NoKindSuffix())),
        left, right,
        tokens=tuple(token for token in (introducer, separator, closing)
                     if token is not None),
    )


_LITERAL_TYPE_MAP = {
    TokenKind.INTEGER_LIT: "INTEGER",
    TokenKind.REAL_LIT: "REAL",
    TokenKind.DOUBLE_LIT: "DOUBLE",
    TokenKind.STRING_LIT: "CHARACTER",
    TokenKind.HEX_LIT: "INTEGER",
    TokenKind.OCTAL_LIT: "INTEGER",
    TokenKind.BINARY_LIT: "INTEGER",
    TokenKind.HOLLERITH: "HOLLERITH",
}
_BOZ_BASE_MAP = {
    TokenKind.HEX_LIT: 16,
    TokenKind.OCTAL_LIT: 8,
    TokenKind.BINARY_LIT: 2,
}
_BOZ_PREFIX_MAP = {16: "0x", 8: "0o", 2: "0b"}
_NO_KIND_SUFFIX = NoKindSuffix()
_SYNTAX_ABSENT = SyntaxAbsent()


def _literal(token: Any) -> SyntaxNode:
    kind = token.kind
    text = token.value
    slices = token.source_slices if type(token) is ReadToken else ()
    if not slices:
        src_toks: tuple[SourceToken, ...] = ()
    elif len(slices) == 1:
        src_toks = (slices[0].token,)
    else:
        src_toks = tuple(dict.fromkeys(part.token for part in slices))
    if kind is TokenKind.INTEGER_LIT and "_" not in text:
        try:
            int_val: str | int = int(text)
        except ValueError:
            int_val = text
        return SyntaxNode._fast(
            SourceSyntaxClass.LITERAL,
            (SyntaxField._fast("value", SyntaxScalar(int_val)),
             SyntaxField._fast("lit_type", SyntaxScalar("INTEGER")),
             SyntaxField._fast("raw", _SYNTAX_ABSENT),
             SyntaxField._fast("kind_syntax", _NO_KIND_SUFFIX)),
            src_toks,
        )
    if kind is TokenKind.STRING_LIT:
        return SyntaxNode._fast(
            SourceSyntaxClass.LITERAL,
            (SyntaxField._fast("value", SyntaxScalar(text)),
             SyntaxField._fast("lit_type", SyntaxScalar("CHARACTER")),
             SyntaxField._fast("raw", _SYNTAX_ABSENT),
             SyntaxField._fast("kind_syntax", _NO_KIND_SUFFIX)),
            src_toks,
        )
    if kind in (TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT) and "_" not in text:
        lit_t = "REAL" if kind is TokenKind.REAL_LIT else "DOUBLE"
        val_s = text.replace("D", "E").replace("d", "e")
        return SyntaxNode._fast(
            SourceSyntaxClass.LITERAL,
            (SyntaxField._fast("value", SyntaxScalar(val_s)),
             SyntaxField._fast("lit_type", SyntaxScalar(lit_t)),
             SyntaxField._fast("raw", _SYNTAX_ABSENT),
             SyntaxField._fast("kind_syntax", _NO_KIND_SUFFIX)),
            src_toks,
        )
    literal_type = _LITERAL_TYPE_MAP.get(kind, "UNKNOWN")
    raw: str | None = None
    value: str | int = text
    kind_syntax: NoKindSuffix | NumericKindSuffix | NamedKindSuffix = _NO_KIND_SUFFIX
    if kind is TokenKind.INTEGER_LIT:
        number, suffix = _split_kind_suffix(text)
        try:
            value = int(number)
        except ValueError:
            value = text
        kind_syntax = _kind_syntax(token, suffix)
    elif kind in (TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT):
        number, suffix = _split_kind_suffix(text)
        value = number.replace("D", "E").replace("d", "e")
        kind_syntax = _kind_syntax(token, suffix)
    elif kind in _BOZ_BASE_MAP:
        base = _BOZ_BASE_MAP[kind]
        raw_digits = _boz_digits(kind, text)
        try:
            value = int(raw_digits, base)
        except ValueError:
            value = text
        raw = _BOZ_PREFIX_MAP[base] + raw_digits
    return SyntaxNode._fast(
        SourceSyntaxClass.LITERAL,
        (SyntaxField._fast("value", SyntaxScalar(value)),
         SyntaxField._fast("lit_type", SyntaxScalar(literal_type)),
         SyntaxField._fast("raw", _SYNTAX_ABSENT if raw is None else SyntaxScalar(raw)),
         SyntaxField._fast("kind_syntax", kind_syntax)),
        src_toks,
    )


def _split_kind_suffix(text: str) -> tuple[str, str | None]:
    if "_" not in text:
        return text, None
    number, _, suffix = text.partition("_")
    return number, suffix or None


def _kind_syntax(
    token: ReadToken,
    suffix: str | None,
) -> NoKindSuffix | NumericKindSuffix | NamedKindSuffix:
    if suffix is None:
        return NoKindSuffix()
    separator = token.lexeme.find("_")
    if separator < 0:
        raise ValueError("lexer value contains a kind suffix absent from its lexeme")
    suffix_token = SyntaxTokenValue.from_read_token_range(
        token, separator + 1, len(token.lexeme), suffix)
    if suffix.isdecimal():
        return NumericKindSuffix(suffix_token)
    return NamedKindSuffix(SyntaxNameSyntax(suffix_token))


def _boz_digits(kind: TokenKind, text: str) -> str:
    if kind is TokenKind.HEX_LIT:
        if text and text[0] in "'\"":
            return text.rstrip("xX").strip("'\"")
        return text[1:].strip("'\"")
    return text[2:].strip("'\"")


def _logical_literal(token: ReadToken) -> SyntaxNode:
    text, suffix = _split_kind_suffix(token.value.upper())
    kind_syntax = _kind_syntax(token, suffix)
    return _node(
        SourceSyntaxClass.LITERAL,
        (SyntaxField._fast("value", SyntaxScalar(text == ".TRUE.")),
         SyntaxField._fast("lit_type", SyntaxScalar("LOGICAL")),
         SyntaxField._fast("kind_syntax", kind_syntax)),
        tokens=(SyntaxTokenValue.from_read_token(token),),
    )


def _character_prefix_literal(
    prefix: SyntaxTokenValue,
    string: ReadToken,
) -> SyntaxNode:
    value = prefix.value[:-1]
    prefix_token = _syntax_token_subrange(
        prefix, 0, len(prefix.lexeme) - 1, value)
    kind_prefix: NumericCharacterKindPrefix | NamedCharacterKindPrefix
    if value.isdecimal():
        kind_prefix = NumericCharacterKindPrefix(prefix_token)
    else:
        kind_prefix = NamedCharacterKindPrefix(SyntaxNameSyntax(prefix_token))
    string_syntax = SyntaxTokenValue.from_read_token(string)
    return _node(
        SourceSyntaxClass.LITERAL,
        (SyntaxField("value", SyntaxScalar(string.value)),
         SyntaxField("lit_type", SyntaxScalar("CHARACTER")),
         SyntaxField("character_kind_prefix", kind_prefix)),
        tokens=(prefix_token, string_syntax),
    )


def _syntax_token_subrange(
    token: SyntaxTokenValue,
    start: int,
    end: int,
    value: str,
) -> SyntaxTokenValue:
    if start < 0 or end <= start or end > len(token.lexeme):
        raise ValueError("syntax token subrange is outside its lexeme")
    lexeme = token.lexeme[start:end]
    slices = []
    offset = 0
    for source_slice in token.source_slices:
        source_end = offset + len(source_slice.spelling)
        overlap_start = max(start, offset)
        overlap_end = min(end, source_end)
        if overlap_start < overlap_end:
            from alforce.parser.production_cursor import SourceTokenSlice
            slices.append(SourceTokenSlice(
                source_slice.token,
                source_slice.start + overlap_start - offset,
                source_slice.start + overlap_end - offset,
            ))
        offset = source_end
    if token.source_id is not None and (
            "".join(part.spelling for part in slices) != lexeme):
        raise ValueError("syntax token subrange lacks exact canonical source slices")
    kind = TokenKind.INTEGER_LIT if value.isdecimal() else TokenKind.IDENTIFIER
    return SyntaxTokenValue(
        kind, value, lexeme, token.line, token.col, token.source_file,
        token.source_id, tuple(slices))


_EXPR_DISPATCH: dict[type[Any], Callable[[ExpressionKernel, ProductionMachine, MachineWorkItem, Any], ProductionEffect]] = {
    ExpressionFrame: ExpressionKernel._step_expression,
    PrimaryFrame: ExpressionKernel._step_primary,
    LiteralFrame: ExpressionKernel._dispatch_literal,
    TypeKindFrame: ExpressionKernel._step_type_kind,
    LengthValueFrame: ExpressionKernel._step_len_value,
    CharacterLengthFrame: ExpressionKernel._step_character_length,
    ExpressionListFrame: ExpressionKernel._step_expression_list,
    TypeParameterKeywordFrame: ExpressionKernel._dispatch_type_param_kw,
    TypeSpecFrame: ExpressionKernel._step_type_spec,
}


__all__ = ["ExpressionKernel"]


