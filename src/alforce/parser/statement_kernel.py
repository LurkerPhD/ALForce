"""Iterative statement and construct step kernel shared across ordinary and guarded paths."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import Any, cast

from alforce.hir.semantic_values import GuardID
from alforce.hir.source_model import SourceSyntaxClass
from alforce.io_specifiers import CHAR_EXPR_IO_SPECS
from alforce.lexer.lexer import TokenKind
from alforce.parser.expression_kernel import (
    _EXPR_DISPATCH,
    ExpressionKernel,
    _call_expression,
    _combined_name,
    _literal,
    _node,
    _peek_at,
    _peek_raw_at,
    _read_simple_atom_at,
    _read_simple_expr_at,
    _try_read_simple_atom,
    _try_read_simple_expr,
)
from alforce.parser.production_cursor import (
    BranchCursor,
    CanonicalTokenChoice,
    ReadToken,
)
from alforce.parser.production_machine import (
    AllocateStmtFrame,
    AllocateStmtPhase,
    AssociateConstructFrame,
    AssociateConstructPhase,
    BlockConstructFrame,
    BlockConstructPhase,
    CallProductionEffect,
    CallSiteID,
    CallStmtFrame,
    CallStmtPhase,
    CharacterLengthFrame,
    CharacterLengthPhase,
    ContinueProductionEffect,
    DeclarationFrame,
    DeclarationPhase,
    DoConstructFrame,
    DoConstructPhase,
    ExpressionFrame,
    ExpressionPhase,
    ExpressionListFrame,
    ExpressionListPhase,
    ForallConstructFrame,
    ForallConstructPhase,
    IfConstructFrame,
    IfConstructPhase,
    InterfaceFrame,
    InterfacePhase,
    IoStmtFrame,
    IoStmtPhase,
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
    SelectCaseFrame,
    SelectCasePhase,
    SelectTypeFrame,
    SelectTypePhase,
    SimpleStatementFrame,
    SimpleStatementPhase,
    StatementBodyFrame,
    StatementBodyPhase,
    TypeDeclFrame,
    TypeDeclPhase,
    TypeKindFrame,
    TypeParameterKeywordFrame,
    TypeSpecFrame,
    UnitFrame,
    UnitPhase,
    WhereConstructFrame,
    WhereConstructPhase,
    _cursor_return_depth,
)
from alforce.parser.production_values import (
    ActualArgumentProductionResult,
    BoundaryKind,
    NoKindSuffix,
    SelectorProductionResult,
    StatementProductionResult,
    StatementResultKind,
    SyntaxAbsent,
    SyntaxActualArgumentSequence,
    SyntaxBoundary,
    SyntaxBuildValue,
    SyntaxField,
    SyntaxMapping,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxScalar,
    SyntaxSequence,
    SyntaxTokenValue,
)

_ORIG_EXPR_STEP = ExpressionKernel.step


def _stamp_node_loc(node: SyntaxNode, line: int, col: int) -> SyntaxNode:
    if line == 0 or node.source_tokens:
        return node
    return SyntaxNode._fast(
        node.syntax_class,
        (*node.fields,
         SyntaxField._fast("line", SyntaxScalar(line)),
         SyntaxField._fast("col", SyntaxScalar(col))),
        node.source_tokens, node.projection_source_file)


def _try_parse_body_stmt_fast_at(
    inp: Any,
    pos: int,
    ident: Any = None,
    *,
    base_cur: BranchCursor | None = None,
    allow_logical_if: bool = True,
) -> tuple[SyntaxNode, int] | None:
    """Fast-path a non-branching simple body statement directly over `(inp, pos)`."""
    obs = _peek_raw_at(inp, pos)
    if obs is None or type(obs) is CanonicalTokenChoice:
        return None
    first_tok = obs
    stmt_label = 0
    if obs.kind is TokenKind.LABEL:
        stmt_label = int(obs.value)
        pos += 1
        obs = _peek_raw_at(inp, pos)
        if obs is None or type(obs) is CanonicalTokenChoice:
            return None
    kind = obs.kind
    if kind is TokenKind.KEYWORD:
        word = obs.value.upper()
        if word in ("CONTINUE", "CYCLE", "EXIT", "RETURN", "GOTO"):
            pos1 = pos + 1
            t1 = _peek_raw_at(inp, pos1)
            if word == "CONTINUE" and (
                    t1 is None or (type(t1) is not CanonicalTokenChoice and (
                        t1.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t1.kind is TokenKind.DELIMITER and t1.value == ";")))):
                node = _node_stmt(
                    SourceSyntaxClass.ASTNODE,
                    (SyntaxField._fast("node_type", SyntaxScalar("CONTINUE")),),
                    label=stmt_label,
                )
                return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, pos1))
            if word in ("CYCLE", "EXIT"):
                loop_n = ""
                end_p = pos1
                if t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind is TokenKind.IDENTIFIER:
                    loop_n = t1.value
                    end_p = pos1 + 1
                    t1 = _peek_raw_at(inp, end_p)
                if t1 is None or (type(t1) is not CanonicalTokenChoice and (
                        t1.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                    flds: tuple[SyntaxField, ...] = (
                        (SyntaxField._fast("node_type", SyntaxScalar(word)),
                         SyntaxField._fast("loop_name", SyntaxScalar(loop_n)))
                        if loop_n else (SyntaxField._fast("node_type", SyntaxScalar(word)),)
                    )
                    node = _node_stmt(SourceSyntaxClass.ASTNODE, flds, label=stmt_label)
                    return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
            if word == "RETURN":
                alt_i = 0
                alt_v = ""
                end_p = pos1
                if t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind is TokenKind.INTEGER_LIT:
                    alt_i = int(t1.value)
                    end_p = pos1 + 1
                    t1 = _peek_raw_at(inp, end_p)
                elif t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind is TokenKind.IDENTIFIER:
                    alt_v = t1.value
                    end_p = pos1 + 1
                    t1 = _peek_raw_at(inp, end_p)
                if t1 is None or (type(t1) is not CanonicalTokenChoice and (
                        t1.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                    node = _node_stmt(
                        SourceSyntaxClass.RETURN,
                        (
                            SyntaxField._fast("alternate_index", SyntaxScalar(alt_i)),
                            SyntaxField._fast("alternate_var", SyntaxScalar(alt_v)),
                        ),
                        label=stmt_label,
                    )
                    return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
            if word == "GOTO" and t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                end_p = pos1 + 1
                t2 = _peek_raw_at(inp, end_p)
                if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                        t2.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                    node = _node_stmt(
                        SourceSyntaxClass.GOTO,
                        (
                            SyntaxField._fast("target_label", SyntaxScalar(int(t1.value))),
                            SyntaxField._fast("is_assigned", SyntaxScalar(False)),
                            SyntaxField._fast("label_variable", SyntaxScalar("")),
                            SyntaxField._fast("allowed_labels", SyntaxSequence(())),
                        ),
                        label=stmt_label,
                    )
                    return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
        if word == "STOP" and StatementKernel._step_stop_stmt is _ORIG_STEP_STOP_STMT:
            pos1 = pos + 1
            t1 = _peek_raw_at(inp, pos1)
            if t1 is None or (type(t1) is not CanonicalTokenChoice and (
                    t1.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                node = _node_stmt(
                    SourceSyntaxClass.STOP,
                    (
                        SyntaxField._fast("message", SyntaxScalar("")),
                        SyntaxField._fast("code_expr", SyntaxAbsent()),
                    ),
                    label=stmt_label,
                )
                return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, pos1))
            if t1 is not None and type(t1) is not CanonicalTokenChoice and (
                    (t1.kind is TokenKind.INTEGER_LIT and "_" not in t1.value)
                    or t1.kind is TokenKind.STRING_LIT):
                end_p = pos1 + 1
                t2 = _peek_raw_at(inp, end_p)
                if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                        t2.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                    rt1 = t1 if type(t1) is ReadToken else _peek_at(inp, pos1)
                    assert isinstance(rt1, ReadToken)
                    lit_node = _literal(rt1)
                    msg = (
                        str(int(t1.value)) if t1.kind is TokenKind.INTEGER_LIT
                        else _char_token_value(t1.value)
                    )
                    node = _node_stmt(
                        SourceSyntaxClass.STOP,
                        (
                            SyntaxField._fast("message", SyntaxScalar(msg)),
                            SyntaxField._fast("code_expr", SyntaxAbsent()),
                            SyntaxField._fast("message_expr", lit_node),
                        ),
                        label=stmt_label,
                    )
                    return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
            return None
        if word == "IF" and allow_logical_if and StatementKernel._step_if_construct is _ORIG_STEP_IF_CONSTRUCT:
            op_tok = _peek_raw_at(inp, pos + 1)
            if op_tok is not None and type(op_tok) is not CanonicalTokenChoice and op_tok.kind is TokenKind.DELIMITER and op_tok.value == "(":
                cond_res = _read_simple_expr_at(inp, pos + 2)
                if cond_res is not None:
                    cond_node, after_cond = cond_res
                    cl_tok = _peek_raw_at(inp, after_cond)
                    if cl_tok is not None and type(cl_tok) is not CanonicalTokenChoice and cl_tok.kind is TokenKind.DELIMITER and cl_tok.value == ")":
                        after_rparen = after_cond + 1
                        body_tok = _peek_raw_at(inp, after_rparen)
                        if (body_tok is not None and type(body_tok) is not CanonicalTokenChoice
                                and body_tok.kind not in (TokenKind.EOL, TokenKind.EOF, TokenKind.INTEGER_LIT)
                                and not (body_tok.kind is TokenKind.DELIMITER and body_tok.value == ";")
                                and not (body_tok.kind is TokenKind.KEYWORD
                                         and body_tok.value.upper() in ("THEN", "IF"))):
                            body_res = _try_parse_body_stmt_fast_at(
                                inp, after_rparen, ident=ident, base_cur=base_cur, allow_logical_if=False)
                            if body_res is not None:
                                body_node, after_body = body_res
                                if_node = _node_stmt(
                                    SourceSyntaxClass.IFBLOCK,
                                    (
                                        SyntaxField._fast("condition", cond_node),
                                        SyntaxField._fast("then_body", SyntaxSequence((body_node,))),
                                        SyntaxField._fast("else_if_blocks", SyntaxSequence(())),
                                        SyntaxField._fast("else_body", SyntaxSequence(())),
                                        SyntaxField._fast("endif_label", SyntaxScalar(0)),
                                    ),
                                    label=stmt_label,
                                )
                                return (_stamp_node_loc(if_node, first_tok.line, first_tok.col), after_body)
            return None
        if word == "CALL" and base_cur is not None:
            fast_call = StatementKernel._try_parse_call_fast(base_cur.at_position(pos), stmt_label=stmt_label)
            if fast_call is not None:
                cnode, after_c, _, _, _, _ = fast_call
                return (
                    _stamp_node_loc(cnode, first_tok.line, first_tok.col),
                    _consume_trailing_eols_pos(inp, after_c.current.position),
                )
            return None
        if word == "ALLOCATE" and StatementKernel._step_allocate_stmt is _ORIG_STEP_ALLOCATE_STMT:
            op_t = _peek_raw_at(inp, pos + 1)
            if op_t is not None and type(op_t) is not CanonicalTokenChoice and op_t.kind is TokenKind.DELIMITER and op_t.value == "(":
                p = pos + 2
                allocs_a: list[SyntaxBuildValue] = []
                while True:
                    it_tok = _peek_raw_at(inp, p)
                    if it_tok is None or type(it_tok) is CanonicalTokenChoice or (
                            it_tok.kind is TokenKind.DELIMITER and it_tok.value == "("):
                        break
                    if it_tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        nxt_it = _peek_raw_at(inp, p + 1)
                        if nxt_it is not None and type(nxt_it) is not CanonicalTokenChoice and (
                                (nxt_it.kind is TokenKind.OPERATOR and nxt_it.value == "=")
                                or (nxt_it.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and nxt_it.value in ("::", ":"))):
                            break
                    it_res = _read_simple_expr_at(inp, p, min_precedence=2)
                    if it_res is None:
                        break
                    it_node, after_it = it_res
                    sep_t = _peek_raw_at(inp, after_it)
                    if sep_t is None or type(sep_t) is CanonicalTokenChoice or sep_t.kind is not TokenKind.DELIMITER:
                        break
                    if sep_t.value == ",":
                        allocs_a.append(_build_allocate_item(it_node))
                        p = after_it + 1
                        continue
                    if sep_t.value == ")":
                        allocs_a.append(_build_allocate_item(it_node))
                        end_p = after_it + 1
                        end_t = _peek_raw_at(inp, end_p)
                        if end_t is None or (type(end_t) is not CanonicalTokenChoice and (
                                end_t.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (end_t.kind is TokenKind.DELIMITER and end_t.value == ";"))):
                            node = _node_stmt(
                                SourceSyntaxClass.ALLOCATE,
                                (
                                    SyntaxField._fast("allocations", SyntaxSequence(tuple(allocs_a))),
                                    SyntaxField._fast("stat_var", SyntaxScalar("")),
                                    SyntaxField._fast("source", SyntaxAbsent()),
                                    SyntaxField._fast("mold", SyntaxAbsent()),
                                    SyntaxField._fast("errmsg", SyntaxAbsent()),
                                    SyntaxField._fast("alloc_type", SyntaxScalar("")),
                                ),
                                label=stmt_label,
                            )
                            return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
                        break
                    break
            return None
        if word == "DEALLOCATE":
            op_t = _peek_raw_at(inp, pos + 1)
            if op_t is not None and type(op_t) is not CanonicalTokenChoice and op_t.kind is TokenKind.DELIMITER and op_t.value == "(":
                p = pos + 2
                allocs: list[SyntaxBuildValue] = []
                while True:
                    it_res = _read_simple_expr_at(inp, p, min_precedence=2)
                    if it_res is None:
                        break
                    it_node, after_it = it_res
                    sep_t = _peek_raw_at(inp, after_it)
                    if sep_t is None or type(sep_t) is CanonicalTokenChoice or sep_t.kind is not TokenKind.DELIMITER:
                        break
                    if sep_t.value == ",":
                        allocs.append(SyntaxSequence((
                            SyntaxScalar(_expr_base_name(it_node)),
                            SyntaxSequence(()),
                            it_node,
                        )))
                        p = after_it + 1
                        continue
                    if sep_t.value == ")":
                        allocs.append(SyntaxSequence((
                            SyntaxScalar(_expr_base_name(it_node)),
                            SyntaxSequence(()),
                            it_node,
                        )))
                        end_p = after_it + 1
                        end_t = _peek_raw_at(inp, end_p)
                        if end_t is None or (type(end_t) is not CanonicalTokenChoice and (
                                end_t.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (end_t.kind is TokenKind.DELIMITER and end_t.value == ";"))):
                            node = _node_stmt(
                                SourceSyntaxClass.DEALLOCATE,
                                (
                                    SyntaxField._fast("allocations", SyntaxSequence(tuple(allocs))),
                                    SyntaxField._fast("stat_var", SyntaxScalar("")),
                                    SyntaxField._fast("errmsg", SyntaxAbsent()),
                                ),
                                label=stmt_label,
                            )
                            return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, end_p))
                        break
                    break
            return None
        if (word in ("PRINT", "WRITE", "READ")
                and ident is not None and base_cur is not None
                and StatementKernel._step_io_stmt is _ORIG_STEP_IO_STMT):
            fast_io = StatementKernel._try_parse_io_fast(
                base_cur.at_position(pos), word, ident, stmt_label=stmt_label)
            if fast_io is not None:
                ionode, after_io = fast_io
                return (
                    _stamp_node_loc(ionode, first_tok.line, first_tok.col),
                    _consume_trailing_eols_pos(inp, after_io.current.position),
                )
            return None
        return None
    if kind is TokenKind.IDENTIFIER:
        atom = _read_simple_atom_at(inp, pos)
        if atom is not None:
            lhs_raw, after_lhs = atom
            eq_tok = _peek_raw_at(inp, after_lhs)
            if eq_tok is not None and type(eq_tok) is not CanonicalTokenChoice and eq_tok.kind is TokenKind.OPERATOR:
                if eq_tok.value == "=":
                    gt_tok = _peek_raw_at(inp, after_lhs + 1)
                    if gt_tok is not None and type(gt_tok) is not CanonicalTokenChoice and gt_tok.kind is TokenKind.OPERATOR and gt_tok.value == ">":
                        rhs_res = _read_simple_expr_at(inp, after_lhs + 2)
                        if rhs_res is not None:
                            fast_rhs, after_rhs = rhs_res
                            end_tok = _peek_raw_at(inp, after_rhs)
                            if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                                    end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                                lhs_val = _assign_lhs_node(lhs_raw)
                                node = _node_stmt(
                                    SourceSyntaxClass.POINTERASSIGNMENT,
                                    (
                                        SyntaxField._fast("target", lhs_val),
                                        SyntaxField._fast("value", fast_rhs),
                                    ),
                                    label=stmt_label,
                                )
                                return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, after_rhs))
                        return None
                    rhs_res = _read_simple_expr_at(inp, after_lhs + 1)
                    if rhs_res is not None:
                        fast_rhs, after_rhs = rhs_res
                        end_tok = _peek_raw_at(inp, after_rhs)
                        if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                                end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                            lhs_val = _assign_lhs_node(lhs_raw)
                            node = _node_stmt(
                                SourceSyntaxClass.ASSIGNMENT,
                                (
                                    SyntaxField._fast("target", lhs_val),
                                    SyntaxField._fast("value", fast_rhs),
                                    SyntaxField._fast("is_assign_stmt", SyntaxScalar(False)),
                                ),
                                label=stmt_label,
                            )
                            return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, after_rhs))
                elif eq_tok.value == "=>":
                    rhs_res = _read_simple_expr_at(inp, after_lhs + 1)
                    if rhs_res is not None:
                        fast_rhs, after_rhs = rhs_res
                        end_tok = _peek_raw_at(inp, after_rhs)
                        if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                                end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                            lhs_val = _assign_lhs_node(lhs_raw)
                            node = _node_stmt(
                                SourceSyntaxClass.POINTERASSIGNMENT,
                                (
                                    SyntaxField._fast("target", lhs_val),
                                    SyntaxField._fast("value", fast_rhs),
                                ),
                                label=stmt_label,
                            )
                            return (_stamp_node_loc(node, first_tok.line, first_tok.col), _consume_trailing_eols_pos(inp, after_rhs))
    return None


def _try_parse_body_stmt_fast(
    cur: BranchCursor,
    ident: Any = None,
) -> tuple[SyntaxNode, BranchCursor] | None:
    """Fast-path a non-branching simple body statement (assignment/leaf/directive)."""
    if cur.returns is not None:
        return None
    res = _try_parse_body_stmt_fast_at(
        cur.current.input, cur.current.position, ident=ident, base_cur=cur)
    if res is None:
        return None
    node, end_pos = res
    return node, cur.at_position(end_pos)

_EXPRESSION_FRAME_TYPES = frozenset({
    ExpressionFrame,
    ExpressionPhase,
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
    if word in (
        "ENDIF", "ENDDO", "ENDSELECT", "ENDWHERE", "ENDBLOCK", "ENDASSOCIATE",
        "ENDTYPE", "ENDINTERFACE", "ENDFORALL", "ENDENUM", "ENDSTRUCTURE", "END",
    ):
        return BoundaryKind.CONSTRUCT_END
    if word in ("ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDBLOCKDATA", "ENDSUBMODULE"):
        return BoundaryKind.UNIT_END
    if word == "CONTAINS":
        return BoundaryKind.CONTAINS
    if word == "CASE":
        return BoundaryKind.CASE
    return None


_DECL_STARTER_KEYWORDS = frozenset({
    "USE",
    "IMPLICIT",
    "PUBLIC",
    "PRIVATE",
    "IMPORT",
    "INTEGER",
    "REAL",
    "DOUBLE",
    "DOUBLEPRECISION",
    "DOUBLECOMPLEX",
    "COMPLEX",
    "LOGICAL",
    "CHARACTER",
    "BYTE",
    "RECORD",
    "CLASS",
    "PROCEDURE",
    "PARAMETER",
    "DIMENSION",
    "COMMON",
    "EQUIVALENCE",
    "SAVE",
    "EXTERNAL",
    "INTRINSIC",
    "NAMELIST",
    "DATA",
    "POINTER",
    "TARGET",
    "ALLOCATABLE",
    "OPTIONAL",
    "VALUE",
    "INTENT",
    "CONTIGUOUS",
    "VOLATILE",
    "ASYNCHRONOUS",
    "PROTECTED",
})

_AMBIGUOUS_SPEC_KEYWORDS = frozenset({
    "PUBLIC", "PRIVATE", "IMPORT", "PARAMETER", "DIMENSION", "COMMON",
    "EQUIVALENCE", "SAVE", "EXTERNAL", "INTRINSIC", "NAMELIST", "DATA",
    "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "VALUE", "INTENT",
    "CONTIGUOUS", "VOLATILE", "ASYNCHRONOUS", "PROTECTED", "PROCEDURE",
    "BYTE", "RECORD", "DOUBLEPRECISION",
})


def _is_stmt_terminator(tok: Any) -> bool:
    """True when *tok* terminates a Fortran statement (EOL, EOF, ';', or None)."""
    return tok is None or (
        type(tok) is not CanonicalTokenChoice
        and (
            tok.kind in (TokenKind.EOL, TokenKind.EOF)
            or (tok.kind is TokenKind.DELIMITER and tok.value == ";")
        )
    )


def _consume_trailing_eols_pos(inp: Any, pos: int) -> int:
    while True:
        tok = _peek_raw_at(inp, pos)
        if (tok is not None and type(tok) is not CanonicalTokenChoice
                and (tok.kind is TokenKind.EOL or (tok.kind is TokenKind.DELIMITER and tok.value == ";"))):
            pos += 1
            continue
        return pos


def _consume_trailing_eols(cur: BranchCursor) -> BranchCursor:
    if cur.returns is None:
        pos = _consume_trailing_eols_pos(cur.current.input, cur.current.position)
        return cur if pos == cur.current.position else cur.at_position(pos)
    while True:
        tok = cur.peek()
        if (tok is not None and not isinstance(tok, CanonicalTokenChoice)
                and (tok.kind is TokenKind.EOL or (tok.kind is TokenKind.DELIMITER and tok.value == ";"))):
            _, cur = cur.advance()
            continue
        return cur


def _stmt_result(node: SyntaxNode, *, cursor: BranchCursor | None = None) -> ReturnValueEffect:
    return ReturnValueEffect(
        StatementProductionResult(StatementResultKind.ONE_STATEMENT, node),
        cursor=cursor,
    )


def _boundary_result(kind: BoundaryKind, label: int = 0) -> ReturnValueEffect:
    return ReturnValueEffect(
        StatementProductionResult(
            StatementResultKind.BOUNDARY,
            SyntaxBoundary(kind, label=(label if label > 0 else None)),
        )
    )


def _call_choice_body_segment(
    machine: ProductionMachine,
    item: MachineWorkItem,
    call_site: CallSiteID,
    continuation: ProductionFrame,
    *,
    is_contains_body: bool = False,
    is_program_file_body: bool = False,
    cursor: BranchCursor | None = None,
) -> CallProductionEffect:
    ident = machine.child_identity_at_cursor(
        item, ProductionID.PARSE_STATEMENT_BODY, call_site, cursor=cursor)
    child = StatementBodyFrame(
        ident,
        StatementBodyPhase.NEXT_STMT,
        stop_at_return_depth=_cursor_return_depth(cursor if cursor is not None else item.cursor),
        choice_path_depth=len(item.source_paths[0]),
        is_contains_body=is_contains_body,
        is_program_file_body=is_program_file_body,
    )
    return CallProductionEffect(child, ident.return_port, continuation, cursor=cursor)


def _node_stmt(
    syntax_class: SourceSyntaxClass,
    fields: tuple[SyntaxField, ...],
    label: int = 0,
    tokens: tuple[SyntaxTokenValue, ...] = (),
) -> SyntaxNode:
    all_fields = (
        SyntaxField._fast("label", SyntaxScalar(label)),
        *fields,
    )
    return _node(syntax_class, all_fields, *(cast(SyntaxBuildValue, f.value) for f in fields), tokens=tokens)


def _stamp_statement_start(effect: ProductionEffect, line: int, col: int) -> ProductionEffect:
    """Record the first-token coordinates in the frame the statement continues with."""
    if type(effect) is ContinueProductionEffect:
        cont = effect.continuation
        if type(cont) is SimpleStatementFrame and cont.start_line == 0:
            return ContinueProductionEffect(
                cont.evolve(start_line=line, start_col=col), cursor=effect.cursor)
    elif type(effect) is CallProductionEffect:
        cont = effect.caller_continuation
        if type(cont) is SimpleStatementFrame and cont.start_line == 0:
            return CallProductionEffect(
                effect.child,
                effect.return_port,
                cont.evolve(start_line=line, start_col=col),
                effect.cursor,
            )
    return effect


def _with_statement_location(
    effect: ProductionEffect, frame: SimpleStatementFrame,
) -> ProductionEffect:
    """Stamp the statement's first-token coordinates on its finished node."""
    if frame.start_line == 0 or type(effect) is not ReturnValueEffect:
        return effect
    result = effect.value
    if (type(result) is not StatementProductionResult
            or result.kind is not StatementResultKind.ONE_STATEMENT
            or type(result.value) is not SyntaxNode):
        return effect
    node = result.value
    if node.source_tokens or any(f.key == "line" for f in node.fields):
        # Source-backed nodes take their coordinates from their own tokens,
        # so a suffix shared by several guarded arms stays one equal value.
        return effect
    located = SyntaxNode(
        node.syntax_class,
        (*node.fields,
         SyntaxField("line", SyntaxScalar(frame.start_line)),
         SyntaxField("col", SyntaxScalar(frame.start_col))),
        node.source_tokens, node.projection_source_file)
    return ReturnValueEffect(StatementProductionResult(
        StatementResultKind.ONE_STATEMENT, located), cursor=effect.cursor)


def _assign_lhs_node(val: SyntaxBuildValue) -> SyntaxBuildValue:
    if type(val) is SyntaxNode and val.syntax_class is SourceSyntaxClass.FUNCTIONCALL:
        fmap = {f.key: f.value for f in val.fields}
        name_val = fmap.get("name", SyntaxAbsent())
        args_val = fmap.get("args", SyntaxSequence(()))
        return SyntaxNode(
            SourceSyntaxClass.ARRAYREF,
            (SyntaxField("name", name_val), SyntaxField("indices", args_val)),
            val.source_tokens,
            val.projection_source_file,
        )
    if type(val) is SyntaxNode and val.syntax_class is SourceSyntaxClass.SUBSTRINGREF:
        new_fields = tuple(
            SyntaxField(f.key, _assign_lhs_node(cast(SyntaxBuildValue, f.value))) if f.key == "target" else f
            for f in val.fields
        )
        return SyntaxNode(
            SourceSyntaxClass.SUBSTRINGREF,
            new_fields,
            val.source_tokens,
            val.projection_source_file,
        )
    return val


def _stmt_has_label(val: SyntaxBuildValue, target: int) -> bool:
    if type(val) is SyntaxNode:
        for f in val.fields:
            if f.key == "label" and type(f.value) is SyntaxScalar and f.value.value == target:
                return True
    return False


def _looks_like_assignment_stmt(cursor: BranchCursor) -> bool:
    """Read-only single-line scan to distinguish `IF = 1` / `TYPE(1) = x` from constructs."""
    if cursor.returns is None:
        inp = cursor.current.input
        pos = cursor.current.position
        first = _peek_raw_at(inp, pos)
        if first is None or type(first) is CanonicalTokenChoice:
            return False
        if first.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return False
        pos += 1
        paren_depth = 0
        expect_op_or_member = True
        while True:
            tok = _peek_raw_at(inp, pos)
            if tok is None or type(tok) is CanonicalTokenChoice:
                return False
            if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    tok.kind is TokenKind.DELIMITER and tok.value == ";"):
                return False
            if paren_depth == 0:
                if tok.kind is TokenKind.OPERATOR and tok.value in ("=", "=>"):
                    return True
                if tok.kind is TokenKind.DELIMITER and tok.value == "(":
                    paren_depth += 1
                    expect_op_or_member = False
                    pos += 1
                    continue
                if tok.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and tok.value in ("%", "."):
                    expect_op_or_member = False
                    pos += 1
                    continue
                if expect_op_or_member:
                    return False
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    expect_op_or_member = True
                    pos += 1
                    continue
                return False
            if tok.kind is TokenKind.DELIMITER and tok.value == "(":
                paren_depth += 1
            elif tok.kind is TokenKind.DELIMITER and tok.value == ")":
                paren_depth -= 1
                if paren_depth == 0:
                    expect_op_or_member = True
            pos += 1
    cur = cursor
    first = cur.peek()
    if first is None or isinstance(first, CanonicalTokenChoice):
        return False
    if first.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
        return False
    _, cur = cur.advance()
    paren_depth = 0
    expect_op_or_member = True
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                tok.kind is TokenKind.DELIMITER and tok.value == ";"):
            return False
        if paren_depth == 0:
            if tok.kind is TokenKind.OPERATOR and tok.value in ("=", "=>"):
                return True
            if tok.kind is TokenKind.DELIMITER and tok.value == "(":
                paren_depth += 1
                expect_op_or_member = False
                _, cur = cur.advance()
                continue
            if tok.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and tok.value in ("%", "."):
                expect_op_or_member = False
                _, cur = cur.advance()
                continue
            if expect_op_or_member:
                return False
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                expect_op_or_member = True
                _, cur = cur.advance()
                continue
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value == "(":
            paren_depth += 1
        elif tok.kind is TokenKind.DELIMITER and tok.value == ")":
            paren_depth -= 1
            if paren_depth == 0:
                expect_op_or_member = True
        _, cur = cur.advance()


def _looks_like_do_stmt(cursor: BranchCursor) -> bool:
    """Read-only single-line scan to distinguish `DO ...` loops from `DO2 = ...`."""
    if cursor.returns is None:
        inp = cursor.current.input
        pos = cursor.current.position
        first = _peek_raw_at(inp, pos)
        if first is None or type(first) is CanonicalTokenChoice:
            return False
        if not (first.kind is TokenKind.KEYWORD and first.value.upper() == "DO"):
            return False
        pos += 1
        tok = _peek_raw_at(inp, pos)
        if tok is None or type(tok) is CanonicalTokenChoice:
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value == ",":
            pos += 1
            tok = _peek_raw_at(inp, pos)
        if tok is None or type(tok) is CanonicalTokenChoice:
            return False
        if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
            pos += 1
            tok = _peek_raw_at(inp, pos)
            if tok is not None and type(tok) is not CanonicalTokenChoice and tok.kind is TokenKind.DELIMITER and tok.value == ",":
                pos += 1
                tok = _peek_raw_at(inp, pos)
        if tok is None or type(tok) is CanonicalTokenChoice:
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                tok.kind is TokenKind.DELIMITER and tok.value == ";"):
            return True
        if tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and tok.value.upper() in ("WHILE", "CONCURRENT"):
            return True
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return False
        pos += 1
        eq = _peek_raw_at(inp, pos)
        if eq is None or type(eq) is CanonicalTokenChoice or not (eq.kind is TokenKind.OPERATOR and eq.value == "="):
            return False
        pos += 1
        paren_depth = 0
        while True:
            t = _peek_raw_at(inp, pos)
            if t is None or type(t) is CanonicalTokenChoice:
                return False
            if t.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    t.kind is TokenKind.DELIMITER and t.value == ";"):
                return False
            if t.kind is TokenKind.DELIMITER and t.value == "(":
                paren_depth += 1
            elif t.kind is TokenKind.DELIMITER and t.value == ")" and paren_depth > 0:
                paren_depth -= 1
            elif paren_depth == 0 and t.kind is TokenKind.DELIMITER and t.value == ",":
                return True
            pos += 1
    cur = cursor
    first = cur.peek()
    if first is None or isinstance(first, CanonicalTokenChoice):
        return False
    if not (first.kind is TokenKind.KEYWORD and first.value.upper() == "DO"):
        return False
    _, cur = cur.advance()
    tok = cur.peek()
    if tok is None or isinstance(tok, CanonicalTokenChoice):
        return False
    if tok.kind is TokenKind.DELIMITER and tok.value == ",":
        _, cur = cur.advance()
        tok = cur.peek()
    if tok is None or isinstance(tok, CanonicalTokenChoice):
        return False
    if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
        _, cur = cur.advance()
        tok = cur.peek()
        if tok is not None and not isinstance(tok, CanonicalTokenChoice) and tok.kind is TokenKind.DELIMITER and tok.value == ",":
            _, cur = cur.advance()
            tok = cur.peek()
    if tok is None or isinstance(tok, CanonicalTokenChoice):
        return False
    if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
            tok.kind is TokenKind.DELIMITER and tok.value == ";"):
        return True
    if tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and tok.value.upper() in ("WHILE", "CONCURRENT"):
        return True
    if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
        return False
    _, cur = cur.advance()
    eq = cur.peek()
    if eq is None or isinstance(eq, CanonicalTokenChoice) or not (eq.kind is TokenKind.OPERATOR and eq.value == "="):
        return False
    _, cur = cur.advance()
    paren_depth = 0
    while True:
        t = cur.peek()
        if t is None or isinstance(t, CanonicalTokenChoice):
            return False
        if t.kind in (TokenKind.EOL, TokenKind.EOF) or (
                t.kind is TokenKind.DELIMITER and t.value == ";"):
            return False
        if t.kind is TokenKind.DELIMITER and t.value == "(":
            paren_depth += 1
        elif t.kind is TokenKind.DELIMITER and t.value == ")" and paren_depth > 0:
            paren_depth -= 1
        elif paren_depth == 0 and t.kind is TokenKind.DELIMITER and t.value == ",":
            return True
        _, cur = cur.advance()


_NON_IMPLIED_DO_IO_TYPES = frozenset((
    "OPEN", "CLOSE", "INQUIRE", "REWIND", "BACKSPACE", "ENDFILE", "FLUSH",
))

_FAST_IO_VALUE_SPECS = frozenset((
    "IOSTAT", "IOMSG", "POS", "SIZE", "EXIST", "OPENED", "NUMBER",
    "NAMED", "NAME", "SEQUENTIAL", "DIRECT", "FORMATTED", "UNFORMATTED",
    "NEXTREC", "BLANK", "POSITION", "ACTION", "DELIM", "PAD", "SIGN",
    "DECIMAL", "NEWUNIT", "IOLENGTH", "REC", "ID", "STREAM", "ROUND",
    "ENCODING", "PENDING", "CONVERT", "ASYNCHRONOUS",
    "FILE", "STATUS", "FORM", "ACCESS", "RECL", "ADVANCE",
))


def _try_consume_simple_io_list(
    cur: BranchCursor,
    io_list: tuple[SyntaxBuildValue, ...],
    allow_implied_do: bool,
) -> tuple[tuple[SyntaxBuildValue, ...], BranchCursor, bool]:
    items = list(io_list)
    if cur.returns is None:
        inp = cur.current.input
        pos = cur.current.position
        while True:
            tok = _peek_raw_at(inp, pos)
            if tok is None:
                return tuple(items), cur.at_position(pos), True
            if type(tok) is CanonicalTokenChoice:
                return tuple(items), cur.at_position(pos), False
            if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    tok.kind is TokenKind.DELIMITER and tok.value == ";"):
                return tuple(items), cur.at_position(pos), True
            if allow_implied_do and tok.kind is TokenKind.DELIMITER and tok.value == "(":
                return tuple(items), cur.at_position(pos), False
            expr_res_p = _read_simple_expr_at(inp, pos)
            if expr_res_p is None:
                return tuple(items), cur.at_position(pos), False
            expr_node_p, after_p = expr_res_p
            sep_p = _peek_raw_at(inp, after_p)
            if sep_p is None:
                items.append(expr_node_p)
                return tuple(items), cur.at_position(after_p), True
            if type(sep_p) is CanonicalTokenChoice:
                return tuple(items), cur.at_position(pos), False
            if sep_p.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    sep_p.kind is TokenKind.DELIMITER and sep_p.value == ";"):
                items.append(expr_node_p)
                return tuple(items), cur.at_position(after_p), True
            if sep_p.kind is TokenKind.DELIMITER and sep_p.value == ",":
                items.append(expr_node_p)
                pos = after_p + 1
                continue
            return tuple(items), cur.at_position(pos), False
    while True:
        tok = cur.peek()
        if tok is None:
            return tuple(items), cur, True
        if isinstance(tok, CanonicalTokenChoice):
            return tuple(items), cur, False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                tok.kind is TokenKind.DELIMITER and tok.value == ";"):
            return tuple(items), cur, True
        if allow_implied_do and tok.kind is TokenKind.DELIMITER and tok.value == "(":
            return tuple(items), cur, False
        expr_res = _try_read_simple_expr(cur)
        if expr_res is None:
            return tuple(items), cur, False
        expr_node, after_expr = expr_res
        sep = after_expr.peek()
        if sep is None:
            items.append(expr_node)
            return tuple(items), after_expr, True
        if isinstance(sep, CanonicalTokenChoice):
            return tuple(items), cur, False
        if sep.kind in (TokenKind.EOL, TokenKind.EOF) or (
                sep.kind is TokenKind.DELIMITER and sep.value == ";"):
            items.append(expr_node)
            return tuple(items), after_expr, True
        if sep.kind is TokenKind.DELIMITER and sep.value == ",":
            items.append(expr_node)
            _, cur = after_expr.advance()
            continue
        return tuple(items), cur, False


def _try_consume_fast_io_specs(
    frame: IoStmtFrame,
    cur: BranchCursor,
) -> tuple[IoStmtFrame, BranchCursor, bool]:
    """Consume simple non-choice IO specifiers up to `)` when possible."""
    io_type = frame.io_type
    pos_ord = frame.pos_ordinal
    unit = frame.unit
    internal_file = frame.internal_file
    fmt = frame.fmt
    fmt_label = frame.fmt_label
    fmt_expr = frame.fmt_expr
    end_label = frame.end_label
    err_label = frame.err_label
    nml_group = frame.nml_group
    iostat_var = frame.iostat_var
    extra_specs = list(frame.extra_specs)
    owned_spec_exprs = list(frame.owned_spec_exprs)
    char_exprs: dict[str, SyntaxBuildValue] = {}
    changed = False

    if cur.returns is None:
        inp = cur.current.input
        pos = cur.current.position
        while True:
            tok = _peek_raw_at(inp, pos)
            if tok is None or type(tok) is CanonicalTokenChoice:
                break
            if tok.kind is TokenKind.DELIMITER and tok.value == ")":
                updated = frame.evolve(
                    phase=IoStmtPhase.IO_LIST,
                    pos_ordinal=pos_ord,
                    unit=unit,
                    internal_file=internal_file,
                    fmt=fmt,
                    fmt_label=fmt_label,
                    fmt_expr=fmt_expr,
                    end_label=end_label,
                    err_label=err_label,
                    nml_group=nml_group,
                    iostat_var=iostat_var,
                    extra_specs=tuple(extra_specs),
                    owned_spec_exprs=tuple(owned_spec_exprs),
                    **char_exprs,
                )
                return updated, cur.at_position(pos + 1), True
            if tok.kind is TokenKind.DELIMITER and tok.value == ",":
                pos += 1
                changed = True
                continue
            if tok.kind is TokenKind.OPERATOR and tok.value == "*":
                if pos_ord == 0 and unit is None:
                    unit = SyntaxScalar("*")
                    pos_ord = 1
                    changed = True
                    pos += 1
                    continue
                if pos_ord == 1 and not fmt:
                    fmt = "*"
                    pos_ord = 2
                    changed = True
                    pos += 1
                    continue
                break
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                eq = _peek_raw_at(inp, pos + 1)
                if eq is not None and type(eq) is not CanonicalTokenChoice and eq.kind is TokenKind.OPERATOR and eq.value == "=":
                    sk = tok.value.upper()
                    val_tok = _peek_raw_at(inp, pos + 2)
                    if val_tok is not None and type(val_tok) is not CanonicalTokenChoice and val_tok.kind is TokenKind.OPERATOR and val_tok.value == "*":
                        sep = _peek_raw_at(inp, pos + 3)
                        if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                            if sk == "UNIT":
                                unit = SyntaxScalar("*")
                            elif sk == "FMT":
                                fmt = "*"
                            else:
                                break
                            pos += 3
                            changed = True
                            continue
                        break
                    expr_res_p = _read_simple_expr_at(inp, pos + 2)
                    if expr_res_p is None:
                        break
                    ev, after_ev_pos = expr_res_p
                    sep = _peek_raw_at(inp, after_ev_pos)
                    if not (sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                        break
                    if sk == "UNIT":
                        unit = ev
                    elif sk == "FMT":
                        fmt_expr = ev
                    elif sk == "END":
                        end_label = _io_int_value(ev)
                    elif sk == "ERR":
                        err_label = _io_int_value(ev)
                    elif sk == "EOR":
                        extra_specs.append(("eor_label", SyntaxScalar(_io_int_value(ev))))
                    elif sk == "NML":
                        nml_group = _expr_base_name(ev)
                    elif sk.lower() in CHAR_EXPR_IO_SPECS and io_type != "INQUIRE":
                        char_exprs[f"{sk.lower()}_expr"] = ev
                    elif sk in _FAST_IO_VALUE_SPECS:
                        field_key = _io_spec_field_key(io_type, sk)
                        if type(ev) is SyntaxNode and ev.syntax_class in (
                                SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                                SourceSyntaxClass.MEMBERACCESS, SourceSyntaxClass.MEMBERARRAYREF,
                                SourceSyntaxClass.SUBSTRINGREF):
                            owned_spec_exprs.append((field_key, ev))
                        elif field_key == "iostat_var":
                            iostat_var = _expr_base_name(ev)
                        else:
                            extra_specs.append((field_key, _io_scalar_or_expr(ev)))
                    else:
                        break
                    pos = after_ev_pos
                    changed = True
                    continue
            if pos_ord == 0 and unit is None:
                expr_res_p = _read_simple_expr_at(inp, pos)
                if expr_res_p is None:
                    break
                ev, after_ev_pos = expr_res_p
                sep = _peek_raw_at(inp, after_ev_pos)
                if not (sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                    break
                is_int_lit = (
                    ev.syntax_class is SourceSyntaxClass.LITERAL
                    and any(f.key == "lit_type" and isinstance(f.value, SyntaxScalar)
                            and str(f.value.value).upper() == "INTEGER"
                            for f in ev.fields)
                )
                if is_int_lit:
                    lv = next(f.value for f in ev.fields if f.key == "value")
                    try:
                        unit = SyntaxScalar(int(cast(SyntaxScalar, lv).value))
                    except (TypeError, ValueError):
                        if io_type in ("READ", "WRITE"):
                            unit = ev
                            internal_file = ev
                        else:
                            unit = ev
                elif io_type in ("READ", "WRITE"):
                    if ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                        unit = SyntaxScalar(_expr_base_name(ev))
                    elif ev.syntax_class in (
                            SourceSyntaxClass.LITERAL,
                            SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                            SourceSyntaxClass.SUBSTRINGREF):
                        unit = ev
                    else:
                        unit = None
                    internal_file = ev
                elif ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                    unit = SyntaxScalar(_expr_base_name(ev))
                else:
                    unit = ev
                pos_ord = 1
                pos = after_ev_pos
                changed = True
                continue
            if pos_ord == 1 and fmt_expr is None and not fmt and fmt_label == 0:
                expr_res_p = _read_simple_expr_at(inp, pos)
                if expr_res_p is None:
                    break
                ev, after_ev_pos = expr_res_p
                sep = _peek_raw_at(inp, after_ev_pos)
                if not (sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                    break
                if ev.syntax_class is SourceSyntaxClass.LITERAL:
                    fmap = {f.key: f.value for f in ev.fields}
                    lt = fmap.get("lit_type")
                    lit_val = fmap.get("value")
                    if isinstance(lt, SyntaxScalar) and str(lt.value).upper() in ("CHARACTER", "STRING") and isinstance(lit_val, SyntaxScalar):
                        fmt = str(lit_val.value)
                    elif isinstance(lt, SyntaxScalar) and str(lt.value).upper() == "INTEGER" and isinstance(lit_val, SyntaxScalar):
                        try:
                            fmt_label = int(lit_val.value)
                        except (TypeError, ValueError):
                            fmt_expr = ev
                    else:
                        fmt_expr = ev
                else:
                    fmt_expr = ev
                pos_ord = 2
                pos = after_ev_pos
                changed = True
                continue
            break
        if not changed:
            return frame, cur.at_position(pos), False
        updated = frame.evolve(
            pos_ordinal=pos_ord,
            unit=unit,
            internal_file=internal_file,
            fmt=fmt,
            fmt_label=fmt_label,
            fmt_expr=fmt_expr,
            end_label=end_label,
            err_label=err_label,
            nml_group=nml_group,
            iostat_var=iostat_var,
            extra_specs=tuple(extra_specs),
            owned_spec_exprs=tuple(owned_spec_exprs),
            **char_exprs,
        )
        return updated, cur.at_position(pos), False

    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            break
        if tok.kind is TokenKind.DELIMITER and tok.value == ")":
            _, after_close = cur.advance()
            updated = frame.evolve(
                phase=IoStmtPhase.IO_LIST,
                pos_ordinal=pos_ord,
                unit=unit,
                internal_file=internal_file,
                fmt=fmt,
                fmt_label=fmt_label,
                fmt_expr=fmt_expr,
                end_label=end_label,
                err_label=err_label,
                nml_group=nml_group,
                iostat_var=iostat_var,
                extra_specs=tuple(extra_specs),
                owned_spec_exprs=tuple(owned_spec_exprs),
                **char_exprs,
            )
            return updated, after_close, True
        if tok.kind is TokenKind.DELIMITER and tok.value == ",":
            _, cur = cur.advance()
            changed = True
            continue
        if tok.kind is TokenKind.OPERATOR and tok.value == "*":
            if pos_ord == 0 and unit is None:
                unit = SyntaxScalar("*")
                pos_ord = 1
                changed = True
                _, cur = cur.advance()
                continue
            if pos_ord == 1 and not fmt:
                fmt = "*"
                pos_ord = 2
                changed = True
                _, cur = cur.advance()
                continue
            break
        if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            _, after_id = cur.advance()
            eq = after_id.peek()
            if isinstance(eq, ReadToken) and eq.kind is TokenKind.OPERATOR and eq.value == "=":
                sk = tok.value.upper()
                _, after_eq = after_id.advance()
                val_tok = after_eq.peek()
                if isinstance(val_tok, ReadToken) and val_tok.kind is TokenKind.OPERATOR and val_tok.value == "*":
                    _, after_star = after_eq.advance()
                    sep = after_star.peek()
                    if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                        if sk == "UNIT":
                            unit = SyntaxScalar("*")
                        elif sk == "FMT":
                            fmt = "*"
                        else:
                            break
                        cur = after_star
                        changed = True
                        continue
                    break
                expr_res = _try_read_simple_expr(after_eq)
                if expr_res is None:
                    break
                ev, after_ev = expr_res
                sep = after_ev.peek()
                if not (isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                    break
                if sk == "UNIT":
                    unit = ev
                elif sk == "FMT":
                    fmt_expr = ev
                elif sk == "END":
                    end_label = _io_int_value(ev)
                elif sk == "ERR":
                    err_label = _io_int_value(ev)
                elif sk == "EOR":
                    extra_specs.append(("eor_label", SyntaxScalar(_io_int_value(ev))))
                elif sk == "NML":
                    nml_group = _expr_base_name(ev)
                elif sk.lower() in CHAR_EXPR_IO_SPECS and io_type != "INQUIRE":
                    char_exprs[f"{sk.lower()}_expr"] = ev
                elif sk in _FAST_IO_VALUE_SPECS:
                    field_key = _io_spec_field_key(io_type, sk)
                    if type(ev) is SyntaxNode and ev.syntax_class in (
                            SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                            SourceSyntaxClass.MEMBERACCESS, SourceSyntaxClass.MEMBERARRAYREF,
                            SourceSyntaxClass.SUBSTRINGREF):
                        owned_spec_exprs.append((field_key, ev))
                    elif field_key == "iostat_var":
                        iostat_var = _expr_base_name(ev)
                    else:
                        extra_specs.append((field_key, _io_scalar_or_expr(ev)))
                else:
                    break
                cur = after_ev
                changed = True
                continue
        if pos_ord == 0 and unit is None:
            expr_res = _try_read_simple_expr(cur)
            if expr_res is None:
                break
            ev, after_ev = expr_res
            sep = after_ev.peek()
            if not (isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                break
            is_int_lit = (
                ev.syntax_class is SourceSyntaxClass.LITERAL
                and any(f.key == "lit_type" and isinstance(f.value, SyntaxScalar)
                        and str(f.value.value).upper() == "INTEGER"
                        for f in ev.fields)
            )
            if is_int_lit:
                lv = next(f.value for f in ev.fields if f.key == "value")
                try:
                    unit = SyntaxScalar(int(cast(SyntaxScalar, lv).value))
                except (TypeError, ValueError):
                    if io_type in ("READ", "WRITE"):
                        unit = ev
                        internal_file = ev
                    else:
                        unit = ev
            elif io_type in ("READ", "WRITE"):
                if ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                    unit = SyntaxScalar(_expr_base_name(ev))
                elif ev.syntax_class in (
                        SourceSyntaxClass.LITERAL,
                        SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                        SourceSyntaxClass.SUBSTRINGREF):
                    unit = ev
                else:
                    unit = None
                internal_file = ev
            elif ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                unit = SyntaxScalar(_expr_base_name(ev))
            else:
                unit = ev
            pos_ord = 1
            cur = after_ev
            changed = True
            continue
        if pos_ord == 1 and fmt_expr is None and not fmt and fmt_label == 0:
            expr_res = _try_read_simple_expr(cur)
            if expr_res is None:
                break
            ev, after_ev = expr_res
            sep = after_ev.peek()
            if not (isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")")):
                break
            if ev.syntax_class is SourceSyntaxClass.LITERAL:
                fmap = {f.key: f.value for f in ev.fields}
                lt = fmap.get("lit_type")
                lit_val = fmap.get("value")
                if isinstance(lt, SyntaxScalar) and str(lt.value).upper() in ("CHARACTER", "STRING") and isinstance(lit_val, SyntaxScalar):
                    fmt = str(lit_val.value)
                elif isinstance(lt, SyntaxScalar) and str(lt.value).upper() == "INTEGER" and isinstance(lit_val, SyntaxScalar):
                    try:
                        fmt_label = int(lit_val.value)
                    except (TypeError, ValueError):
                        fmt_expr = ev
                else:
                    fmt_expr = ev
            else:
                fmt_expr = ev
            pos_ord = 2
            cur = after_ev
            changed = True
            continue
        break

    if not changed:
        return frame, cur, False
    updated = frame.evolve(
        pos_ordinal=pos_ord,
        unit=unit,
        internal_file=internal_file,
        fmt=fmt,
        fmt_label=fmt_label,
        fmt_expr=fmt_expr,
        end_label=end_label,
        err_label=err_label,
        nml_group=nml_group,
        iostat_var=iostat_var,
        extra_specs=tuple(extra_specs),
        owned_spec_exprs=tuple(owned_spec_exprs),
        **char_exprs,
    )
    return updated, cur, False


def _advance_past_double_colon_in_parens(cursor: Any) -> Any | None:
    """If ``::`` appears at paren-depth 0 before matching ``)``, return cursor after ``::``."""
    cur = cursor
    depth = 0
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice) or tok.kind in (TokenKind.EOL, TokenKind.EOF):
            return None
        if tok.kind is TokenKind.DELIMITER and tok.value == "(":
            depth += 1
        elif tok.kind is TokenKind.DELIMITER and tok.value == ")":
            if depth == 0:
                return None
            depth -= 1
        elif depth == 0 and tok.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and tok.value == "::":
            _, after_dc = cur.advance()
            return after_dc
        elif depth == 0 and tok.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and tok.value == ":":
            _, nxt_c = cur.advance()
            nxt = nxt_c.peek()
            if (nxt is not None and not isinstance(nxt, CanonicalTokenChoice)
                    and nxt.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and nxt.value == ":"):
                _, after_dc = nxt_c.advance()
                return after_dc
        _, cur = cur.advance()


def _finish_do_node(
    frame: DoConstructFrame,
    *,
    body: tuple[SyntaxBuildValue, ...] | None = None,
) -> SyntaxNode:
    """Build the authoritative DOLOOP SyntaxNode from a completed DoConstructFrame."""
    conc_seq = SyntaxSequence(tuple(
        SyntaxSequence((
            SyntaxScalar(v),
            s,
            e,
            SyntaxAbsent() if st is None else st,
        ))
        for v, s, e, st in frame.concurrent_controls
    ))
    return _node_stmt(
        SourceSyntaxClass.DOLOOP,
        (
            SyntaxField("var_name", SyntaxScalar(frame.var_name)),
            SyntaxField("start", SyntaxAbsent() if frame.start_expr is None else frame.start_expr),
            SyntaxField("end", SyntaxAbsent() if frame.end_expr is None else frame.end_expr),
            SyntaxField("step", SyntaxAbsent() if frame.step_expr is None else frame.step_expr),
            SyntaxField("body", SyntaxSequence(frame.body if body is None else body)),
            SyntaxField("stmt_label", SyntaxScalar(frame.stmt_label)),
            SyntaxField("is_do_while", SyntaxScalar(frame.is_do_while)),
            SyntaxField("while_condition", SyntaxAbsent() if frame.while_cond is None else frame.while_cond),
            SyntaxField("construct_name", SyntaxScalar(frame.construct_name)),
            SyntaxField("concurrent_controls", conc_seq),
            SyntaxField(
                "concurrent_mask",
                SyntaxAbsent() if frame.concurrent_mask is None else frame.concurrent_mask,
            ),
        ),
        label=frame.end_label,
    )


def _flush_where_elsewhere(frame: WhereConstructFrame) -> WhereConstructFrame:
    """Commit any open ELSEWHERE branch statements before closing or opening the next branch."""
    if not frame.in_elsewhere:
        return frame
    if frame.elsewhere_mask is not None or frame.has_masked_elsewhere:
        mask_node: SyntaxBuildValue = (
            SyntaxAbsent() if frame.elsewhere_mask is None else frame.elsewhere_mask
        )
        entry: tuple[SyntaxBuildValue, ...] = (
            SyntaxSequence((mask_node, SyntaxSequence(frame.cur_elsewhere_body))),
        )
        return frame.evolve(
            elsewhere_body=(*frame.elsewhere_body, *entry),
            elsewhere_mask=None,
            cur_elsewhere_body=(),
            has_masked_elsewhere=True,
        )
    return frame.evolve(
        elsewhere_body=(*frame.elsewhere_body, *frame.cur_elsewhere_body),
        elsewhere_mask=None,
        cur_elsewhere_body=(),
    )


@dataclass(slots=True)
class StatementKernel:
    """Step registered statement, construct, and expression frames iteratively."""

    _expr_kernel: ExpressionKernel

    def __init__(self, expr_kernel: ExpressionKernel | None = None) -> None:
        self._expr_kernel = expr_kernel or ExpressionKernel()

    def _dispatch_simple_statement(
        self, machine: ProductionMachine, item: MachineWorkItem, frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        first = None
        if frame.start_line == 0 and frame.phase is SimpleStatementPhase.ENTER:
            cand = item.cursor.peek()
            if not (cand is None or isinstance(cand, CanonicalTokenChoice)
                    or cand.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (cand.kind is TokenKind.DELIMITER and cand.value == ";")):
                first = cand
        effect = self._step_simple_statement(machine, item, frame)
        if first is not None:
            effect = _stamp_statement_start(effect, first.line, first.col)
            frame = frame.evolve(start_line=first.line, start_col=first.col)
        return _with_statement_location(effect, frame)

    def step(self, machine: ProductionMachine, item: MachineWorkItem) -> ProductionEffect:
        if item.stack is None:
            raise ValueError("statement kernel cannot step a completed root")
        frame = machine.stack_table.record(item.stack).frame
        frame_t = type(frame)
        if frame_t is IoStmtFrame and StatementKernel._step_io_stmt is not _ORIG_STEP_IO_STMT:
            return StatementKernel._step_io_stmt(self, machine, item, cast(IoStmtFrame, frame))
        expr_h = _EXPR_DISPATCH.get(frame_t)
        if expr_h is not None:
            return expr_h(self._expr_kernel, machine, item, frame)
        stmt_h = _STMT_DISPATCH.get(frame_t)
        if stmt_h is None:
            raise TypeError("statement kernel received an unregistered frame")
        return stmt_h(self, machine, item, frame)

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

    def parse_select_case(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_select_case(
            cursor, lexical_scope, active_guard,
            stmt_label=stmt_label, construct_name=construct_name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_where_construct(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        construct_name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_where_construct(
            cursor, lexical_scope, active_guard,
            stmt_label=stmt_label, construct_name=construct_name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_block_construct(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_block_construct(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label, name=name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_associate_construct(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
        name: str = "",
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_associate_construct(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label, name=name)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def parse_call_stmt(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
        *,
        stmt_label: int = 0,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_call_stmt(
            cursor, lexical_scope, active_guard, stmt_label=stmt_label)
        return machine._drive((root,), lambda item: self.step(machine, item))

    def _step_simple_statement(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if isinstance(raw_obs, CanonicalTokenChoice):
            if frame.pending_result is not None:
                return _stmt_result(frame.pending_result)
            if (frame.phase is SimpleStatementPhase.WAIT_LEAF_END
                    and frame.leaf_kind == "INCLUDE"
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.EOL):
                # A line-oriented leaf statement whose terminating EOL was
                # already consumed is complete; the next line's guarded
                # choice belongs to the enclosing body, not this statement.
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.NO_STATEMENT, SyntaxAbsent()))
            if frame.phase is SimpleStatementPhase.WAIT_ASSIGN_RHS and item.last_return is None:
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_EXPRESSION, CallSiteID.ASSIGN_RHS)
                child = ExpressionFrame(ident, ExpressionPhase.ENTER, False, 0)
                return CallProductionEffect(child, ident.return_port, frame)
            if item.last_return is None:
                return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.pending_result is not None:
            if obs is not None and (obs.kind is TokenKind.EOL or (obs.kind is TokenKind.DELIMITER and obs.value == ";")):
                return ReadTokenEffect(consume=True)
            return _stmt_result(frame.pending_result)

        if frame.phase is SimpleStatementPhase.ENTER:
            if obs is None or obs.kind is TokenKind.EOF:
                return _boundary_result(BoundaryKind.EOF, frame.stmt_label)
            if obs.kind is TokenKind.EOL or (obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ContinueProductionEffect(frame, cursor=_consume_trailing_eols(item.cursor))
            if obs.kind is TokenKind.OMP_DIRECTIVE:
                _, after_dir = item.cursor.advance()
                return self._finish_simple_stmt(frame, _node_stmt(
                    SourceSyntaxClass.OMPDIRECTIVE,
                    (SyntaxField("payload", SyntaxScalar(obs.value)),
                     *((SyntaxField("line", SyntaxScalar(obs.line)),)
                       if obs.line > 0 else ())),
                    label=frame.stmt_label,
                ), cursor=after_dir)
            if obs.kind is TokenKind.CPP_DIRECTIVE:
                _, after_dir = item.cursor.advance()
                return self._finish_simple_stmt(frame, _node_stmt(
                    SourceSyntaxClass.CPPDIRECTIVE,
                    (SyntaxField("text", SyntaxScalar(obs.value)),
                     *((SyntaxField("line", SyntaxScalar(obs.line)),)
                       if obs.line > 0 else ())),
                    label=frame.stmt_label,
                ), cursor=after_dir)
            if frame.stmt_label == 0 and obs.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                try:
                    lbl = int(obs.value)
                except ValueError:
                    lbl = 0
                if lbl > 0:
                    _, after_lbl = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(stmt_label=lbl), cursor=after_lbl)
            if obs.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT) and frame.stmt_label > 0:
                return ReadTokenEffect(consume=True)

            if frame.allow_case_boundary and obs.kind is TokenKind.IDENTIFIER and obs.value.upper() == "CASE":
                return _boundary_result(BoundaryKind.CASE, frame.stmt_label)
            if frame.allow_type_guard_boundary:
                wu = obs.value.upper() if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) else ""
                if wu == "TYPE":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() == "IS"):
                        return _boundary_result(BoundaryKind.TYPE_IS, frame.stmt_label)
                if wu == "CLASS":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
                        nu = nxt_tok.value.upper()
                        if nu == "IS":
                            return _boundary_result(BoundaryKind.CLASS_IS, frame.stmt_label)
                        if nu == "DEFAULT":
                            return _boundary_result(BoundaryKind.CLASS_DEFAULT, frame.stmt_label)
                if wu == "RANK":
                    return _boundary_result(BoundaryKind.RANK, frame.stmt_label)

            if (obs.kind is TokenKind.IDENTIFIER
                    and (obs.value.upper() in _AMBIGUOUS_SPEC_KEYWORDS
                         or (obs.value.upper().startswith("DIMENSION") and len(obs.value) > 9))
                    and not _looks_like_assignment_stmt(item.cursor)):
                _, nxt_cur = item.cursor.advance()
                nxt_tok = nxt_cur.peek()
                is_spec = nxt_tok is None or (
                    not isinstance(nxt_tok, CanonicalTokenChoice)
                    and nxt_tok.kind in (TokenKind.EOL, TokenKind.EOF, TokenKind.DELIMITER, TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.OPERATOR)
                    and not (nxt_tok.kind is TokenKind.OPERATOR and nxt_tok.value == "=")
                )
                if is_spec:
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_DECLARATION, CallSiteID.STMT_BODY_CHILD, obs)
                    decl_child = DeclarationFrame(
                        ident, DeclarationPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        decl_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))

            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value.upper() in ("ENUM", "ABSTRACT", "GO", "POINTER"):
                _, nxt_cur = item.cursor.advance()
                nxt_tok = nxt_cur.peek()
                if nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice):
                    wu = obs.value.upper()
                    if wu == "ENUM" and nxt_tok.kind is TokenKind.DELIMITER and nxt_tok.value == ",":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_DECLARATION, CallSiteID.STMT_BODY_CHILD, obs)
                        enum_child = DeclarationFrame(
                            ident, DeclarationPhase.ENTER, stmt_label=frame.stmt_label, decl_kind="ENUM")
                        return CallProductionEffect(
                            enum_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                    if (wu == "ABSTRACT" and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() == "INTERFACE"):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_INTERFACE, CallSiteID.STMT_BODY_CHILD, obs)
                        if_child = InterfaceFrame(
                            ident, InterfacePhase.ENTER, stmt_label=frame.stmt_label, is_abstract=True)
                        return CallProductionEffect(
                            if_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                    if (wu == "GO" and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() == "TO"):
                        _, after_to = nxt_cur.advance()
                        lbl_tok = after_to.peek()
                        if isinstance(lbl_tok, ReadToken) and lbl_tok.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                            _, after_lbl = after_to.advance()
                            end_tok = after_lbl.peek()
                            if end_tok is None or (isinstance(end_tok, ReadToken) and (
                                    end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                                return self._finish_simple_stmt(frame, _node_stmt(
                                    SourceSyntaxClass.GOTO,
                                    (
                                        SyntaxField("target_label", SyntaxScalar(int(lbl_tok.value))),
                                        SyntaxField("is_assigned", SyntaxScalar(False)),
                                        SyntaxField("label_variable", SyntaxScalar("")),
                                        SyntaxField("allowed_labels", SyntaxSequence(())),
                                    ),
                                    label=frame.stmt_label,
                                ), cursor=after_lbl)
                        return ContinueProductionEffect(frame.evolve(
                            phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind="GOTO"))
                    if wu == "POINTER" and nxt_tok.kind is TokenKind.DELIMITER and nxt_tok.value == "(":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_DECLARATION, CallSiteID.STMT_BODY_CHILD, obs)
                        cray_child = DeclarationFrame(
                            ident, DeclarationPhase.ENTER, stmt_label=frame.stmt_label, decl_kind="CRAY_POINTER")
                        return CallProductionEffect(
                            cray_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))

            if (obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.leaf_name
                    and obs.value.upper() not in _DECL_STARTER_KEYWORDS):
                _, nc = item.cursor.advance()
                nt = nc.peek()
                if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == ":":
                    _, nc2 = nc.advance()
                    nt2 = nc2.peek()
                    if nt2 is None or isinstance(nt2, CanonicalTokenChoice) or not (nt2.kind is TokenKind.DELIMITER and nt2.value == ":"):
                        return ContinueProductionEffect(frame.evolve(leaf_name=obs.value))
            if frame.leaf_name and (
                    (obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.leaf_name)
                    or (obs.kind is TokenKind.DELIMITER and obs.value == ":")):
                return ReadTokenEffect(consume=True)

            if (obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "INCLUDE"):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind is TokenKind.STRING_LIT):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind="INCLUDE"))

            if (obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "ERROR"):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and nxt_t.value.upper() == "STOP"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_STOP_EXPR, is_error_stop=True))

            if obs.kind is TokenKind.KEYWORD:
                word = obs.value.upper()
                if _looks_like_assignment_stmt(item.cursor):
                    return _call_expression(
                        machine, item,
                        frame.evolve(phase=SimpleStatementPhase.AFTER_ASSIGN_LHS),
                        obs, CallSiteID.ASSIGN_LHS, stop_at_logical=False, min_precedence=2,
                    )
                if word == "END":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() == "FILE"):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_IO_STMT, CallSiteID.STMT_BODY_CHILD, obs)
                        io_child = IoStmtFrame(
                            ident, IoStmtPhase.ENTER, stmt_label=frame.stmt_label)
                        return CallProductionEffect(
                            io_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                bkind = _boundary_for_keyword(word)
                if bkind is not None:
                    return _boundary_result(bkind, frame.stmt_label)
                if word == "IF":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_IF_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    if_stmt_child = IfConstructFrame(
                        ident, IfConstructPhase.ENTER, stmt_label=frame.stmt_label,
                        construct_name=frame.leaf_name)
                    return CallProductionEffect(
                        if_stmt_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "DO" and _looks_like_do_stmt(item.cursor):
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_DO_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    do_child = DoConstructFrame(
                        ident, DoConstructPhase.ENTER, stmt_label=frame.stmt_label,
                        construct_name=frame.leaf_name)
                    return CallProductionEffect(
                        do_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "DO":
                    return _call_expression(
                        machine, item,
                        frame.evolve(phase=SimpleStatementPhase.AFTER_ASSIGN_LHS),
                        obs, CallSiteID.ASSIGN_LHS, stop_at_logical=False, min_precedence=2,
                    )
                if word == "SELECT":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() in ("TYPE", "RANK")):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_SELECT_TYPE, CallSiteID.STMT_BODY_CHILD, obs)
                        st_child = SelectTypeFrame(
                            ident, SelectTypePhase.ENTER, stmt_label=frame.stmt_label,
                            construct_name=frame.leaf_name,
                            is_rank=(nxt_tok.value.upper() == "RANK"))
                        return CallProductionEffect(
                            st_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_SELECT_CASE, CallSiteID.STMT_BODY_CHILD, obs)
                    sc_child = SelectCaseFrame(
                        ident, SelectCasePhase.ENTER, stmt_label=frame.stmt_label,
                        construct_name=frame.leaf_name)
                    return CallProductionEffect(
                        sc_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "FORALL":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_FORALL_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    fa_child = ForallConstructFrame(
                        ident, ForallConstructPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        fa_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "INTERFACE":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_INTERFACE, CallSiteID.STMT_BODY_CHILD, obs)
                    iface_child = InterfaceFrame(
                        ident, InterfacePhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        iface_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "ABSTRACT":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_tok.value.upper() == "INTERFACE"):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_INTERFACE, CallSiteID.STMT_BODY_CHILD, obs)
                        iface_child = InterfaceFrame(
                            ident, InterfacePhase.ENTER, stmt_label=frame.stmt_label, is_abstract=True)
                        return CallProductionEffect(
                            iface_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "STRUCTURE":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.STMT_BODY_CHILD, obs)
                    td_child = TypeDeclFrame(
                        ident, TypeDeclPhase.ENTER, stmt_label=frame.stmt_label, is_structure=True)
                    return CallProductionEffect(
                        td_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "ENUM":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_DECLARATION, CallSiteID.STMT_BODY_CHILD, obs)
                    enum_child = DeclarationFrame(
                        ident, DeclarationPhase.ENTER, stmt_label=frame.stmt_label, decl_kind="ENUM")
                    return CallProductionEffect(
                        enum_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "ENTRY":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_UNIT, CallSiteID.STMT_BODY_CHILD, obs)
                    entry_child = UnitFrame(
                        ident, UnitPhase.NAME, unit_kind="ENTRY", is_entry=True,
                        stmt_label=frame.stmt_label, header_line=obs.line, header_col=obs.col)
                    return CallProductionEffect(
                        entry_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "WHERE":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_WHERE_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    wh_child = WhereConstructFrame(
                        ident, WhereConstructPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        wh_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "BLOCK":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_BLOCK_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    blk_child = BlockConstructFrame(
                        ident, BlockConstructPhase.ENTER, stmt_label=frame.stmt_label,
                        name=frame.leaf_name)
                    return CallProductionEffect(
                        blk_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "ASSOCIATE":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_ASSOCIATE_CONSTRUCT, CallSiteID.STMT_BODY_CHILD, obs)
                    assoc_child = AssociateConstructFrame(
                        ident, AssociateConstructPhase.ENTER, stmt_label=frame.stmt_label,
                        name=frame.leaf_name)
                    return CallProductionEffect(
                        assoc_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "CALL":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_CALL_STMT, CallSiteID.STMT_BODY_CHILD, obs)
                    call_child = CallStmtFrame(
                        ident, CallStmtPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        call_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word in ("PRINT", "WRITE", "READ", "OPEN", "CLOSE", "INQUIRE",
                            "REWIND", "BACKSPACE", "ENDFILE", "FLUSH", "FORMAT"):
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_IO_STMT, CallSiteID.STMT_BODY_CHILD, obs)
                    io_child = IoStmtFrame(
                        ident, IoStmtPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        io_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "TYPE":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    is_dec_type_io = False
                    if nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice):
                        if ((nxt_tok.kind is TokenKind.OPERATOR and nxt_tok.value == "*")
                                or nxt_tok.kind in (TokenKind.INTEGER_LIT, TokenKind.STRING_LIT)):
                            is_dec_type_io = True
                        elif nxt_tok.kind is TokenKind.IDENTIFIER:
                            _, nxt2_cur = nxt_cur.advance()
                            nxt2_tok = nxt2_cur.peek()
                            if (nxt2_tok is not None and not isinstance(nxt2_tok, CanonicalTokenChoice)
                                    and nxt2_tok.kind is TokenKind.DELIMITER and nxt2_tok.value == ","):
                                is_dec_type_io = True
                            elif nxt2_tok is not None and not isinstance(nxt2_tok, CanonicalTokenChoice) and nxt2_tok.kind in (TokenKind.EOL, TokenKind.EOF):
                                # `TYPE nmlist` (DEC namelist print) has no matching `END TYPE` in the unit.
                                sc_c = nxt2_cur
                                found_end_type = False
                                while True:
                                    st = sc_c.peek()
                                    if st is None:
                                        break
                                    if isinstance(st, CanonicalTokenChoice):
                                        if not st.alternatives:
                                            break
                                        sc_c = sc_c.select(st.alternatives[0])
                                        continue
                                    if st.kind is TokenKind.EOF:
                                        break
                                    if st.kind is TokenKind.KEYWORD:
                                        su = st.value.upper()
                                        if su == "ENDTYPE":
                                            found_end_type = True
                                            break
                                        if su in ("ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDSUBMODULE"):
                                            break
                                        if su == "END":
                                            _, s2_c = sc_c.advance()
                                            s2 = s2_c.peek()
                                            if s2 is not None and not isinstance(s2, CanonicalTokenChoice) and s2.kind is TokenKind.KEYWORD and s2.value.upper() == "TYPE":
                                                found_end_type = True
                                            break
                                    _, sc_c = sc_c.advance()
                                if not found_end_type:
                                    is_dec_type_io = True
                    if is_dec_type_io:
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_IO_STMT, CallSiteID.STMT_BODY_CHILD, obs)
                        io_child = IoStmtFrame(
                            ident, IoStmtPhase.ENTER, stmt_label=frame.stmt_label)
                        return CallProductionEffect(
                            io_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word == "ALLOCATE":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_ALLOCATE_STMT, CallSiteID.STMT_BODY_CHILD, obs)
                    alloc_child = AllocateStmtFrame(
                        ident, AllocateStmtPhase.ENTER, stmt_label=frame.stmt_label)
                    return CallProductionEffect(
                        alloc_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word in _DECL_STARTER_KEYWORDS or word == "TYPE":
                    is_type_decl = True
                    if word == "TYPE":
                        _, nxt_cur = item.cursor.advance()
                        nxt_tok = nxt_cur.peek()
                        is_type_decl = (
                            nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind is TokenKind.DELIMITER and nxt_tok.value == "("
                        )
                    elif word in _AMBIGUOUS_SPEC_KEYWORDS:
                        _, nxt_cur = item.cursor.advance()
                        nxt_tok = nxt_cur.peek()
                        is_type_decl = nxt_tok is None or (
                            not isinstance(nxt_tok, CanonicalTokenChoice)
                            and not (nxt_tok.kind is TokenKind.OPERATOR and nxt_tok.value == "=")
                        )
                    if is_type_decl:
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_DECLARATION, CallSiteID.STMT_BODY_CHILD, obs)
                        decl_child = DeclarationFrame(
                            ident, DeclarationPhase.ENTER, stmt_label=frame.stmt_label)
                        return CallProductionEffect(
                            decl_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                    if word == "TYPE":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_TYPE_DECL, CallSiteID.STMT_BODY_CHILD, obs)
                        td_child = TypeDeclFrame(
                            ident, TypeDeclPhase.ENTER, stmt_label=frame.stmt_label)
                        return CallProductionEffect(
                            td_child, ident.return_port, frame.evolve(phase=SimpleStatementPhase.RETURN))
                if word in ("NULLIFY", "DEALLOCATE"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LIST_ITEM, leaf_kind=word))
                if word in ("CONTINUE", "CYCLE", "EXIT", "RETURN", "GOTO"):
                    _, after_kw = item.cursor.advance()
                    t1 = after_kw.peek()
                    if word == "CONTINUE" and (
                            t1 is None or (isinstance(t1, ReadToken) and (
                                t1.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t1.kind is TokenKind.DELIMITER and t1.value == ";")))):
                        return self._finish_simple_stmt(frame, _node_stmt(
                            SourceSyntaxClass.ASTNODE,
                            (SyntaxField("node_type", SyntaxScalar("CONTINUE")),),
                            label=frame.stmt_label,
                        ), cursor=after_kw)
                    if word in ("CYCLE", "EXIT"):
                        loop_n = ""
                        end_c = after_kw
                        if isinstance(t1, ReadToken) and t1.kind is TokenKind.IDENTIFIER:
                            loop_n = t1.value
                            _, end_c = after_kw.advance()
                            t1 = end_c.peek()
                        if t1 is None or (isinstance(t1, ReadToken) and (
                                t1.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                            flds = [SyntaxField("node_type", SyntaxScalar(word))]
                            if loop_n:
                                flds.append(SyntaxField("loop_name", SyntaxScalar(loop_n)))
                            return self._finish_simple_stmt(frame, _node_stmt(
                                SourceSyntaxClass.ASTNODE, tuple(flds), label=frame.stmt_label,
                            ), cursor=end_c)
                    if word == "RETURN":
                        alt_i = 0
                        alt_v = ""
                        end_c = after_kw
                        if isinstance(t1, ReadToken) and t1.kind is TokenKind.INTEGER_LIT:
                            alt_i = int(t1.value)
                            _, end_c = after_kw.advance()
                            t1 = end_c.peek()
                        elif isinstance(t1, ReadToken) and t1.kind is TokenKind.IDENTIFIER:
                            alt_v = t1.value
                            _, end_c = after_kw.advance()
                            t1 = end_c.peek()
                        if t1 is None or (isinstance(t1, ReadToken) and (
                                t1.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                            return self._finish_simple_stmt(frame, _node_stmt(
                                SourceSyntaxClass.RETURN,
                                (
                                    SyntaxField("alternate_index", SyntaxScalar(alt_i)),
                                    SyntaxField("alternate_var", SyntaxScalar(alt_v)),
                                ),
                                label=frame.stmt_label,
                            ), cursor=end_c)
                    if word == "GOTO" and isinstance(t1, ReadToken) and t1.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                        _, end_c = after_kw.advance()
                        t2 = end_c.peek()
                        if t2 is None or (isinstance(t2, ReadToken) and (
                                t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                            return self._finish_simple_stmt(frame, _node_stmt(
                                SourceSyntaxClass.GOTO,
                                (
                                    SyntaxField("target_label", SyntaxScalar(int(t1.value))),
                                    SyntaxField("is_assigned", SyntaxScalar(False)),
                                    SyntaxField("label_variable", SyntaxScalar("")),
                                    SyntaxField("allowed_labels", SyntaxSequence(())),
                                ),
                                label=frame.stmt_label,
                            ), cursor=end_c)
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind=word))
                if word in ("PAUSE", "ASSIGN"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind=word))
                if word == "INCLUDE" and not _looks_like_assignment_stmt(item.cursor):
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind="INCLUDE"))
                if word == "STOP":
                    return ContinueProductionEffect(frame.evolve(
                        phase=SimpleStatementPhase.WAIT_STOP_EXPR, is_error_stop=False))
                if word == "ERROR":
                    _, nxt_c = item.cursor.advance()
                    nxt_t = nxt_c.peek()
                    if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                            and nxt_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and nxt_t.value.upper() == "STOP"):
                        return ContinueProductionEffect(frame.evolve(
                            phase=SimpleStatementPhase.WAIT_STOP_EXPR, is_error_stop=True))

            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                atom = _try_read_simple_atom(item.cursor)
                if atom is not None:
                    lhs_raw, after_lhs = atom
                    eq_tok = after_lhs.peek()
                    if isinstance(eq_tok, ReadToken) and eq_tok.kind is TokenKind.OPERATOR and eq_tok.value in ("=", "=>"):
                        _, after_eq = after_lhs.advance()
                        rhs_tok = after_eq.peek()
                        is_ptr = eq_tok.value == "=>"
                        if (not is_ptr and isinstance(rhs_tok, ReadToken)
                                and rhs_tok.kind is TokenKind.OPERATOR and rhs_tok.value == ">"):
                            _, after_eq = after_eq.advance()
                            rhs_tok = after_eq.peek()
                            is_ptr = True
                        lhs_val = _assign_lhs_node(lhs_raw)
                        if not is_ptr and isinstance(rhs_tok, ReadToken) and ExpressionKernel.step is _ORIG_EXPR_STEP:
                            rhs_res = _try_read_simple_expr(after_eq)
                            if rhs_res is not None:
                                fast_rhs, after_rhs = rhs_res
                                end_tok = after_rhs.peek()
                                if end_tok is None or (type(end_tok) is ReadToken and (
                                        end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                        or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                                    stmt_node = _node_stmt(
                                        SourceSyntaxClass.ASSIGNMENT,
                                        (
                                            SyntaxField._fast("target", lhs_val),
                                            SyntaxField._fast("value", fast_rhs),
                                            SyntaxField._fast("is_assign_stmt", SyntaxScalar(False)),
                                        ),
                                        label=frame.stmt_label,
                                    )
                                    return self._finish_simple_stmt(frame, stmt_node, cursor=after_rhs)
                        wait_frame = frame.evolve(
                            phase=SimpleStatementPhase.WAIT_ASSIGN_RHS,
                            lhs=lhs_val,
                            is_pointer_assign=is_ptr,
                        )
                        if isinstance(rhs_tok, ReadToken):
                            return _call_expression(
                                machine, item, wait_frame, rhs_tok, CallSiteID.ASSIGN_RHS,
                                stop_at_logical=False, min_precedence=0, cursor=after_eq,
                            )
                        if isinstance(rhs_tok, CanonicalTokenChoice):
                            return ContinueProductionEffect(wait_frame, cursor=after_eq)

            return _call_expression(
                machine, item,
                frame.evolve(phase=SimpleStatementPhase.AFTER_ASSIGN_LHS),
                obs, CallSiteID.ASSIGN_LHS, stop_at_logical=False, min_precedence=2,
            )

        if frame.phase is SimpleStatementPhase.WAIT_LEAF_END:
            return self._step_leaf_statement(item, frame)

        if frame.phase is SimpleStatementPhase.WAIT_LIST_ITEM:
            return self._step_list_statement(machine, item, frame)

        if frame.phase is SimpleStatementPhase.WAIT_GOTO_EXPR:
            return self._step_goto_expr(machine, item, frame)

        if frame.phase is SimpleStatementPhase.WAIT_STOP_EXPR:
            return self._step_stop_stmt(machine, item, frame)

        if frame.phase is SimpleStatementPhase.AFTER_ASSIGN_LHS:
            if item.last_return is None:
                raise ValueError("assignment lhs return missing")
            lhs_val = _assign_lhs_node(cast(SyntaxBuildValue, item.last_return.value))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>"):
                _, after_eq = item.cursor.advance()
                rhs_tok = after_eq.peek()
                is_ptr = obs.value == "=>"
                if (not is_ptr and isinstance(rhs_tok, ReadToken)
                        and rhs_tok.kind is TokenKind.OPERATOR and rhs_tok.value == ">"):
                    _, after_eq = after_eq.advance()
                    rhs_tok = after_eq.peek()
                    is_ptr = True
                wait_frame = frame.evolve(
                    phase=SimpleStatementPhase.WAIT_ASSIGN_RHS,
                    lhs=lhs_val,
                    is_pointer_assign=is_ptr,
                )
                if isinstance(rhs_tok, ReadToken):
                    return _call_expression(
                        machine, item, wait_frame, rhs_tok, CallSiteID.ASSIGN_RHS,
                        stop_at_logical=False, min_precedence=0, cursor=after_eq,
                    )
                return ContinueProductionEffect(wait_frame, cursor=after_eq)
            return ContinueProductionEffect(frame.evolve(
                phase=SimpleStatementPhase.WAIT_LEAF_END, leaf_kind="INCLUDE"))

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
                    return _stmt_result(stmt_node, cursor=_consume_trailing_eols(item.cursor))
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
            if frame.consume_eol and isinstance(item.last_return.value, StatementProductionResult):
                res_v = item.last_return.value
                if res_v.kind is StatementResultKind.ONE_STATEMENT and type(res_v.value) is SyntaxNode:
                    return _stmt_result(res_v.value, cursor=_consume_trailing_eols(item.cursor))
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

        if kind == "INCLUDE":
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.NO_STATEMENT, SyntaxAbsent()))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            if frame.consume_eol and obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ReturnValueEffect(StatementProductionResult(
                StatementResultKind.NO_STATEMENT, SyntaxAbsent()))

        if kind == "OMP_DIRECTIVE":
            if obs is not None and obs.kind is TokenKind.OMP_DIRECTIVE:
                return ReadTokenEffect(consume=True)
            return self._finish_simple_stmt(frame, _node_stmt(
                SourceSyntaxClass.OMPDIRECTIVE,
                (SyntaxField("payload", SyntaxScalar(frame.leaf_name)),
                 *((SyntaxField("line", SyntaxScalar(frame.leaf_int)),)
                   if frame.leaf_int > 0 else ())),
                label=frame.stmt_label,
            ), cursor=item.cursor)

        if kind == "CPP_DIRECTIVE":
            if obs is not None and obs.kind is TokenKind.CPP_DIRECTIVE:
                return ReadTokenEffect(consume=True)
            return self._finish_simple_stmt(frame, _node_stmt(
                SourceSyntaxClass.CPPDIRECTIVE,
                (SyntaxField("text", SyntaxScalar(frame.leaf_name)),
                 *((SyntaxField("line", SyntaxScalar(frame.leaf_int)),)
                   if frame.leaf_int > 0 else ())),
                label=frame.stmt_label,
            ), cursor=item.cursor)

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
            if not frame.is_pointer_assign:
                if (just_consumed and consumed is not None
                        and consumed.value.upper() in ("GOTO", "TO")):
                    return ContinueProductionEffect(frame.evolve(is_pointer_assign=True))
                if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and obs.value.upper() in ("GOTO", "GO", "TO")):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(is_pointer_assign=True))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(
                    phase=SimpleStatementPhase.WAIT_GOTO_EXPR, is_pointer_assign=False))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.leaf_name:
                return ContinueProductionEffect(frame.evolve(
                    phase=SimpleStatementPhase.WAIT_GOTO_EXPR, leaf_name=obs.value, is_pointer_assign=False))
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
        if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("ERROR", "STOP"):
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
                                SyntaxField("message_expr", code_val),
                                SyntaxField("is_error_stop", SyntaxScalar(frame.is_error_stop)),
                            ),
                            label=frame.stmt_label,
                        ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.STOP,
                (
                    SyntaxField("message", SyntaxScalar("")),
                    SyntaxField("code_expr", code_val),
                    SyntaxField("is_error_stop", SyntaxScalar(frame.is_error_stop)),
                ),
                label=frame.stmt_label,
            ))
        if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.STOP,
                (
                    SyntaxField("message", SyntaxScalar("")),
                    SyntaxField("code_expr", SyntaxAbsent()),
                    SyntaxField("is_error_stop", SyntaxScalar(frame.is_error_stop)),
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
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (
                    IfConstructPhase.BODY_LOOP, IfConstructPhase.ELSE_BODY_LOOP,
                    IfConstructPhase.AFTER_BODY_CHILD, IfConstructPhase.WAIT_SINGLE_STMT)
                and not (frame.phase is IfConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase in (IfConstructPhase.AFTER_ELSEIF_COND,)):
                return ContinueProductionEffect(frame.evolve(phase=IfConstructPhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is IfConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IF":
                cur0 = item.cursor
                if cur0.returns is None:
                    inp0 = cur0.current.input
                    p0 = cur0.current.position
                    open_t = _peek_raw_at(inp0, p0 + 1)
                    if open_t is not None and type(open_t) is not CanonicalTokenChoice and open_t.kind is TokenKind.DELIMITER and open_t.value == "(":
                        cond_res = _read_simple_expr_at(inp0, p0 + 2)
                        if cond_res is not None:
                            cond_e, after_cond_p = cond_res
                            close_t = _peek_raw_at(inp0, after_cond_p)
                            if close_t is not None and type(close_t) is not CanonicalTokenChoice and close_t.kind is TokenKind.DELIMITER and close_t.value == ")":
                                after_close_p = after_cond_p + 1
                                nxt = _peek_raw_at(inp0, after_close_p)
                                if nxt is not None and type(nxt) is not CanonicalTokenChoice:
                                    if nxt.kind is TokenKind.KEYWORD and nxt.value.upper() == "THEN":
                                        after_then = _peek_raw_at(inp0, after_close_p + 1)
                                        if type(after_then) is CanonicalTokenChoice:
                                            return ReadTokenEffect(consume=True)
                                        if _is_stmt_terminator(after_then):
                                            end_p = _consume_trailing_eols_pos(inp0, after_close_p + 1)
                                            return ContinueProductionEffect(
                                                frame.evolve(phase=IfConstructPhase.BODY_LOOP, condition=cond_e),
                                                cursor=cur0.at_position(end_p))
                                    if nxt.kind is TokenKind.INTEGER_LIT:
                                        return ContinueProductionEffect(
                                            frame.evolve(phase=IfConstructPhase.WAIT_ARITH_IF, condition=cond_e),
                                            cursor=cur0.at_position(after_close_p))
                                    if nxt.kind not in (TokenKind.EOL, TokenKind.EOF):
                                        fast_b = _try_parse_body_stmt_fast_at(
                                            inp0, after_close_p, ident=frame.identity,
                                            base_cur=cur0, allow_logical_if=False)
                                        if fast_b is not None:
                                            bnode, b_end_p = fast_b
                                            return _stmt_result(_node_stmt(
                                                SourceSyntaxClass.IFBLOCK,
                                                (
                                                    SyntaxField("condition", cond_e),
                                                    SyntaxField("then_body", SyntaxSequence((bnode,))),
                                                    SyntaxField("else_if_blocks", SyntaxSequence(())),
                                                    SyntaxField("else_body", SyntaxSequence(())),
                                                    SyntaxField("endif_label", SyntaxScalar(0)),
                                                ),
                                                label=frame.stmt_label,
                                            ), cursor=cur0.at_position(b_end_p))
                                        after_close_cur = cur0.at_position(after_close_p)
                                        nxt_rt = _peek_at(inp0, after_close_p)
                                        assert isinstance(nxt_rt, ReadToken)
                                        ident = machine.child_identity(
                                            item, ProductionID.PARSE_SIMPLE_STATEMENT,
                                            CallSiteID.IF_BODY_STMT, nxt_rt, cursor=after_close_cur)
                                        child = SimpleStatementFrame(
                                            ident, SimpleStatementPhase.ENTER, consume_eol=True)
                                        return CallProductionEffect(
                                            child, ident.return_port,
                                            frame.evolve(phase=IfConstructPhase.WAIT_SINGLE_STMT, condition=cond_e),
                                            cursor=after_close_cur)
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.KEYWORD
                    and item.last_token.value.upper() == "IF"):
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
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
            if not (item.last_token is not None
                    and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == ")"):
                raise ValueError(f"Expected DELIMITER ')' after IF condition, got {obs}")
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "THEN":
                _, after_then_cur = item.cursor.advance()
                after_then = after_then_cur.peek()
                if _is_stmt_terminator(after_then):
                    return ContinueProductionEffect(
                        frame.evolve(phase=IfConstructPhase.BODY_LOOP),
                        cursor=_consume_trailing_eols(after_then_cur))
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                return ContinueProductionEffect(frame.evolve(phase=IfConstructPhase.WAIT_ARITH_IF))
            if obs is None:
                raise ValueError("unexpected EOF in single-line IF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.IF_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port,
                frame.evolve(phase=IfConstructPhase.WAIT_SINGLE_STMT))

        if frame.phase is IfConstructPhase.WAIT_ARITH_IF:
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if just_consumed and consumed is not None and consumed.kind is TokenKind.INTEGER_LIT:
                return ContinueProductionEffect(frame.evolve(
                    arith_labels=(*frame.arith_labels, int(consumed.value))))
            if obs is not None and obs.kind in (TokenKind.INTEGER_LIT, TokenKind.DELIMITER) and (
                    obs.kind is TokenKind.INTEGER_LIT or obs.value == ","):
                return ReadTokenEffect(consume=True)
            if frame.condition is None or len(frame.arith_labels) != 3:
                raise ValueError("arithmetic IF requires condition and 3 integer labels")
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.ARITHMETICIF,
                (
                    SyntaxField("expression", frame.condition),
                    SyntaxField("neg_label", SyntaxScalar(frame.arith_labels[0])),
                    SyntaxField("zero_label", SyntaxScalar(frame.arith_labels[1])),
                    SyntaxField("pos_label", SyntaxScalar(frame.arith_labels[2])),
                ),
                label=frame.stmt_label,
            ))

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
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.IF_BODY_STMT,
                    frame.evolve(phase=IfConstructPhase.AFTER_BODY_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                cur = item.cursor
                if cur.returns is None:
                    inp = cur.current.input
                    pos = cur.current.position
                    while True:
                        t = _peek_raw_at(inp, pos)
                        if t is not None and type(t) is not CanonicalTokenChoice and t.kind is TokenKind.EOL:
                            pos += 1
                            continue
                        break
                    cur = cur.at_position(pos)
                    return ContinueProductionEffect(frame, cursor=cur)
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed IF construct at EOF")
            cur = item.cursor
            if (cur.returns is None and StatementKernel._step_simple_statement is _ORIG_STEP_SIMPLE_STMT
                    and StatementKernel.step is _ORIG_STMT_STEP and ExpressionKernel.step is _ORIG_EXPR_STEP):
                batch: list[SyntaxBuildValue] = []
                inp = cur.current.input
                pos = cur.current.position
                nxt = raw_obs
                while True:
                    fast_stmt = _try_parse_body_stmt_fast_at(
                        inp, pos, ident=frame.identity, base_cur=cur)
                    if fast_stmt is None:
                        break
                    stmt_node, pos = fast_stmt
                    pos = _consume_trailing_eols_pos(inp, pos)
                    batch.append(stmt_node)
                    nxt = _peek_at(inp, pos)
                    if nxt is None or isinstance(nxt, CanonicalTokenChoice) or nxt.kind is TokenKind.EOF:
                        break
                if batch:
                    cur = cur.at_position(pos)
                    if frame.in_else:
                        frame = frame.evolve(else_body=(*frame.else_body, *batch))
                    elif frame.in_elseif:
                        frame = frame.evolve(current_elseif_body=(*frame.current_elseif_body, *batch))
                    else:
                        frame = frame.evolve(then_body=(*frame.then_body, *batch))
                    if isinstance(nxt, CanonicalTokenChoice):
                        return _call_choice_body_segment(
                            machine, item, CallSiteID.IF_BODY_STMT,
                            frame.evolve(phase=IfConstructPhase.AFTER_BODY_CHILD), cursor=cur,
                        )
                    if nxt is None or nxt.kind is TokenKind.EOF:
                        raise ValueError("unclosed IF construct at EOF")
                    if nxt.kind is TokenKind.KEYWORD:
                        wu = nxt.value.upper()
                        if wu == "ENDIF":
                            t2 = _peek_raw_at(inp, pos + 1)
                            if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                                    t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                                end_p = _consume_trailing_eols_pos(inp, pos + 1)
                                branches = frame.elseif_branches
                                if frame.in_elseif and frame.current_elseif_cond is not None:
                                    branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                                if frame.condition is None:
                                    raise ValueError("IF construct missing condition")
                                return _stmt_result(_node_stmt(
                                    SourceSyntaxClass.IFBLOCK,
                                    (
                                        SyntaxField("condition", frame.condition),
                                        SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                                        SyntaxField("else_if_blocks", SyntaxSequence(tuple(
                                            SyntaxSequence((c, SyntaxSequence(b))) for c, b in branches
                                        ))),
                                        SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                                        SyntaxField("endif_label", SyntaxScalar(0)),
                                    ),
                                    label=frame.stmt_label,
                                ), cursor=cur.at_position(end_p))
                        elif wu == "END":
                            t2 = _peek_raw_at(inp, pos + 1)
                            t3 = _peek_raw_at(inp, pos + 2)
                            if (t2 is not None and type(t2) is not CanonicalTokenChoice
                                    and t2.kind is TokenKind.KEYWORD and t2.value.upper() == "IF"
                                    and (t3 is None or (type(t3) is not CanonicalTokenChoice and (
                                        t3.kind in (TokenKind.EOL, TokenKind.EOF)
                                        or (t3.kind is TokenKind.DELIMITER and t3.value == ";"))))):
                                end_p = _consume_trailing_eols_pos(inp, pos + 2)
                                branches = frame.elseif_branches
                                if frame.in_elseif and frame.current_elseif_cond is not None:
                                    branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                                if frame.condition is None:
                                    raise ValueError("IF construct missing condition")
                                return _stmt_result(_node_stmt(
                                    SourceSyntaxClass.IFBLOCK,
                                    (
                                        SyntaxField("condition", frame.condition),
                                        SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                                        SyntaxField("else_if_blocks", SyntaxSequence(tuple(
                                            SyntaxSequence((c, SyntaxSequence(b))) for c, b in branches
                                        ))),
                                        SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                                        SyntaxField("endif_label", SyntaxScalar(0)),
                                    ),
                                    label=frame.stmt_label,
                                ), cursor=cur.at_position(end_p))
                        elif wu == "ELSE" and not frame.in_else:
                            t2 = _peek_raw_at(inp, pos + 1)
                            if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                                    t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                                end_p = _consume_trailing_eols_pos(inp, pos + 1)
                                branches = frame.elseif_branches
                                if frame.in_elseif and frame.current_elseif_cond is not None:
                                    branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                                return ContinueProductionEffect(
                                    frame.evolve(
                                        phase=IfConstructPhase.BODY_LOOP,
                                        elseif_branches=branches,
                                        current_elseif_cond=None,
                                        current_elseif_body=(),
                                        in_else=True,
                                        in_elseif=False,
                                    ),
                                    cursor=cur.at_position(end_p),
                                )
                    assert isinstance(nxt, ReadToken)
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.IF_BODY_STMT, nxt, cursor=cur)
                    child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
                    return CallProductionEffect(
                        child, ident.return_port,
                        frame.evolve(phase=IfConstructPhase.AFTER_BODY_CHILD), cursor=cur)
            if cur.returns is None and obs.kind is TokenKind.KEYWORD:
                inp = cur.current.input
                pos = cur.current.position
                wu = obs.value.upper()
                if wu == "ENDIF":
                    t2 = _peek_raw_at(inp, pos + 1)
                    if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                            t2.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                        end_p = _consume_trailing_eols_pos(inp, pos + 1)
                        branches = frame.elseif_branches
                        if frame.in_elseif and frame.current_elseif_cond is not None:
                            branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                        if frame.condition is None:
                            raise ValueError("IF construct missing condition")
                        return _stmt_result(_node_stmt(
                            SourceSyntaxClass.IFBLOCK,
                            (
                                SyntaxField("condition", frame.condition),
                                SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                                SyntaxField("else_if_blocks", SyntaxSequence(tuple(
                                    SyntaxSequence((c, SyntaxSequence(b))) for c, b in branches
                                ))),
                                SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                                SyntaxField("endif_label", SyntaxScalar(0)),
                            ),
                            label=frame.stmt_label,
                        ), cursor=cur.at_position(end_p))
                elif wu == "END":
                    t2 = _peek_raw_at(inp, pos + 1)
                    t3 = _peek_raw_at(inp, pos + 2)
                    if (t2 is not None and type(t2) is not CanonicalTokenChoice
                            and t2.kind is TokenKind.KEYWORD and t2.value.upper() == "IF"
                            and (t3 is None or (type(t3) is not CanonicalTokenChoice and (
                                t3.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t3.kind is TokenKind.DELIMITER and t3.value == ";"))))):
                        end_p = _consume_trailing_eols_pos(inp, pos + 2)
                        branches = frame.elseif_branches
                        if frame.in_elseif and frame.current_elseif_cond is not None:
                            branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                        if frame.condition is None:
                            raise ValueError("IF construct missing condition")
                        return _stmt_result(_node_stmt(
                            SourceSyntaxClass.IFBLOCK,
                            (
                                SyntaxField("condition", frame.condition),
                                SyntaxField("then_body", SyntaxSequence(frame.then_body)),
                                SyntaxField("else_if_blocks", SyntaxSequence(tuple(
                                    SyntaxSequence((c, SyntaxSequence(b))) for c, b in branches
                                ))),
                                SyntaxField("else_body", SyntaxSequence(frame.else_body)),
                                SyntaxField("endif_label", SyntaxScalar(0)),
                            ),
                            label=frame.stmt_label,
                        ), cursor=cur.at_position(end_p))
                elif wu == "ELSE" and not frame.in_else:
                    t2 = _peek_raw_at(inp, pos + 1)
                    if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                            t2.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                        end_p = _consume_trailing_eols_pos(inp, pos + 1)
                        branches = frame.elseif_branches
                        if frame.in_elseif and frame.current_elseif_cond is not None:
                            branches = (*branches, (frame.current_elseif_cond, frame.current_elseif_body))
                        return ContinueProductionEffect(
                            frame.evolve(
                                phase=IfConstructPhase.BODY_LOOP,
                                elseif_branches=branches,
                                current_elseif_cond=None,
                                current_elseif_body=(),
                                in_else=True,
                                in_elseif=False,
                            ),
                            cursor=cur.at_position(end_p),
                        )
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
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                if frame.in_else:
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.BODY_LOOP,
                        else_body=(*frame.else_body, *added),
                    ))
                if frame.in_elseif:
                    return ContinueProductionEffect(frame.evolve(
                        phase=IfConstructPhase.BODY_LOOP,
                        current_elseif_body=(*frame.current_elseif_body, *added),
                    ))
                return ContinueProductionEffect(frame.evolve(
                    phase=IfConstructPhase.BODY_LOOP,
                    then_body=(*frame.then_body, *added),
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
            if isinstance(raw_obs, CanonicalTokenChoice):
                return ReadTokenEffect(consume=False)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ELSE":
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "IF"
                    and item.last_token is not None and item.last_token.kind is TokenKind.KEYWORD
                    and item.last_token.value.upper() == "ELSE"):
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
            flushed = frame.elseif_branches
            if frame.in_elseif and frame.current_elseif_cond is not None:
                flushed = (*flushed, (frame.current_elseif_cond, frame.current_elseif_body))
            return ContinueProductionEffect(frame.evolve(
                phase=IfConstructPhase.BODY_LOOP,
                elseif_branches=flushed,
                current_elseif_cond=None,
                current_elseif_body=(),
                in_else=True,
                in_elseif=False,
            ))

        if frame.phase is IfConstructPhase.WAIT_ELSEIF_COND:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ELSEIF", "ELSE", "IF"):
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.KEYWORD
                    and item.last_token.value.upper() in ("ELSEIF", "IF")):
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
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
            if (item.last_token is not None and obs is not None
                    and obs.kind in (TokenKind.EOL, TokenKind.EOF)
                    and not (item.last_token.kind is TokenKind.DELIMITER
                             and item.last_token.value == ")")
                    and not (item.last_token.kind is TokenKind.KEYWORD
                             and item.last_token.value.upper() == "THEN")):
                raise ValueError(f"Expected DELIMITER ')' after ELSE IF condition, got {obs}")
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "THEN":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                cur = item.cursor
                if cur.returns is None:
                    inp = cur.current.input
                    pos = cur.current.position
                    while True:
                        t = _peek_raw_at(inp, pos)
                        if t is not None and type(t) is not CanonicalTokenChoice and t.kind is TokenKind.EOL:
                            pos += 1
                            continue
                        break
                    cur = cur.at_position(pos)
                    return ContinueProductionEffect(
                        frame.evolve(phase=IfConstructPhase.BODY_LOOP), cursor=cur)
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
                        SyntaxField("construct_name", SyntaxScalar(frame.construct_name)),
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
                    SyntaxField("construct_name", SyntaxScalar(frame.construct_name)),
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
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (DoConstructPhase.BODY_LOOP, DoConstructPhase.AFTER_BODY_CHILD)
                and not (frame.phase is DoConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase is not DoConstructPhase.RETURN):
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is DoConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "DO":
                _, cur = item.cursor.advance()
                tok = cur.peek()
                end_lbl = frame.end_label
                if isinstance(tok, ReadToken) and tok.kind is TokenKind.INTEGER_LIT and end_lbl == 0:
                    end_lbl = int(tok.value)
                    _, cur = cur.advance()
                    tok = cur.peek()
                    if isinstance(tok, ReadToken) and tok.kind is TokenKind.DELIMITER and tok.value == ",":
                        _, cur = cur.advance()
                        tok = cur.peek()
                if isinstance(tok, ReadToken):
                    if tok.kind is TokenKind.EOL:
                        _, cur = cur.advance()
                        return ContinueProductionEffect(
                            frame.evolve(phase=DoConstructPhase.BODY_LOOP, end_label=end_lbl),
                            cursor=cur)
                    if tok.kind is TokenKind.DELIMITER and tok.value == ";":
                        return ContinueProductionEffect(
                            frame.evolve(phase=DoConstructPhase.BODY_LOOP, end_label=end_lbl),
                            cursor=cur)
                    if tok.kind is TokenKind.KEYWORD and tok.value.upper() == "WHILE":
                        _, after_w = cur.advance()
                        op_t = after_w.peek()
                        if isinstance(op_t, ReadToken) and op_t.kind is TokenKind.DELIMITER and op_t.value == "(":
                            _, after_op = after_w.advance()
                            cond_res = _try_read_simple_expr(after_op)
                            if cond_res is not None:
                                cond_e, after_c = cond_res
                                cl_t = after_c.peek()
                                if isinstance(cl_t, ReadToken) and cl_t.kind is TokenKind.DELIMITER and cl_t.value == ")":
                                    _, after_cl = after_c.advance()
                                    end_t = after_cl.peek()
                                    if isinstance(end_t, ReadToken) and (
                                            end_t.kind is TokenKind.EOL
                                            or (end_t.kind is TokenKind.DELIMITER and end_t.value == ";")):
                                        if end_t.kind is TokenKind.EOL:
                                            _, after_cl = after_cl.advance()
                                        return ContinueProductionEffect(
                                            frame.evolve(
                                                phase=DoConstructPhase.BODY_LOOP,
                                                end_label=end_lbl,
                                                is_do_while=True,
                                                while_cond=cond_e),
                                            cursor=after_cl)
                    if (tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                            and tok.value.upper() not in ("WHILE", "CONCURRENT")):
                        vname = tok.value
                        _, after_v = cur.advance()
                        eq_t = after_v.peek()
                        if isinstance(eq_t, ReadToken) and eq_t.kind is TokenKind.OPERATOR and eq_t.value == "=":
                            _, after_eq = after_v.advance()
                            s_res = _try_read_simple_expr(after_eq)
                            if s_res is not None:
                                s_e, after_s = s_res
                                c1 = after_s.peek()
                                if isinstance(c1, ReadToken) and c1.kind is TokenKind.DELIMITER and c1.value == ",":
                                    _, after_c1 = after_s.advance()
                                    e_res = _try_read_simple_expr(after_c1)
                                    if e_res is not None:
                                        e_e, after_e = e_res
                                        sep = after_e.peek()
                                        step_e: SyntaxBuildValue | None = None
                                        after_ctrl = after_e
                                        ok_ctrl = False
                                        if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value == ",":
                                            _, after_c2 = after_e.advance()
                                            st_res = _try_read_simple_expr(after_c2)
                                            if st_res is not None:
                                                step_e, after_ctrl = st_res
                                                sep = after_ctrl.peek()
                                                ok_ctrl = True
                                        else:
                                            ok_ctrl = True
                                        if ok_ctrl and isinstance(sep, ReadToken) and (
                                                sep.kind is TokenKind.EOL
                                                or (sep.kind is TokenKind.DELIMITER and sep.value == ";")):
                                            if sep.kind is TokenKind.EOL:
                                                _, after_ctrl = after_ctrl.advance()
                                            return ContinueProductionEffect(
                                                frame.evolve(
                                                    phase=DoConstructPhase.BODY_LOOP,
                                                    end_label=end_lbl,
                                                    var_name=vname,
                                                    start_expr=s_e,
                                                    end_expr=e_e,
                                                    step_expr=step_e),
                                                cursor=after_ctrl)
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
            if item.last_token is not None and (
                    item.last_token.kind is TokenKind.EOL
                    or (item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ";")):
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if obs.kind is TokenKind.DELIMITER and obs.value == ";":
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "WHILE":
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_WHILE_COND, is_do_while=True))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "CONCURRENT":
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONCURRENT_HEADER))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.var_name:
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_START, var_name=obs.value))
            raise ValueError(f"unexpected token in DO header: {obs}")

        if frame.phase is DoConstructPhase.CONCURRENT_HEADER:
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unclosed DO CONCURRENT at EOF")
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "CONCURRENT":
                return ReadTokenEffect(consume=True)
            if (obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and not frame.concurrent_controls and frame.concurrent_mask is None):
                _, cur = item.cursor.advance()
                after_dc = _advance_past_double_colon_in_parens(cur)
                return ContinueProductionEffect(
                    frame,
                    cursor=after_dc if after_dc is not None else cur,
                )
            if obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.CONCURRENT_TAIL))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind is TokenKind.OPERATOR and nxt_t.value == "="):
                    return ContinueProductionEffect(frame.evolve(
                        phase=DoConstructPhase.CONCURRENT_START,
                        cur_conc_var=obs.value,
                        var_name=frame.var_name or obs.value,
                    ))
            if frame.concurrent_controls:
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.CONCURRENT_MASK))
            raise ValueError(f"unexpected token in DO CONCURRENT header: {obs}")

        if frame.phase is DoConstructPhase.CONCURRENT_START:
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value == frame.cur_conc_var
                    and item.last_token != obs
                    and not (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR and item.last_token.value == "=")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                start_v = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONCURRENT_END,
                    cur_conc_start=start_v,
                    start_expr=frame.start_expr if frame.start_expr is not None else start_v,
                ))
            if obs is None:
                raise ValueError("unexpected EOF in DO CONCURRENT start")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.CONCURRENT_END:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                end_v = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(
                        phase=DoConstructPhase.CONCURRENT_STEP,
                        cur_conc_end=end_v,
                        end_expr=frame.end_expr if frame.end_expr is not None else end_v,
                    ))
                assert frame.cur_conc_start is not None
                ctrl_no_step = (frame.cur_conc_var, frame.cur_conc_start, end_v, None)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONCURRENT_HEADER,
                    concurrent_controls=(*frame.concurrent_controls, ctrl_no_step),
                    end_expr=frame.end_expr if frame.end_expr is not None else end_v,
                    cur_conc_var="",
                    cur_conc_start=None,
                    cur_conc_end=None,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in DO CONCURRENT end")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.CONCURRENT_STEP:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                step_v = cast(SyntaxBuildValue, item.last_return.value)
                assert frame.cur_conc_start is not None and frame.cur_conc_end is not None
                ctrl_step = (frame.cur_conc_var, frame.cur_conc_start, frame.cur_conc_end, step_v)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONCURRENT_HEADER,
                    concurrent_controls=(*frame.concurrent_controls, ctrl_step),
                    step_expr=frame.step_expr if frame.step_expr is not None else step_v,
                    cur_conc_var="",
                    cur_conc_start=None,
                    cur_conc_end=None,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in DO CONCURRENT step")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.CONCURRENT_MASK:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.CONCURRENT_HEADER,
                    concurrent_mask=cast(SyntaxBuildValue, item.last_return.value),
                ))
            if obs is None:
                raise ValueError("unexpected EOF in DO CONCURRENT mask")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DO_CONTROL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is DoConstructPhase.CONCURRENT_TAIL:
            if item.last_token is not None and (
                    item.last_token.kind is TokenKind.EOL
                    or (item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ";")):
                return ContinueProductionEffect(frame.evolve(phase=DoConstructPhase.BODY_LOOP))
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unclosed DO CONCURRENT at EOF")
            return ReadTokenEffect(consume=True)

        if frame.phase is DoConstructPhase.WAIT_WHILE_COND:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "WHILE":
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and item.last_token is not None
                    and item.last_token.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and item.last_token.value.upper() == "WHILE"):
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
                    and obs.value == frame.var_name and item.last_token != obs
                    and not (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR and item.last_token.value == "=")):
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
            if item.last_return is not None and frame.end_expr is None:
                end_val = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=DoConstructPhase.WAIT_STEP, end_expr=end_val))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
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
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.DO_BODY_STMT,
                    frame.evolve(phase=DoConstructPhase.AFTER_BODY_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                cur = item.cursor
                if cur.returns is None:
                    inp = cur.current.input
                    pos = cur.current.position
                    while True:
                        t = _peek_raw_at(inp, pos)
                        if t is not None and type(t) is not CanonicalTokenChoice and t.kind is TokenKind.EOL:
                            pos += 1
                            continue
                        break
                    cur = cur.at_position(pos)
                    return ContinueProductionEffect(frame, cursor=cur)
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed DO construct at EOF")
            cur = item.cursor
            if (cur.returns is None and StatementKernel._step_simple_statement is _ORIG_STEP_SIMPLE_STMT
                    and StatementKernel.step is _ORIG_STMT_STEP and ExpressionKernel.step is _ORIG_EXPR_STEP):
                batch: list[SyntaxBuildValue] = []
                end_lbl = frame.end_label
                inp = cur.current.input
                pos = cur.current.position
                nxt: Any = obs
                while True:
                    if end_lbl > 0:
                        peek_t = _peek_at(inp, pos)
                        if (type(peek_t) is ReadToken
                                and peek_t.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT)
                                and int(peek_t.value) == end_lbl):
                            nxt = peek_t
                            break
                    fast_stmt = _try_parse_body_stmt_fast_at(
                        inp, pos, ident=frame.identity, base_cur=cur)
                    if fast_stmt is None:
                        break
                    stmt_node, pos = fast_stmt
                    pos = _consume_trailing_eols_pos(inp, pos)
                    batch.append(stmt_node)
                    nxt = _peek_at(inp, pos)
                    if nxt is None or type(nxt) is CanonicalTokenChoice or nxt.kind is TokenKind.EOF:
                        break
                if batch:
                    cur = cur.at_position(pos)
                    frame = frame.evolve(body=(*frame.body, *batch))
                    if isinstance(nxt, CanonicalTokenChoice):
                        return _call_choice_body_segment(
                            machine, item, CallSiteID.DO_BODY_STMT,
                            frame.evolve(phase=DoConstructPhase.AFTER_BODY_CHILD), cursor=cur,
                        )
                    if nxt is None or nxt.kind is TokenKind.EOF:
                        raise ValueError("unclosed DO construct at EOF")
                    if frame.end_label == 0 and not frame.construct_name and nxt.kind is TokenKind.KEYWORD:
                        wu = nxt.value.upper()
                        do_end_p = -1
                        if wu == "ENDDO":
                            t2 = _peek_raw_at(inp, pos + 1)
                            if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                                    t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                                do_end_p = _consume_trailing_eols_pos(inp, pos + 1)
                        elif wu == "END":
                            t2 = _peek_raw_at(inp, pos + 1)
                            t3 = _peek_raw_at(inp, pos + 2)
                            if (t2 is not None and type(t2) is not CanonicalTokenChoice
                                    and t2.kind is TokenKind.KEYWORD and t2.value.upper() == "DO"
                                    and (t3 is None or (type(t3) is not CanonicalTokenChoice and (
                                        t3.kind in (TokenKind.EOL, TokenKind.EOF)
                                        or (t3.kind is TokenKind.DELIMITER and t3.value == ";"))))):
                                do_end_p = _consume_trailing_eols_pos(inp, pos + 2)
                        if do_end_p >= 0:
                            return _stmt_result(_finish_do_node(frame), cursor=cur.at_position(do_end_p))
                    assert isinstance(nxt, ReadToken)
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.DO_BODY_STMT, nxt, cursor=cur)
                    child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
                    return CallProductionEffect(
                        child, ident.return_port,
                        frame.evolve(phase=DoConstructPhase.AFTER_BODY_CHILD), cursor=cur)
            if cur.returns is None and frame.end_label == 0 and not frame.construct_name and obs.kind is TokenKind.KEYWORD:
                inp = cur.current.input
                pos = cur.current.position
                wu = obs.value.upper()
                do_end_p = -1
                if wu == "ENDDO":
                    t2 = _peek_raw_at(inp, pos + 1)
                    if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                            t2.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                        do_end_p = _consume_trailing_eols_pos(inp, pos + 1)
                elif wu == "END":
                    t2 = _peek_raw_at(inp, pos + 1)
                    t3 = _peek_raw_at(inp, pos + 2)
                    if (t2 is not None and type(t2) is not CanonicalTokenChoice
                            and t2.kind is TokenKind.KEYWORD and t2.value.upper() == "DO"
                            and (t3 is None or (type(t3) is not CanonicalTokenChoice and (
                                t3.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t3.kind is TokenKind.DELIMITER and t3.value == ";"))))):
                        do_end_p = _consume_trailing_eols_pos(inp, pos + 2)
                if do_end_p >= 0:
                    return _stmt_result(_finish_do_node(frame), cursor=cur.at_position(do_end_p))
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
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                new_body = (*frame.body, *added)
                if (res.kind is StatementResultKind.ONE_STATEMENT
                        and frame.end_label > 0 and _stmt_has_label(res.value, frame.end_label)):
                    return _stmt_result(_finish_do_node(frame, body=new_body))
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
                return _stmt_result(_finish_do_node(frame))
            if obs is not None and obs.kind is TokenKind.KEYWORD:
                wu = obs.value.upper()
                if wu in ("ENDDO", "END") or (
                        wu == "DO" and item.last_token is not None
                        and item.last_token.kind is TokenKind.KEYWORD
                        and item.last_token.value.upper() == "END"):
                    return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name
                    and obs.value.lower() == frame.construct_name.lower()):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_finish_do_node(frame))

        raise NotImplementedError(f"do-construct phase {frame.phase.value}")

    def _step_statement_body(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: StatementBodyFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        in_next = frame.phase is StatementBodyPhase.NEXT_STMT
        if (in_next and isinstance(raw_obs, CanonicalTokenChoice)
                and frame.choice_path_depth >= 0
                and len(item.source_paths[0]) <= frame.choice_path_depth
                and not frame.items):
            return ReadTokenEffect(consume=False)
        if (in_next and frame.stop_at_return_depth >= 0
                and _cursor_return_depth(item.cursor) <= frame.stop_at_return_depth):
            return ReturnValueEffect(StatementProductionResult(
                StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
        if isinstance(raw_obs, CanonicalTokenChoice) and in_next:
            return _call_choice_body_segment(
                machine, item, CallSiteID.STMT_BODY_CHILD,
                frame.evolve(phase=StatementBodyPhase.AFTER_STMT),
                is_contains_body=frame.is_contains_body,
                is_program_file_body=frame.is_program_file_body,
            )
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is StatementBodyPhase.NEXT_STMT:
            if obs is not None and obs.kind is TokenKind.EOL:
                cur = item.cursor
                if cur.returns is None:
                    inp = cur.current.input
                    pos = cur.current.position
                    while True:
                        t = _peek_raw_at(inp, pos)
                        if t is not None and type(t) is not CanonicalTokenChoice and t.kind is TokenKind.EOL:
                            pos += 1
                            continue
                        break
                    cur = cur.at_position(pos)
                    return ContinueProductionEffect(frame, cursor=cur)
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
            if frame.is_program_file_body:
                if obs.kind in (TokenKind.CPP_DIRECTIVE, TokenKind.OMP_DIRECTIVE):
                    if obs.kind is TokenKind.CPP_DIRECTIVE:
                        dnode = _node_stmt(
                            SourceSyntaxClass.CPPDIRECTIVE,
                            (SyntaxField("text", SyntaxScalar(obs.value)),
                             SyntaxField("line", SyntaxScalar(obs.line))),
                        )
                    else:
                        dnode = _node_stmt(
                            SourceSyntaxClass.OMPDIRECTIVE,
                            (SyntaxField("payload", SyntaxScalar(obs.value)),
                             SyntaxField("line", SyntaxScalar(obs.line))),
                        )
                    return ContinueProductionEffect(
                        frame.evolve(items=(*frame.items, dnode)),
                        cursor=item.cursor.advance()[1],
                    )
                if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "TYPE":
                    _, nxt_c = item.cursor.advance()
                    nxt_t = nxt_c.peek()
                    if not (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                            and nxt_t.kind is TokenKind.DELIMITER and nxt_t.value == "("):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_TYPE_DECL, CallSiteID.PROGRAM_UNIT, obs)
                        td_child = TypeDeclFrame(ident, TypeDeclPhase.ENTER)
                        return CallProductionEffect(
                            td_child, ident.return_port,
                            frame.evolve(phase=StatementBodyPhase.AFTER_STMT))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_UNIT, CallSiteID.PROGRAM_UNIT, obs)
                child_pf = UnitFrame(ident, UnitPhase.PREFIX)
                return CallProductionEffect(
                    child_pf, ident.return_port,
                    frame.evolve(phase=StatementBodyPhase.AFTER_STMT))
            if frame.is_contains_body:
                if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "CONTAINS":
                    return ReadTokenEffect(consume=True)
                if obs.kind is TokenKind.KEYWORD and obs.value.upper() in (
                        "END", "ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION",
                        "ENDMODULE", "ENDSUBMODULE"):
                    return ReturnValueEffect(StatementProductionResult(
                        StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_UNIT, CallSiteID.UNIT_CONTAINED, obs)
                child_u = UnitFrame(ident, UnitPhase.PREFIX)
                return CallProductionEffect(
                    child_u, ident.return_port, frame.evolve(phase=StatementBodyPhase.AFTER_STMT))
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.STMT_BODY_CHILD, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=StatementBodyPhase.AFTER_STMT))
        if frame.phase is StatementBodyPhase.AFTER_STMT:
            if item.last_return is None:
                raise ValueError("statement-body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=StatementBodyPhase.NEXT_STMT,
                    items=(*frame.items, *added),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                if (frame.stop_at_return_depth >= 0 and not frame.is_contains_body
                        and cast(SyntaxBoundary, res.value).kind is BoundaryKind.CONTAINS):
                    return ContinueProductionEffect(frame.evolve(
                        phase=StatementBodyPhase.NEXT_STMT, is_contains_body=True))
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.items)))
            return ContinueProductionEffect(frame.evolve(phase=StatementBodyPhase.NEXT_STMT))
        raise NotImplementedError(f"statement-body phase {frame.phase.value}")

    def _finish_simple_stmt(
        self,
        frame: SimpleStatementFrame,
        node: SyntaxNode,
        *,
        cursor: BranchCursor | None = None,
    ) -> ProductionEffect:
        if frame.consume_eol:
            if cursor is not None:
                return _stmt_result(node, cursor=_consume_trailing_eols(cursor))
            return ContinueProductionEffect(frame.evolve(pending_result=node))
        return _stmt_result(node)

    def _step_list_statement(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        kind = frame.leaf_kind
        if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == kind:
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(" and item.last_token is not None and item.last_token.value.upper() == kind:
            return ReadTokenEffect(consume=True)
        if frame.lhs is not None:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                val = cast(SyntaxBuildValue, item.last_return.value)
                if frame.leaf_name == "STAT":
                    svar = _expr_base_name(val)
                    return ContinueProductionEffect(frame.evolve(
                        lhs=None, leaf_name="", stat_var=svar))
                if frame.leaf_name == "ERRMSG":
                    return ContinueProductionEffect(frame.evolve(
                        lhs=None, leaf_name="", errmsg_expr=val))
            if obs is None:
                raise ValueError("unexpected EOF in DEALLOCATE specifier")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DEALLOCATE_ITEM,
                stop_at_logical=False, min_precedence=0,
            )
        if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
            val = cast(SyntaxBuildValue, item.last_return.value)
            if (kind == "DEALLOCATE" and obs is not None and obs.kind is TokenKind.OPERATOR
                    and obs.value == "=" and type(val) is SyntaxNode
                    and val.syntax_class is SourceSyntaxClass.IDENTIFIER):
                kw = ""
                for f in val.fields:
                    if f.key == "name":
                        if hasattr(f.value, "token"):
                            kw = cast(Any, f.value).token.value.upper()
                        elif type(f.value) is SyntaxScalar and isinstance(f.value.value, str):
                            kw = f.value.value.upper()
                if kw in ("STAT", "ERRMSG"):
                    return ContinueProductionEffect(frame.evolve(lhs=val, leaf_name=kw))
            if not frame.list_items or frame.list_items[-1] is not val:
                return ContinueProductionEffect(frame.evolve(list_items=(*frame.list_items, val)))
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
            return ReadTokenEffect(consume=True)
        if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
            return ReadTokenEffect(consume=True)
        if item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ")":
            if kind == "NULLIFY":
                return self._finish_simple_stmt(frame, _node_stmt(
                    SourceSyntaxClass.NULLIFYSTMT,
                    (SyntaxField("targets", SyntaxSequence(frame.list_items)),),
                    label=frame.stmt_label,
                ))
            alloc_seqs = tuple(
                SyntaxSequence((
                    SyntaxScalar(_expr_base_name(it)),
                    SyntaxSequence(()),
                    it,
                ))
                for it in frame.list_items
            )
            return self._finish_simple_stmt(frame, _node_stmt(
                SourceSyntaxClass.DEALLOCATE,
                (
                    SyntaxField("allocations", SyntaxSequence(alloc_seqs)),
                    SyntaxField("stat_var", SyntaxScalar(frame.stat_var)),
                    SyntaxField("errmsg", SyntaxAbsent() if frame.errmsg_expr is None else frame.errmsg_expr),
                ),
                label=frame.stmt_label,
            ))
        if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
            raise ValueError(f"unclosed {kind} list")
        cs = CallSiteID.NULLIFY_TARGET if kind == "NULLIFY" else CallSiteID.DEALLOCATE_ITEM
        return _call_expression(
            machine, item, frame, obs, cs, stop_at_logical=False, min_precedence=2,
        )

    def _step_goto_expr(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SimpleStatementFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        consumed = item.last_token
        just_consumed = consumed is not None and consumed != obs
        if frame.leaf_name:
            # Assigned GOTO var [(l1, l2, ...)]
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value.upper() != "TO" and not frame.extra_labels):
                tok_tag = f"@{obs.line}:{obs.col}"
                if frame.leaf_kind != tok_tag:
                    new_name = (
                        obs.value if (frame.leaf_kind == "GOTO" and obs.value == frame.leaf_name)
                        else frame.leaf_name + obs.value
                    )
                    return ContinueProductionEffect(frame.evolve(
                        leaf_name=new_name, leaf_kind=tok_tag))
                return ReadTokenEffect(consume=True)
            if just_consumed and consumed is not None and consumed.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                return ContinueProductionEffect(frame.evolve(
                    extra_labels=(*frame.extra_labels, int(consumed.value))))
            if obs is not None and (
                    obs.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL)
                    or (obs.kind is TokenKind.DELIMITER and obs.value in ("(", ",", ")"))
                    or (obs.kind is TokenKind.KEYWORD and obs.value.upper() == "TO")):
                return ReadTokenEffect(consume=True)
            return self._finish_simple_stmt(frame, _node_stmt(
                SourceSyntaxClass.GOTO,
                (
                    SyntaxField("target_label", SyntaxScalar(0)),
                    SyntaxField("is_assigned", SyntaxScalar(True)),
                    SyntaxField("label_variable", SyntaxScalar(frame.leaf_name)),
                    SyntaxField("allowed_labels", SyntaxSequence(tuple(
                        SyntaxScalar(lbl) for lbl in frame.extra_labels))),
                ),
                label=frame.stmt_label,
            ))
        # Computed GOTO (l1, l2, ...) [,] expr
        if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
            expr = cast(SyntaxBuildValue, item.last_return.value)
            return self._finish_simple_stmt(frame, _node_stmt(
                SourceSyntaxClass.COMPUTEDGOTO,
                (
                    SyntaxField("labels", SyntaxSequence(tuple(
                        SyntaxScalar(lbl) for lbl in frame.extra_labels))),
                    SyntaxField("expression", expr),
                ),
                label=frame.stmt_label,
            ))
        if not frame.is_pointer_assign:
            # is_pointer_assign doubles as "closed label list ')' seen"
            if just_consumed and consumed is not None and consumed.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                return ContinueProductionEffect(frame.evolve(
                    extra_labels=(*frame.extra_labels, int(consumed.value))))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(is_pointer_assign=True))
            if obs is not None and (
                    obs.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL)
                    or (obs.kind is TokenKind.DELIMITER and obs.value in ("(", ","))):
                return ReadTokenEffect(consume=True)
            raise ValueError("malformed computed GOTO label list")
        if obs is not None and (
                (obs.kind is TokenKind.DELIMITER and obs.value in (")", ","))
                or (obs.kind is TokenKind.KEYWORD and obs.value.upper() == "TO")):
            return ReadTokenEffect(consume=True)
        if obs is None:
            raise ValueError("unexpected EOF in computed GOTO expression")
        return _call_expression(
            machine, item, frame, obs, CallSiteID.GOTO_EXPR,
            stop_at_logical=False, min_precedence=0,
        )

    def _step_select_case(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SelectCaseFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (SelectCasePhase.BODY_LOOP, SelectCasePhase.AFTER_CHILD)
                and not (frame.phase is SelectCasePhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase in (SelectCasePhase.AFTER_EXPR,)):
                return ContinueProductionEffect(frame.evolve(phase=SelectCasePhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is SelectCasePhase.ENTER:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("SELECT", "CASE"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in SELECT CASE")
            return _call_expression(
                machine, item, frame.evolve(phase=SelectCasePhase.WAIT_EXPR),
                obs, CallSiteID.SELECT_EXPR, stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is SelectCasePhase.WAIT_EXPR:
            if item.last_return is None:
                raise ValueError("SELECT CASE expression missing")
            return ContinueProductionEffect(frame.evolve(
                phase=SelectCasePhase.AFTER_EXPR,
                expr=cast(SyntaxBuildValue, item.last_return.value),
            ))
        if frame.phase is SelectCasePhase.AFTER_EXPR:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=SelectCasePhase.BODY_LOOP))
        if frame.phase is SelectCasePhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.SELECT_BODY_STMT,
                    frame.evolve(phase=SelectCasePhase.AFTER_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed SELECT CASE at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.SELECT_BODY_STMT, obs)
            child = SimpleStatementFrame(
                ident, SimpleStatementPhase.ENTER, consume_eol=True, allow_case_boundary=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=SelectCasePhase.AFTER_CHILD))
        if frame.phase is SelectCasePhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("SELECT CASE child missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectCasePhase.BODY_LOOP,
                    current_body=(*frame.current_body, *added),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                cases = frame.cases
                def_body = frame.default_body
                if frame.in_default:
                    def_body = (*def_body, *frame.current_body)
                elif frame.has_current_case:
                    cases = (*cases, (frame.current_selectors, frame.current_body))
                if b.kind is BoundaryKind.CASE:
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectCasePhase.CASE_HEADER,
                        cases=cases, default_body=def_body,
                        current_selectors=(), current_low=None, current_body=(),
                        has_current_case=False, in_default=False,
                    ))
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectCasePhase.RETURN,
                        cases=cases, default_body=def_body,
                        current_selectors=(), current_low=None, current_body=(),
                        has_current_case=False, in_default=False,
                        end_label=b.label or 0,
                    ))
                raise ValueError(f"unexpected boundary {b.kind.value} inside SELECT CASE")
            return ContinueProductionEffect(frame.evolve(phase=SelectCasePhase.BODY_LOOP))
        if frame.phase is SelectCasePhase.CASE_HEADER:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "CASE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "DEFAULT" and not frame.in_default:
                return ContinueProductionEffect(frame.evolve(in_default=True))
            if frame.in_default:
                if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "DEFAULT":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.EOL:
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=SelectCasePhase.BODY_LOOP))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectCasePhase.WAIT_CASE_VAL, has_current_case=True))
            raise ValueError(f"unexpected token after CASE: {obs}")
        if frame.phase is SelectCasePhase.WAIT_CASE_VAL:
            if (item.last_return is not None
                    and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY):
                lo = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectCasePhase.WAIT_CASE_HI, current_low=lo))
                if not frame.current_selectors or frame.current_selectors[-1][0] is not lo:
                    return ContinueProductionEffect(frame.evolve(
                        current_selectors=(*frame.current_selectors, (lo, lo))))
            if item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=SelectCasePhase.BODY_LOOP))
            if (obs is not None and obs.kind is TokenKind.DELIMITER
                    and (obs.value == "," or (
                        obs.value == "(" and (
                            item.last_token is None
                            or item.last_token.kind is not TokenKind.DELIMITER
                            or item.last_token.value != "(")))):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectCasePhase.WAIT_CASE_HI, current_low=SyntaxAbsent()))
            if obs is None:
                raise ValueError("unexpected EOF in CASE selector")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.SELECT_CASE_VALUE,
                stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is SelectCasePhase.WAIT_CASE_HI:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            lo_val = frame.current_low if frame.current_low is not None else SyntaxAbsent()
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                hi_val = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectCasePhase.WAIT_CASE_VAL,
                    current_selectors=(*frame.current_selectors, (lo_val, hi_val)),
                    current_low=None,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")"):
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectCasePhase.WAIT_CASE_VAL,
                    current_selectors=(*frame.current_selectors, (lo_val, SyntaxAbsent())),
                    current_low=None,
                ))
            if obs is None:
                raise ValueError("unexpected EOF in CASE range")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.SELECT_CASE_VALUE,
                stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is SelectCasePhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return self._finish_select_case(frame)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDSELECT", "END", "SELECT"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name and obs.value.lower() == frame.construct_name.lower():
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return self._finish_select_case(frame)
        raise NotImplementedError(f"select-case phase {frame.phase.value}")

    @staticmethod
    def _finish_select_case(frame: SelectCaseFrame) -> ProductionEffect:
        if frame.expr is None:
            raise ValueError("SELECT CASE missing selector expression")
        cases_seq = SyntaxSequence(tuple(
            SyntaxSequence((
                SyntaxSequence(tuple(SyntaxSequence((lo,)) if lo is hi else SyntaxSequence((lo, hi)) for lo, hi in sels)),
                SyntaxSequence(body),
            ))
            for sels, body in frame.cases
        ))
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.SELECTCASE,
            (
                SyntaxField("expression", frame.expr),
                SyntaxField("cases", cases_seq),
                SyntaxField("default_body", SyntaxSequence(frame.default_body)),
                SyntaxField("end_label", SyntaxScalar(frame.end_label)),
            ),
            label=frame.stmt_label,
        ))

    def _step_where_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: WhereConstructFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (WhereConstructPhase.BODY_LOOP, WhereConstructPhase.AFTER_CHILD)
                and not (frame.phase is WhereConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase in (WhereConstructPhase.AFTER_MASK,)):
                return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is WhereConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "WHERE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in WHERE mask")
            return _call_expression(
                machine, item, frame.evolve(phase=WhereConstructPhase.WAIT_MASK),
                obs, CallSiteID.WHERE_MASK, stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is WhereConstructPhase.WAIT_MASK:
            if item.last_return is None:
                raise ValueError("WHERE mask missing")
            return ContinueProductionEffect(frame.evolve(
                phase=WhereConstructPhase.AFTER_MASK,
                mask_expr=cast(SyntaxBuildValue, item.last_return.value),
            ))
        if frame.phase is WhereConstructPhase.AFTER_MASK:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.BODY_LOOP))
            if obs is None:
                raise ValueError("unexpected EOF in single-line WHERE")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.WHERE_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=WhereConstructPhase.WAIT_SINGLE_STMT))
        if frame.phase is WhereConstructPhase.WAIT_SINGLE_STMT:
            if item.last_return is None or frame.mask_expr is None:
                raise ValueError("single-line WHERE missing statement or mask")
            res = cast(StatementProductionResult, item.last_return.value)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.WHERECONSTRUCT,
                (
                    SyntaxField("mask_expr", frame.mask_expr),
                    SyntaxField("body", SyntaxSequence((res.value,))),
                    SyntaxField("elsewhere_body", SyntaxSequence(())),
                ),
                label=frame.stmt_label,
            ))
        if frame.phase is WhereConstructPhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.WHERE_BODY_STMT,
                    frame.evolve(phase=WhereConstructPhase.AFTER_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed WHERE construct at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.WHERE_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=WhereConstructPhase.AFTER_CHILD))
        if frame.phase is WhereConstructPhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("WHERE child missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                if frame.in_elsewhere:
                    return ContinueProductionEffect(frame.evolve(
                        phase=WhereConstructPhase.BODY_LOOP,
                        cur_elsewhere_body=(*frame.cur_elsewhere_body, *added),
                    ))
                return ContinueProductionEffect(frame.evolve(
                    phase=WhereConstructPhase.BODY_LOOP,
                    body=(*frame.body, *added),
                ))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind in (BoundaryKind.ELSE_WHERE, BoundaryKind.ELSE):
                    flushed = _flush_where_elsewhere(frame)
                    return ContinueProductionEffect(flushed.evolve(
                        phase=WhereConstructPhase.ELSEWHERE_HEADER,
                        in_elsewhere=True,
                        elsewhere_mask=None,
                        cur_elsewhere_body=(),
                    ))
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.RETURN))
                raise ValueError(f"unexpected boundary {b.kind.value} inside WHERE")
            return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.BODY_LOOP))
        if frame.phase is WhereConstructPhase.ELSEWHERE_HEADER:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.BODY_LOOP))
            if (item.last_return is not None
                    and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY
                    and frame.elsewhere_mask is None):
                return ContinueProductionEffect(frame.evolve(
                    elsewhere_mask=cast(SyntaxBuildValue, item.last_return.value),
                    has_masked_elsewhere=True,
                ))
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ELSEWHERE", "ELSE", "WHERE"):
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "("
                    and frame.elsewhere_mask is None
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.KEYWORD
                    and item.last_token.value.upper() in ("ELSEWHERE", "WHERE")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                if (frame.elsewhere_mask is None
                        and item.last_token is not None
                        and item.last_token.kind is TokenKind.DELIMITER
                        and item.last_token.value == "("):
                    return _call_expression(
                        machine, item, frame, obs, CallSiteID.WHERE_MASK,
                        stop_at_logical=False, min_precedence=0,
                    )
                if obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                if (obs.kind is TokenKind.IDENTIFIER
                        and frame.construct_name
                        and obs.value.lower() == frame.construct_name.lower()):
                    return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=WhereConstructPhase.BODY_LOOP))
        if frame.phase is WhereConstructPhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return self._finish_where(frame)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDWHERE", "END", "WHERE"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return self._finish_where(frame)
        raise NotImplementedError(f"where-construct phase {frame.phase.value}")

    @staticmethod
    def _finish_where(frame: WhereConstructFrame) -> ProductionEffect:
        if frame.mask_expr is None:
            raise ValueError("WHERE construct missing mask")
        flushed = _flush_where_elsewhere(frame)
        if flushed.mask_expr is None:
            raise ValueError("WHERE construct missing mask")
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.WHERECONSTRUCT,
            (
                SyntaxField("mask_expr", flushed.mask_expr),
                SyntaxField("body", SyntaxSequence(flushed.body)),
                SyntaxField("elsewhere_body", SyntaxSequence(flushed.elsewhere_body)),
            ),
            label=flushed.stmt_label,
        ))

    def _step_block_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: BlockConstructFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (BlockConstructPhase.BODY_LOOP, BlockConstructPhase.AFTER_CHILD)
                and not (frame.phase is BlockConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase in (BlockConstructPhase.ENTER,)):
                return ContinueProductionEffect(frame.evolve(phase=BlockConstructPhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is BlockConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "BLOCK":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=BlockConstructPhase.BODY_LOOP))
        if frame.phase is BlockConstructPhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.BLOCK_BODY_STMT,
                    frame.evolve(phase=BlockConstructPhase.AFTER_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed BLOCK construct at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.BLOCK_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=BlockConstructPhase.AFTER_CHILD))
        if frame.phase is BlockConstructPhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("BLOCK child missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=BlockConstructPhase.BODY_LOOP, body=(*frame.body, *added)))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(phase=BlockConstructPhase.RETURN))
                raise ValueError(f"unexpected boundary {b.kind.value} inside BLOCK")
            return ContinueProductionEffect(frame.evolve(phase=BlockConstructPhase.BODY_LOOP))
        if frame.phase is BlockConstructPhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.BLOCKCONSTRUCT,
                    (SyntaxField("name", SyntaxScalar(frame.name)),
                     SyntaxField("body", SyntaxSequence(frame.body))),
                    label=frame.stmt_label,
                ))
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDBLOCK", "END", "BLOCK"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.name and obs.value.lower() == frame.name.lower():
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.BLOCKCONSTRUCT,
                (SyntaxField("name", SyntaxScalar(frame.name)),
                 SyntaxField("body", SyntaxSequence(frame.body))),
                label=frame.stmt_label,
            ))
        raise NotImplementedError(f"block-construct phase {frame.phase.value}")

    def _step_associate_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: AssociateConstructFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (AssociateConstructPhase.BODY_LOOP, AssociateConstructPhase.AFTER_CHILD)
                and not (frame.phase is AssociateConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            if (item.last_token is not None and item.last_token.kind is TokenKind.EOL
                    and frame.phase in (AssociateConstructPhase.ASSOC_HEADER,)):
                return ContinueProductionEffect(frame.evolve(phase=AssociateConstructPhase.BODY_LOOP))
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is AssociateConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ASSOCIATE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=AssociateConstructPhase.ASSOC_HEADER))
            raise ValueError(f"expected '(' after ASSOCIATE, got {obs}")
        if frame.phase is AssociateConstructPhase.ASSOC_HEADER:
            if (obs is not None and obs.kind is TokenKind.DELIMITER
                    and (obs.value == "," or (
                        obs.value == "(" and (
                            item.last_token is None
                            or item.last_token.kind is not TokenKind.DELIMITER
                            or item.last_token.value != "(")))):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and (
                obs.kind is TokenKind.EOL
                or (obs.kind is TokenKind.DELIMITER and obs.value == ";")
            ):
                return ReadTokenEffect(consume=True)
            if item.last_token is not None and (
                item.last_token.kind is TokenKind.EOL
                or (item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ";")
            ):
                return ContinueProductionEffect(frame.evolve(phase=AssociateConstructPhase.BODY_LOOP))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.current_assoc_name:
                return ContinueProductionEffect(frame.evolve(
                    phase=AssociateConstructPhase.WAIT_TARGET, current_assoc_name=obs.value))
            raise ValueError(f"unexpected token in ASSOCIATE header: {obs}")
        if frame.phase is AssociateConstructPhase.WAIT_TARGET:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">", "=>"):
                return ReadTokenEffect(consume=True)
            if item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR and item.last_token.value in (">", "=>"):
                return ContinueProductionEffect(frame.evolve(phase=AssociateConstructPhase.AFTER_TARGET))
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value == frame.current_assoc_name):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in ASSOCIATE binding: {obs}")
        if frame.phase is AssociateConstructPhase.AFTER_TARGET:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                sel = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    phase=AssociateConstructPhase.ASSOC_HEADER,
                    associations=(*frame.associations, (frame.current_assoc_name, sel, frame.current_paren)),
                    current_assoc_name="",
                    current_paren=False,
                ))
            if obs is None:
                raise ValueError("unexpected EOF in ASSOCIATE selector")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.ASSOCIATE_SELECTOR,
                stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is AssociateConstructPhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.ASSOCIATE_BODY_STMT,
                    frame.evolve(phase=AssociateConstructPhase.AFTER_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed ASSOCIATE construct at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.ASSOCIATE_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=AssociateConstructPhase.AFTER_CHILD))
        if frame.phase is AssociateConstructPhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("ASSOCIATE child missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=AssociateConstructPhase.BODY_LOOP, body=(*frame.body, *added)))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(
                        phase=AssociateConstructPhase.RETURN, end_label=b.label or 0))
                raise ValueError(f"unexpected boundary {b.kind.value} inside ASSOCIATE")
            return ContinueProductionEffect(frame.evolve(phase=AssociateConstructPhase.BODY_LOOP))
        if frame.phase is AssociateConstructPhase.RETURN:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return self._finish_associate(frame)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDASSOCIATE", "END", "ASSOCIATE"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.name and obs.value.lower() == frame.name.lower():
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            return self._finish_associate(frame)
        raise NotImplementedError(f"associate-construct phase {frame.phase.value}")

    @staticmethod
    def _finish_associate(frame: AssociateConstructFrame) -> ProductionEffect:
        assoc_nodes = tuple(
            _node(
                SourceSyntaxClass.ASSOCIATION,
                (
                    SyntaxField("name", SyntaxScalar(aname)),
                    SyntaxField("target", asel),
                    SyntaxField("selector_parenthesized", SyntaxScalar(aparen)),
                ),
            )
            for aname, asel, aparen in frame.associations
        )
        return _stmt_result(_node_stmt(
            SourceSyntaxClass.ASSOCIATECONSTRUCT,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("associations", SyntaxSequence(assoc_nodes)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("end_label", SyntaxScalar(frame.end_label)),
            ),
            label=frame.stmt_label,
        ))

    def _step_call_stmt(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: CallStmtFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            if (frame.phase is CallStmtPhase.WAIT_ARGS
                    and item.last_return is None and frame.args is None
                    and not frame.call_args_items and not frame.alt_labels
                    and item.last_token is not None
                    and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == "("):
                # A choice at the start of the actual list is closed by the
                # list production's own bounded segment, not by this frame.
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_EXPRESSION_LIST, CallSiteID.CALL_ARGS)
                child = ExpressionListFrame(
                    ident, ExpressionListPhase.ENTER, allow_implied_do=False,
                    allow_keywords=True, keyword_offset=0)
                return CallProductionEffect(child, ident.return_port, frame)
            return ReadTokenEffect(consume=False)
        if frame.phase is CallStmtPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "CALL":
                fast_call = self._try_parse_call_fast(item.cursor, stmt_label=frame.stmt_label)
                if fast_call is not None:
                    cnode, after_c, _, _, _, _ = fast_call
                    return _stmt_result(cnode, cursor=after_c)
                _, after_call = item.cursor.advance()
                ntok = after_call.peek()
                if isinstance(ntok, ReadToken) and ntok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    cname = ntok.value.lower() if ntok.kind is TokenKind.KEYWORD else ntok.value
                    name_tok = SyntaxTokenValue.from_read_token(ntok)
                    _, after_name = after_call.advance()
                    return ContinueProductionEffect(frame.evolve(
                        phase=CallStmtPhase.WAIT_NAME, name=cname,
                        name_token=name_tok,
                        pending_kw=f"@{ntok.line}:{ntok.col}"), cursor=after_name)
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                cname = obs.value.lower() if obs.kind is TokenKind.KEYWORD else obs.value
                return ContinueProductionEffect(frame.evolve(
                    phase=CallStmtPhase.WAIT_NAME, name=cname,
                    name_token=SyntaxTokenValue.from_read_token(obs),
                    pending_kw=f"@{obs.line}:{obs.col}"))
            raise ValueError(f"expected subroutine name after CALL, got {obs}")
        if frame.phase is CallStmtPhase.WAIT_NAME:
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                tok_tag = f"@{obs.line}:{obs.col}"
                if frame.pending_kw != tok_tag:
                    if frame.called_via is not None:
                        base = frame.called_via
                    else:
                        src = (frame.name_token,) if frame.name_token is not None else ()
                        base = _node(SourceSyntaxClass.IDENTIFIER, (
                            SyntaxField(
                                "name",
                                SyntaxNameSyntax(frame.name_token)
                                if frame.name_token is not None
                                else SyntaxScalar(frame.name),
                            ),
                        ), tokens=src)
                    return ContinueProductionEffect(frame.evolve(
                        called_via=base, pending_kw=tok_tag,
                        via_member_token=None))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                tok_tag = f"@{obs.line}:{obs.col}"
                if frame.pending_kw != tok_tag:
                    part = obs.value.lower() if obs.kind is TokenKind.KEYWORD else obs.value
                    if frame.called_via is not None:
                        tok_val = SyntaxTokenValue.from_read_token(obs)
                        ma = _node(SourceSyntaxClass.MEMBERACCESS, (
                            SyntaxField("target", frame.called_via),
                            SyntaxField("member", SyntaxScalar(part.lower())),
                        ), frame.called_via, tokens=(tok_val,))
                        return ContinueProductionEffect(frame.evolve(
                            called_via=ma, name=part, pending_kw=tok_tag,
                            via_member_token=tok_val))
                    return ContinueProductionEffect(frame.evolve(
                        name=frame.name + part, pending_kw=tok_tag))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                # Procedure-designator subscript: `call arr(i)%proc(...)`,
                # `call self%list(self%nc)%proc(...)`.  The subscript list is
                # part of the data-ref (F2018 R1521), so it is parsed by the
                # expression-list production exactly like an array-element
                # designator; only the matching `)` followed by `%` makes the
                # parenthesized group a subscript rather than the call's
                # actual-argument list.
                sc_cur = item.cursor
                p_depth = 0
                after_subscript: BranchCursor | None = None
                while True:
                    st = sc_cur.peek()
                    if st is None or isinstance(st, CanonicalTokenChoice):
                        break
                    if st.kind is TokenKind.DELIMITER and st.value == "(":
                        p_depth += 1
                    elif st.kind is TokenKind.DELIMITER and st.value == ")":
                        p_depth -= 1
                        if p_depth == 0:
                            _, after_subscript = sc_cur.advance()
                            break
                    elif st.kind in (TokenKind.EOL, TokenKind.EOF):
                        break
                    _, sc_cur = sc_cur.advance()
                has_member_after = False
                if after_subscript is not None:
                    at = after_subscript.peek()
                    has_member_after = (
                        at is not None and not isinstance(at, CanonicalTokenChoice)
                        and at.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR)
                        and at.value == "%"
                    )
                if has_member_after:
                    open_tok = SyntaxTokenValue.from_read_token(obs)
                    _, after_open = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(
                            phase=CallStmtPhase.WAIT_SUBSCRIPT,
                            via_subscript_open=open_tok,
                            pending_kw="",
                        ),
                        cursor=after_open,
                    )
                return ContinueProductionEffect(frame.evolve(phase=CallStmtPhase.WAIT_ARGS, pending_kw=""))
            return self._finish_call(frame, SyntaxSequence(()))
        if frame.phase is CallStmtPhase.WAIT_SUBSCRIPT:
            if item.last_return is None:
                if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    raise ValueError("unclosed CALL designator subscript")
                ident = machine.child_identity(
                    item, ProductionID.PARSE_EXPRESSION_LIST,
                    CallSiteID.CALL_VIA_SUBSCRIPT, obs)
                child = ExpressionListFrame(
                    ident, ExpressionListPhase.ENTER, allow_implied_do=False,
                    allow_keywords=False, keyword_offset=0)
                return CallProductionEffect(child, ident.return_port, frame)
            if item.last_return.return_port is not ReturnPortID.LIST_ITEM:
                raise ValueError("CALL designator subscript returned through the wrong port")
            seq_val = item.last_return.value
            if type(seq_val) is SyntaxActualArgumentSequence:
                raw_items = tuple(actual.expression for actual in seq_val.items)
            elif type(seq_val) is SyntaxSequence:
                raw_items = seq_val.items
            else:
                raise ValueError("CALL designator subscript is not an expression list")
            if not (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")"):
                raise ValueError(f"unclosed CALL designator subscript, got {obs}")
            close_tok = SyntaxTokenValue.from_read_token(obs)
            _, after_close = item.cursor.advance()
            new_via = self._designator_with_subscript(
                frame, SyntaxSequence(raw_items), close_tok)
            return ContinueProductionEffect(
                frame.evolve(
                    phase=CallStmtPhase.WAIT_NAME,
                    called_via=new_via,
                    via_subscript_open=None,
                    via_member_token=None,
                    pending_kw="",
                ),
                cursor=after_close,
            )
        if frame.phase is CallStmtPhase.WAIT_ARGS:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.LIST_ITEM:
                args_val = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "*"):
                    return ContinueProductionEffect(frame.evolve(args=args_val))
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ContinueProductionEffect(frame.evolve(args=args_val))
                return ContinueProductionEffect(frame.evolve(
                    phase=CallStmtPhase.RETURN, args=args_val))
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    call_args_items=(*frame.call_args_items, ev), pending_kw=""))
            if (obs is not None and obs.kind is TokenKind.DELIMITER
                    and (obs.value == "," or (
                        obs.value == "("
                        and frame.args is None
                        and not frame.call_args_items
                        and not frame.alt_labels
                        and (
                            item.last_token is None
                            or item.last_token.kind is not TokenKind.DELIMITER
                            or item.last_token.value not in ("(", ","))))):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(phase=CallStmtPhase.WAIT_ALT_LABEL))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(
                    phase=CallStmtPhase.RETURN,
                    args=(frame.args if frame.args is not None else SyntaxSequence(frame.call_args_items)),
                ))
            if obs is None:
                raise ValueError("unclosed CALL argument list")
            if frame.args is None and not frame.call_args_items and not frame.alt_labels and not _call_has_alt_return(item.cursor):
                ident = machine.child_identity(
                    item, ProductionID.PARSE_EXPRESSION_LIST, CallSiteID.CALL_ARGS, obs)
                child = ExpressionListFrame(
                    ident, ExpressionListPhase.ENTER, allow_implied_do=False,
                    allow_keywords=True, keyword_offset=0)
                return CallProductionEffect(child, ident.return_port, frame)
            return _call_expression(
                machine, item, frame, obs, CallSiteID.CALL_ARG_EXPR,
                stop_at_logical=False, min_precedence=0,
            )
        if frame.phase is CallStmtPhase.WAIT_ALT_LABEL:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            consumed = item.last_token
            if consumed is not None and consumed != obs and consumed.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                return ContinueProductionEffect(frame.evolve(
                    phase=CallStmtPhase.WAIT_ARGS,
                    alt_labels=(*frame.alt_labels, int(consumed.value)),
                ))
            if obs is not None and obs.kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"expected alternate return label after '*', got {obs}")
        if frame.phase is CallStmtPhase.RETURN:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            args_v = frame.args if frame.args is not None else SyntaxSequence(frame.call_args_items)
            return self._finish_call(frame, args_v)
        raise NotImplementedError(f"call-stmt phase {frame.phase.value}")

    @staticmethod
    def _designator_with_subscript(
        frame: CallStmtFrame,
        indices_seq: SyntaxSequence,
        close_tok: SyntaxTokenValue,
    ) -> SyntaxNode:
        """Attach a parsed subscript list to the CALL procedure designator."""
        open_tok = frame.via_subscript_open
        base_via = frame.called_via
        if base_via is None:
            name_tok = frame.name_token
            name_syntax: SyntaxBuildValue = (
                _combined_name((name_tok,)) if name_tok is not None else SyntaxScalar(frame.name)
            )
            leading: tuple[SyntaxTokenValue, ...] = (
                (name_tok, open_tok) if name_tok is not None and open_tok is not None
                else ((name_tok,) if name_tok is not None
                      else ((open_tok,) if open_tok is not None else ()))
            )
            return _node(
                SourceSyntaxClass.ARRAYREF,
                (
                    SyntaxField("name", name_syntax),
                    SyntaxField("indices", indices_seq),
                ),
                *indices_seq.items,
                leading_tokens=leading,
                tokens=(close_tok,),
            )
        if (type(base_via) is SyntaxNode
                and base_via.syntax_class is SourceSyntaxClass.MEMBERACCESS):
            fmap = {f.key: f.value for f in base_via.fields}
            target = cast(SyntaxBuildValue, fmap.get("target", SyntaxAbsent()))
            member = cast(SyntaxBuildValue, fmap.get("member", SyntaxScalar("")))
            member_syntax: SyntaxBuildValue = (
                SyntaxNameSyntax(frame.via_member_token)
                if frame.via_member_token is not None else member
            )
            extra_tokens: tuple[SyntaxTokenValue, ...] = (
                ((frame.via_member_token,) if frame.via_member_token is not None else ())
                + ((open_tok,) if open_tok is not None else ())
                + (close_tok,)
            )
            return _node(
                SourceSyntaxClass.MEMBERARRAYREF,
                (
                    SyntaxField("target", target),
                    SyntaxField("member", member_syntax),
                    SyntaxField("indices", indices_seq),
                    SyntaxField("keyword_args", SyntaxAbsent()),
                ),
                target,
                *indices_seq.items,
                tokens=extra_tokens,
            )
        raise ValueError("CALL designator subscript follows an unsupported designator")

    @staticmethod
    def _build_call_node(
        name: str,
        args_v: SyntaxBuildValue,
        *,
        alt_labels: tuple[int, ...] = (),
        called_via: SyntaxBuildValue | None = None,
        stmt_label: int = 0,
    ) -> SyntaxNode:
        return _node_stmt(
            SourceSyntaxClass.CALL,
            (
                SyntaxField("name", SyntaxScalar(name)),
                SyntaxField("args", args_v),
                SyntaxField("alternate_return_labels", SyntaxSequence(tuple(
                    SyntaxScalar(lbl) for lbl in alt_labels
                ))),
                SyntaxField("is_intrinsic", SyntaxScalar(False)),
                SyntaxField("keyword_args", SyntaxSequence(())),
                SyntaxField("called_via", SyntaxAbsent() if called_via is None else called_via),
                SyntaxField("paren_args", SyntaxSequence(())),
                SyntaxField("by_val_args", SyntaxSequence(())),
            ),
            label=stmt_label,
        )

    @classmethod
    def _try_parse_call_fast(
        cls,
        cur: BranchCursor,
        stmt_label: int = 0,
    ) -> tuple[SyntaxNode, BranchCursor, ReadToken, str, SyntaxTokenValue, BranchCursor] | None:
        """Try parsing a simple positional CALL statement without entering CallStmtFrame."""
        if cur.returns is None:
            inp = cur.current.input
            pos = cur.current.position
            ntok_raw = _peek_raw_at(inp, pos + 1)
            if (ntok_raw is None or type(ntok_raw) is CanonicalTokenChoice
                    or ntok_raw.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                return None
            cname = ntok_raw.value.lower() if ntok_raw.kind is TokenKind.KEYWORD else ntok_raw.value
            after_name_p = pos + 2
            nxt = _peek_raw_at(inp, after_name_p)
            if nxt is None or (type(nxt) is not CanonicalTokenChoice and (
                    nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (nxt.kind is TokenKind.DELIMITER and nxt.value == ";"))):
                ntok_rt = ntok_raw if type(ntok_raw) is ReadToken else _peek_at(inp, pos + 1)
                assert isinstance(ntok_rt, ReadToken)
                after_name_cur = cur.at_position(after_name_p)
                return (
                    cls._build_call_node(cname, SyntaxSequence(()), stmt_label=stmt_label),
                    after_name_cur, ntok_rt, cname, SyntaxTokenValue.from_read_token(ntok_rt), after_name_cur,
                )
            if nxt is not None and type(nxt) is not CanonicalTokenChoice and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                arg_p = after_name_p + 1
                first_arg = _peek_raw_at(inp, arg_p)
                if (first_arg is not None and type(first_arg) is not CanonicalTokenChoice
                        and first_arg.kind is TokenKind.DELIMITER and first_arg.value == ")"):
                    after_close_p = arg_p + 1
                    after_c_tok = _peek_raw_at(inp, after_close_p)
                    if after_c_tok is None or (type(after_c_tok) is not CanonicalTokenChoice and (
                            after_c_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (after_c_tok.kind is TokenKind.DELIMITER and after_c_tok.value == ";"))):
                        ntok_rt = ntok_raw if type(ntok_raw) is ReadToken else _peek_at(inp, pos + 1)
                        assert isinstance(ntok_rt, ReadToken)
                        return (
                            cls._build_call_node(cname, SyntaxActualArgumentSequence(()), stmt_label=stmt_label),
                            cur.at_position(after_close_p), ntok_rt, cname,
                            SyntaxTokenValue.from_read_token(ntok_rt), cur.at_position(after_name_p),
                        )
                else:
                    actuals: list[ActualArgumentProductionResult] = []
                    while True:
                        at = _peek_raw_at(inp, arg_p)
                        if (at is None or type(at) is CanonicalTokenChoice
                                or (at.kind is TokenKind.OPERATOR and at.value in ("*", "%"))
                                or (at.kind is TokenKind.DELIMITER and at.value in ("(", "%", ")"))):
                            break
                        if at.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                            eq = _peek_raw_at(inp, arg_p + 1)
                            if eq is not None and type(eq) is not CanonicalTokenChoice and eq.kind is TokenKind.OPERATOR and eq.value == "=":
                                break
                        expr_res = _read_simple_expr_at(inp, arg_p)
                        if expr_res is None:
                            break
                        expr_node, arg_p = expr_res
                        actuals.append(ActualArgumentProductionResult(expr_node, SyntaxAbsent(), False))
                        sep = _peek_raw_at(inp, arg_p)
                        if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER:
                            if sep.value == ",":
                                arg_p += 1
                                continue
                            if sep.value == ")":
                                after_close_p = arg_p + 1
                                after_c_tok = _peek_raw_at(inp, after_close_p)
                                if after_c_tok is None or (type(after_c_tok) is not CanonicalTokenChoice and (
                                        after_c_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                        or (after_c_tok.kind is TokenKind.DELIMITER and after_c_tok.value == ";"))):
                                    ntok_rt = ntok_raw if type(ntok_raw) is ReadToken else _peek_at(inp, pos + 1)
                                    assert isinstance(ntok_rt, ReadToken)
                                    return (
                                        cls._build_call_node(
                                            cname, SyntaxActualArgumentSequence(tuple(actuals)), stmt_label=stmt_label),
                                        cur.at_position(after_close_p), ntok_rt, cname,
                                        SyntaxTokenValue.from_read_token(ntok_rt), cur.at_position(after_name_p),
                                    )
                        break
            return None
        _, after_call = cur.advance()
        ntok = after_call.peek()
        if not (isinstance(ntok, ReadToken) and ntok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
            return None
        cname = ntok.value.lower() if ntok.kind is TokenKind.KEYWORD else ntok.value
        name_tok = SyntaxTokenValue.from_read_token(ntok)
        _, after_name = after_call.advance()
        nxt = after_name.peek()
        if nxt is None or (isinstance(nxt, ReadToken) and (
                nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                or (nxt.kind is TokenKind.DELIMITER and nxt.value == ";"))):
            return (
                cls._build_call_node(cname, SyntaxSequence(()), stmt_label=stmt_label),
                after_name, ntok, cname, name_tok, after_name,
            )
        if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
            _, arg_cur = after_name.advance()
            first_arg = arg_cur.peek()
            if isinstance(first_arg, ReadToken) and first_arg.kind is TokenKind.DELIMITER and first_arg.value == ")":
                _, after_close = arg_cur.advance()
                after_c_tok = after_close.peek()
                if after_c_tok is None or (isinstance(after_c_tok, ReadToken) and (
                        after_c_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (after_c_tok.kind is TokenKind.DELIMITER and after_c_tok.value == ";"))):
                    return (
                        cls._build_call_node(cname, SyntaxActualArgumentSequence(()), stmt_label=stmt_label),
                        after_close, ntok, cname, name_tok, after_name,
                    )
            else:
                actuals_cur: list[ActualArgumentProductionResult] = []
                while True:
                    at = arg_cur.peek()
                    if (at is None or not isinstance(at, ReadToken)
                            or (at.kind is TokenKind.OPERATOR and at.value == "*")
                            or (at.kind is TokenKind.DELIMITER and at.value in ("(", "%", ")"))
                            or (at.kind is TokenKind.OPERATOR and at.value == "%")):
                        break
                    if at.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        _, after_id = arg_cur.advance()
                        eq = after_id.peek()
                        if isinstance(eq, ReadToken) and eq.kind is TokenKind.OPERATOR and eq.value == "=":
                            break
                    expr_res_cur = _try_read_simple_expr(arg_cur)
                    if expr_res_cur is None:
                        break
                    expr_node_cur, arg_cur = expr_res_cur
                    actuals_cur.append(ActualArgumentProductionResult(expr_node_cur, SyntaxAbsent(), False))
                    sep = arg_cur.peek()
                    if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER:
                        if sep.value == ",":
                            _, arg_cur = arg_cur.advance()
                            continue
                        if sep.value == ")":
                            _, after_close = arg_cur.advance()
                            after_c_tok = after_close.peek()
                            if after_c_tok is None or (isinstance(after_c_tok, ReadToken) and (
                                    after_c_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (after_c_tok.kind is TokenKind.DELIMITER and after_c_tok.value == ";"))):
                                return (
                                    cls._build_call_node(
                                        cname, SyntaxActualArgumentSequence(tuple(actuals_cur)), stmt_label=stmt_label),
                                    after_close, ntok, cname, name_tok, after_name,
                                )
                    break
        return None

    @staticmethod
    def _finish_call(
        frame: CallStmtFrame,
        args_v: SyntaxBuildValue,
        *,
        cursor: BranchCursor | None = None,
    ) -> ProductionEffect:
        if type(args_v) is not SyntaxActualArgumentSequence:
            pass
        return _stmt_result(StatementKernel._build_call_node(
            frame.name,
            args_v,
            alt_labels=frame.alt_labels,
            called_via=frame.called_via,
            stmt_label=frame.stmt_label,
        ), cursor=cursor)

    def _step_io_stmt(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: IoStmtFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if frame.phase is IoStmtPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and not frame.io_type:
                io_t = obs.value.upper()
                if io_t in ("PRINT", "TYPE", "WRITE", "READ"):
                    fast_io = self._try_parse_io_fast(item.cursor, io_t, frame.identity, stmt_label=frame.stmt_label)
                    if fast_io is not None:
                        ionode, after_io = fast_io
                        return _stmt_result(ionode, cursor=after_io)
                _, after_kw = item.cursor.advance()
                nxt = after_kw.peek()
                if (io_t == "END" and isinstance(nxt, ReadToken)
                        and nxt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and nxt.value.upper() == "FILE"):
                    io_t = "ENDFILE"
                    _, after_kw = after_kw.advance()
                    nxt = after_kw.peek()
                if io_t == "FORMAT":
                    return ContinueProductionEffect(
                        frame.evolve(phase=IoStmtPhase.FORMAT_BODY, io_type=io_t), cursor=after_kw)
                if io_t in ("PRINT", "TYPE"):
                    return ContinueProductionEffect(
                        frame.evolve(phase=IoStmtPhase.PRINT_FMT, io_type=io_t), cursor=after_kw)
                if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                    _, after_open = after_kw.advance()
                    after_open_tok = after_open.peek()
                    if (isinstance(after_open_tok, ReadToken)
                            and not (after_open_tok.kind is TokenKind.DELIMITER and after_open_tok.value == "(")):
                        spec_f = frame.evolve(phase=IoStmtPhase.SPEC_LIST, io_type=io_t)
                        spec_f, after_specs, closed = _try_consume_fast_io_specs(spec_f, after_open)
                        if closed:
                            io_items, after_list, done = _try_consume_simple_io_list(
                                after_specs, (), allow_implied_do=(io_t not in _NON_IMPLIED_DO_IO_TYPES))
                            if done:
                                return self._finish_io_stmt(
                                    spec_f.evolve(io_list=io_items), cursor=after_list)
                            return ContinueProductionEffect(
                                spec_f.evolve(phase=IoStmtPhase.IO_LIST, io_list=io_items),
                                cursor=after_list)
                        return ContinueProductionEffect(spec_f, cursor=after_specs)
                    return ContinueProductionEffect(
                        frame.evolve(phase=IoStmtPhase.SPEC_LIST, io_type=io_t), cursor=after_kw)
                return ContinueProductionEffect(
                    frame.evolve(phase=IoStmtPhase.IO_LIST, io_type=io_t), cursor=after_kw)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == frame.io_type:
                return ReadTokenEffect(consume=True)
            if frame.io_type == "FORMAT":
                return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.FORMAT_BODY))
            if frame.io_type in ("PRINT", "TYPE"):
                return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.PRINT_FMT))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.SPEC_LIST))
            return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.IO_LIST))

        if frame.phase is IoStmtPhase.FORMAT_BODY:
            cur = item.cursor
            if cur.returns is None and item.last_token is None:
                inp = cur.current.input
                pos = cur.current.position
                parts = [frame.format_text] if frame.format_text else []
                hit_choice = False
                while True:
                    tok = _peek_raw_at(inp, pos)
                    if type(tok) is CanonicalTokenChoice:
                        hit_choice = True
                        break
                    if tok is None or tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                            tok.kind is TokenKind.DELIMITER and tok.value == ";"):
                        break
                    parts.append(tok.value)
                    pos += 1
                if not hit_choice:
                    return _stmt_result(_node_stmt(
                        SourceSyntaxClass.FORMAT,
                        (
                            SyntaxField("format_string", SyntaxScalar("".join(parts))),
                            SyntaxField("items", SyntaxSequence(())),
                        ),
                        label=frame.stmt_label,
                    ), cursor=cur.at_position(pos))
                return ContinueProductionEffect(
                    frame.evolve(format_text="".join(parts)), cursor=cur.at_position(pos))
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if just_consumed and consumed is not None:
                return ContinueProductionEffect(frame.evolve(
                    format_text=frame.format_text + consumed.value))
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF) and not (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ReadTokenEffect(consume=True)
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.FORMAT,
                (
                    SyntaxField("format_string", SyntaxScalar(frame.format_text)),
                    SyntaxField("items", SyntaxSequence(())),
                ),
                label=frame.stmt_label,
            ))

        if frame.phase is IoStmtPhase.PRINT_FMT:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    fmt_expr=cast(SyntaxBuildValue, item.last_return.value)))
            if (not frame.fmt and frame.fmt_label == 0 and frame.fmt_expr is None
                    and obs is not None):
                updated_pf: IoStmtFrame | None = None
                if obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    updated_pf = frame.evolve(fmt="*")
                elif obs.kind is TokenKind.STRING_LIT:
                    updated_pf = frame.evolve(fmt=obs.value)
                elif obs.kind is TokenKind.INTEGER_LIT:
                    updated_pf = frame.evolve(fmt_label=int(obs.value))
                if updated_pf is not None:
                    _, after_tok = item.cursor.advance()
                    nxt = after_tok.peek()
                    if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == ",":
                        _, after_c = after_tok.advance()
                        return ContinueProductionEffect(updated_pf.evolve(phase=IoStmtPhase.IO_LIST), cursor=after_c)
                    if nxt is None or (isinstance(nxt, ReadToken) and (
                            nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (nxt.kind is TokenKind.DELIMITER and nxt.value == ";"))):
                        return self._finish_io_stmt(updated_pf, cursor=after_tok)
                    return ContinueProductionEffect(updated_pf, cursor=after_tok)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if not frame.fmt:
                    return ContinueProductionEffect(frame.evolve(fmt="*"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.STRING_LIT and not frame.fmt:
                return ContinueProductionEffect(frame.evolve(fmt=obs.value))
            if obs is not None and obs.kind is TokenKind.STRING_LIT and obs.value == frame.fmt:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT and frame.fmt_label == 0:
                return ContinueProductionEffect(frame.evolve(fmt_label=int(obs.value)))
            if obs is not None and obs.kind is TokenKind.INTEGER_LIT and int(obs.value) == frame.fmt_label:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.IO_LIST))
            if (obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF)
                    and not (obs.kind is TokenKind.DELIMITER and obs.value == ";")
                    and frame.fmt_expr is None and not frame.fmt and frame.fmt_label == 0):
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.IO_SPEC_EXPR,
                    stop_at_logical=False, min_precedence=0,
                )
            return self._finish_io_stmt(frame)

        if frame.phase is IoStmtPhase.SPEC_LIST:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                if frame.pos_ordinal == 0 and frame.unit is None:
                    is_int_lit = (
                        type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.LITERAL
                        and any(f.key == "lit_type" and isinstance(f.value, SyntaxScalar)
                                and str(f.value.value).upper() == "INTEGER"
                                for f in ev.fields)
                    )
                    if is_int_lit:
                        lv = next(f.value for f in cast(SyntaxNode, ev).fields if f.key == "value")
                        try:
                            return ContinueProductionEffect(frame.evolve(
                                unit=SyntaxScalar(int(cast(SyntaxScalar, lv).value)), pos_ordinal=1))
                        except (TypeError, ValueError):
                            pass
                    if frame.io_type in ("READ", "WRITE") and not is_int_lit:
                        unit_val: SyntaxBuildValue | None = None
                        if type(ev) is SyntaxNode:
                            if ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                                unit_val = SyntaxScalar(_expr_base_name(ev))
                            elif ev.syntax_class in (
                                    SourceSyntaxClass.LITERAL,
                                    SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                                    SourceSyntaxClass.SUBSTRINGREF):
                                unit_val = ev
                        return ContinueProductionEffect(frame.evolve(
                            unit=unit_val, internal_file=ev, pos_ordinal=1))
                    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
                        return ContinueProductionEffect(frame.evolve(
                            unit=SyntaxScalar(_expr_base_name(ev)), pos_ordinal=1))
                    return ContinueProductionEffect(frame.evolve(unit=ev, pos_ordinal=1))
                if frame.pos_ordinal == 1 and frame.fmt_expr is None and not frame.fmt and frame.fmt_label == 0:
                    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.LITERAL:
                        fmap = {f.key: f.value for f in ev.fields}
                        lt = fmap.get("lit_type")
                        lit_val = fmap.get("value")
                        if isinstance(lt, SyntaxScalar) and str(lt.value).upper() in ("CHARACTER", "STRING") and isinstance(lit_val, SyntaxScalar):
                            return ContinueProductionEffect(frame.evolve(fmt=str(lit_val.value), pos_ordinal=2))
                        if isinstance(lt, SyntaxScalar) and str(lt.value).upper() == "INTEGER" and isinstance(lit_val, SyntaxScalar):
                            try:
                                return ContinueProductionEffect(frame.evolve(fmt_label=int(lit_val.value), pos_ordinal=2))
                            except (TypeError, ValueError):
                                pass
                    return ContinueProductionEffect(frame.evolve(fmt_expr=ev, pos_ordinal=2))
            if (obs is not None and obs.kind is TokenKind.DELIMITER
                    and (obs.value == "," or (
                        obs.value == "(" and (
                            item.last_token is None
                            or item.last_token.kind is not TokenKind.DELIMITER
                            or item.last_token.value != "(")))):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                _, after_close = item.cursor.advance()
                t_after = after_close.peek()
                if t_after is None or (isinstance(t_after, ReadToken) and (
                        t_after.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t_after.kind is TokenKind.DELIMITER and t_after.value == ";"))):
                    return self._finish_io_stmt(frame, cursor=after_close)
                return ContinueProductionEffect(frame.evolve(phase=IoStmtPhase.IO_LIST), cursor=after_close)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.pos_ordinal == 0 and frame.unit is None:
                    _, cur = item.cursor.advance()
                    fmt_val = frame.fmt
                    pos_ord = 1
                    t1 = cur.peek()
                    if isinstance(t1, ReadToken) and t1.kind is TokenKind.DELIMITER and t1.value == ",":
                        _, after_c = cur.advance()
                        t2 = after_c.peek()
                        if isinstance(t2, ReadToken) and t2.kind is TokenKind.OPERATOR and t2.value == "*":
                            _, cur = after_c.advance()
                            fmt_val = "*"
                            pos_ord = 2
                        elif not (isinstance(t2, ReadToken) and t2.kind is TokenKind.DELIMITER and t2.value == "("):
                            cur = after_c
                    t_end = cur.peek()
                    if isinstance(t_end, ReadToken) and t_end.kind is TokenKind.DELIMITER and t_end.value == ")":
                        _, after_close = cur.advance()
                        t_after = after_close.peek()
                        updated_io = frame.evolve(unit=SyntaxScalar("*"), fmt=fmt_val, pos_ordinal=pos_ord)
                        if t_after is None or (isinstance(t_after, ReadToken) and (
                                t_after.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t_after.kind is TokenKind.DELIMITER and t_after.value == ";"))):
                            return self._finish_io_stmt(updated_io, cursor=after_close)
                        return ContinueProductionEffect(updated_io.evolve(phase=IoStmtPhase.IO_LIST), cursor=after_close)
                    return ContinueProductionEffect(frame.evolve(
                        unit=SyntaxScalar("*"), fmt=fmt_val, pos_ordinal=pos_ord), cursor=cur)
                if (frame.pos_ordinal == 1 and not frame.fmt
                        and item.last_token is not None
                        and item.last_token.kind is TokenKind.DELIMITER
                        and item.last_token.value == ","):
                    return ContinueProductionEffect(frame.evolve(fmt="*", pos_ordinal=2))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice) and nxt_t.kind is TokenKind.OPERATOR and nxt_t.value == "=":
                    _, after_eq = nxt_c.advance()
                    val_tok = after_eq.peek()
                    sk = obs.value.upper()
                    if isinstance(val_tok, ReadToken) and val_tok.kind is TokenKind.OPERATOR and val_tok.value == "*":
                        _, after_star = after_eq.advance()
                        if sk == "UNIT":
                            return ContinueProductionEffect(frame.evolve(unit=SyntaxScalar("*")), cursor=after_star)
                        if sk == "FMT":
                            return ContinueProductionEffect(frame.evolve(fmt="*"), cursor=after_star)
                    if isinstance(val_tok, ReadToken):
                        return _call_expression(
                            machine, item,
                            frame.evolve(phase=IoStmtPhase.SPEC_VALUE, pending_spec_key=sk),
                            val_tok, CallSiteID.IO_SPEC_EXPR,
                            stop_at_logical=False, min_precedence=0, cursor=after_eq,
                        )
                    return ContinueProductionEffect(frame.evolve(
                        phase=IoStmtPhase.SPEC_VALUE, pending_spec_key=sk), cursor=after_eq)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unclosed IO specifier list")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.IO_SPEC_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is IoStmtPhase.SPEC_VALUE:
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value.upper() == frame.pending_spec_key
                    and (item.last_token is None or item.last_token.value != "=")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                sk = frame.pending_spec_key
                updates: dict[str, Any] = {"phase": IoStmtPhase.SPEC_LIST, "pending_spec_key": ""}
                if sk == "UNIT":
                    updates["unit"] = ev
                elif sk == "FMT":
                    updates["fmt_expr"] = ev
                elif sk in ("END", "ERR", "EOR"):
                    label_val = _io_int_value(ev)
                    if sk == "EOR":
                        updates["extra_specs"] = (*frame.extra_specs, ("eor_label", SyntaxScalar(label_val)))
                    else:
                        updates["end_label" if sk == "END" else "err_label"] = label_val
                elif sk == "NML":
                    updates["nml_group"] = _expr_base_name(ev)
                elif sk.lower() in CHAR_EXPR_IO_SPECS and frame.io_type != "INQUIRE":
                    updates[f"{sk.lower()}_expr"] = ev
                elif sk in ("IOSTAT", "IOMSG", "POS", "SIZE", "EXIST", "OPENED", "NUMBER",
                            "NAMED", "NAME", "SEQUENTIAL", "DIRECT", "FORMATTED", "UNFORMATTED",
                            "NEXTREC", "BLANK", "POSITION", "ACTION", "DELIM", "PAD", "SIGN",
                            "DECIMAL", "NEWUNIT", "IOLENGTH", "REC", "ID", "STREAM", "ROUND",
                            "ENCODING", "PENDING", "CONVERT", "ASYNCHRONOUS",
                            "FILE", "STATUS", "FORM", "ACCESS", "RECL", "ADVANCE"):
                    field_key = _io_spec_field_key(frame.io_type, sk)
                    if type(ev) is SyntaxNode and ev.syntax_class in (
                            SourceSyntaxClass.ARRAYREF, SourceSyntaxClass.FUNCTIONCALL,
                            SourceSyntaxClass.MEMBERACCESS, SourceSyntaxClass.MEMBERARRAYREF,
                            SourceSyntaxClass.SUBSTRINGREF):
                        updates["owned_spec_exprs"] = (*frame.owned_spec_exprs, (field_key, ev))
                    elif field_key == "iostat_var":
                        updates["iostat_var"] = _expr_base_name(ev)
                    else:
                        updates["extra_specs"] = (*frame.extra_specs, (field_key, _io_scalar_or_expr(ev)))
                return ContinueProductionEffect(frame.evolve(**updates))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                sk = frame.pending_spec_key
                updates = {"phase": IoStmtPhase.SPEC_LIST, "pending_spec_key": ""}
                if sk == "UNIT":
                    updates["unit"] = SyntaxScalar("*")
                elif sk == "FMT":
                    updates["fmt"] = "*"
                return ContinueProductionEffect(frame.evolve(**updates))
            if obs is None:
                raise ValueError("unexpected EOF in IO specifier value")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.IO_SPEC_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is IoStmtPhase.IO_LIST:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                new_list = (*frame.io_list, ev) if (not frame.io_list or frame.io_list[-1] is not ev) else frame.io_list
                if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                        obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                    return self._finish_io_stmt(frame.evolve(io_list=new_list))
                if obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    _, after_c = item.cursor.advance()
                    io_items, after_list, done = _try_consume_simple_io_list(
                        after_c, new_list,
                        allow_implied_do=(frame.io_type not in _NON_IMPLIED_DO_IO_TYPES))
                    if done:
                        return self._finish_io_stmt(
                            frame.evolve(io_list=io_items), cursor=after_list)
                    nxt = after_list.peek()
                    if (isinstance(nxt, ReadToken)
                            and nxt.kind not in (TokenKind.EOL, TokenKind.EOF)
                            and not (nxt.kind is TokenKind.DELIMITER and nxt.value in (";", ")", ","))):
                        return _call_expression(
                            machine, item, frame.evolve(io_list=io_items), nxt, CallSiteID.IO_LIST_ITEM,
                            stop_at_logical=False, min_precedence=0,
                            allow_implied_do=(
                                frame.io_type not in _NON_IMPLIED_DO_IO_TYPES
                                and nxt.kind is TokenKind.DELIMITER and nxt.value == "("),
                            cursor=after_list,
                        )
                    return ContinueProductionEffect(frame.evolve(io_list=io_items), cursor=after_list)
                if new_list is not frame.io_list:
                    return ContinueProductionEffect(frame.evolve(io_list=new_list))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (")", ","):
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return self._finish_io_stmt(frame)
            allow_ido = frame.io_type not in _NON_IMPLIED_DO_IO_TYPES
            io_items, after_list, done = _try_consume_simple_io_list(
                item.cursor, frame.io_list, allow_implied_do=allow_ido)
            if done:
                return self._finish_io_stmt(frame.evolve(io_list=io_items), cursor=after_list)
            cur_after = after_list
            obs_after = cur_after.peek()
            if isinstance(obs_after, CanonicalTokenChoice):
                return ContinueProductionEffect(frame.evolve(io_list=io_items), cursor=cur_after)
            if obs_after is None:
                return self._finish_io_stmt(frame.evolve(io_list=io_items), cursor=cur_after)
            uf = frame.evolve(io_list=io_items) if io_items is not frame.io_list else frame
            if not allow_ido:
                return _call_expression(
                    machine, item, uf, obs_after, CallSiteID.IO_LIST_ITEM,
                    stop_at_logical=False, min_precedence=0, cursor=cur_after,
                )
            return _call_expression(
                machine, item, uf, obs_after, CallSiteID.IO_LIST_ITEM,
                stop_at_logical=False, min_precedence=0,
                allow_implied_do=(obs_after.kind is TokenKind.DELIMITER and obs_after.value == "("),
                cursor=cur_after,
            )

        if frame.phase is IoStmtPhase.RETURN:
            return self._finish_io_stmt(frame)

        raise NotImplementedError(f"io-stmt phase {frame.phase.value}")

    @staticmethod
    def _build_io_node(frame: IoStmtFrame) -> SyntaxNode:
        return _node_stmt(
            SourceSyntaxClass.IOSTATEMENT,
            (
                SyntaxField("io_type", SyntaxScalar(frame.io_type)),
                SyntaxField("unit", SyntaxAbsent() if frame.unit is None else frame.unit),
                SyntaxField("internal_file", SyntaxAbsent() if frame.internal_file is None else frame.internal_file),
                SyntaxField("fmt", SyntaxScalar(frame.fmt)),
                SyntaxField("fmt_label", SyntaxScalar(frame.fmt_label)),
                SyntaxField("fmt_expr", SyntaxAbsent() if frame.fmt_expr is None else frame.fmt_expr),
                SyntaxField("io_list", SyntaxSequence(frame.io_list)),
                SyntaxField("iostat_var", SyntaxScalar(frame.iostat_var)),
                SyntaxField("end_label", SyntaxScalar(frame.end_label)),
                SyntaxField("err_label", SyntaxScalar(frame.err_label)),
                SyntaxField("nml_group", SyntaxScalar(frame.nml_group)),
                SyntaxField("file", SyntaxScalar("") if frame.file_expr is None else frame.file_expr),
                SyntaxField("status", SyntaxScalar("") if frame.status_expr is None else frame.status_expr),
                SyntaxField("form", SyntaxScalar("") if frame.form_expr is None else frame.form_expr),
                SyntaxField("access", SyntaxScalar("") if frame.access_expr is None else frame.access_expr),
                SyntaxField("blank", SyntaxScalar("") if frame.blank_expr is None else frame.blank_expr),
                SyntaxField("position", SyntaxScalar("") if frame.position_expr is None else frame.position_expr),
                SyntaxField("action", SyntaxScalar("") if frame.action_expr is None else frame.action_expr),
                SyntaxField("delim", SyntaxScalar("") if frame.delim_expr is None else frame.delim_expr),
                SyntaxField("sign", SyntaxScalar("") if frame.sign_expr is None else frame.sign_expr),
                SyntaxField("decimal", SyntaxScalar("") if frame.decimal_expr is None else frame.decimal_expr),
                SyntaxField("pad", SyntaxScalar("") if frame.pad_expr is None else frame.pad_expr),
                SyntaxField("recl", SyntaxAbsent() if frame.recl_expr is None else frame.recl_expr),
                SyntaxField("advance", SyntaxScalar("") if frame.advance_expr is None else frame.advance_expr),
                SyntaxField("extra_specs", SyntaxMapping(frame.extra_specs)),
                SyntaxField("owned_spec_exprs", SyntaxMapping(frame.owned_spec_exprs)),
            ),
            label=frame.stmt_label,
        )

    @classmethod
    def _try_parse_io_fast(
        cls,
        cur: BranchCursor,
        io_t: str,
        ident: Any,
        *,
        stmt_label: int = 0,
    ) -> tuple[SyntaxNode, BranchCursor] | None:
        """Try parsing a simple non-choice PRINT/WRITE/READ statement in one shot."""
        if ident.production is not ProductionID.PARSE_IO_STMT:
            ident = type(ident)(
                ProductionID.PARSE_IO_STMT,
                ident.activation,
                ident.lexical_scope,
                ident.parent,
                CallSiteID.STMT_BODY_CHILD,
                ident.source_occurrence,
                ReturnPortID.STATEMENT_RESULT,
            )
        if cur.returns is None:
            inp = cur.current.input
            pos = cur.current.position
            if io_t in ("PRINT", "TYPE"):
                pf_tok = _peek_raw_at(inp, pos + 1)
                if pf_tok is None or type(pf_tok) is CanonicalTokenChoice:
                    return None
                if pf_tok.kind is TokenKind.OPERATOR and pf_tok.value == "*":
                    updated_p = IoStmtFrame(ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt="*")
                elif pf_tok.kind is TokenKind.STRING_LIT:
                    updated_p = IoStmtFrame(
                        ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt=pf_tok.value)
                elif pf_tok.kind is TokenKind.INTEGER_LIT:
                    updated_p = IoStmtFrame(
                        ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt_label=int(pf_tok.value))
                else:
                    return None
                after_pf_tok = _peek_raw_at(inp, pos + 2)
                if after_pf_tok is None or (type(after_pf_tok) is not CanonicalTokenChoice and (
                        after_pf_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (after_pf_tok.kind is TokenKind.DELIMITER and after_pf_tok.value == ";"))):
                    return cls._build_io_node(updated_p), cur.at_position(pos + 2)
                if after_pf_tok is not None and type(after_pf_tok) is not CanonicalTokenChoice and after_pf_tok.kind is TokenKind.DELIMITER and after_pf_tok.value == ",":
                    io_items, after_list, done = _try_consume_simple_io_list(
                        cur.at_position(pos + 3), (), allow_implied_do=True)
                    if done:
                        return cls._build_io_node(updated_p.evolve(io_list=io_items)), after_list
                return None
            if io_t in ("WRITE", "READ"):
                nxt = _peek_raw_at(inp, pos + 1)
                if nxt is not None and type(nxt) is not CanonicalTokenChoice and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                    after_open_tok = _peek_raw_at(inp, pos + 2)
                    if (after_open_tok is not None and type(after_open_tok) is not CanonicalTokenChoice
                            and not (after_open_tok.kind is TokenKind.DELIMITER and after_open_tok.value == "(")):
                        spec_f = IoStmtFrame(ident, IoStmtPhase.SPEC_LIST, stmt_label=stmt_label, io_type=io_t)
                        spec_f, after_specs, closed = _try_consume_fast_io_specs(spec_f, cur.at_position(pos + 2))
                        if closed:
                            io_items, after_list, done = _try_consume_simple_io_list(
                                after_specs, (), allow_implied_do=(io_t not in _NON_IMPLIED_DO_IO_TYPES))
                            if done:
                                return cls._build_io_node(spec_f.evolve(io_list=io_items)), after_list
            return None
        _, after_kw = cur.advance()
        if io_t in ("PRINT", "TYPE"):
            pf_tok = after_kw.peek()
            if not isinstance(pf_tok, ReadToken):
                return None
            if pf_tok.kind is TokenKind.OPERATOR and pf_tok.value == "*":
                updated_p = IoStmtFrame(ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt="*")
            elif pf_tok.kind is TokenKind.STRING_LIT:
                updated_p = IoStmtFrame(
                    ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt=pf_tok.value)
            elif pf_tok.kind is TokenKind.INTEGER_LIT:
                updated_p = IoStmtFrame(
                    ident, IoStmtPhase.IO_LIST, stmt_label=stmt_label, io_type=io_t, fmt_label=int(pf_tok.value))
            else:
                return None
            _, after_pf = after_kw.advance()
            after_pf_tok = after_pf.peek()
            if after_pf_tok is None or (isinstance(after_pf_tok, ReadToken) and (
                    after_pf_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (after_pf_tok.kind is TokenKind.DELIMITER and after_pf_tok.value == ";"))):
                return cls._build_io_node(updated_p), after_pf
            if isinstance(after_pf_tok, ReadToken) and after_pf_tok.kind is TokenKind.DELIMITER and after_pf_tok.value == ",":
                _, list_cur = after_pf.advance()
                io_items, after_list, done = _try_consume_simple_io_list(
                    list_cur, (), allow_implied_do=True)
                if done:
                    return cls._build_io_node(updated_p.evolve(io_list=io_items)), after_list
            return None
        if io_t in ("WRITE", "READ"):
            nxt = after_kw.peek()
            if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                _, after_open = after_kw.advance()
                after_open_tok = after_open.peek()
                if (isinstance(after_open_tok, ReadToken)
                        and not (after_open_tok.kind is TokenKind.DELIMITER and after_open_tok.value == "(")):
                    spec_f = IoStmtFrame(ident, IoStmtPhase.SPEC_LIST, stmt_label=stmt_label, io_type=io_t)
                    spec_f, after_specs, closed = _try_consume_fast_io_specs(spec_f, after_open)
                    if closed:
                        io_items, after_list, done = _try_consume_simple_io_list(
                            after_specs, (), allow_implied_do=(io_t not in _NON_IMPLIED_DO_IO_TYPES))
                        if done:
                            return cls._build_io_node(spec_f.evolve(io_list=io_items)), after_list
        return None

    @staticmethod
    def _finish_io_stmt(frame: IoStmtFrame, *, cursor: BranchCursor | None = None) -> ReturnValueEffect:
        return _stmt_result(StatementKernel._build_io_node(frame), cursor=cursor)

    def _step_allocate_stmt(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: AllocateStmtFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if frame.phase is AllocateStmtPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ALLOCATE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=AllocateStmtPhase.ITEM_LIST))
            raise ValueError(f"expected '(' after ALLOCATE, got {obs}")

        if frame.phase is AllocateStmtPhase.ITEM_LIST:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                return ContinueProductionEffect(frame.evolve(
                    length_selector=sel, alloc_type="CHARACTER", type_spec_checked=True))
            if not frame.type_spec_checked:
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(" and not frame.pending_spec_key:
                    return ReadTokenEffect(consume=True)
                if frame.pending_spec_key == "ALLOC_CHAR_SEL":
                    if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "CHARACTER":
                        return ReadTokenEffect(consume=True)
                    if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value in ("(", "*"):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_CHARACTER_LENGTH,
                            CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                        return CallProductionEffect(
                            CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                            ident.return_port, frame.evolve(pending_spec_key=""))
                    return ReadTokenEffect(consume=True)
                if _allocate_has_type_spec(item.cursor):
                    if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                        wu = obs.value.upper()
                        if wu == "CHARACTER":
                            _, nc = item.cursor.advance()
                            nt = nc.peek()
                            if (nt is not None and not isinstance(nt, CanonicalTokenChoice)
                                    and ((nt.kind is TokenKind.DELIMITER and nt.value == "(")
                                         or (nt.kind is TokenKind.OPERATOR and nt.value == "*"))):
                                return ContinueProductionEffect(frame.evolve(
                                    alloc_type="CHARACTER", pending_spec_key="ALLOC_CHAR_SEL"))
                            return ContinueProductionEffect(frame.evolve(
                                alloc_type="CHARACTER", type_spec_checked=True))
                        if wu in ("TYPE", "CLASS"):
                            return ContinueProductionEffect(frame.evolve(
                                pending_spec_key=wu, alloc_type=""))
                        if not frame.pending_spec_key:
                            return ContinueProductionEffect(frame.evolve(
                                alloc_type=obs.value.lower(), pending_spec_key="GENERAL_TS"))
                        if frame.pending_spec_key == "TYPE" and not frame.alloc_type:
                            return ContinueProductionEffect(frame.evolve(alloc_type=obs.value.lower()))
                        return ReadTokenEffect(consume=True)
                    if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value in ("::", ":"):
                        return ContinueProductionEffect(frame.evolve(
                            type_spec_checked=True, pending_spec_key=""))
                    if obs is not None and obs.kind is not TokenKind.EOF:
                        return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(type_spec_checked=True))
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                alloc_item = _build_allocate_item(ev)
                if not frame.allocations or frame.allocations[-1] is not alloc_item:
                    return ContinueProductionEffect(frame.evolve(
                        allocations=(*frame.allocations, alloc_item)))
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value in (",", "::", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=AllocateStmtPhase.RETURN))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind is TokenKind.OPERATOR and nxt_t.value == "="
                        and obs.value.upper() in ("STAT", "SOURCE", "MOLD", "ERRMSG")):
                    return ContinueProductionEffect(frame.evolve(
                        phase=AllocateStmtPhase.SPEC_VALUE, pending_spec_key=obs.value.upper()))
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unclosed ALLOCATE list")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.ALLOCATE_ITEM,
                stop_at_logical=False, min_precedence=2,
            )

        if frame.phase is AllocateStmtPhase.SPEC_VALUE:
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value.upper() == frame.pending_spec_key
                    and (item.last_token is None or item.last_token.value != "=")):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                ev = cast(SyntaxBuildValue, item.last_return.value)
                sk = frame.pending_spec_key
                updates: dict[str, Any] = {"phase": AllocateStmtPhase.ITEM_LIST, "pending_spec_key": ""}
                if sk == "STAT":
                    updates["stat_var"] = _expr_base_name(ev)
                elif sk == "SOURCE":
                    updates["source_expr"] = ev
                elif sk == "MOLD":
                    updates["mold_expr"] = ev
                elif sk == "ERRMSG":
                    updates["errmsg_expr"] = ev
                return ContinueProductionEffect(frame.evolve(**updates))
            if obs is None:
                raise ValueError("unexpected EOF in ALLOCATE specifier")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.ALLOCATE_ITEM,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is AllocateStmtPhase.RETURN:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            fields: list[SyntaxField] = [
                SyntaxField("allocations", SyntaxSequence(frame.allocations)),
                SyntaxField("stat_var", SyntaxScalar(frame.stat_var)),
                SyntaxField("source", SyntaxAbsent() if frame.source_expr is None else frame.source_expr),
                SyntaxField("mold", SyntaxAbsent() if frame.mold_expr is None else frame.mold_expr),
                SyntaxField("errmsg", SyntaxAbsent() if frame.errmsg_expr is None else frame.errmsg_expr),
                SyntaxField("alloc_type", SyntaxScalar(frame.alloc_type)),
            ]
            if frame.length_selector is not None:
                fields.append(SyntaxField("length_selector", frame.length_selector))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.ALLOCATE, tuple(fields), label=frame.stmt_label))

        raise NotImplementedError(f"allocate-stmt phase {frame.phase.value}")

    def _step_forall_construct(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ForallConstructFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (ForallConstructPhase.BODY_LOOP, ForallConstructPhase.AFTER_CHILD)
                and not (frame.phase is ForallConstructPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is ForallConstructPhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "FORALL":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                _, cur = item.cursor.advance()
                after_dc = _advance_past_double_colon_in_parens(cur)
                return ContinueProductionEffect(
                    frame.evolve(phase=ForallConstructPhase.HEADER_VAR),
                    cursor=after_dc if after_dc is not None else cur,
                )
            raise ValueError(f"expected '(' after FORALL, got {obs}")

        if frame.phase is ForallConstructPhase.HEADER_VAR:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and obs.value == "%":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(phase=ForallConstructPhase.BODY_LOOP))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind is TokenKind.OPERATOR and nxt_t.value == "="):
                    return ContinueProductionEffect(frame.evolve(
                        phase=ForallConstructPhase.HEADER_START, cur_var=obs.value))
            if frame.indices and obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ContinueProductionEffect(frame.evolve(phase=ForallConstructPhase.HEADER_MASK))
            raise ValueError(f"unexpected token in FORALL header: {obs}")

        if frame.phase is ForallConstructPhase.HEADER_START:
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.cur_var:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=ForallConstructPhase.HEADER_END,
                    cur_start=cast(SyntaxBuildValue, item.last_return.value)))
            if obs is None:
                raise ValueError("unexpected EOF in FORALL start")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.FORALL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is ForallConstructPhase.HEADER_END:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                end_v = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(
                        phase=ForallConstructPhase.HEADER_STEP, cur_end=end_v))
                idx = (frame.cur_var, (SyntaxAbsent() if frame.cur_start is None else frame.cur_start), end_v, None)
                return ContinueProductionEffect(frame.evolve(
                    phase=ForallConstructPhase.HEADER_VAR,
                    indices=(*frame.indices, idx),
                    cur_var="", cur_start=None, cur_end=None, cur_step=None,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in FORALL end")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.FORALL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is ForallConstructPhase.HEADER_STEP:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                step_v = cast(SyntaxBuildValue, item.last_return.value)
                idx2 = (frame.cur_var, (SyntaxAbsent() if frame.cur_start is None else frame.cur_start), (SyntaxAbsent() if frame.cur_end is None else frame.cur_end), step_v)
                return ContinueProductionEffect(frame.evolve(
                    phase=ForallConstructPhase.HEADER_VAR,
                    indices=(*frame.indices, idx2),
                    cur_var="", cur_start=None, cur_end=None, cur_step=None,
                ))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unexpected EOF in FORALL step")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.FORALL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is ForallConstructPhase.HEADER_MASK:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=ForallConstructPhase.BODY_LOOP,
                    mask=cast(SyntaxBuildValue, item.last_return.value),
                ))
            if obs is None:
                raise ValueError("unexpected EOF in FORALL mask")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.FORALL_EXPR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is ForallConstructPhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.FORALL_BODY_STMT,
                    frame.evolve(phase=ForallConstructPhase.AFTER_CHILD, single_stmt=False),
                )
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed FORALL construct at EOF")
            just_had_eol = item.last_token is not None and item.last_token.kind is TokenKind.EOL
            single = not just_had_eol and not frame.body
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.FORALL_BODY_STMT, obs)
            child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
            return CallProductionEffect(
                child, ident.return_port,
                frame.evolve(phase=ForallConstructPhase.AFTER_CHILD, single_stmt=single),
            )

        if frame.phase is ForallConstructPhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("FORALL body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                new_body = (*frame.body, *added)
                if frame.single_stmt:
                    return ContinueProductionEffect(frame.evolve(
                        phase=ForallConstructPhase.RETURN, body=new_body))
                return ContinueProductionEffect(frame.evolve(
                    phase=ForallConstructPhase.BODY_LOOP, body=new_body))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(phase=ForallConstructPhase.RETURN))
                raise ValueError(f"unexpected boundary {b.kind.value} inside FORALL")
            return ContinueProductionEffect(frame.evolve(phase=ForallConstructPhase.BODY_LOOP))

        if frame.phase is ForallConstructPhase.RETURN:
            eol_done = item.last_token is not None and item.last_token.kind is TokenKind.EOL
            if not frame.single_stmt and not eol_done:
                if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDFORALL", "END", "FORALL"):
                    return ReadTokenEffect(consume=True)
                if (obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name
                        and obs.value.lower() == frame.construct_name.lower()):
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.EOL:
                    return ReadTokenEffect(consume=True)
            idx_seq = SyntaxSequence(tuple(
                SyntaxSequence((
                    SyntaxScalar(v), s, e,
                    SyntaxAbsent() if st is None else st,
                ))
                for v, s, e, st in frame.indices
            ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.FORALLCONSTRUCT,
                (
                    SyntaxField("indices", idx_seq),
                    SyntaxField("mask", SyntaxAbsent() if frame.mask is None else frame.mask),
                    SyntaxField("body", SyntaxSequence(frame.body)),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"forall phase {frame.phase.value}")

    def _step_select_type(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: SelectTypeFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if (isinstance(raw_obs, CanonicalTokenChoice)
                and frame.phase not in (SelectTypePhase.BODY_LOOP, SelectTypePhase.AFTER_CHILD)
                and not (frame.phase is SelectTypePhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is SelectTypePhase.ENTER:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "SELECT":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("TYPE", "RANK"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.ASSOC_OR_SELECTOR))
            raise ValueError(f"expected '(' in SELECT TYPE/RANK, got {obs}")

        if frame.phase is SelectTypePhase.ASSOC_OR_SELECTOR:
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                _, c1 = item.cursor.advance()
                t1 = c1.peek()
                if (t1 is not None and not isinstance(t1, CanonicalTokenChoice)
                        and t1.kind is TokenKind.OPERATOR and t1.value == "="):
                    _, c2 = c1.advance()
                    t2 = c2.peek()
                    if (t2 is not None and not isinstance(t2, CanonicalTokenChoice)
                            and t2.kind is TokenKind.OPERATOR and t2.value == ">"):
                        return ContinueProductionEffect(frame.evolve(
                            phase=SelectTypePhase.SELECTOR, assoc_name=obs.value))
            return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.SELECTOR))

        if frame.phase is SelectTypePhase.SELECTOR:
            if frame.assoc_name and obs is not None and (
                (obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.assoc_name)
                or (obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"))
            ):
                return ReadTokenEffect(consume=True)
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectTypePhase.BODY_LOOP,
                    selector=cast(SyntaxBuildValue, item.last_return.value),
                ))
            if obs is None:
                raise ValueError("unexpected EOF in SELECT TYPE selector")
            return _call_expression(
                machine, item, frame, obs, CallSiteID.SELECT_TYPE_SELECTOR,
                stop_at_logical=False, min_precedence=0,
            )

        if frame.phase is SelectTypePhase.BODY_LOOP:
            if isinstance(raw_obs, CanonicalTokenChoice):
                return _call_choice_body_segment(
                    machine, item, CallSiteID.SELECT_TYPE_BODY_STMT,
                    frame.evolve(phase=SelectTypePhase.AFTER_CHILD),
                )
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None:
                raise ValueError("unclosed SELECT TYPE/RANK at EOF")
            ident = machine.child_identity(
                item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.SELECT_TYPE_BODY_STMT, obs)
            child = SimpleStatementFrame(
                ident, SimpleStatementPhase.ENTER, consume_eol=True, allow_type_guard_boundary=True)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=SelectTypePhase.AFTER_CHILD))

        if frame.phase is SelectTypePhase.AFTER_CHILD:
            if item.last_return is None:
                raise ValueError("SELECT TYPE child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                if frame.in_default:
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectTypePhase.BODY_LOOP,
                        default_body=(*frame.default_body, *added),
                    ))
                if frame.has_current_branch:
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectTypePhase.BODY_LOOP,
                        cur_body=(*frame.cur_body, *added),
                    ))
                return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.BODY_LOOP))
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                branches = frame.branches
                if frame.has_current_branch and not frame.in_default:
                    branches = (*branches, (
                        frame.cur_guard_kind, frame.cur_guard_spec,
                        frame.cur_guard_rank, frame.cur_guard_is_default, frame.cur_body,
                    ))
                if b.kind is BoundaryKind.CONSTRUCT_END:
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectTypePhase.RETURN,
                        branches=branches,
                        has_current_branch=False,
                        cur_body=(),
                    ))
                if b.kind in (BoundaryKind.TYPE_IS, BoundaryKind.CLASS_IS, BoundaryKind.CLASS_DEFAULT, BoundaryKind.RANK):
                    gkind = (
                        "type_is" if b.kind is BoundaryKind.TYPE_IS
                        else "rank" if b.kind is BoundaryKind.RANK
                        else "class_is"
                    )
                    return ContinueProductionEffect(frame.evolve(
                        phase=SelectTypePhase.GUARD_HEAD,
                        branches=branches,
                        cur_guard_kind=gkind,
                        cur_guard_spec="",
                        cur_guard_rank=-1,
                        cur_guard_is_default=(b.kind is BoundaryKind.CLASS_DEFAULT),
                        has_current_branch=True,
                        in_default=(b.kind is BoundaryKind.CLASS_DEFAULT),
                        cur_body=(),
                        paren_depth=0,
                    ))
                raise ValueError(f"unexpected boundary {b.kind.value} inside SELECT TYPE/RANK")
            return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.BODY_LOOP))

        if frame.phase is SelectTypePhase.GUARD_HEAD:
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF in SELECT TYPE guard")
            if obs.kind is TokenKind.EOL:
                return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.BODY_LOOP))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("TYPE", "CLASS", "IS", "RANK"):
                    return ReadTokenEffect(consume=True)
                if wu == "DEFAULT":
                    return ContinueProductionEffect(frame.evolve(
                        cur_guard_is_default=True, in_default=True,
                    )) if not frame.cur_guard_is_default else ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ContinueProductionEffect(frame.evolve(
                    phase=SelectTypePhase.GUARD_SPEC, paren_depth=0))
            return ReadTokenEffect(consume=True)

        if frame.phase is SelectTypePhase.GUARD_SPEC:
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if just_consumed and consumed is not None:
                cv = consumed.value
                if consumed.kind is TokenKind.DELIMITER and cv == "(":
                    depth = frame.paren_depth + 1
                    return ContinueProductionEffect(frame.evolve(
                        paren_depth=depth,
                        cur_guard_spec=frame.cur_guard_spec + ("(" if depth > 1 else ""),
                    ))
                if consumed.kind is TokenKind.DELIMITER and cv == ")":
                    depth = frame.paren_depth - 1
                    if depth <= 0:
                        return ContinueProductionEffect(frame.evolve(
                            phase=SelectTypePhase.GUARD_HEAD, paren_depth=0))
                    return ContinueProductionEffect(frame.evolve(
                        paren_depth=depth, cur_guard_spec=frame.cur_guard_spec + ")"))
                if (consumed.kind is TokenKind.INTEGER_LIT and frame.cur_guard_kind == "rank"
                        and frame.cur_guard_rank < 0):
                    return ContinueProductionEffect(frame.evolve(
                        cur_guard_rank=int(cv), cur_guard_spec=frame.cur_guard_spec + cv))
                return ContinueProductionEffect(frame.evolve(
                    cur_guard_spec=frame.cur_guard_spec + cv))
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
                return ContinueProductionEffect(frame.evolve(phase=SelectTypePhase.BODY_LOOP))
            return ReadTokenEffect(consume=True)

        if frame.phase is SelectTypePhase.RETURN:
            eol_done = item.last_token is not None and item.last_token.kind is TokenKind.EOL
            if not eol_done and obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDSELECT", "END", "SELECT"):
                return ReadTokenEffect(consume=True)
            if (not eol_done and obs is not None and obs.kind is TokenKind.IDENTIFIER and frame.construct_name
                    and obs.value.lower() == frame.construct_name.lower()):
                return ReadTokenEffect(consume=True)
            if not eol_done and obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            b_seq = SyntaxSequence(tuple(
                SyntaxSequence((
                    SyntaxScalar(gk), SyntaxScalar(gs),
                    SyntaxScalar(gr), SyntaxScalar(gd), SyntaxSequence(gb),
                ))
                for gk, gs, gr, gd, gb in frame.branches
            ))
            return _stmt_result(_node_stmt(
                SourceSyntaxClass.SELECTTYPE,
                (
                    SyntaxField("selector", SyntaxAbsent() if frame.selector is None else frame.selector),
                    SyntaxField("name", SyntaxScalar(frame.assoc_name)),
                    SyntaxField("branches", b_seq),
                    SyntaxField("default_body", SyntaxSequence(frame.default_body)),
                    SyntaxField("is_rank", SyntaxScalar(frame.is_rank)),
                ),
                label=frame.stmt_label,
            ))

        raise NotImplementedError(f"select-type phase {frame.phase.value}")


def _io_int_value(ev: SyntaxBuildValue) -> int:
    if type(ev) is SyntaxNode:
        for lf in ev.fields:
            if lf.key == "value" and type(lf.value) is SyntaxScalar:
                try:
                    return int(lf.value.value)
                except (TypeError, ValueError):
                    return 0
    return 0


def _io_spec_field_key(io_type: str, sk: str) -> str:
    if io_type == "INQUIRE":
        return {
            "IOSTAT": "iostat_var", "IOMSG": "iomsg_var", "FILE": "file",
            "EXIST": "exist_var", "OPENED": "opened_var", "NUMBER": "number_var",
            "NAMED": "named_var", "NAME": "name_var", "ACCESS": "access_var",
            "SEQUENTIAL": "sequential_var", "DIRECT": "direct_var",
            "FORM": "form_var", "FORMATTED": "formatted_var",
            "UNFORMATTED": "unformatted_var", "RECL": "recl_var",
            "NEXTREC": "nextrec_var", "BLANK": "blank_var",
            "POSITION": "position_var", "ACTION": "action_var",
            "DELIM": "delim_var", "PAD": "pad_var", "POS": "pos_var",
            "SIZE": "size_var", "IOLENGTH": "iolength_expr",
            "STREAM": "stream_var", "SIGN": "sign_var", "DECIMAL": "decimal_var",
            "ROUND": "round_var", "ENCODING": "encoding_var",
            "PENDING": "pending_var", "ASYNCHRONOUS": "asynchronous_var",
            "ID": "id_var",
        }.get(sk, f"{sk.lower()}_var")
    return {
        "IOSTAT": "iostat_var", "IOMSG": "iomsg_var", "POS": "pos",
        "SIZE": "size_out_var", "REC": "rec", "SIGN": "sign",
        "DECIMAL": "decimal", "BLANK": "blank", "POSITION": "position",
        "ACTION": "action", "DELIM": "delim", "PAD": "pad",
        "NEWUNIT": "newunit_var", "CONVERT": "convert", "ENCODING": "encoding",
        "ROUND": "round", "ASYNCHRONOUS": "asynchronous", "ID": "id",
        "STREAM": "stream",
    }.get(sk, sk.lower())


def _io_scalar_or_expr(ev: SyntaxBuildValue) -> SyntaxBuildValue:
    if type(ev) is SyntaxNode:
        fmap = {f.key: f.value for f in ev.fields}
        if ev.syntax_class is SourceSyntaxClass.IDENTIFIER:
            return SyntaxScalar(_expr_base_name(ev))
        if ev.syntax_class is SourceSyntaxClass.LITERAL:
            lv = fmap.get("value")
            if isinstance(lv, SyntaxScalar):
                return lv
    return ev


def _allocate_has_type_spec(cursor: BranchCursor) -> bool:
    cur = cursor
    depth = 0
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF):
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value in ("(", "[", "(/"):
            depth += 1
        elif tok.kind is TokenKind.DELIMITER and tok.value in (")", "]", "/)"):
            if depth == 0:
                return False
            depth -= 1
        elif depth == 0:
            if tok.kind is TokenKind.DELIMITER and tok.value == ",":
                return False
            if tok.kind is TokenKind.OPERATOR and tok.value == "=":
                return False
            if tok.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and tok.value in ("::", ":"):
                return True
        _, cur = cur.advance()


def _build_allocate_item(ev: SyntaxBuildValue) -> SyntaxSequence:
    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.ARRAYREF:
        fmap: dict[str, SyntaxBuildValue] = {f.key: cast(SyntaxBuildValue, f.value) for f in ev.fields}
        indices = fmap.get("indices", SyntaxSequence(()))
        return SyntaxSequence((SyntaxScalar(_expr_base_name(ev)), indices, SyntaxAbsent()))
    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.FUNCTIONCALL:
        fmap = {f.key: cast(SyntaxBuildValue, f.value) for f in ev.fields}
        args_val = fmap.get("args", SyntaxSequence(()))
        shape: SyntaxBuildValue = (
            SyntaxSequence(tuple(a.expression for a in args_val.items))
            if type(args_val) is SyntaxActualArgumentSequence else args_val
        )
        return SyntaxSequence((SyntaxScalar(_expr_base_name(ev)), shape, SyntaxAbsent()))
    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.MEMBERARRAYREF:
        fmap = {f.key: cast(SyntaxBuildValue, f.value) for f in ev.fields}
        target = fmap.get("target", SyntaxAbsent())
        member = fmap.get("member", SyntaxScalar(""))
        indices = fmap.get("indices", SyntaxSequence(()))
        shape = (
            SyntaxSequence(tuple(a.expression for a in indices.items))
            if type(indices) is SyntaxActualArgumentSequence else indices
        )
        ma = _node(SourceSyntaxClass.MEMBERACCESS, (
            SyntaxField("target", target), SyntaxField("member", member),
        ), target, tokens=((member.token,) if hasattr(member, "token") else ()))
        return SyntaxSequence((SyntaxScalar(_expr_base_name(target)), shape, ma))
    return SyntaxSequence((SyntaxScalar(_expr_base_name(ev)), SyntaxSequence(()), ev))


def _call_has_alt_return(cursor: BranchCursor) -> bool:
    cur = cursor
    depth = 0
    at_arg_start = True
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF):
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value == "(":
            depth += 1
            at_arg_start = False
        elif tok.kind is TokenKind.DELIMITER and tok.value == ")":
            if depth == 0:
                return False
            depth -= 1
            at_arg_start = False
        elif depth == 0:
            if at_arg_start and tok.kind is TokenKind.OPERATOR and tok.value == "*":
                return True
            at_arg_start = tok.kind is TokenKind.DELIMITER and tok.value == ","
        _, cur = cur.advance()


def _expr_base_name(val: SyntaxBuildValue) -> str:
    if type(val) is SyntaxNode and val.syntax_class in (
            SourceSyntaxClass.IDENTIFIER, SourceSyntaxClass.ARRAYREF,
            SourceSyntaxClass.FUNCTIONCALL):
        for f in val.fields:
            if f.key == "name":
                if hasattr(f.value, "token"):
                    return cast(Any, f.value).token.value
                if isinstance(f.value, SyntaxScalar) and isinstance(f.value.value, str):
                    return f.value.value
    return ""


_STMT_DISPATCH: dict[type[Any], Callable[[StatementKernel, ProductionMachine, MachineWorkItem, Any], ProductionEffect]] = {
    SimpleStatementFrame: StatementKernel._dispatch_simple_statement,
    IfConstructFrame: StatementKernel._step_if_construct,
    DoConstructFrame: StatementKernel._step_do_construct,
    StatementBodyFrame: StatementKernel._step_statement_body,
    SelectCaseFrame: StatementKernel._step_select_case,
    WhereConstructFrame: StatementKernel._step_where_construct,
    BlockConstructFrame: StatementKernel._step_block_construct,
    AssociateConstructFrame: StatementKernel._step_associate_construct,
    CallStmtFrame: StatementKernel._step_call_stmt,
    IoStmtFrame: StatementKernel._step_io_stmt,
    AllocateStmtFrame: StatementKernel._step_allocate_stmt,
    ForallConstructFrame: StatementKernel._step_forall_construct,
    SelectTypeFrame: StatementKernel._step_select_type,
}

_ORIG_STMT_STEP = StatementKernel.step
_ORIG_STEP_SIMPLE_STMT = StatementKernel._step_simple_statement
_ORIG_STEP_IO_STMT = StatementKernel._step_io_stmt
_ORIG_STEP_IF_CONSTRUCT = StatementKernel._step_if_construct
_ORIG_STEP_STOP_STMT = StatementKernel._step_stop_stmt
_ORIG_STEP_ALLOCATE_STMT = StatementKernel._step_allocate_stmt


__all__ = ["StatementKernel"]
