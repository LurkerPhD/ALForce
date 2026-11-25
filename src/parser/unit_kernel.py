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
    InterfaceFrame,
    InterfacePhase,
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
    TypeDeclFrame,
    TypeDeclPhase,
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

_UNIT_KINDS = frozenset({"PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE", "SUBMODULE", "BLOCK"})
_UNIT_PREFIX_WORDS = frozenset({
    "PURE", "ELEMENTAL", "RECURSIVE", "IMPURE",
    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL", "CHARACTER",
})
_UNIT_END_WORDS = frozenset({
    "END", "ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDSUBMODULE", "ENDBLOCKDATA",
})


def _looks_like_unit_header(cursor: BranchCursor) -> bool:
    """Read-only single-line scan to distinguish `INTEGER FUNCTION f()` from `INTEGER :: x`."""
    cur = cursor
    paren_depth = 0
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                tok.kind is TokenKind.DELIMITER and tok.value == ";"):
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value == "(":
            paren_depth += 1
        elif tok.kind is TokenKind.DELIMITER and tok.value == ")" and paren_depth > 0:
            paren_depth -= 1
        elif paren_depth == 0:
            if tok.kind is TokenKind.DELIMITER and tok.value in (":", "::", ",", "="):
                return False
            if tok.kind is TokenKind.OPERATOR and tok.value == "=":
                return False
            if tok.kind is TokenKind.KEYWORD and tok.value.upper() in _UNIT_KINDS:
                return True
        _, cur = cur.advance()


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
        if frame_t is TypeDeclFrame:
            return self._step_type_decl(machine, item, cast(TypeDeclFrame, frame))
        if frame_t is InterfaceFrame:
            return self._step_interface(machine, item, cast(InterfaceFrame, frame))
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
            if (not frame.unit_kind and not frame.return_type and not frame.is_pure
                    and not frame.is_elemental and not _looks_like_unit_header(item.cursor)):
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.BODY_LOOP, unit_kind="PROGRAM", name="main"))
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
                if word == "MODULE":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind is TokenKind.KEYWORD
                            and nxt_tok.value.upper() in ("SUBROUTINE", "FUNCTION", *_UNIT_PREFIX_WORDS)):
                        return ReadTokenEffect(consume=True)
                if word == "SUBMODULE":
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.SUBMODULE_PARENT, unit_kind="SUBMODULE", header_line=obs.line))
                if word in _UNIT_KINDS:
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.NAME, unit_kind=word, header_line=obs.line))
            if frame.return_type or frame.is_pure or frame.is_elemental:
                return ReadTokenEffect(consume=True)
            # Implicit main program without PROGRAM header:
            return ContinueProductionEffect(frame.evolve(
                phase=UnitPhase.BODY_LOOP, unit_kind="PROGRAM", name="main"))

        if frame.phase is UnitPhase.SUBMODULE_PARENT:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "SUBMODULE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if not frame.ancestor_module:
                    return ContinueProductionEffect(frame.evolve(ancestor_module=obs.value))
                if obs.value == frame.ancestor_module and item.last_token != obs:
                    return ReadTokenEffect(consume=True)
                if not frame.parent_submodule:
                    return ContinueProductionEffect(frame.evolve(parent_submodule=obs.value))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.NAME))
            raise ValueError(f"unexpected token in SUBMODULE parent identifier: {obs}")

        if frame.phase is UnitPhase.NAME:
            if (obs is not None and obs.kind is TokenKind.KEYWORD
                    and obs.value.upper() in (frame.unit_kind, "DATA")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.name:
                return ContinueProductionEffect(frame.evolve(name=obs.value))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.name and item.last_token != obs:
                return ReadTokenEffect(consume=True)
            if frame.unit_kind in ("SUBROUTINE", "FUNCTION", "ENTRY") and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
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
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "BIND":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (")", "("):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "RESULT":
                return ReadTokenEffect(consume=True)
            if (item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == "(" and obs is not None
                    and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value.upper() != "C"
                    and not frame.result_name):
                return ContinueProductionEffect(frame.evolve(result_name=obs.value))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.result_name and frame.result_name:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                if frame.unit_kind == "ENTRY":
                    return _stmt_result(_build_unit_node(frame))
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.BODY_LOOP))
            if obs is None or obs.kind is TokenKind.EOF:
                if frame.unit_kind == "ENTRY":
                    return _stmt_result(_build_unit_node(frame))
                raise ValueError("unexpected EOF in unit header suffix")
            return ReadTokenEffect(consume=True)

        if frame.phase is UnitPhase.BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                if frame.unit_kind == "PROGRAM":
                    return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE))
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
            if frame.decl_kind == "ENUM":
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.SPEC_STMT, var_type="INTEGER", attributes=("PARAMETER",)))
            if frame.decl_kind == "CRAY_POINTER":
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.SPEC_STMT))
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
                if w in ("PARAMETER", "DIMENSION", "COMMON", "EQUIVALENCE", "SAVE",
                         "EXTERNAL", "INTRINSIC", "NAMELIST", "DATA",
                         "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "VALUE",
                         "INTENT", "CONTIGUOUS", "VOLATILE", "ASYNCHRONOUS", "PROTECTED"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind=w, var_type=w))
                if w.startswith("DIMENSION") and len(w) > 9:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind="DIMENSION", var_type="DIMENSION"))
                if w in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
                         "CHARACTER", "TYPE", "CLASS", "BYTE", "DOUBLECOMPLEX", "RECORD", "PROCEDURE"):
                    vt = (
                        "DOUBLE PRECISION" if w in ("DOUBLE", "DOUBLEPRECISION")
                        else ("DOUBLE COMPLEX" if w == "DOUBLECOMPLEX" else w)
                    )
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_KIND,
                        var_type=vt,
                        is_polymorphic=(w == "CLASS"),
                    ))
            raise ValueError(f"unexpected token in declaration: {obs}")

        if frame.phase is DeclarationPhase.USE_STMT:
            return self._step_use_stmt(item, frame)

        if frame.phase is DeclarationPhase.ACCESS_STMT:
            return self._step_access_stmt(item, frame)

        if frame.phase is DeclarationPhase.IMPORT_STMT:
            return self._step_import_stmt(item, frame)

        if frame.phase is DeclarationPhase.SPEC_STMT:
            return self._step_spec_stmt(machine, item, frame)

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
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_STAR_SPEC))
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.ATTRS, kind_selector=sel))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.var_type in ("TYPE", "CLASS", "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_DERIVED_NAME))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND, CallSiteID.DECL_KIND_SELECTOR, obs)
                child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.var_type)
                return CallProductionEffect(child, ident.return_port, frame)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/" and frame.var_type == "RECORD":
                return ReadTokenEffect(consume=True)
            if (frame.var_type == "RECORD" and item.last_token is not None
                    and item.last_token.kind is TokenKind.OPERATOR and item.last_token.value == "/"
                    and obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                return ContinueProductionEffect(frame.evolve(var_type=obs.value))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/" and frame.var_type not in ("INTEGER", "REAL", "DOUBLE PRECISION", "DOUBLE COMPLEX", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS", "BYTE", "RECORD", "PROCEDURE"):
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))

        if frame.phase is DeclarationPhase.WAIT_STAR_SPEC:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                if obs.value == ")":
                    return ReadTokenEffect(consume=True)
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                n = int(obs.value)
                if frame.var_type == "CHARACTER":
                    return ContinueProductionEffect(frame.evolve(
                        length_val=n, length_specified=True)) if frame.length_val != n else ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(
                    kind_val=n)) if frame.kind_val != n else ReadTokenEffect(consume=True)
            if item.last_token is not None and item.last_token.kind is TokenKind.INTEGER_LIT:
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                if frame.var_type == "CHARACTER":
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.ATTRS, length_specified=True))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))

        if frame.phase is DeclarationPhase.WAIT_DERIVED_NAME:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if item.last_token is not None and item.last_token.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and item.last_token.value.upper() in ("TYPE", "CLASS", "PROCEDURE") and frame.kind_val == 0:
                    return ReadTokenEffect(consume=True)
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.var_type in ("TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(var_type="CLASS(*)"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                if frame.var_type in ("TYPE", "CLASS", "PROCEDURE") and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    new_vt = f"{frame.var_type}({obs.value})" if frame.var_type == "PROCEDURE" else obs.value
                    return ContinueProductionEffect(frame.evolve(var_type=new_vt))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                _, nc = item.cursor.advance()
                nt = nc.peek()
                if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == ")":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
            if obs is not None and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER) and obs.value in ("=", ","):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in derived type spec: {obs}")

        if frame.phase is DeclarationPhase.ATTRS:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.VAR_LIST, has_double_colon=True))
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "DIMENSION"):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM, dim_for_attr=True))
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() in ("IN", "OUT", "INOUT")
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == "("
                    and frame.attributes and frame.attributes[-1] == "INTENT"):
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() in (
                        "PARAMETER", "SAVE", "ALLOCATABLE", "POINTER", "TARGET",
                        "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                        "PUBLIC", "PRIVATE", "CONTIGUOUS", "VOLATILE",
                        "ASYNCHRONOUS", "PROTECTED", "INTENT")
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == ","):
                kw_u = obs.value.upper()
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
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ContinueProductionEffect(frame.evolve(in_var_star_len=True)) if not frame.in_var_star_len else ReadTokenEffect(consume=True)
                if frame.in_var_star_len:
                    if just_consumed and consumed is not None and consumed.kind is TokenKind.INTEGER_LIT:
                        return ContinueProductionEffect(frame.evolve(
                            length_val=int(consumed.value), length_specified=True,
                            in_var_star_len=False))
                    if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                        return ReadTokenEffect(consume=True)
                    if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                        return ReadTokenEffect(consume=True)
                    if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                        return ReadTokenEffect(consume=True)
                    if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF, TokenKind.DELIMITER, TokenKind.OPERATOR):
                        return ReadTokenEffect(consume=True)
                    return ContinueProductionEffect(frame.evolve(in_var_star_len=False))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM, dim_for_attr=False))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>") and frame.current_init is None:
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_INIT))
                if (frame.decl_kind != "COMMON" and obs is not None
                        and obs.kind is TokenKind.OPERATOR and obs.value == "/" and frame.current_init is None):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_INIT, in_data_vals=True))
                dims_to_use = frame.current_dims or frame.decl_dims
                vnode = _node(
                    SourceSyntaxClass.VARIABLEINFO,
                    (
                        SyntaxField("name", SyntaxScalar(frame.current_var_name)),
                        SyntaxField("dimension", SyntaxSequence(dims_to_use)),
                        SyntaxField("initial_value", SyntaxAbsent() if frame.current_init is None else frame.current_init),
                        SyntaxField("char_len", SyntaxScalar(frame.length_val if frame.var_type == "CHARACTER" else 0)),
                        SyntaxField("fortran_type", SyntaxAbsent()),
                    ),
                )
                return ContinueProductionEffect(frame.evolve(
                    variables=(*frame.variables, vnode),
                    current_var_name="",
                    current_dims=(),
                    current_init=None,
                ))
            if frame.decl_kind in ("COMMON", "SAVE") and obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                if frame.decl_kind == "SAVE":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.SPEC_STMT, common_name=""))
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value in (";", ")")):
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                return _stmt_result(_build_decl_node(frame))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in variable list: {obs}")

        if frame.phase is DeclarationPhase.WAIT_DIM:
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "DIMENSION"):
                return ReadTokenEffect(consume=True)
            if (item.last_return is not None
                    and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY):
                dim_e = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM_HI, dim_low=dim_e, in_dim_range=True))
                target_dims = frame.decl_dims if frame.dim_for_attr else frame.current_dims
                if not target_dims or target_dims[-1] is not dim_e:
                    if frame.dim_for_attr:
                        return ContinueProductionEffect(frame.evolve(decl_dims=(*frame.decl_dims, dim_e)))
                    return ContinueProductionEffect(frame.evolve(current_dims=(*frame.current_dims, dim_e)))
            if item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ")":
                next_p = (
                    DeclarationPhase.SPEC_STMT if frame.decl_kind == "CRAY_POINTER"
                    else DeclarationPhase.ATTRS if frame.dim_for_attr
                    else DeclarationPhase.VAR_LIST
                )
                return ContinueProductionEffect(frame.evolve(phase=next_p, dim_for_attr=False))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")"):
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and (item.last_token is None or item.last_token.kind is not TokenKind.DELIMITER or item.last_token.value not in ("(", ","))):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM_HI, dim_low=SyntaxAbsent(), in_dim_range=True))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM_HI, dim_low=SyntaxScalar("*")))
            if obs is None:
                raise ValueError("unexpected EOF in dimension list")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_DIM_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DeclarationPhase.WAIT_DIM_HI:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                hi_e = cast(SyntaxBuildValue, item.last_return.value)
                lo_e = frame.dim_low if frame.dim_low is not None else SyntaxScalar(1)
                pair = SyntaxSequence((lo_e, hi_e))
                if frame.dim_for_attr:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM, decl_dims=(*frame.decl_dims, pair),
                        dim_low=None, in_dim_range=False))
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM, current_dims=(*frame.current_dims, pair),
                    dim_low=None, in_dim_range=False))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")"):
                deferred_dim: SyntaxBuildValue = (
                    SyntaxScalar("*") if frame.dim_low == SyntaxScalar("*") else SyntaxScalar(":")
                )
                if frame.dim_for_attr:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM, decl_dims=(*frame.decl_dims, deferred_dim),
                        dim_low=None, in_dim_range=False))
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM, current_dims=(*frame.current_dims, deferred_dim),
                    dim_low=None, in_dim_range=False))
            if obs is None:
                raise ValueError("unexpected EOF in dimension upper bound")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_DIM_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DeclarationPhase.WAIT_INIT:
            if frame.in_data_vals:
                if (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR
                        and item.last_token.value == "/" and frame.current_init is not None):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.VAR_LIST, in_data_vals=False))
                if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                        obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.VAR_LIST, in_data_vals=False))
                if obs.kind is TokenKind.OPERATOR and obs.value == "/":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ReadTokenEffect(consume=True)
                if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                    return ContinueProductionEffect(frame.evolve(
                        current_init=cast(SyntaxBuildValue, item.last_return.value)))
                if obs is None or obs.kind is TokenKind.EOF:
                    raise ValueError("unexpected EOF in inline DATA initializer")
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.DECL_INIT_EXPR,
                    stop_at_logical=False, min_precedence=10,
                )
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>", ">"):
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
                if not frame.module_nature:
                    return ContinueProductionEffect(frame.evolve(module_nature=obs.value.upper()))
                return ReadTokenEffect(consume=True)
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
            wu = obs.value.upper()
            if wu in ("OPERATOR", "ASSIGNMENT"):
                return ContinueProductionEffect(frame.evolve(decl_kind=f"{frame.decl_kind}_OP")) if not frame.decl_kind.endswith("_OP") else ReadTokenEffect(consume=True)
            if not frame.access_names or frame.access_names[-1] != obs.value:
                return ContinueProductionEffect(frame.evolve(
                    access_names=(*frame.access_names, obs.value)))
            return ReadTokenEffect(consume=True)
        if frame.decl_kind.endswith("_OP") and obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (obs.kind is TokenKind.DELIMITER and obs.value == ";"):
            if obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(decl_kind=frame.decl_kind[:-3]))
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
            return ReadTokenEffect(consume=True)
        acc = frame.decl_kind[:-3] if frame.decl_kind.endswith("_OP") else frame.decl_kind
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.ACCESSIBILITYSTMT,
            (
                SyntaxField("access", SyntaxScalar(acc)),
                SyntaxField("names", SyntaxSequence(tuple(SyntaxScalar(n) for n in frame.access_names))),
            ),
            label=frame.stmt_label,
        ))

    def _step_spec_stmt(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: DeclarationFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        dk = frame.decl_kind
        if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == dk and not (
                item.last_token is not None and item.last_token.value.upper() == dk):
            return ReadTokenEffect(consume=True)
        if dk == "ENUM":
            if obs is None or obs.kind is TokenKind.EOF:
                return _stmt_result(_build_decl_node(frame))
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            in_list = frame.common_name == "ENUMERATOR"
            if (just_consumed and consumed is not None and not in_list
                    and consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and consumed.value.upper() == "ENUMERATOR"):
                return ContinueProductionEffect(frame.evolve(common_name="ENUMERATOR"))
            if in_list and frame.current_var_name:
                if just_consumed and consumed is not None and consumed.kind is TokenKind.INTEGER_LIT:
                    val = int(consumed.value)
                    return ContinueProductionEffect(frame.evolve(
                        variables=(*frame.variables, _enumerator_node(frame.current_var_name, val)),
                        current_var_name="", kind_val=val + 1))
                if just_consumed and consumed is not None and consumed.value == "=":
                    if obs.kind is not TokenKind.INTEGER_LIT:
                        raise ValueError("ENUMERATOR value must be an integer literal")
                    return ReadTokenEffect(consume=True)
                if obs.kind is TokenKind.OPERATOR and obs.value == "=":
                    return ReadTokenEffect(consume=True)
                if obs.kind is TokenKind.EOL or (
                        obs.kind is TokenKind.DELIMITER and obs.value == ","):
                    return ContinueProductionEffect(frame.evolve(
                        variables=(*frame.variables, _enumerator_node(
                            frame.current_var_name, frame.kind_val)),
                        current_var_name="", kind_val=frame.kind_val + 1))
                raise ValueError(f"unexpected token in ENUMERATOR list: {obs}")
            if (in_list and just_consumed and consumed is not None
                    and consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                return ContinueProductionEffect(frame.evolve(current_var_name=consumed.value))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("END", "ENDENUM"):
                return ContinueProductionEffect(frame.evolve(decl_kind="ENUM_END"))
            if in_list and obs.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(common_name=""))
            return ReadTokenEffect(consume=True)
        if dk == "ENUM_END":
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            return _stmt_result(_build_decl_node(frame.evolve(kind_val=0)))
        if dk in ("PARAMETER", "SAVE", "EXTERNAL", "INTRINSIC", "DIMENSION",
                  "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "VALUE",
                  "INTENT", "CONTIGUOUS", "VOLATILE", "ASYNCHRONOUS", "PROTECTED"):
            if (dk == "DIMENSION" and obs is not None and obs.kind is TokenKind.IDENTIFIER
                    and obs.value.upper().startswith("DIMENSION") and len(obs.value) > 9):
                if not frame.current_var_name:
                    return ContinueProductionEffect(frame.evolve(current_var_name=obs.value[9:]))
                return ReadTokenEffect(consume=True)
            if dk == "PARAMETER" and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if dk == "INTENT" and obs is not None and (
                    (obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"))
                    or (obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("IN", "OUT", "INOUT"))):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))
        if dk in ("COMMON", "NAMELIST"):
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("/", "//"):
                return ReadTokenEffect(consume=True)
            if (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR
                    and item.last_token.value == "/"):
                if frame.common_name:
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return ContinueProductionEffect(frame.evolve(common_name=obs.value))
            if (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR
                    and item.last_token.value == "//"):
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.common_name and frame.common_name:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))
        if dk == "DATA":
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                if frame.in_data_vals:
                    if not frame.data_values or frame.data_values[-1] is not ev:
                        next_in = False if (obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/") else True
                        return ContinueProductionEffect(frame.evolve(
                            data_values=(*frame.data_values, ev), in_data_vals=next_in))
                elif not frame.decl_dims or frame.decl_dims[-1] is not ev:
                    next_in = True if (obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/") else False
                    return ContinueProductionEffect(frame.evolve(
                        decl_dims=(*frame.decl_dims, ev), in_data_vals=next_in))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.DATASTMT,
                    (
                        SyntaxField("targets", SyntaxSequence(frame.decl_dims)),
                        SyntaxField("values", SyntaxSequence(frame.data_values)),
                        SyntaxField("groups", SyntaxSequence(())),
                        SyntaxField("target_groups", SyntaxSequence(())),
                        SyntaxField("value_groups", SyntaxSequence(())),
                    ),
                    label=frame.stmt_label,
                ))
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_INIT_EXPR,
                stop_at_logical=False, min_precedence=10,
            )
        if dk == "CRAY_POINTER":
            if not frame.has_double_colon:
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "POINTER":
                    return ContinueProductionEffect(frame.evolve(has_double_colon=True)) if (
                        item.last_token is not None and item.last_token.value.upper() == "POINTER"
                    ) else ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(has_double_colon=True))
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if just_consumed and consumed is not None and consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if not frame.common_name:
                    return ContinueProductionEffect(frame.evolve(common_name=consumed.value))
                if not frame.current_var_name:
                    return ContinueProductionEffect(frame.evolve(current_var_name=consumed.value))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.common_name and frame.current_var_name:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM, dim_for_attr=False))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                if frame.common_name and frame.current_var_name:
                    pair = SyntaxSequence((
                        SyntaxScalar(frame.common_name),
                        SyntaxScalar(frame.current_var_name),
                        SyntaxSequence(frame.current_dims),
                    ))
                    return ContinueProductionEffect(frame.evolve(
                        data_values=(*frame.data_values, pair),
                        common_name="",
                        current_var_name="",
                        current_dims=(),
                    ))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.POINTERSTMT,
                (SyntaxField("pairs", SyntaxSequence(frame.data_values)),),
                label=frame.stmt_label,
            ))
        if dk == "EQUIVALENCE":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ",", ")"):
                if obs.value == ")" and frame.decl_dims:
                    grp = SyntaxSequence(frame.decl_dims)
                    return ContinueProductionEffect(frame.evolve(
                        data_values=(*frame.data_values, grp), decl_dims=()))
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.EQUIVALENCE,
                    (SyntaxField("groups", SyntaxSequence(frame.data_values)),),
                    label=frame.stmt_label,
                ))
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                if not frame.decl_dims or frame.decl_dims[-1] is not ev:
                    return ContinueProductionEffect(frame.evolve(decl_dims=(*frame.decl_dims, ev)))
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_DIM_EXPR,
                stop_at_logical=False, min_precedence=0,
            )
        raise NotImplementedError(f"spec statement {dk!r}")

    def _step_import_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IMPORT":
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ","):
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

    def _step_type_decl(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: TypeDeclFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is TypeDeclPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("TYPE", "STRUCTURE"):
                return ReadTokenEffect(consume=True)
            if frame.is_structure:
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.NAME))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.ATTRS))

        if frame.phase is TypeDeclPhase.ATTRS:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.NAME))
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("PUBLIC", "PRIVATE"):
                    return ContinueProductionEffect(frame.evolve(access=wu.lower())) if frame.access != wu.lower() else ReadTokenEffect(consume=True)
                if wu == "EXTENDS":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.ATTR_PAREN))
                if wu in ("ABSTRACT", "BIND"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.ATTR_PAREN)) if wu == "BIND" else ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.NAME))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.NAME))

        if frame.phase is TypeDeclPhase.ATTR_PAREN:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("EXTENDS", "BIND"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.ATTRS))
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and not frame.extends and item.last_token is not None and item.last_token.value == "("):
                if obs.value.upper() != "C":
                    return ContinueProductionEffect(frame.evolve(extends=obs.value.lower()))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.NAME))

        if frame.phase is TypeDeclPhase.NAME:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ReadTokenEffect(consume=True)
            if frame.is_structure and obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.name:
                return ContinueProductionEffect(frame.evolve(name=obs.value))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.name and item.last_token != obs:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BODY_LOOP))

        if frame.phase is TypeDeclPhase.BODY_LOOP:
            if obs is not None and (obs.kind is TokenKind.EOL or (obs.kind is TokenKind.DELIMITER and obs.value == ";")):
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed TYPE/STRUCTURE {frame.name} at EOF")
            if obs.kind is TokenKind.KEYWORD:
                wu = obs.value.upper()
                if wu in ("ENDTYPE", "ENDSTRUCTURE", "END"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.RETURN))
                if wu == "CONTAINS":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.CONTAINS_LOOP, in_contains=True))
                if wu == "PRIVATE":
                    return ReadTokenEffect(consume=True)
                if wu == "PUBLIC":
                    return ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.IDENTIFIER and obs.value.upper() == "SEQUENCE":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE, is_sequence=True))
            if obs.kind in (TokenKind.OMP_DIRECTIVE, TokenKind.CPP_DIRECTIVE):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS", "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=TypeDeclPhase.MEMBER_TYPE,
                        cur_var_type=("DOUBLE PRECISION" if wu == "DOUBLE" else wu),
                        cur_kind=0, cur_kind_name="", cur_char_len=0, cur_length_name="",
                        cur_length_expr=None, cur_attrs=(), cur_var_name="",
                        cur_dims=(), cur_init=None, cur_nopass=False, cur_pass_arg="",
                        has_double_colon=False,
                    ))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE))

        if frame.phase is TypeDeclPhase.SKIP_LINE:
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            next_p = TypeDeclPhase.CONTAINS_LOOP if frame.in_contains else TypeDeclPhase.BODY_LOOP
            return ContinueProductionEffect(frame.evolve(phase=next_p))

        if frame.phase is TypeDeclPhase.MEMBER_TYPE:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in (
                    "INTEGER", "REAL", "DOUBLE", "PRECISION", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS"):
                if obs.value.upper() == "COMPLEX" and frame.cur_var_type == "DOUBLE PRECISION":
                    return ContinueProductionEffect(frame.evolve(cur_var_type="DOUBLE COMPLEX"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.IDENTIFIER and obs.value.upper() == "PROCEDURE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.cur_var_type in ("TYPE", "CLASS", "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_WAIT_DERIVED))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND, CallSiteID.TYPE_MEMBER_KIND, obs)
                child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.cur_var_type)
                return CallProductionEffect(
                    child, ident.return_port, frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS))

        if frame.phase is TypeDeclPhase.MEMBER_KIND:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                n = int(obs.value)
                if frame.cur_var_type == "CHARACTER":
                    return ContinueProductionEffect(frame.evolve(cur_char_len=n)) if frame.cur_char_len != n else ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(cur_kind=n)) if frame.cur_kind != n else ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS))

        if frame.phase is TypeDeclPhase.MEMBER_WAIT_DERIVED:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if frame.cur_var_type in ("TYPE", "CLASS", "PROCEDURE"):
                    new_vt = f"TYPE({obs.value})" if frame.cur_var_type in ("TYPE", "CLASS") else f"PROCEDURE({obs.value})"
                    return ContinueProductionEffect(frame.evolve(
                        cur_var_type=new_vt,
                        cur_attrs=((*frame.cur_attrs, "POLYMORPHIC") if frame.cur_var_type == "CLASS" else frame.cur_attrs),
                    ))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.cur_var_type in ("TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(cur_var_type="CLASS(*)"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS))
            raise ValueError(f"unexpected token in derived member type: {obs}")

        if frame.phase is TypeDeclPhase.MEMBER_ATTRS:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.MEMBER_VAR_LIST, has_double_colon=True))
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("POINTER", "ALLOCATABLE", "NOPASS", "PUBLIC", "PRIVATE", "CONTIGUOUS"):
                    if wu == "NOPASS" and not frame.cur_nopass:
                        return ContinueProductionEffect(frame.evolve(cur_nopass=True))
                    if not frame.cur_attrs or frame.cur_attrs[-1] != wu:
                        return ContinueProductionEffect(frame.evolve(cur_attrs=(*frame.cur_attrs, wu)))
                    return ReadTokenEffect(consume=True)
                if wu == "PASS":
                    return ReadTokenEffect(consume=True)
                if wu == "DIMENSION":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_DIM))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_VAR_LIST))

        if frame.phase is TypeDeclPhase.MEMBER_VAR_LIST:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ",", ")"):
                return ReadTokenEffect(consume=True)
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if not frame.cur_var_name and just_consumed and consumed is not None and consumed.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(cur_var_name=consumed.value))
            if frame.cur_var_name:
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_STAR_LEN))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_DIM))
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_INIT))
                mnode = _node(
                    SourceSyntaxClass.TYPEMEMBER,
                    (
                        SyntaxField("name", SyntaxScalar(frame.cur_var_name)),
                        SyntaxField("var_type", SyntaxScalar(frame.cur_var_type)),
                        SyntaxField("kind", SyntaxScalar(frame.cur_kind)),
                        SyntaxField("kind_name", SyntaxScalar(frame.cur_kind_name)),
                        SyntaxField("char_len", SyntaxScalar(frame.cur_char_len)),
                        SyntaxField("length_name", SyntaxScalar(frame.cur_length_name)),
                        SyntaxField("length_inquiry", SyntaxScalar(False)),
                        SyntaxField("length_expr", SyntaxAbsent() if frame.cur_length_expr is None else frame.cur_length_expr),
                        SyntaxField("dimension", SyntaxSequence(frame.cur_dims)),
                        SyntaxField("initial_value", SyntaxAbsent() if frame.cur_init is None else frame.cur_init),
                        SyntaxField("is_pointer", SyntaxScalar("POINTER" in frame.cur_attrs)),
                        SyntaxField("is_allocatable", SyntaxScalar("ALLOCATABLE" in frame.cur_attrs)),
                        SyntaxField("is_polymorphic", SyntaxScalar("POLYMORPHIC" in frame.cur_attrs)),
                        SyntaxField("nopass", SyntaxScalar(frame.cur_nopass)),
                        SyntaxField("pass_arg", SyntaxScalar(frame.cur_pass_arg)),
                    ),
                )
                return ContinueProductionEffect(frame.evolve(
                    members=(*frame.members, mnode),
                    cur_var_name="", cur_dims=(), cur_init=None,
                ))
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BODY_LOOP))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in TYPE member list: {obs}")

        if frame.phase is TypeDeclPhase.MEMBER_STAR_LEN:
            consumed = item.last_token
            if consumed is not None and consumed != obs and consumed.kind is TokenKind.INTEGER_LIT:
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.MEMBER_VAR_LIST, cur_char_len=int(consumed.value)))
            if obs is not None and obs.kind in (TokenKind.INTEGER_LIT, TokenKind.OPERATOR, TokenKind.DELIMITER):
                if obs.kind is TokenKind.DELIMITER and obs.value not in ("(", ")"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_VAR_LIST))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_VAR_LIST))

        if frame.phase is TypeDeclPhase.MEMBER_DIM:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "DIMENSION":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                dim_e = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(dim_low=dim_e, in_dim_range=True))
                if frame.in_dim_range:
                    rng = _node(SourceSyntaxClass.BINARYOP, (
                        SyntaxField("op", SyntaxScalar(":")),
                        SyntaxField("left", (SyntaxAbsent() if frame.dim_low is None else frame.dim_low)),
                        SyntaxField("right", dim_e),
                    ))
                    return ContinueProductionEffect(frame.evolve(
                        cur_dims=(*frame.cur_dims, rng), dim_low=None, in_dim_range=False))
                if not frame.cur_dims or frame.cur_dims[-1] is not dim_e:
                    return ContinueProductionEffect(frame.evolve(cur_dims=(*frame.cur_dims, dim_e)))
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if (just_consumed and consumed is not None and not frame.in_dim_range
                    and consumed.value in (":", "*")
                    and consumed.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR)):
                bare = _node(SourceSyntaxClass.IDENTIFIER, (
                    SyntaxField("name", SyntaxScalar(consumed.value)),))
                return ContinueProductionEffect(frame.evolve(cur_dims=(*frame.cur_dims, bare)))
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")")
                    and frame.in_dim_range):
                half = _node(SourceSyntaxClass.BINARYOP, (
                    SyntaxField("op", SyntaxScalar(":")),
                    SyntaxField("left", frame.dim_low if frame.dim_low is not None else SyntaxAbsent()),
                    SyntaxField("right", SyntaxAbsent()),
                ))
                return ContinueProductionEffect(frame.evolve(
                    cur_dims=(*frame.cur_dims, half), dim_low=None, in_dim_range=False))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ",", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                next_p = TypeDeclPhase.MEMBER_VAR_LIST if frame.cur_var_name else TypeDeclPhase.MEMBER_ATTRS
                return ContinueProductionEffect(frame.evolve(phase=next_p))
            if obs is None:
                raise ValueError("unexpected EOF in TYPE member dims")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.TYPE_MEMBER_DIM,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is TypeDeclPhase.MEMBER_INIT:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"):
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.MEMBER_VAR_LIST,
                    cur_init=cast(SyntaxBuildValue, item.last_return.value),
                ))
            if obs is None:
                raise ValueError("unexpected EOF in TYPE member initializer")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.TYPE_MEMBER_INIT,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is TypeDeclPhase.CONTAINS_LOOP:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "CONTAINS":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed TYPE CONTAINS {frame.name} at EOF")
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDTYPE", "END"):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.RETURN))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu == "FINAL":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.FINAL_LIST))
                if wu in ("PROCEDURE", "GENERIC"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=TypeDeclPhase.BINDING_SPEC,
                        cur_nopass=False, cur_pass_arg="", cur_deferred=False,
                        cur_non_overridable=False, cur_iface="", cur_bind_name="",
                        cur_bind_target="", cur_generics=(), cur_is_generic=(wu == "GENERIC"),
                    ))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE))

        if frame.phase is TypeDeclPhase.FINAL_LIST:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "FINAL":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ","):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                fn = obs.value.lower()
                if not frame.finals or frame.finals[-1] != fn:
                    return ContinueProductionEffect(frame.evolve(finals=(*frame.finals, fn)))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.CONTAINS_LOOP))

        if frame.phase is TypeDeclPhase.BINDING_SPEC:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("PROCEDURE", "GENERIC"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BINDING_TARGET))
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("PUBLIC", "PRIVATE"):
                    return ReadTokenEffect(consume=True)
                if wu == "NOPASS" and not frame.cur_nopass:
                    return ContinueProductionEffect(frame.evolve(cur_nopass=True))
                if wu == "DEFERRED" and not frame.cur_deferred:
                    return ContinueProductionEffect(frame.evolve(cur_deferred=True))
                if wu == "NON_OVERRIDABLE" and not frame.cur_non_overridable:
                    return ContinueProductionEffect(frame.evolve(cur_non_overridable=True))
                if item.last_token is not None and item.last_token.value == "(" and not frame.cur_iface and not frame.cur_pass_arg:
                    return ContinueProductionEffect(frame.evolve(cur_iface=obs.value.lower()))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BINDING_TARGET))

        if frame.phase is TypeDeclPhase.BINDING_TARGET:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if not frame.cur_bind_name:
                    return ContinueProductionEffect(frame.evolve(cur_bind_name=obs.value.lower()))
                if obs.value.lower() == frame.cur_bind_name and item.last_token != obs:
                    return ReadTokenEffect(consume=True)
                if frame.cur_is_generic:
                    gn = obs.value.lower()
                    if not frame.cur_generics or frame.cur_generics[-1] != gn:
                        return ContinueProductionEffect(frame.evolve(cur_generics=(*frame.cur_generics, gn)))
                    return ReadTokenEffect(consume=True)
                if not frame.cur_bind_target:
                    return ContinueProductionEffect(frame.evolve(cur_bind_target=obs.value.lower()))
                return ReadTokenEffect(consume=True)
            bnode = _node(
                SourceSyntaxClass.TYPEBOUNDPROCEDURE,
                (
                    SyntaxField("name", SyntaxScalar(frame.cur_bind_name)),
                    SyntaxField("target", SyntaxScalar("" if frame.cur_is_generic else (frame.cur_bind_target or frame.cur_bind_name))),
                    SyntaxField("nopass", SyntaxScalar(frame.cur_nopass)),
                    SyntaxField("pass_arg", SyntaxScalar(frame.cur_pass_arg)),
                    SyntaxField("generics", SyntaxSequence(tuple(SyntaxScalar(g) for g in frame.cur_generics))),
                    SyntaxField("deferred", SyntaxScalar(frame.cur_deferred)),
                    SyntaxField("non_overridable", SyntaxScalar(frame.cur_non_overridable)),
                    SyntaxField("iface", SyntaxScalar(frame.cur_iface)),
                ),
            )
            return ContinueProductionEffect(frame.evolve(
                phase=TypeDeclPhase.CONTAINS_LOOP,
                bindings=(*frame.bindings, bnode),
            ))

        if frame.phase is TypeDeclPhase.RETURN:
            eol_done = item.last_token is not None and item.last_token.kind is TokenKind.EOL
            if not eol_done and obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDTYPE", "ENDSTRUCTURE", "END", "TYPE", "STRUCTURE"):
                return ReadTokenEffect(consume=True)
            if not eol_done and obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and frame.name and obs.value.lower() == frame.name.lower():
                return ReadTokenEffect(consume=True)
            if not eol_done and obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if frame.is_structure:
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.STRUCTUREDECLARATION,
                    (
                        SyntaxField("name", SyntaxScalar(frame.name)),
                        SyntaxField("members", SyntaxSequence(frame.members)),
                    ),
                    label=frame.stmt_label,
                ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.TYPEDECLARATION,
                (
                    SyntaxField("name", SyntaxScalar(frame.name)),
                    SyntaxField("members", SyntaxSequence(frame.members)),
                    SyntaxField("is_sequence", SyntaxScalar(frame.is_sequence)),
                    SyntaxField("bindings", SyntaxSequence(frame.bindings)),
                    SyntaxField("finals", SyntaxSequence(tuple(SyntaxScalar(f) for f in frame.finals))),
                    SyntaxField("extends", SyntaxScalar(frame.extends)),
                    SyntaxField("access", SyntaxScalar(frame.access)),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"type-decl phase {frame.phase.value}")

    def _step_interface(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: InterfaceFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)

        if frame.phase is InterfacePhase.ENTER:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("ABSTRACT", "INTERFACE"):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.HEADER))

        if frame.phase is InterfacePhase.HEADER:
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF in INTERFACE header")
            if obs.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.BODY_LOOP))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.name:
                return ContinueProductionEffect(frame.evolve(name=obs.value))
            return ReadTokenEffect(consume=True)

        if frame.phase is InterfacePhase.BODY_LOOP:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed INTERFACE {frame.name} at EOF")
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDINTERFACE", "END"):
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.RETURN))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "MODULE":
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and nxt_t.value.upper() == "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.MOD_PROC_LIST))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "PROCEDURE":
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.MOD_PROC_LIST))
            ident = machine.child_identity(
                item, ProductionID.PARSE_UNIT, CallSiteID.INTERFACE_UNIT, obs)
            child = UnitFrame(ident, UnitPhase.PREFIX)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=InterfacePhase.AFTER_UNIT))

        if frame.phase is InterfacePhase.MOD_PROC_LIST:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("MODULE", "PROCEDURE"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ","):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                pn = obs.value
                if not frame.module_procedures or frame.module_procedures[-1] != pn:
                    return ContinueProductionEffect(frame.evolve(
                        procedures=(*frame.procedures, pn),
                        module_procedures=(*frame.module_procedures, pn),
                    ))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.BODY_LOOP))

        if frame.phase is InterfacePhase.AFTER_UNIT:
            if item.last_return is None:
                raise ValueError("INTERFACE unit return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                uval = res.value
                procs = frame.procedures
                if type(uval) is SyntaxNode:
                    for f in uval.fields:
                        if f.key == "name" and isinstance(f.value, SyntaxScalar) and isinstance(f.value.value, str) and f.value.value:
                            procs = (*procs, f.value.value)
                            break
                return ContinueProductionEffect(frame.evolve(
                    phase=InterfacePhase.BODY_LOOP,
                    procedures=procs,
                    proc_bodies=(*frame.proc_bodies, uval),
                ))
            return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.BODY_LOOP))

        if frame.phase is InterfacePhase.RETURN:
            eol_done = item.last_token is not None and item.last_token.kind is TokenKind.EOL
            if not eol_done and obs is not None and obs.kind is not TokenKind.EOF:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.INTERFACEBLOCK,
                (
                    SyntaxField("name", SyntaxScalar(frame.name)),
                    SyntaxField("procedures", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.procedures))),
                    SyntaxField("module_procedures", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.module_procedures))),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"interface phase {frame.phase.value}")


def _enumerator_node(name: str, value: int) -> SyntaxNode:
    init_node = _node(SourceSyntaxClass.LITERAL, (
        SyntaxField("value", SyntaxScalar(str(value))),
        SyntaxField("lit_type", SyntaxScalar("INTEGER")),
    ))
    return _node(SourceSyntaxClass.VARIABLEINFO, (
        SyntaxField("name", SyntaxScalar(name)),
        SyntaxField("dimension", SyntaxSequence(())),
        SyntaxField("initial_value", init_node),
        SyntaxField("char_len", SyntaxScalar(0)),
        SyntaxField("fortran_type", SyntaxAbsent()),
    ))


def _build_decl_node(frame: DeclarationFrame) -> SyntaxNode:
    fields: list[SyntaxField] = [
        SyntaxField("var_type", SyntaxScalar(frame.var_type)),
        SyntaxField("is_polymorphic", SyntaxScalar(frame.is_polymorphic)),
        SyntaxField("variables", SyntaxSequence(frame.variables)),
        SyntaxField("attributes", SyntaxSequence(tuple(SyntaxScalar(a) for a in frame.attributes))),
        SyntaxField("kind", SyntaxScalar(frame.kind_val)),
        SyntaxField("length", SyntaxScalar(frame.length_val)),
        SyntaxField("length_specified", SyntaxScalar(frame.length_specified)),
        SyntaxField("length_deferred", SyntaxScalar(frame.length_deferred)),
        SyntaxField("common_name", SyntaxScalar(frame.common_name)),
        SyntaxField("dimension", SyntaxSequence(frame.decl_dims)),
    ]
    if frame.kind_selector is not None:
        fields.append(SyntaxField("kind_selector", frame.kind_selector))
    return _node_stmt(SourceSyntaxClass.DECLARATION, tuple(fields), label=frame.stmt_label)


def _build_unit_node(frame: UnitFrame) -> SyntaxNode:
    loc = (SyntaxField("line", SyntaxScalar(frame.header_line)),) if frame.header_line > 0 else ()
    k = frame.unit_kind
    if k == "PROGRAM":
        return _node_stmt(
            SourceSyntaxClass.PROGRAM,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
                *loc,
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
                *loc,
            ),
            label=frame.stmt_label,
        )
    if k == "BLOCK":
        return _node_stmt(
            SourceSyntaxClass.BLOCKDATA,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                *loc,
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
                *loc,
            ),
            label=frame.stmt_label,
        )
    if k == "ENTRY":
        return _node_stmt(
            SourceSyntaxClass.SUBROUTINE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("params", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.params))),
                SyntaxField("alternate_returns", SyntaxScalar(frame.alternate_returns)),
                SyntaxField("is_entry", SyntaxScalar(True)),
                SyntaxField("result_name", SyntaxScalar(frame.result_name)),
                *loc,
            ),
            label=frame.stmt_label,
        )
    if k == "SUBMODULE":
        return _node_stmt(
            SourceSyntaxClass.SUBMODULE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("ancestor_module", SyntaxScalar(frame.ancestor_module)),
                SyntaxField("parent_submodule", SyntaxScalar(frame.parent_submodule)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(frame.contains)),
                *loc,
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
                *loc,
            ),
            label=frame.stmt_label,
        )
    raise ValueError(f"unsupported unit kind {k!r}")


__all__ = ["UnitKernel"]
