"""Iterative statement and construct step kernel shared across ordinary and guarded paths."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from src.hir.semantic_values import GuardID
from src.hir.source_model import SourceSyntaxClass
from src.lexer.lexer import TokenKind
from src.parser.expression_kernel import ExpressionKernel, _call_expression, _node
from src.parser.production_cursor import (
    BranchCursor,
    CanonicalTokenChoice,
)
from src.parser.production_machine import (
    CallProductionEffect,
    CallSiteID,
    CharacterLengthFrame,
    ContinueProductionEffect,
    DoConstructFrame,
    DoConstructPhase,
    ExpressionFrame,
    ExpressionListFrame,
    IfConstructFrame,
    IfConstructPhase,
    LengthValueFrame,
    LiteralFrame,
    MachineWorkItem,
    ParserScopeRef,
    PrimaryFrame,
    ProductionEffect,
    ProductionFrame,
    ProductionID,
    ProductionMachine,
    ReadTokenEffect,
    ReturnPortID,
    ReturnValueEffect,
    SimpleStatementFrame,
    SimpleStatementPhase,
    StatementBodyFrame,
    StatementBodyPhase,
    TypeKindFrame,
    TypeParameterKeywordFrame,
    TypeSpecFrame,
)
from src.parser.production_values import (
    BoundaryKind,
    NoKindSuffix,
    StatementProductionResult,
    StatementResultKind,
    SyntaxAbsent,
    SyntaxBoundary,
    SyntaxBuildValue,
    SyntaxField,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTokenValue,
)

_EXPRESSION_FRAME_TYPES = frozenset({
    ExpressionFrame,
    PrimaryFrame,
    LiteralFrame,
    TypeKindFrame,
    LengthValueFrame,
    CharacterLengthFrame,
    ExpressionListFrame,
    TypeParameterKeywordFrame,
    TypeSpecFrame,
})


def _char_token_value(token_text: object) -> str:
    s = str(token_text)
    if len(s) >= 2 and s[0] in "'\"" and s[-1] == s[0]:
        quote = s[0]
        return s[1:-1].replace(quote * 2, quote)
    return s


def _boundary_for_keyword(word: str) -> BoundaryKind | None:
    if word == "ELSEIF":
        return BoundaryKind.ELSE_IF
    if word == "ELSE":
        return BoundaryKind.ELSE
    if word == "ELSEWHERE":
        return BoundaryKind.ELSE_WHERE
    if word in ("ENDIF", "ENDDO", "END"):
        return BoundaryKind.CONSTRUCT_END
    if word == "CONTAINS":
        return BoundaryKind.CONTAINS
    if word == "CASE":
        return BoundaryKind.CASE
    return None


def _stmt_result(node: SyntaxNode) -> ReturnValueEffect:
    return ReturnValueEffect(StatementProductionResult(StatementResultKind.ONE_STATEMENT, node))


def _boundary_result(kind: BoundaryKind, label: int = 0) -> ReturnValueEffect:
    return ReturnValueEffect(
        StatementProductionResult(
            StatementResultKind.BOUNDARY,
            SyntaxBoundary(kind, label=(label if label > 0 else None)),
        )
    )


def _node_stmt(
    syntax_class: SourceSyntaxClass,
    fields: tuple[SyntaxField, ...],
    label: int = 0,
    tokens: tuple[SyntaxTokenValue, ...] = (),
) -> SyntaxNode:
    all_fields = (
        SyntaxField("label", SyntaxScalar(label)),
        *fields,
    )
    return _node(syntax_class, all_fields, tokens=tokens)


def _stmt_has_label(val: SyntaxBuildValue, target: int) -> bool:
    if type(val) is SyntaxNode:
        for f in val.fields:
            if f.key == "label" and type(f.value) is SyntaxScalar and f.value.value == target:
                return True
    return False


@dataclass(slots=True)
class StatementKernel:
    """Step registered statement, construct, and expression frames iteratively."""

    _expr_kernel: ExpressionKernel

    def __init__(self, expr_kernel: ExpressionKernel | None = None) -> None:
        self._expr_kernel = expr_kernel or ExpressionKernel()

    def step(self, machine: ProductionMachine, item: MachineWorkItem) -> ProductionEffect:
        if item.stack is None:
            raise ValueError("statement kernel cannot step a completed root")
        frame = machine.stack_table.record(item.stack).frame
        frame_t = type(frame)
        if frame_t in _EXPRESSION_FRAME_TYPES:
            return self._expr_kernel.step(machine, item)
        if frame_t is SimpleStatementFrame:
            return self._step_simple_statement(machine, item, cast(SimpleStatementFrame, frame))
        if frame_t is IfConstructFrame:
            return self._step_if_construct(machine, item, cast(IfConstructFrame, frame))
        if frame_t is DoConstructFrame:
            return self._step_do_construct(machine, item, cast(DoConstructFrame, frame))
        if frame_t is StatementBodyFrame:
            return self._step_statement_body(machine, item, cast(StatementBodyFrame, frame))
        raise TypeError("statement kernel received an unregistered frame")

    def parse_simple_statement(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_simple_statement(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_if_construct(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_if_construct(
            cursor, lexical_scope, active_guard,
            stmt_label=stmt_label, construct_name=construct_name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_do_construct(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_do_construct(
            cursor, lexical_scope, active_guard,
            stmt_label=stmt_label, construct_name=construct_name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_statement_body(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_statement_body(cursor, lexical_scope, active_guard)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def _step_simple_statement(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.pending_result is not None:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return _stmt_result(frame.pending_result)

        if frame.phase is SimpleStatementPhase.ENTER:
            if obs is None or obs.kind is TokenKind.EOF:
                return _boundary_result(BoundaryKind.EOF, frame.stmt_label)
            if obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if frame.stmt_label == 0 and obs.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                try:
                    lbl = int(obs.value)
                except ValueError:
                    lbl = 0
                if lbl > 0:
                    return ContinueProductionEffect(frame.evolve(stmt_label=lbl))
            if obs.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT) and frame.stmt_label > 0:
                return ReadTokenEffect(consume=True)

            if obs.kind is TokenKind.KEYWORD:
                word = obs.value.upper()
                bkind = _boundary_for_keyword(word)
                if bkind is not None:
                    return _boundary_result(bkind, frame.stmt_label)
                if word == "IF":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_IF_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    child: ProductionFrame = IfConstructFrame(
                        ident, IfConstructPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "DO":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_DO_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    child = DoConstructFrame(
                        ident, DoConstructPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word in ("CONTINUE", "CYCLE", "EXIT", "RETURN", "PAUSE", "GOTO", "ASSIGN"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind=word))
                if word == "STOP":
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_STOP_EXPR, is_error_stop=False))

            return _call_expression(
                machine, item,
                frame.evolve(phase=SimpleStatementPhase.AFTER_ASSIGN_LHS),
                obs, CallSiteID.ASSIGN_LHS, stop_at_logical=False, min_precedence=2,
            )

        if frame.phase is SimpleStatementPhase.WAIT_LEAF_END:
            return self._step_leaf_statement(item, frame)

        if frame.phase is SimpleStatementPhase.WAIT_STOP_EXPR:
            return self._step_stop_stmt(machine, item, frame)

        if frame.phase is SimpleStatementPhase.AFTER_ASSIGN_LHS:
            if item.last_return is None:
                raise ValueError("assignment lhs return missing")
            lhs_val = cast(SyntaxBuildValue, item.last_return.value)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>"):
                return ContinueProductionEffect(frame.evolve(
                    phase=SimpleStatementPhase.WAIT_ASSIGN_RHS,
                    lhs=lhs_val,
                    is_pointer_assign=(obs.value == "=>"),
                ))
            raise ValueError(f"expected '=' or '=>' after assignment target, got {obs}")

        if frame.phase is SimpleStatementPhase.WAIT_ASSIGN_RHS:
            if frame.lhs is None:
                raise ValueError("assignment missing lhs")
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=" and item.last_token != obs:
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == ">"
                    and item.last_token is not None and item.last_token.value == "="):
                return ContinueProductionEffect(frame.evolve(is_pointer_assign=True))
            if (obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == ">"
                    and frame.is_pointer_assign and item.last_token != obs):
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                rhs_val = cast(SyntaxBuildValue, item.last_return.value)
                cls = (SourceSyntaxClass.POINTERASSIGNMENT
                       if frame.is_pointer_assign else SourceSyntaxClass.ASSIGNMENT)
                fields: tuple[SyntaxField, ...] = (
                    SyntaxField("target", frame.lhs),
                    SyntaxField("value", rhs_val),
                )
                if cls is SourceSyntaxClass.ASSIGNMENT:
                    fields = (*fields, SyntaxField("is_assign_stmt", SyntaxScalar(False)))
                stmt_node = _node_stmt(cls, fields, label=frame.stmt_label)
                if frame.consume_eol:
                    return ContinueProductionEffect(frame.evolve(pending_result=stmt_node))
                return _stmt_result(stmt_node)
            if obs is None:
                raise ValueError("unexpected EOF before assignment rhs")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.ASSIGN_RHS,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is SimpleStatementPhase.RETURN:
            if item.last_return is None:
                raise ValueError("construct child return missing")
            return ReturnValueEffect(item.last_return.value)

        raise NotImplementedError(f"simple-statement phase {frame.phase.value}")

    def _step_leaf_statement(
        self,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        kind = frame.leaf_kind
        consumed = item.last_token
        just_consumed = consumed is not None and consumed != obs

        if kind in ("CONTINUE", "CYCLE", "EXIT"):
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == kind:
                return ReadTokenEffect(consume=True)
            if (kind in ("CYCLE", "EXIT") and just_consumed
                    and consumed is not None and consumed.kind is TokenKind.IDENTIFIER
                    and not frame.leaf_name):
                return ContinueProductionEffect(frame.evolve(leaf_name=consumed.value))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ReadTokenEffect(consume=True)
            fields: list[SyntaxField] = [SyntaxField("node_type", SyntaxScalar(kind))]
            if frame.leaf_name:
                fields.append(SyntaxField("loop_name", SyntaxScalar(frame.leaf_name)))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.ASTNODE, tuple(fields), label=frame.stmt_label))

        if kind == "PAUSE":
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.ASTNODE,
                (SyntaxField("node_type", SyntaxScalar("PAUSE")),),
                label=frame.stmt_label,
            ))

        if kind == "RETURN":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "RETURN" and not (
                    just_consumed and consumed is not None and consumed.value.upper() == "RETURN"):
                return ReadTokenEffect(consume=True)
            if just_consumed and consumed is not None:
                if consumed.kind is TokenKind.INTEGER_LIT and frame.leaf_int == 0:
                    return ContinueProductionEffect(frame.evolve(leaf_int=int(consumed.value)))
                if consumed.kind is TokenKind.IDENTIFIER and not frame.leaf_name:
                    return ContinueProductionEffect(frame.evolve(leaf_name=consumed.value))
            if obs is not None and obs.kind in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER) and frame.leaf_int == 0 and not frame.leaf_name:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.RETURN,
                (
                    SyntaxField("alternate_index", SyntaxScalar(frame.leaf_int)),
                    SyntaxField("alternate_var", SyntaxScalar(frame.leaf_name)),
                ),
                label=frame.stmt_label,
            ))

        if kind == "GOTO":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "GOTO":
                return ReadTokenEffect(consume=True)
            if just_consumed and consumed is not None and consumed.kind in (
                    TokenKind.INTEGER_LIT, TokenKind.LABEL) and frame.leaf_int == 0:
                return ContinueProductionEffect(frame.evolve(leaf_int=int(consumed.value)))
            if obs is not None and obs.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL) and frame.leaf_int == 0:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.GOTO,
                (
                    SyntaxField("target_label", SyntaxScalar(frame.leaf_int)),
                    SyntaxField("is_assigned", SyntaxScalar(False)),
                    SyntaxField("label_variable", SyntaxScalar("")),
                    SyntaxField("allowed_labels", SyntaxSequence(())),
                ),
                label=frame.stmt_label,
            ))

        if kind == "ASSIGN":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ASSIGN" and not (
                    just_consumed and consumed is not None and consumed.value.upper() == "ASSIGN"):
                return ReadTokenEffect(consume=True)
            if just_consumed and consumed is not None:
                if consumed.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL) and frame.leaf_int == 0 and not frame.leaf_name:
                    return ContinueProductionEffect(frame.evolve(leaf_int=int(consumed.value)))
                if consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    if frame.leaf_name or consumed.value.upper() not in ("ASSIGN", "TO"):
                        return ContinueProductionEffect(frame.evolve(leaf_name=frame.leaf_name + consumed.value))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ReadTokenEffect(consume=True)
            target_node = _node(
                SourceSyntaxClass.IDENTIFIER,
                (SyntaxField("name", SyntaxScalar(frame.leaf_name)),),
            )
            value_node = _node(
                SourceSyntaxClass.LITERAL,
                (
                    SyntaxField("value", SyntaxScalar(frame.leaf_int)),
                    SyntaxField("lit_type", SyntaxScalar("INTEGER")),
                    SyntaxField("raw", SyntaxAbsent()),
                    SyntaxField("kind_syntax", NoKindSuffix()),
                ),
            )
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.ASSIGNMENT,
                (
                    SyntaxField("target", target_node),
                    SyntaxField("value", value_node),
                    SyntaxField("is_assign_stmt", SyntaxScalar(True)),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"leaf statement {kind!r}")

    def _step_stop_stmt(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "STOP":
            return ReadTokenEffect(consume=True)
        if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
            code_val = cast(SyntaxBuildValue, item.last_return.value)
            # Match FortranParser.parse_stop: literal INTEGER/CHARACTER goes into Stop.message.
            if type(code_val) is SyntaxNode and code_val.syntax_class is SourceSyntaxClass.LITERAL:
                fmap = {f.key: f.value for f in code_val.fields}
                lt = fmap.get("lit_type")
                lv = fmap.get("value")
                if isinstance(lt, SyntaxScalar) and isinstance(lt.value, str):
                    lt_up = lt.value.upper()
                    if lt_up in ("INTEGER", "CHARACTER", "STRING") and isinstance(lv, SyntaxScalar):
                        msg = (
                            str(lv.value) if lt_up == "INTEGER"
                            else _char_token_value(lv.value)
                        )
                        return _stmt_result(_node_stmt(
                            SourceSyntaxClass.STOP,
                            (
                                SyntaxField("message", SyntaxScalar(msg)),
                                SyntaxField("code_expr", SyntaxAbsent()),
                            ),
                            label=frame.stmt_label,
                        ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.STOP,
                (
                    SyntaxField("message", SyntaxScalar("")),
                    SyntaxField("code_expr", code_val),
                ),
                label=frame.stmt_label,
            ))
        if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.STOP,
                (
                    SyntaxField("message", SyntaxScalar("")),
                    SyntaxField("code_expr", SyntaxAbsent()),
                ),
                label=frame.stmt_label,
            ))
        return _call_expression(
            machine, item, frame, obs, CallSiteID.STOP_CODE_EXPR,
            stop_at_logical=False, min_precedence=0,
        )

    def _step_if_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: IfConstructFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is IfConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IF":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in IF condition")
            return _call_expression(
                machine, item, frame.evolve(phase=IfConstructPhase.WAIT_COND),
                obs, CallSiteID.IF_CONDITION, stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is IfConstructPhase.WAIT_COND:
            if item.last_return is None:
                raise ValueError("IF condition missing")
            cond = cast(SyntaxBuildValue, item.last_return.value)
            return ContinueProductionEffect(
                frame.evolve(phase=IfConstructPhase.AFTER_COND, condition=cond))

        if frame.phase is IfConstructPhase.AFTER_COND:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "THEN":
                return ReadTokenEffect(consume=True)
            if (item.last_token is not None and item.last_token.kind is TokenKind.KEYWORD
                    and item.last_token.value.upper() == "THEN"):
                if obs is not None and obs.kind is TokenKind.EOL:
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=IfConstructPhase.BODY_LOOP))
            if obs is None:
                raise ValueError("unexpected EOF in single-line IF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.IF_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port,
                frame.evolve(phase=IfConstructPhase.WAIT_SINGLE_STMT))

        if frame.phase is IfConstructPhase.WAIT_SINGLE_STMT:
            if item.last_return is None:
                raise ValueError("single-line IF body statement missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if frame.condition is None:
                raise ValueError("IF missing condition")
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.IFBLOCK,
                (
                    SyntaxField("condition", frame.condition),
                    SyntaxField("then_body", SyntaxSequence((res.value,))),
                    SyntaxField("else_if_blocks", SyntaxSequence(())),
                    SyntaxField("else_body", SyntaxSequence(())),
                    SyntaxField("endif_label", SyntaxScalar(0)),
                ),
                label=frame.stmt_label,
            ))

        if frame.phase is IfConstructPhase.BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed IF construct at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.IF_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port,
                frame.evolve(phase=IfConstructPhase.AFTER_BODY_CHILD))

        if frame.phase is IfConstructPhase.AFTER_BODY_CHILD:
            if item.last_return is None:
                raise ValueError("IF body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                if frame.in_else:
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.BODY_LOOP,
                        else_body=(*frame.else_body, res.value),
                    ))
                if frame.in_elseif:
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.BODY_LOOP,
                        current_elseif_body=(*frame.current_elseif_body, res.value),
                    ))
                return ContinueProductionEffect(frame.evolve(
                    phase=IfConstructPhase.BODY_LOOP,
                    then_body=(*frame.then_body, res.value),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.ELSE_IF:
                    branches = frame.elseif_branches
                    if frame.in_elseif and frame.current_elseif_cond is not None:
                        branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.WAIT_ELSEIF_COND,
                        elseif_branches=branches,
                        current_elseif_cond=None,
                        current_elseif_body=(),
                        in_elseif=True,
                        in_else=False,
                    ))
                if b.kind is BoundaryKind.ELSE:
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.ELSE_BODY_LOOP,
                        in_else=False,
                    ))
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    branches = frame.elseif_branches
                    if frame.in_elseif and frame.current_elseif_cond is not None:
                        branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.RETURN,
                        elseif_branches=branches,
                        current_elseif_cond=None,
                        current_elseif_body=(),
                        endif_label=b.label or 0,
                    ))
                raise ValueError(f"unexpected boundary {b.kind.value} inside IF construct")
            return ContinueProductionEffect(frame.evolve(phase=IfConstructPhase.BODY_LOOP))

        if frame.phase is IfConstructPhase.ELSE_BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ELSE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IF":
                branches = frame.elseif_branches
                if frame.in_elseif and frame.current_elseif_cond is not None:
                    branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                return ContinueProductionEffect(frame.evolve(
                    phase=IfConstructPhase.WAIT_ELSEIF_COND,
                    elseif_branches=branches,
                    current_elseif_cond=None,
                    current_elseif_body=(),
                    in_elseif=True,
                    in_else=False,
                ))
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(
                phase=IfConstructPhase.BODY_LOOP,
                in_else=True,
                in_elseif=False,
            ))

        if frame.phase is IfConstructPhase.WAIT_ELSEIF_COND:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ELSEIF", "ELSE", "IF"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in ELSE IF condition")
            return _call_expression(
                machine, item, frame.evolve(phase=IfConstructPhase.AFTER_ELSEIF_COND),
                obs, CallSiteID.IF_ELSEIF_CONDITION, stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is IfConstructPhase.AFTER_ELSEIF_COND:
            if item.last_return is not None and frame.current_elseif_cond is None:
                cond = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(current_elseif_cond=cond))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "THEN":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=IfConstructPhase.BODY_LOOP))

        if frame.phase is IfConstructPhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                if frame.condition is None:
                    raise ValueError("IF construct missing condition")
                elseif_seq = SyntaxSequence(tuple(
                    SyntaxSequence((c, SyntaxSequence(b))) for c, b in frame.elseif_branches
                ))
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.IFBLOCK,
                    (
                        SyntaxField("condition", frame.condition),
                        SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                        SyntaxField("else_if_blocks", elseif_seq),
                        SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                        SyntaxField("endif_label", SyntaxScalar(frame.endif_label)),
                    ),
                    label=frame.stmt_label,
                ))
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDIF", "END", "IF"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name and obs.value.lower() == frame.construct_name.lower():
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if frame.condition is None:
                raise ValueError("IF construct missing condition")
            elseif_seq = SyntaxSequence(tuple(
                SyntaxSequence((c, SyntaxSequence(b))) for c, b in frame.elseif_branches
            ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.IFBLOCK,
                (
                    SyntaxField("condition", frame.condition),
                    SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                    SyntaxField("else_if_blocks", elseif_seq),
                    SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                    SyntaxField("endif_label", SyntaxScalar(frame.endif_label)),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"if-construct phase {frame.phase.value}")

    def _step_do_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: DoConstructFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is DoConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "DO":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT and frame.end_label == 0:
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONTROL, end_label=int(obs.value)))
            return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.CONTROL))

        if frame.phase is DoConstructPhase.CONTROL:
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT and frame.end_label != 0 and item.last_token != obs:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unclosed DO construct at EOF")
            if obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "WHILE":
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_WHILE_COND, is_do_while=True))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.var_name:
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_START, var_name=obs.value))
            raise ValueError(f"unexpected token in DO header: {obs}")

        if frame.phase is DoConstructPhase.WAIT_WHILE_COND:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "WHILE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and frame.while_cond is None:
                cond = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(while_cond=cond))
            if frame.while_cond is not None:
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.EOL:
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if obs is None:
                raise ValueError("unexpected EOF in DO WHILE condition")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.WAIT_START:
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value == frame.var_name and item.last_token != obs):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and frame.start_expr is None:
                start_val = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_END, start_expr=start_val))
            if obs is None:
                raise ValueError("unexpected EOF in DO start expr")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.WAIT_END:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and frame.end_expr is None:
                end_val = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_STEP, end_expr=end_val))
            if obs is None:
                raise ValueError("unexpected EOF in DO end expr")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.WAIT_STEP:
            if (item.last_return is not None
                    and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY
                    and frame.step_expr is None and item.last_token is None):
                return ContinueProductionEffect(frame.evolve(
                    step_expr=cast(SyntaxBuildValue, item.last_return.value)))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if frame.step_expr is not None or (item.last_token is not None and item.last_token.kind is TokenKind.EOL):
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if (obs is not None and item.last_token is not None
                    and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ","):
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                    stop_at_logical=False, min_precedence=0,
                )
            return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))

        if frame.phase is DoConstructPhase.BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed DO construct at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.DO_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port,
                frame.evolve(phase=DoConstructPhase.AFTER_BODY_CHILD))

        if frame.phase is DoConstructPhase.AFTER_BODY_CHILD:
            if item.last_return is None:
                raise ValueError("DO body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                new_body = (*frame.body, res.value)
                if frame.end_label > 0 and _stmt_has_label(res.value, frame.end_label):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DoConstructPhase.RETURN, body=new_body))
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.BODY_LOOP, body=new_body))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DoConstructPhase.RETURN))
                raise ValueError(f"unexpected boundary {b.kind.value} inside DO construct")
            return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))

        if frame.phase is DoConstructPhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.DOLOOP,
                    (
                        SyntaxField("var_name", SyntaxScalar(frame.var_name)),
                        SyntaxField("start", SyntaxAbsent() if frame.start_expr is None else frame.start_expr),
                        SyntaxField("end", SyntaxAbsent() if frame.end_expr is None else frame.end_expr),
                        SyntaxField("step", SyntaxAbsent() if frame.step_expr is None else frame.step_expr),
                        SyntaxField("body", SyntaxSequence(frame.body)),
                        SyntaxField("stmt_label", SyntaxScalar(frame.stmt_label)),
                        SyntaxField("is_do_while", SyntaxScalar(frame.is_do_while)),
                        SyntaxField("while_condition", SyntaxAbsent() if frame.while_cond is None else frame.while_cond),
                        SyntaxField("construct_name", SyntaxScalar(frame.construct_name)),
                    ),
                    label=frame.end_label,
                ))
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDDO", "END", "DO"):
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name
                    and obs.value.lower() == frame.construct_name.lower()):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.DOLOOP,
                (
                    SyntaxField("var_name", SyntaxScalar(frame.var_name)),
                    SyntaxField("start", SyntaxAbsent() if frame.start_expr is None else frame.start_expr),
                    SyntaxField("end", SyntaxAbsent() if frame.end_expr is None else frame.end_expr),
                    SyntaxField("step", SyntaxAbsent() if frame.step_expr is None else frame.step_expr),
                    SyntaxField("body", SyntaxSequence(frame.body)),
                    SyntaxField("stmt_label", SyntaxScalar(frame.stmt_label)),
                    SyntaxField("is_do_while", SyntaxScalar(frame.is_do_while)),
                    SyntaxField("while_condition", SyntaxAbsent() if frame.while_cond is None else frame.while_cond),
                    SyntaxField("construct_name", SyntaxScalar(frame.construct_name)),
                ),
                label=frame.end_label,
            ))

        raise NotImplementedError(f"do-construct phase {frame.phase.value}")

    def _step_statement_body(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: StatementBodyFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if frame.phase is StatementBodyPhase.NEXT_STMT:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.STMT_BODY_CHILD, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=StatementBodyPhase.AFTER_STMT))
        if frame.phase is StatementBodyPhase.AFTER_STMT:
            if item.last_return is None:
                raise ValueError("statement-body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                return ContinueProductionEffect(frame.evolve(
                    phase=StatementBodyPhase.NEXT_STMT,
                    items=(*frame.items, res.value),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
            return ContinueProductionEffect(frame.evolve(phase=StatementBodyPhase.NEXT_STMT))
        raise NotImplementedError(f"statement-body phase {frame.phase.value}")


__all__ = ["StatementKernel"]
