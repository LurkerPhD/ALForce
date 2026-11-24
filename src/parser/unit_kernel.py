"""Iterative declaration, program-unit, and file step kernel for ProductionMachine."""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

from src.hir.semantic_values import GuardID
from src.hir.source_model import SourceSyntaxClass
from src.lexer.lexer import TokenKind
from src.parser.expression_kernel import ExpressionKernel, _call_expression, _node
from src.parser.production_cursor import BranchCursor, CanonicalTokenChoice, ReadToken
from src.parser.production_machine import (
    CallProductionEffect,
    CallSiteID,
    ContinueProductionEffect,
    DeclarationFrame,
    DeclarationPhase,
    MachineWorkItem,
    ParserScopeRef,
    ProductionEffect,
    ProductionID,
    ProductionMachine,
    ProgramFileFrame,
    ProgramFilePhase,
    ReadTokenEffect,
    ReturnPortID,
    ReturnValueEffect,
    SimpleStatementFrame,
    SimpleStatementPhase,
    TypeKindFrame,
    TypeKindPhase,
    UnitFrame,
    UnitPhase,
)
from src.parser.production_values import (
    BoundaryKind,
    SelectorProductionResult,
    StatementProductionResult,
    StatementResultKind,
    SyntaxAbsent,
    SyntaxBoundary,
    SyntaxBuildValue,
    SyntaxField,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
)
from src.parser.statement_kernel import StatementKernel, _node_stmt, _stmt_result

_UNIT_KINDS = frozenset({"PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE", "BLOCK"})
_UNIT_PREFIX_WORDS = frozenset({
    "PURE", "ELEMENTAL", "RECURSIVE", "IMPURE",
    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL", "CHARACTER",
})
_UNIT_END_WORDS = frozenset({
    "END", "ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDBLOCKDATA",
})


@dataclass(slots=True)
class UnitKernel:
    """Unified iterative step kernel from ProgramFile down to Expression."""

    _stmt_kernel: StatementKernel

    def __init__(self, stmt_kernel: StatementKernel | None = None) -> None:
        self._stmt_kernel = stmt_kernel or StatementKernel()

    @property
    def expr_kernel(self) -> ExpressionKernel:
        return self._stmt_kernel._expr_kernel

    def step(self, machine: ProductionMachine, item: MachineWorkItem) -> ProductionEffect:
        if item.stack is None:
            raise ValueError("unit kernel cannot step a completed root")
        frame = machine.stack_table.record(item.stack).frame
        frame_t = type(frame)
        if frame_t is DeclarationFrame:
            return self._step_declaration(machine, item, cast(DeclarationFrame, frame))
        if frame_t is UnitFrame:
            return self._step_unit(machine, item, cast(UnitFrame, frame))
        if frame_t is ProgramFileFrame:
            return self._step_program_file(machine, item, cast(ProgramFileFrame, frame))
        return self._stmt_kernel.step(machine, item)

    def parse_declaration(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_declaration(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_unit(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_unit(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_program_file(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_program_file(cursor, lexical_scope, active_guard)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def _step_program_file(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ProgramFileFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if frame.phase is ProgramFilePhase.NEXT_UNIT:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.units)))
            ident = machine.child_identity(
                item, ProductionID.PARSE_UNIT, CallSiteID.PROGRAM_UNIT, obs)
            child = UnitFrame(ident, UnitPhase.PREFIX)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=ProgramFilePhase.AFTER_UNIT))
        if frame.phase is ProgramFilePhase.AFTER_UNIT:
            if item.last_return is None:
                raise ValueError("program-file unit return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                return ContinueProductionEffect(frame.evolve(
                    phase=ProgramFilePhase.NEXT_UNIT,
                    units=(*frame.units, res.value),
                ))
            return ContinueProductionEffect(frame.evolve(phase=ProgramFilePhase.NEXT_UNIT))
        raise NotImplementedError(f"program-file phase {frame.phase.value}")

    def _step_unit(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: UnitFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is UnitPhase.PREFIX:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF before unit header")
            if obs.kind is TokenKind.KEYWORD:
                word = obs.value.upper()
                if word == "PURE":
                    return ContinueProductionEffect(frame.evolve(is_pure=True)) if not frame.is_pure else ReadTokenEffect(consume=True)
                if word == "ELEMENTAL":
                    return ContinueProductionEffect(frame.evolve(is_elemental=True)) if not frame.is_elemental else ReadTokenEffect(consume=True)
                if word in _UNIT_PREFIX_WORDS:
                    if not frame.return_type and word in (
                            "INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER"):
                        return ContinueProductionEffect(frame.evolve(return_type=word))
                    return ReadTokenEffect(consume=True)
                if word in _UNIT_KINDS:
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.NAME, unit_kind=word))
            raise ValueError(f"unexpected token in unit header prefix: {obs}")

        if frame.phase is UnitPhase.NAME:
            if (obs is not None and obs.kind is TokenKind.KEYWORD
                    and obs.value.upper() in (frame.unit_kind, "DATA")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.name:
                return ContinueProductionEffect(frame.evolve(name=obs.value))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.name and item.last_token != obs:
                return ReadTokenEffect(consume=True)
            if frame.unit_kind in ("SUBROUTINE", "FUNCTION") and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.PARAMS))
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.SUFFIX))

        if frame.phase is UnitPhase.PARAMS:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ","):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.PARAMS_ALT,
                    alternate_returns=frame.alternate_returns + 1,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.SUFFIX))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if not frame.params or frame.params[-1] != obs.value:
                    return ContinueProductionEffect(frame.evolve(
                        params=(*frame.params, obs.value)))
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in procedure dummy list: {obs}")

        if frame.phase is UnitPhase.PARAMS_ALT:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.PARAMS))

        if frame.phase is UnitPhase.SUFFIX:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (")", "("):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "RESULT":
                return ReadTokenEffect(consume=True)
            if (item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == "(" and obs is not None
                    and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.result_name):
                return ContinueProductionEffect(frame.evolve(result_name=obs.value))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.result_name and frame.result_name:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.BODY_LOOP))
            if obs is None:
                raise ValueError("unexpected EOF in unit header suffix")
            return ReadTokenEffect(consume=True)

        if frame.phase is UnitPhase.BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed {frame.unit_kind} unit at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.UNIT_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=UnitPhase.AFTER_BODY_CHILD))

        if frame.phase is UnitPhase.AFTER_BODY_CHILD:
            if item.last_return is None:
                raise ValueError("unit body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.BODY_LOOP,
                    body=(*frame.body, res.value),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONTAINS:
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.CONTAINS_LOOP, in_contains=True))
                if b.kind in (BoundaryKind.UNIT_END, BoundaryKind.CONSTRUCT_END):
                    return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE))
                raise ValueError(f"unexpected boundary {b.kind.value} inside {frame.unit_kind}")
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.BODY_LOOP))

        if frame.phase is UnitPhase.CONTAINS_LOOP:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "CONTAINS":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed CONTAINS in {frame.unit_kind}")
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in _UNIT_END_WORDS:
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE))
            ident = machine.child_identity(
                item, ProductionID.PARSE_UNIT, CallSiteID.UNIT_CONTAINED, obs)
            child_u = UnitFrame(ident, UnitPhase.PREFIX)
            return CallProductionEffect(
                child_u, ident.return_port, frame.evolve(phase=UnitPhase.AFTER_CONTAINED))

        if frame.phase is UnitPhase.AFTER_CONTAINED:
            if item.last_return is None:
                raise ValueError("contained unit return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.CONTAINS_LOOP,
                    contains=(*frame.contains, res.value),
                ))
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CONTAINS_LOOP))

        if frame.phase is UnitPhase.CLOSE:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return _stmt_result(_build_unit_node(frame))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_build_unit_node(frame))

        raise NotImplementedError(f"unit phase {frame.phase.value}")

    def _step_declaration(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: DeclarationFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is DeclarationPhase.ENTER:
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF in declaration")
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                w = obs.value.upper()
                if w == "USE":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.USE_STMT))
                if w in ("PUBLIC", "PRIVATE"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.ACCESS_STMT, decl_kind=w))
                if w == "IMPORT":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.IMPORT_STMT))
                if w == "IMPLICIT":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.IMPLICIT_STMT))
                if w in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_KIND,
                        var_type=("DOUBLE PRECISION" if w == "DOUBLE" else w),
                        is_polymorphic=(w == "CLASS"),
                    ))
            raise ValueError(f"unexpected token in declaration: {obs}")

        if frame.phase is DeclarationPhase.USE_STMT:
            return self._step_use_stmt(item, frame)

        if frame.phase is DeclarationPhase.ACCESS_STMT:
            return self._step_access_stmt(item, frame)

        if frame.phase is DeclarationPhase.IMPORT_STMT:
            return self._step_import_stmt(item, frame)

        if frame.phase is DeclarationPhase.IMPLICIT_STMT:
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.DECLARATION,
                (SyntaxField("var_type", SyntaxScalar("IMPLICIT_NONE")),),
                label=frame.stmt_label,
            ))

        if frame.phase is DeclarationPhase.WAIT_KIND:
            if (obs is not None and obs.kind is TokenKind.KEYWORD
                    and obs.value.upper() in ("INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS")):
                if obs.value.upper() == "COMPLEX" and frame.var_type == "DOUBLE PRECISION":
                    return ContinueProductionEffect(frame.evolve(var_type="DOUBLE COMPLEX"))
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.ATTRS, kind_selector=sel))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.var_type in ("TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_DERIVED_NAME))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND, CallSiteID.DECL_KIND_SELECTOR, obs)
                child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.var_type)
                return CallProductionEffect(child, ident.return_port, frame)
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))

        if frame.phase is DeclarationPhase.WAIT_DERIVED_NAME:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if frame.var_type in ("TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(var_type=obs.value))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
            raise ValueError(f"unexpected token in derived type spec: {obs}")

        if frame.phase is DeclarationPhase.ATTRS:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.VAR_LIST, has_double_colon=True))
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() in (
                        "PARAMETER", "SAVE", "ALLOCATABLE", "POINTER", "TARGET",
                        "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                        "INTENT", "IN", "OUT", "INOUT")):
                kw_u = obs.value.upper()
                if kw_u in ("IN", "OUT", "INOUT") and frame.attributes and frame.attributes[-1].startswith("INTENT"):
                    return ReadTokenEffect(consume=True)
                if not frame.attributes or frame.attributes[-1] != kw_u:
                    return ContinueProductionEffect(frame.evolve(
                        attributes=(*frame.attributes, kw_u)))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))

        if frame.phase is DeclarationPhase.VAR_LIST:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ","):
                return ReadTokenEffect(consume=True)
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if not frame.current_var_name and just_consumed and consumed is not None and consumed.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(current_var_name=consumed.value))
            if frame.current_var_name:
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_INIT))
                vnode = _node(
                    SourceSyntaxClass.VARIABLEINFO,
                    (
                        SyntaxField("name", SyntaxScalar(frame.current_var_name)),
                        SyntaxField("dimension", SyntaxSequence(frame.current_dims)),
                        SyntaxField("initial_value", SyntaxAbsent() if frame.current_init is None else frame.current_init),
                        SyntaxField("char_len", SyntaxScalar(0)),
                        SyntaxField("fortran_type", SyntaxAbsent()),
                    ),
                )
                return ContinueProductionEffect(frame.evolve(
                    variables=(*frame.variables, vnode),
                    current_var_name="",
                    current_dims=(),
                    current_init=None,
                ))
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return _stmt_result(_build_decl_node(frame))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in variable list: {obs}")

        if frame.phase is DeclarationPhase.WAIT_INIT:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.VAR_LIST,
                    current_init=cast(SyntaxBuildValue, item.last_return.value),
                ))
            if obs is None:
                raise ValueError("unexpected EOF in declaration initializer")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_INIT_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        raise NotImplementedError(f"declaration phase {frame.phase.value}")

    def _step_use_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        consumed = item.last_token
        just_consumed = consumed is not None and consumed != obs
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "USE" and not (
                just_consumed and consumed is not None and consumed.value.upper() == "USE"):
            return ReadTokenEffect(consume=True)
        if not frame.module_name:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("INTRINSIC", "NON_INTRINSIC"):
                return ContinueProductionEffect(frame.evolve(module_nature=obs.value.upper()))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "::"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(module_name=obs.value))
        if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                and obs.value == frame.module_name and not just_consumed):
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ONLY":
            return ContinueProductionEffect(frame.evolve(only_flag=True)) if not frame.only_flag else ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ":"):
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
            return ReadTokenEffect(consume=True)
        pairs_seq = SyntaxSequence(tuple(
            SyntaxSequence((SyntaxScalar(a), SyntaxScalar(b))) for a, b in frame.rename_pairs
        ))
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.USESTMT,
            (
                SyntaxField("module_name", SyntaxScalar(frame.module_name)),
                SyntaxField("only_flag", SyntaxScalar(frame.only_flag)),
                SyntaxField("rename_pairs", pairs_seq),
                SyntaxField("module_nature", SyntaxScalar(frame.module_nature)),
            ),
            label=frame.stmt_label,
        ))

    def _step_access_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("PUBLIC", "PRIVATE") and not (
                item.last_token is not None and item.last_token == obs):
            if item.last_token is None or item.last_token.value.upper() not in ("PUBLIC", "PRIVATE"):
                return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ","):
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            if not frame.access_names or frame.access_names[-1] != obs.value:
                return ContinueProductionEffect(frame.evolve(
                    access_names=(*frame.access_names, obs.value)))
            return ReadTokenEffect(consume=True)
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.ACCESSIBILITYSTMT,
            (
                SyntaxField("access", SyntaxScalar(frame.decl_kind)),
                SyntaxField("names", SyntaxSequence(tuple(SyntaxScalar(n) for n in frame.access_names))),
            ),
            label=frame.stmt_label,
        ))

    def _step_import_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IMPORT":
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ","):
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            if not frame.access_names or frame.access_names[-1] != obs.value:
                return ContinueProductionEffect(frame.evolve(
                    access_names=(*frame.access_names, obs.value)))
            return ReadTokenEffect(consume=True)
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.IMPORTSTMT,
            (
                SyntaxField("mode", SyntaxScalar(frame.import_mode)),
                SyntaxField("names", SyntaxSequence(tuple(SyntaxScalar(n) for n in frame.access_names))),
            ),
            label=frame.stmt_label,
        ))


def _build_decl_node(frame: DeclarationFrame) -> SyntaxNode:
    fields: list[SyntaxField] = [
        SyntaxField("var_type", SyntaxScalar(frame.var_type)),
        SyntaxField("is_polymorphic", SyntaxScalar(frame.is_polymorphic)),
        SyntaxField("variables", SyntaxSequence(frame.variables)),
        SyntaxField("attributes", SyntaxSequence(tuple(SyntaxScalar(a) for a in frame.attributes))),
    ]
    if frame.kind_selector is not None:
        fields.append(SyntaxField("kind_selector", frame.kind_selector))
    return _node_stmt(SourceSyntaxClass.DECLARATION, tuple(fields), label=frame.stmt_label)


def _build_unit_node(frame: UnitFrame) -> SyntaxNode:
    k = frame.unit_kind
    if k == "PROGRAM":
        return _node_stmt(
            SourceSyntaxClass.PROGRAM,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
            ),
            label=frame.stmt_label,
        )
    if k == "MODULE":
        return _node_stmt(
            SourceSyntaxClass.MODULE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
            ),
            label=frame.stmt_label,
        )
    if k == "BLOCK":
        return _node_stmt(
            SourceSyntaxClass.BLOCKDATA,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
            ),
            label=frame.stmt_label,
        )
    if k == "SUBROUTINE":
        return _node_stmt(
            SourceSyntaxClass.SUBROUTINE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("params", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.params))),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
                SyntaxField("alternate_returns", SyntaxScalar(frame.alternate_returns)),
                SyntaxField("is_elemental", SyntaxScalar(frame.is_elemental)),
                SyntaxField("is_pure", SyntaxScalar(frame.is_pure)),
                SyntaxField("is_bind_c", SyntaxScalar(frame.is_bind_c)),
                SyntaxField("bind_c_name", SyntaxScalar(frame.bind_c_name)),
            ),
            label=frame.stmt_label,
        )
    if k == "FUNCTION":
        return _node_stmt(
            SourceSyntaxClass.FUNCTION,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("params", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.params))),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
                SyntaxField("return_type", SyntaxScalar(frame.return_type)),
                SyntaxField("return_kind", SyntaxScalar(frame.return_kind)),
                SyntaxField("is_elemental", SyntaxScalar(frame.is_elemental)),
                SyntaxField("is_pure", SyntaxScalar(frame.is_pure)),
                SyntaxField("is_bind_c", SyntaxScalar(frame.is_bind_c)),
                SyntaxField("bind_c_name", SyntaxScalar(frame.bind_c_name)),
                SyntaxField("result_name", SyntaxScalar(frame.result_name)),
            ),
            label=frame.stmt_label,
        )
    raise ValueError(f"unsupported unit kind {k!r}")


__all__ = ["UnitKernel"]
