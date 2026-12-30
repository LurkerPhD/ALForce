"""Iterative declaration, program-unit, and file step kernel for ProductionMachine."""

from __future__ import annotations

from dataclasses import dataclass
from collections.abc import Callable
from typing import Any, cast

from alforce.hir.semantic_values import GuardID
from alforce.hir.source_model import SourceSyntaxClass
from alforce.lexer.lexer import TokenKind
from alforce.parser.expression_kernel import (
    _EXPR_DISPATCH,
    ExpressionKernel,
    _call_expression,
    _node,
    _peek_at,
    _peek_raw_at,
    _read_simple_expr_at,
    _try_read_simple_expr,
)
from alforce.parser.production_cursor import BranchCursor, CanonicalTokenChoice, ReadToken
from alforce.parser.production_machine import (
    CallProductionEffect,
    CallSiteID,
    ContinueProductionEffect,
    CharacterLengthFrame,
    CharacterLengthPhase,
    DeclarationFrame,
    DeclarationPhase,
    InterfaceFrame,
    InterfacePhase,
    IoStmtFrame,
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
    StatementBodyFrame,
    StatementBodyPhase,
    TypeDeclFrame,
    TypeDeclPhase,
    TypeKindFrame,
    TypeKindPhase,
    UnitFrame,
    UnitPhase,
    _cursor_return_depth,
)
from alforce.parser.production_values import (
    BoundaryKind,
    SelectorProductionResult,
    SelectorResultKind,
    StatementProductionResult,
    StatementResultKind,
    SyntaxAbsent,
    SyntaxBoundary,
    SyntaxBuildValue,
    SyntaxActualArgumentSequence,
    SyntaxField,
    SyntaxMapping,
    SyntaxNameSyntax,
    SyntaxNode,
    SyntaxTokenValue,
    SyntaxScalar,
    SyntaxSequence,
)
from alforce.parser.statement_kernel import (
    _STMT_DISPATCH,
    StatementKernel, _consume_trailing_eols_pos, _node_stmt,
    _stamp_node_loc, _stmt_result, _try_parse_body_stmt_fast_at,
)
from alforce.parser.syntax_projection import (
    _apply_kind_selector,
    _apply_length_selector,
    project_production_result,
)

_UNIT_KINDS = frozenset({"PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE", "SUBMODULE", "BLOCK"})
_UNIT_PREFIX_WORDS = frozenset({
    "PURE", "ELEMENTAL", "RECURSIVE", "IMPURE",
    "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "PRECISION",
    "COMPLEX", "DOUBLECOMPLEX", "LOGICAL", "CHARACTER",
})
_ATTRIBUTE_STATEMENTS = frozenset({
    "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "VALUE", "INTENT",
    "CONTIGUOUS", "VOLATILE", "ASYNCHRONOUS", "PROTECTED",
})
_DECL_FAST_STARTERS = frozenset({
    "USE", "IMPLICIT", "PARAMETER", "DIMENSION", "EXTERNAL", "INTRINSIC",
    "COMMON", "TYPE", "CLASS", "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION",
    "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX",
    "PUBLIC", "PRIVATE",
})


def _dispatch_unit_body_decl_check(inp: Any, pos: int) -> bool:
    tok = _peek_raw_at(inp, pos)
    return (tok is not None and type(tok) is not CanonicalTokenChoice
            and tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
            and tok.value.upper() in _DECL_FAST_STARTERS)


_UNIT_END_WORDS = frozenset({
    "END", "ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDSUBMODULE", "ENDBLOCKDATA", "ENDPROCEDURE",
})


def _looks_like_unit_header(cursor: BranchCursor, paren_depth: int = 0) -> bool:
    """Read-only single-line scan to distinguish `INTEGER FUNCTION f()` from `INTEGER :: x`."""
    if cursor.returns is None and paren_depth == 0:
        inp = cursor.current.input
        p = cursor.current.position
        first_tok = _peek_raw_at(inp, p)
        if first_tok is None:
            return False
        if type(first_tok) is not CanonicalTokenChoice:
            if first_tok.kind is TokenKind.KEYWORD and first_tok.value.upper() == "MODULE":
                nt = _peek_raw_at(inp, p + 1)
                if nt is not None and type(nt) is not CanonicalTokenChoice and nt.kind is TokenKind.KEYWORD and nt.value.upper() == "PROCEDURE":
                    return True
            pd = 0
            while True:
                tok_r = _peek_raw_at(inp, p)
                if tok_r is None:
                    return False
                if type(tok_r) is CanonicalTokenChoice:
                    return _looks_like_unit_header(cursor.at_position(p), pd)
                if tok_r.kind in (TokenKind.EOL, TokenKind.EOF) or (
                        tok_r.kind is TokenKind.DELIMITER and tok_r.value == ";"):
                    return False
                if tok_r.kind is TokenKind.DELIMITER and tok_r.value == "(":
                    pd += 1
                elif tok_r.kind is TokenKind.DELIMITER and tok_r.value == ")" and pd > 0:
                    pd -= 1
                elif pd == 0:
                    if tok_r.kind is TokenKind.DELIMITER and tok_r.value in (":", "::", ",", "="):
                        return False
                    if tok_r.kind is TokenKind.OPERATOR and tok_r.value == "=":
                        return False
                    if tok_r.kind is TokenKind.KEYWORD and tok_r.value.upper() in _UNIT_KINDS:
                        return True
                p += 1
    cur = cursor
    if paren_depth == 0:
        first_tok = cur.peek()
        if (first_tok is not None and not isinstance(first_tok, CanonicalTokenChoice)
                and first_tok.kind is TokenKind.KEYWORD and first_tok.value.upper() == "MODULE"):
            _, nc = cur.advance()
            nt = nc.peek()
            if (nt is not None and not isinstance(nt, CanonicalTokenChoice)
                    and nt.kind is TokenKind.KEYWORD and nt.value.upper() == "PROCEDURE"):
                return True
    while True:
        tok = cur.peek()
        if tok is None:
            return False
        if isinstance(tok, CanonicalTokenChoice):
            return any(_looks_like_unit_header(cur.select(alt), paren_depth) for alt in tok.alternatives)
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


_UNIT_KINDS = frozenset({"PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE", "SUBMODULE", "BLOCK"})
_UNIT_PREFIX_WORDS = frozenset({
    "PURE", "ELEMENTAL", "RECURSIVE", "IMPURE",
    "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "PRECISION",
    "COMPLEX", "DOUBLECOMPLEX", "LOGICAL", "CHARACTER",
})
_ATTRIBUTE_STATEMENTS = frozenset({
    "POINTER", "TARGET", "ALLOCATABLE", "OPTIONAL", "VALUE", "INTENT",
    "CONTIGUOUS", "VOLATILE", "ASYNCHRONOUS", "PROTECTED",
})
_UNIT_END_WORDS = frozenset({
    "END", "ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDSUBMODULE", "ENDBLOCKDATA", "ENDPROCEDURE",
})


def _match_double_colon_pos(inp: Any, pos: int) -> int:
    t0 = _peek_raw_at(inp, pos)
    if t0 is not None and type(t0) is not CanonicalTokenChoice and t0.kind is TokenKind.DELIMITER:
        if t0.value == "::":
            return pos + 1
        if t0.value == ":":
            t1 = _peek_raw_at(inp, pos + 1)
            if t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind is TokenKind.DELIMITER and t1.value == ":":
                return pos + 2
    return -1


def _match_double_colon(cur: BranchCursor) -> BranchCursor | None:
    if cur.returns is None:
        end_p = _match_double_colon_pos(cur.current.input, cur.current.position)
        return cur.at_position(end_p) if end_p >= 0 else None
    t0 = cur.peek()
    if type(t0) is ReadToken and t0.kind is TokenKind.DELIMITER:
        if t0.value == "::":
            return cur.advance()[1]
        if t0.value == ":":
            _, c1 = cur.advance()
            t1 = c1.peek()
            if type(t1) is ReadToken and t1.kind is TokenKind.DELIMITER and t1.value == ":":
                return c1.advance()[1]
    return None


def _try_read_simple_dims_pos(
    inp: Any,
    pos: int,
) -> tuple[tuple[SyntaxBuildValue, ...], int] | None:
    """Parse `(d1, d2, ...)` after `(` when all bounds are simple non-choice expressions."""
    dims: list[SyntaxBuildValue] = []
    while True:
        tok = _peek_raw_at(inp, pos)
        if tok is None or type(tok) is CanonicalTokenChoice:
            return None
        if tok.kind is TokenKind.OPERATOR and tok.value == "*":
            sep = _peek_raw_at(inp, pos + 1)
            if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                dims.append(SyntaxScalar("*"))
                if sep.value == ")":
                    return tuple(dims), pos + 2
                pos += 2
                continue
            return None
        if tok.kind is TokenKind.DELIMITER and tok.value == ":":
            col_p = pos + 1
            hi_tok = _peek_raw_at(inp, col_p)
            if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                return None
            if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")"):
                dims.append(SyntaxScalar(":"))
                if hi_tok.value == ")":
                    return tuple(dims), col_p + 1
                pos = col_p + 1
                continue
            if hi_tok.kind is TokenKind.OPERATOR and hi_tok.value == "*":
                sep = _peek_raw_at(inp, col_p + 1)
                if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                    dims.append(SyntaxSequence((SyntaxScalar(1), SyntaxScalar("*"))))
                    if sep.value == ")":
                        return tuple(dims), col_p + 2
                    pos = col_p + 2
                    continue
                return None
            hi_res = _read_simple_expr_at(inp, col_p)
            if hi_res is None:
                return None
            hi_expr, after_hi_p = hi_res
            sep = _peek_raw_at(inp, after_hi_p)
            if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                dims.append(SyntaxSequence((SyntaxScalar(1), hi_expr)))
                if sep.value == ")":
                    return tuple(dims), after_hi_p + 1
                pos = after_hi_p + 1
                continue
            return None
        lo_res = _read_simple_expr_at(inp, pos)
        if lo_res is None:
            return None
        lo_expr, after_lo_p = lo_res
        sep = _peek_raw_at(inp, after_lo_p)
        if sep is None or type(sep) is CanonicalTokenChoice:
            return None
        if sep.kind is TokenKind.DELIMITER and sep.value == ":":
            col_p = after_lo_p + 1
            hi_tok = _peek_raw_at(inp, col_p)
            if hi_tok is None or type(hi_tok) is CanonicalTokenChoice:
                return None
            if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")"):
                dims.append(SyntaxSequence((lo_expr, SyntaxScalar(":"))))
                if hi_tok.value == ")":
                    return tuple(dims), col_p + 1
                pos = col_p + 1
                continue
            if hi_tok.kind is TokenKind.OPERATOR and hi_tok.value == "*":
                sep2 = _peek_raw_at(inp, col_p + 1)
                if sep2 is not None and type(sep2) is not CanonicalTokenChoice and sep2.kind is TokenKind.DELIMITER and sep2.value in (",", ")"):
                    dims.append(SyntaxSequence((lo_expr, SyntaxScalar("*"))))
                    if sep2.value == ")":
                        return tuple(dims), col_p + 2
                    pos = col_p + 2
                    continue
                return None
            hi_res = _read_simple_expr_at(inp, col_p)
            if hi_res is None:
                return None
            hi_expr, after_hi_p = hi_res
            sep2 = _peek_raw_at(inp, after_hi_p)
            if sep2 is not None and type(sep2) is not CanonicalTokenChoice and sep2.kind is TokenKind.DELIMITER and sep2.value in (",", ")"):
                dims.append(SyntaxSequence((lo_expr, hi_expr)))
                if sep2.value == ")":
                    return tuple(dims), after_hi_p + 1
                pos = after_hi_p + 1
                continue
            return None
        if sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
            dims.append(lo_expr)
            if sep.value == ")":
                return tuple(dims), after_lo_p + 1
            pos = after_lo_p + 1
            continue
        return None


def _try_read_simple_decl_attrs_pos(
    inp: Any,
    pos: int,
    existing_dims: tuple[SyntaxBuildValue, ...] = (),
) -> tuple[tuple[str, ...], tuple[SyntaxBuildValue, ...], int] | None:
    """Parse `, attr1, attr2 ::` up to after `::`, returning `(attrs, dims, after_dc_pos)`."""
    attrs_acc: list[str] = []
    decl_dims_acc = existing_dims
    attr_p = pos
    while True:
        if (dc_p := _match_double_colon_pos(inp, attr_p)) >= 0:
            return tuple(attrs_acc), decl_dims_acc, dc_p
        ctok = _peek_raw_at(inp, attr_p)
        if not (ctok is not None and type(ctok) is not CanonicalTokenChoice
                and ctok.kind is TokenKind.DELIMITER and ctok.value == ","):
            return None
        kw_t = _peek_raw_at(inp, attr_p + 1)
        if not (kw_t is not None and type(kw_t) is not CanonicalTokenChoice
                and kw_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
            return None
        kw_u = kw_t.value.upper()
        if kw_u in (
                "PARAMETER", "SAVE", "ALLOCATABLE", "POINTER", "TARGET",
                "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                "PUBLIC", "PRIVATE", "CONTIGUOUS", "VOLATILE",
                "ASYNCHRONOUS", "PROTECTED"):
            attrs_acc.append(kw_u)
            attr_p += 2
        elif kw_u == "INTENT":
            t_open = _peek_raw_at(inp, attr_p + 2)
            if not (t_open is not None and type(t_open) is not CanonicalTokenChoice
                    and t_open.kind is TokenKind.DELIMITER and t_open.value == "("):
                return None
            t_spec = _peek_raw_at(inp, attr_p + 3)
            if not (t_spec is not None and type(t_spec) is not CanonicalTokenChoice
                    and t_spec.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
                return None
            spec = t_spec.value.upper()
            if spec not in ("IN", "OUT", "INOUT"):
                return None
            spec_end_p = attr_p + 4
            t_close = _peek_raw_at(inp, spec_end_p)
            if (spec == "IN" and t_close is not None and type(t_close) is not CanonicalTokenChoice
                    and t_close.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and t_close.value.upper() == "OUT"):
                spec = "INOUT"
                spec_end_p += 1
                t_close = _peek_raw_at(inp, spec_end_p)
            if not (t_close is not None and type(t_close) is not CanonicalTokenChoice
                    and t_close.kind is TokenKind.DELIMITER and t_close.value == ")"):
                return None
            attrs_acc.append(f"INTENT({spec})")
            attr_p = spec_end_p + 1
        elif kw_u == "DIMENSION" and not decl_dims_acc:
            t_open = _peek_raw_at(inp, attr_p + 2)
            if not (t_open is not None and type(t_open) is not CanonicalTokenChoice
                    and t_open.kind is TokenKind.DELIMITER and t_open.value == "("):
                return None
            d_res = _try_read_simple_dims_pos(inp, attr_p + 3)
            if d_res is None:
                return None
            decl_dims_acc, attr_p = d_res
        else:
            return None


def _try_read_simple_dims(
    cur: BranchCursor,
) -> tuple[tuple[SyntaxBuildValue, ...], BranchCursor] | None:
    """Parse `(d1, d2, ...)` after `(` when all bounds are simple non-choice expressions."""
    if cur.returns is None:
        res = _try_read_simple_dims_pos(cur.current.input, cur.current.position)
        if res is None:
            return None
        return res[0], cur.at_position(res[1])
    dims: list[SyntaxBuildValue] = []
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return None
        if tok.kind is TokenKind.OPERATOR and tok.value == "*":
            _, after_star = cur.advance()
            sep = after_star.peek()
            if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                dims.append(SyntaxScalar("*"))
                if sep.value == ")":
                    _, after_close = after_star.advance()
                    return tuple(dims), after_close
                _, cur = after_star.advance()
                continue
            return None
        if tok.kind is TokenKind.DELIMITER and tok.value == ":":
            _, after_col = cur.advance()
            hi_tok = after_col.peek()
            if hi_tok is None or isinstance(hi_tok, CanonicalTokenChoice):
                return None
            if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")"):
                dims.append(SyntaxScalar(":"))
                if hi_tok.value == ")":
                    _, after_close = after_col.advance()
                    return tuple(dims), after_close
                _, cur = after_col.advance()
                continue
            if hi_tok.kind is TokenKind.OPERATOR and hi_tok.value == "*":
                _, after_star = after_col.advance()
                sep = after_star.peek()
                if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                    dims.append(SyntaxSequence((SyntaxScalar(1), SyntaxScalar("*"))))
                    if sep.value == ")":
                        _, after_close = after_star.advance()
                        return tuple(dims), after_close
                    _, cur = after_star.advance()
                    continue
                return None
            hi_res = _try_read_simple_expr(after_col)
            if hi_res is None:
                return None
            hi_expr, after_hi = hi_res
            sep = after_hi.peek()
            if isinstance(sep, ReadToken) and sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
                dims.append(SyntaxSequence((SyntaxScalar(1), hi_expr)))
                if sep.value == ")":
                    _, after_close = after_hi.advance()
                    return tuple(dims), after_close
                _, cur = after_hi.advance()
                continue
            return None
        lo_res = _try_read_simple_expr(cur)
        if lo_res is None:
            return None
        lo_expr, after_lo = lo_res
        sep = after_lo.peek()
        if sep is None or isinstance(sep, CanonicalTokenChoice):
            return None
        if sep.kind is TokenKind.DELIMITER and sep.value == ":":
            _, after_col = after_lo.advance()
            hi_tok = after_col.peek()
            if hi_tok is None or isinstance(hi_tok, CanonicalTokenChoice):
                return None
            if hi_tok.kind is TokenKind.DELIMITER and hi_tok.value in (",", ")"):
                dims.append(SyntaxSequence((lo_expr, SyntaxScalar(":"))))
                if hi_tok.value == ")":
                    _, after_close = after_col.advance()
                    return tuple(dims), after_close
                _, cur = after_col.advance()
                continue
            if hi_tok.kind is TokenKind.OPERATOR and hi_tok.value == "*":
                _, after_star = after_col.advance()
                sep2 = after_star.peek()
                if isinstance(sep2, ReadToken) and sep2.kind is TokenKind.DELIMITER and sep2.value in (",", ")"):
                    dims.append(SyntaxSequence((lo_expr, SyntaxScalar("*"))))
                    if sep2.value == ")":
                        _, after_close = after_star.advance()
                        return tuple(dims), after_close
                    _, cur = after_star.advance()
                    continue
                return None
            hi_res = _try_read_simple_expr(after_col)
            if hi_res is None:
                return None
            hi_expr, after_hi = hi_res
            sep2 = after_hi.peek()
            if isinstance(sep2, ReadToken) and sep2.kind is TokenKind.DELIMITER and sep2.value in (",", ")"):
                dims.append(SyntaxSequence((lo_expr, hi_expr)))
                if sep2.value == ")":
                    _, after_close = after_hi.advance()
                    return tuple(dims), after_close
                _, cur = after_hi.advance()
                continue
            return None
        if sep.kind is TokenKind.DELIMITER and sep.value in (",", ")"):
            dims.append(lo_expr)
            if sep.value == ")":
                _, after_close = after_lo.advance()
                return tuple(dims), after_close
            _, cur = after_lo.advance()
            continue
        return None


def _is_stmt_sep(tok: ReadToken | None) -> bool:
    """True when *tok* is a Fortran statement separator (EOL or ';', F2018 6.3.2.5)."""
    return tok is not None and (
        tok.kind is TokenKind.EOL
        or (tok.kind is TokenKind.DELIMITER and tok.value == ";")
    )


def _consume_eols(cur: BranchCursor) -> BranchCursor:
    if cur.returns is None:
        inp = cur.current.input
        pos = cur.current.position
        while True:
            tok = _peek_raw_at(inp, pos)
            if tok is not None and type(tok) is not CanonicalTokenChoice and tok.kind is TokenKind.EOL:
                pos += 1
                continue
            return cur if pos == cur.current.position else cur.at_position(pos)
    while True:
        tok = cur.peek()
        if tok is not None and not isinstance(tok, CanonicalTokenChoice) and tok.kind is TokenKind.EOL:
            _, cur = cur.advance()
            continue
        return cur


def _is_letter_spec_tokens(tokens: list[Any]) -> bool:
    """Do *tokens* match ``letter-spec-list``: ``letter[-letter](, ...)*``?"""
    if not tokens:
        return False
    i = 0
    n = len(tokens)
    while i < n:
        tok = tokens[i]
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return False
        if len(tok.value) != 1 or not tok.value.isalpha():
            return False
        i += 1
        if i < n and tokens[i].kind is TokenKind.OPERATOR and tokens[i].value == "-":
            i += 1
            if i >= n:
                return False
            end_tok = tokens[i]
            if end_tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return False
            if len(end_tok.value) != 1 or not end_tok.value.isalpha():
                return False
            i += 1
        if i < n:
            sep = tokens[i]
            if not (sep.kind is TokenKind.DELIMITER and sep.value == ","):
                return False
            i += 1
            if i >= n:
                return False
    return True


def _implicit_selector_ahead(cursor: BranchCursor) -> bool:
    """Is the ``(`` at the cursor a type-spec selector rather than letters?

    ``IMPLICIT`` is ``implicit-spec-list`` of ``declaration-type-spec
    (letter-spec-list)`` (F2018 R864).  A parenthesised group is therefore the
    letter-spec-list only when its contents match ``letter-spec-list`` and no
    second ``(`` follows it; everything else (including a named kind such as
    ``real(wp)``) is the type-spec selector.
    """
    cur = cursor
    depth = 0
    inner: list[Any] = []
    while True:
        tok = cur.peek()
        if tok is None or isinstance(tok, CanonicalTokenChoice):
            return False
        if tok.kind in (TokenKind.EOL, TokenKind.EOF):
            return False
        if tok.kind is TokenKind.DELIMITER and tok.value == "(":
            depth += 1
            if depth > 1:
                return True
        elif tok.kind is TokenKind.DELIMITER and tok.value == ")":
            depth -= 1
            if depth == 0:
                _, after = cur.advance()
                nxt = after.peek()
                if (nxt is not None and not isinstance(nxt, CanonicalTokenChoice)
                        and nxt.kind is TokenKind.DELIMITER and nxt.value == "("):
                    return True
                return not _is_letter_spec_tokens(inner)
        elif depth == 1:
            inner.append(tok)
        _, cur = cur.advance()


def _implicit_rule_value(frame: DeclarationFrame) -> SyntaxBuildValue:
    """The ``(type, kind_or_len[, selector_spec])`` value of one IMPLICIT rule."""
    kwargs: dict[str, object] = {}
    kind = 0
    selector_spec: SyntaxBuildValue | None = None
    if frame.length_selector is not None:
        expression = frame.length_selector.expression
        if type(expression) is not SyntaxSequence or len(expression.items) != 2:
            raise ValueError("IMPLICIT character selector lost its value ports")
        projected = project_production_result(frame.length_selector)
        _apply_length_selector(kwargs, frame.length_selector, projected[1][0], projected[1][1])
        kind = int(cast(int, kwargs.get("length", 0)))
        if kwargs.get("length_name") or kwargs.get("length_expr") is not None:
            kind = -1
            selector_spec = SyntaxMapping((
                ("name", SyntaxScalar(str(kwargs.get("length_name", "")))),
                ("inquiry", SyntaxScalar(bool(kwargs.get("length_inquiry", False)))),
                ("expr", expression.items[0]),
            ))
        if kwargs.get("kind_name") or kwargs.get("kind_inquiry"):
            raise ValueError("unsupported IMPLICIT type-spec selector: CHARACTER kind")
    elif frame.kind_selector is not None:
        projected = project_production_result(frame.kind_selector)
        _apply_kind_selector(kwargs, projected[1])
        if kwargs.get("kind_name") or kwargs.get("kind_inquiry") or kwargs.get("kind_expr") is not None:
            selector_spec = SyntaxMapping((
                ("name", SyntaxScalar(str(kwargs.get("kind_name", "")))),
                ("inquiry", SyntaxScalar(bool(kwargs.get("kind_inquiry", False)))),
                ("expr", frame.kind_selector.expression),
            ))
        else:
            kind = int(cast(int, kwargs["kind"]))
    else:
        kind = frame.kind_val // 2 if frame.var_type == "COMPLEX" else frame.kind_val
    items: tuple[SyntaxBuildValue, ...] = (SyntaxScalar(frame.var_type), SyntaxScalar(kind))
    if selector_spec is not None:
        items = (*items, selector_spec)
    return SyntaxSequence(items)


def _implicit_node(frame: DeclarationFrame) -> SyntaxNode:
    rules: dict[str, SyntaxBuildValue] = dict(frame.impl_rules)
    return _node_stmt(
        SourceSyntaxClass.DECLARATION,
        (
            SyntaxField("var_type", SyntaxScalar("IMPLICIT")),
            SyntaxField("implicit_rules", SyntaxMapping(tuple(rules.items()))),
        ),
        label=frame.stmt_label,
    )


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
        if frame_t in _EXPR_DISPATCH:
            if ExpressionKernel.step is not _ORIG_EXPR_STEP:
                return self._stmt_kernel._expr_kernel.step(machine, item)
            return _EXPR_DISPATCH[frame_t](self._stmt_kernel._expr_kernel, machine, item, frame)
        if frame_t in _STMT_DISPATCH:
            if StatementKernel.step is not _ORIG_STMT_STEP:
                return self._stmt_kernel.step(machine, item)
            if frame_t is IoStmtFrame and StatementKernel._step_io_stmt is not _ORIG_STEP_IO_STMT:
                return StatementKernel._step_io_stmt(self._stmt_kernel, machine, item, cast(IoStmtFrame, frame))
            return _STMT_DISPATCH[frame_t](self._stmt_kernel, machine, item, frame)
        handler = _UNIT_DISPATCH.get(frame_t)
        if handler is None:
            raise TypeError("unit kernel received an unregistered frame")
        return handler(self, machine, item, frame)

    def _fast_stepper(
        self, machine: ProductionMachine,
    ) -> Callable[[MachineWorkItem], ProductionEffect]:
        if (UnitKernel.step is not _ORIG_UNIT_STEP
                or StatementKernel.step is not _ORIG_STMT_STEP
                or ExpressionKernel.step is not _ORIG_EXPR_STEP
                or StatementKernel._step_io_stmt is not _ORIG_STEP_IO_STMT):
            return lambda item: self.step(machine, item)
        owners = (self._stmt_kernel._expr_kernel, self._stmt_kernel, self)
        dispatch = _FLAT_UNIT_DISPATCH
        stack_table = machine.stack_table
        records = stack_table._records
        scope = stack_table.scope

        def _step(item: MachineWorkItem) -> ProductionEffect:
            stack = item.stack
            if stack is None:
                raise ValueError("unit kernel cannot step a completed root")
            if stack.scope is scope:
                frame = records[stack.slot].frame
            else:
                frame = stack_table.record(stack).frame
            entry = dispatch.get(type(frame))
            if entry is None:
                raise TypeError("unit kernel received an unregistered frame")
            owner_idx, handler = entry
            return handler(owners[owner_idx], machine, item, frame)

        return _step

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
        return machine._drive((root,), self._fast_stepper(machine))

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
        return machine._drive((root,), self._fast_stepper(machine))

    def parse_program_file(
        self,
        machine: ProductionMachine,
        cursor: BranchCursor,
        lexical_scope: ParserScopeRef,
        active_guard: GuardID,
    ) -> tuple[MachineWorkItem, ...]:
        root = machine.start_program_file(cursor, lexical_scope, active_guard)
        return machine._drive((root,), self._fast_stepper(machine))

    def _step_program_file(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: ProgramFileFrame,
    ) -> ProductionEffect:
        raw_obs = item.cursor.peek()
        if isinstance(raw_obs, CanonicalTokenChoice):
            if frame.phase is ProgramFilePhase.NEXT_UNIT and not frame.pending_directives:
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_STATEMENT_BODY, CallSiteID.PROGRAM_FILE_SEGMENT)
                seg = StatementBodyFrame(
                    ident,
                    StatementBodyPhase.NEXT_STMT,
                    stop_at_return_depth=_cursor_return_depth(item.cursor),
                    choice_path_depth=len(item.source_paths[0]),
                    is_program_file_body=True,
                )
                return CallProductionEffect(
                    seg, ident.return_port, frame.evolve(phase=ProgramFilePhase.AFTER_UNIT))
            if frame.phase is not ProgramFilePhase.AFTER_UNIT:
                return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs
        if frame.phase is ProgramFilePhase.NEXT_UNIT:
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.CPP_DIRECTIVE, TokenKind.OMP_DIRECTIVE):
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
                return ContinueProductionEffect(frame.evolve(
                    phase=ProgramFilePhase.CONSUME_DIRECTIVE,
                    pending_directives=(*frame.pending_directives, dnode),
                ))
            if obs is None or obs.kind is TokenKind.EOF:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT,
                    SyntaxSequence(_resolve_submodule_file_units(frame.units))))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "TYPE":
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if not (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind is TokenKind.DELIMITER and nxt_t.value == "("):
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.PROGRAM_UNIT, obs)
                    td_child = TypeDeclFrame(ident, TypeDeclPhase.ENTER)
                    return CallProductionEffect(
                        td_child, ident.return_port, frame.evolve(phase=ProgramFilePhase.AFTER_UNIT))
            ident = machine.child_identity(
                item, ProductionID.PARSE_UNIT, CallSiteID.PROGRAM_UNIT, obs)
            child = UnitFrame(ident, UnitPhase.PREFIX)
            return CallProductionEffect(
                child, ident.return_port, frame.evolve(phase=ProgramFilePhase.AFTER_UNIT))
        if frame.phase is ProgramFilePhase.CONSUME_DIRECTIVE:
            if obs is not None and obs.kind in (TokenKind.CPP_DIRECTIVE, TokenKind.OMP_DIRECTIVE):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=ProgramFilePhase.NEXT_UNIT))
        if frame.phase is ProgramFilePhase.AFTER_UNIT:
            if item.last_return is None:
                raise ValueError("program-file unit return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                pending = frame.pending_directives
                if pending and len(added) == 1:
                    uval = added[0]
                    if (type(uval) is SyntaxNode
                            and uval.syntax_class is not SourceSyntaxClass.TYPEDECLARATION):
                        uval = SyntaxNode(
                            uval.syntax_class,
                            tuple(
                                SyntaxField("body", SyntaxSequence((*pending, *f.value.items)))
                                if f.key == "body" and type(f.value) is SyntaxSequence
                                else f
                                for f in uval.fields
                            ),
                            uval.source_tokens,
                            uval.projection_source_file,
                        )
                        added = (uval,)
                        pending = ()
                return ContinueProductionEffect(frame.evolve(
                    phase=ProgramFilePhase.NEXT_UNIT,
                    units=(*frame.units, *added),
                    pending_directives=pending,
                ))
            return ContinueProductionEffect(frame.evolve(phase=ProgramFilePhase.NEXT_UNIT))
        raise NotImplementedError(f"program-file phase {frame.phase.value}")

    def _step_unit(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: UnitFrame,
    ) -> ProductionEffect:
        if frame.phase is UnitPhase.CLOSE and item.last_token is not None and item.last_token.kind is TokenKind.EOL:
            return _stmt_result(_build_unit_node(frame))
        raw_obs = item.cursor.peek()
        if isinstance(raw_obs, CanonicalTokenChoice):
            if frame.phase is UnitPhase.BODY_LOOP:
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_STATEMENT_BODY, CallSiteID.UNIT_BODY_STMT)
                child_body = StatementBodyFrame(
                    ident,
                    StatementBodyPhase.NEXT_STMT,
                    stop_at_return_depth=_cursor_return_depth(item.cursor),
                    choice_path_depth=len(item.source_paths[0]),
                )
                return CallProductionEffect(
                    child_body, ident.return_port, frame.evolve(phase=UnitPhase.AFTER_BODY_CHILD))
            if frame.phase is UnitPhase.CONTAINS_LOOP:
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_STATEMENT_BODY, CallSiteID.UNIT_CONTAINED)
                child_body = StatementBodyFrame(
                    ident,
                    StatementBodyPhase.NEXT_STMT,
                    stop_at_return_depth=_cursor_return_depth(item.cursor),
                    choice_path_depth=len(item.source_paths[0]),
                    is_contains_body=True,
                )
                return CallProductionEffect(
                    child_body, ident.return_port, frame.evolve(phase=UnitPhase.AFTER_CONTAINED))
            if frame.phase not in (UnitPhase.AFTER_BODY_CHILD, UnitPhase.AFTER_CONTAINED):
                return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is UnitPhase.PREFIX:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                if sel.selector is SelectorResultKind.CHARACTER_LENGTH:
                    return ContinueProductionEffect(frame.evolve(
                        return_length_selector=sel, prefix_stage=""))
                return ContinueProductionEffect(frame.evolve(
                    return_kind_selector=sel, prefix_stage=""))
            if frame.prefix_stage == "RET_SEL":
                if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("PRECISION", "COMPLEX") and frame.return_type == "DOUBLE":
                    vt = "DOUBLE PRECISION" if obs.value.upper() == "PRECISION" else "DOUBLE COMPLEX"
                    return ContinueProductionEffect(frame.evolve(return_type=vt))
                if (obs is not None and obs.kind is TokenKind.KEYWORD
                        and obs.value.upper() in ("DOUBLE", "DOUBLEPRECISION", "PRECISION", "COMPLEX",
                                                  "DOUBLECOMPLEX", "INTEGER", "REAL", "LOGICAL", "CHARACTER",
                                                  "TYPE", "CLASS")):
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    if frame.return_type == "CHARACTER":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_CHARACTER_LENGTH,
                            CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                        return CallProductionEffect(
                            CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                            ident.return_port, frame.evolve(prefix_stage=""))
                    if frame.return_type in ("INTEGER", "REAL", "COMPLEX", "LOGICAL"):
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_TYPE_KIND,
                            CallSiteID.TYPE_KIND_SELECTOR, obs)
                        child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.return_type)
                        return CallProductionEffect(child, ident.return_port, frame.evolve(prefix_stage=""))
                    return ContinueProductionEffect(frame.evolve(prefix_stage="TYPE_PAREN"))
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    if frame.return_type == "CHARACTER":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_CHARACTER_LENGTH,
                            CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                        return CallProductionEffect(
                            CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                            ident.return_port, frame.evolve(prefix_stage=""))
                    return ContinueProductionEffect(frame.evolve(prefix_stage="STAR_KIND"))
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "TYPE_PAREN":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                if item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ")":
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and "(" not in frame.return_type:
                    return ContinueProductionEffect(frame.evolve(return_type=f"{frame.return_type}({obs.value})"))
                if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "STAR_KIND":
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                    kv = int(obs.value)
                    if frame.return_type == "COMPLEX":
                        kv = kv // 2
                    return ContinueProductionEffect(frame.evolve(return_kind=kv, prefix_stage="STAR_DONE"))
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "STAR_DONE":
                if obs is not None and obs.kind is TokenKind.INTEGER_LIT:
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if obs is not None and obs.kind is TokenKind.EOL:
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF before unit header")
            if (not frame.unit_kind and not frame.return_type and not frame.is_pure
                    and not frame.is_elemental and not frame.is_recursive
                    and not frame.is_module_proc and not _looks_like_unit_header(item.cursor)):
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.BODY_LOOP, unit_kind="PROGRAM", name="main"))
            if obs.kind is TokenKind.KEYWORD:
                word = obs.value.upper()
                if word == "PURE":
                    return ContinueProductionEffect(frame.evolve(is_pure=True)) if not frame.is_pure else ReadTokenEffect(consume=True)
                if word == "ELEMENTAL":
                    return ContinueProductionEffect(frame.evolve(is_elemental=True)) if not frame.is_elemental else ReadTokenEffect(consume=True)
                if word == "RECURSIVE":
                    return ContinueProductionEffect(frame.evolve(is_recursive=True)) if not frame.is_recursive else ReadTokenEffect(consume=True)
                if word == "IMPURE":
                    return ReadTokenEffect(consume=True)
                if word in ("TYPE", "CLASS"):
                    _, nc = item.cursor.advance()
                    nt = nc.peek()
                    if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == "(":
                        return ContinueProductionEffect(frame.evolve(return_type=word, prefix_stage="RET_SEL"))
                if word in _UNIT_PREFIX_WORDS:
                    if not frame.return_type and word in (
                            "INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION",
                            "COMPLEX", "DOUBLECOMPLEX", "LOGICAL", "CHARACTER"):
                        vt = ("DOUBLE PRECISION" if word in ("DOUBLE", "DOUBLEPRECISION")
                              else ("DOUBLE COMPLEX" if word == "DOUBLECOMPLEX" else word))
                        return ContinueProductionEffect(frame.evolve(
                            return_type=vt, prefix_stage="RET_SEL"))
                    return ReadTokenEffect(consume=True)
                if word == "MODULE":
                    _, nxt_cur = item.cursor.advance()
                    nxt_tok = nxt_cur.peek()
                    if (nxt_tok is not None and not isinstance(nxt_tok, CanonicalTokenChoice)
                            and nxt_tok.kind is TokenKind.KEYWORD):
                        nu = nxt_tok.value.upper()
                        if nu == "PROCEDURE":
                            return ContinueProductionEffect(frame.evolve(
                                phase=UnitPhase.NAME, unit_kind="MODULE_PROCEDURE",
                                is_module_proc=True, header_line=nxt_tok.line, header_col=nxt_tok.col))
                        if nu in ("SUBROUTINE", "FUNCTION"):
                            return ContinueProductionEffect(frame.evolve(is_module_proc=True)) if not frame.is_module_proc else ReadTokenEffect(consume=True)
                        if nu in _UNIT_PREFIX_WORDS:
                            _, after_nxt = nxt_cur.advance()
                            t_after = after_nxt.peek()
                            is_mod_name = (
                                t_after is None
                                or (not isinstance(t_after, CanonicalTokenChoice)
                                    and (t_after.kind in (TokenKind.EOL, TokenKind.EOF)
                                         or (t_after.kind is TokenKind.DELIMITER and t_after.value == ";")))
                            )
                            if not is_mod_name:
                                return ContinueProductionEffect(frame.evolve(is_module_proc=True)) if not frame.is_module_proc else ReadTokenEffect(consume=True)
                if word == "SUBMODULE":
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.SUBMODULE_PARENT, unit_kind="SUBMODULE", header_line=obs.line, header_col=obs.col))
                if word in _UNIT_KINDS:
                    if not frame.prefix_stage and not frame.unit_kind and item.cursor.returns is None:
                        inp = item.cursor.current.input
                        pos = item.cursor.current.position
                        no_prefix = (
                            not frame.return_type and not frame.is_pure and not frame.is_elemental
                            and not frame.is_recursive and not frame.is_module_proc
                        )
                        if word in ("PROGRAM", "MODULE") and no_prefix:
                            ntok = _peek_raw_at(inp, pos + 1)
                            if (ntok is not None and type(ntok) is not CanonicalTokenChoice
                                    and ntok.kind is TokenKind.IDENTIFIER
                                    and (word != "MODULE" or ntok.value.upper() not in (
                                        "PROCEDURE", "SUBROUTINE", "FUNCTION", *_UNIT_PREFIX_WORDS))):
                                t_after_n = _peek_raw_at(inp, pos + 2)
                                if t_after_n is not None and type(t_after_n) is not CanonicalTokenChoice and t_after_n.kind is TokenKind.EOL:
                                    rt_n = cast(ReadToken, ntok if type(ntok) is ReadToken else _peek_at(inp, pos + 1))
                                    return ContinueProductionEffect(
                                        frame.evolve(
                                            phase=UnitPhase.BODY_LOOP,
                                            unit_kind=word,
                                            name=ntok.value,
                                            name_token=SyntaxNameSyntax(SyntaxTokenValue.from_read_token(rt_n)),
                                            header_line=obs.line,
                                            header_col=obs.col,
                                        ),
                                        cursor=item.cursor.at_position(pos + 3),
                                    )
                        elif word in ("SUBROUTINE", "FUNCTION"):
                            ntok = _peek_raw_at(inp, pos + 1)
                            if (ntok is not None and type(ntok) is not CanonicalTokenChoice
                                    and ntok.kind is TokenKind.IDENTIFIER):
                                t_after_n = _peek_raw_at(inp, pos + 2)
                                if t_after_n is not None and type(t_after_n) is not CanonicalTokenChoice and t_after_n.kind is TokenKind.EOL:
                                    rt_n = cast(ReadToken, ntok if type(ntok) is ReadToken else _peek_at(inp, pos + 1))
                                    return ContinueProductionEffect(
                                        frame.evolve(
                                            phase=UnitPhase.BODY_LOOP,
                                            unit_kind=word,
                                            name=ntok.value,
                                            name_token=SyntaxNameSyntax(SyntaxTokenValue.from_read_token(rt_n)),
                                            header_line=obs.line,
                                            header_col=obs.col,
                                        ),
                                        cursor=item.cursor.at_position(pos + 3),
                                    )
                                if (t_after_n is not None and type(t_after_n) is not CanonicalTokenChoice
                                        and t_after_n.kind is TokenKind.DELIMITER and t_after_n.value == "("):
                                    p_pos = pos + 3
                                    p_list: list[str] = []
                                    p_ok = True
                                    expect_param = True
                                    while True:
                                        pt = _peek_raw_at(inp, p_pos)
                                        if pt is None or type(pt) is CanonicalTokenChoice:
                                            p_ok = False
                                            break
                                        if pt.kind is TokenKind.DELIMITER and pt.value == ")":
                                            if expect_param and p_list:
                                                p_ok = False
                                            break
                                        if expect_param:
                                            if pt.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                                                p_list.append(pt.value)
                                                expect_param = False
                                                p_pos += 1
                                                continue
                                            p_ok = False
                                            break
                                        if pt.kind is TokenKind.DELIMITER and pt.value == ",":
                                            expect_param = True
                                            p_pos += 1
                                            continue
                                        p_ok = False
                                        break
                                    if p_ok:
                                        t_after_rp = _peek_raw_at(inp, p_pos + 1)
                                        if t_after_rp is not None and type(t_after_rp) is not CanonicalTokenChoice and t_after_rp.kind is TokenKind.EOL:
                                            rt_n = cast(ReadToken, ntok if type(ntok) is ReadToken else _peek_at(inp, pos + 1))
                                            return ContinueProductionEffect(
                                                frame.evolve(
                                                    phase=UnitPhase.BODY_LOOP,
                                                    unit_kind=word,
                                                    name=ntok.value,
                                                    name_token=SyntaxNameSyntax(SyntaxTokenValue.from_read_token(rt_n)),
                                                    params=tuple(p_list),
                                                    param_sep=True,
                                                    header_line=obs.line,
                                                    header_col=obs.col,
                                                ),
                                                cursor=item.cursor.at_position(p_pos + 2),
                                            )
                    _, after_kw = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.NAME, unit_kind=word, header_line=obs.line, header_col=obs.col),
                        cursor=after_kw)
            if frame.return_type or frame.is_pure or frame.is_elemental or frame.is_recursive or frame.is_module_proc:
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
            cur = item.cursor
            tok: ReadToken | CanonicalTokenChoice | None = None
            while True:
                tok = cur.peek()
                if isinstance(tok, CanonicalTokenChoice):
                    return ContinueProductionEffect(frame, cursor=cur) if cur is not item.cursor else ReadTokenEffect(consume=False)
                if tok is not None and ((tok.kind is TokenKind.KEYWORD and (
                        tok.value.upper() in (frame.unit_kind, "MODULE", "PROCEDURE")
                        or (frame.unit_kind == "BLOCK" and tok.value.upper() == "DATA")))
                                        or (tok.kind is TokenKind.DELIMITER and tok.value == ")")):
                    _, cur = cur.advance()
                    continue
                break
            if not frame.name and tok is not None and tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name = tok.value
                name_token = SyntaxNameSyntax(SyntaxTokenValue.from_read_token(tok))
                _, after_name = cur.advance()
                nxt = after_name.peek()
                if frame.unit_kind in ("SUBROUTINE", "FUNCTION", "ENTRY") and isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                    _, after_open = after_name.advance()
                    return ContinueProductionEffect(
                        frame.evolve(phase=UnitPhase.PARAMS, name=name, name_token=name_token, param_sep=True),
                        cursor=after_open,
                    )
                if frame.unit_kind != "ENTRY" and isinstance(nxt, ReadToken) and nxt.kind is TokenKind.EOL:
                    _, after_eol = after_name.advance()
                    return ContinueProductionEffect(
                        frame.evolve(phase=UnitPhase.BODY_LOOP, name=name, name_token=name_token),
                        cursor=after_eol,
                    )
                return ContinueProductionEffect(
                    frame.evolve(phase=UnitPhase.SUFFIX, name=name, name_token=name_token),
                    cursor=after_name,
                )
            if tok is not None and tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and tok.value == frame.name and item.last_token != tok:
                _, cur = cur.advance()
                tok = cur.peek()
                if isinstance(tok, CanonicalTokenChoice):
                    return ContinueProductionEffect(frame, cursor=cur)
            if frame.unit_kind in ("SUBROUTINE", "FUNCTION", "ENTRY") and tok is not None and tok.kind is TokenKind.DELIMITER and tok.value == "(":
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.PARAMS), cursor=cur)
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.SUFFIX), cursor=cur)

        if frame.phase is UnitPhase.PARAMS:
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if just_consumed and consumed is not None and consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if not frame.param_sep and frame.params:
                    return ContinueProductionEffect(frame.evolve(
                        params=(*frame.params[:-1], frame.params[-1] + consumed.value),
                        param_sep=False,
                    ))
                return ContinueProductionEffect(frame.evolve(
                    params=(*frame.params, consumed.value), param_sep=False))
            cur = item.cursor
            params = list(frame.params)
            psep = frame.param_sep
            while True:
                tok = cur.peek()
                if tok is None or isinstance(tok, CanonicalTokenChoice):
                    break
                if tok.kind is TokenKind.EOL:
                    _, cur = cur.advance()
                    continue
                if tok.kind is TokenKind.DELIMITER and tok.value in ("(", ","):
                    psep = True
                    _, cur = cur.advance()
                    continue
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    if not psep and params:
                        params[-1] = params[-1] + tok.value
                    else:
                        params.append(tok.value)
                    psep = False
                    _, cur = cur.advance()
                    continue
                if tok.kind is TokenKind.DELIMITER and tok.value == ")":
                    _, after_close = cur.advance()
                    nxt = after_close.peek()
                    if frame.unit_kind != "ENTRY" and isinstance(nxt, ReadToken) and nxt.kind is TokenKind.EOL:
                        _, after_eol = after_close.advance()
                        return ContinueProductionEffect(
                            frame.evolve(phase=UnitPhase.BODY_LOOP, params=tuple(params), param_sep=psep),
                            cursor=after_eol,
                        )
                    return ContinueProductionEffect(
                        frame.evolve(phase=UnitPhase.SUFFIX, params=tuple(params), param_sep=psep),
                        cursor=after_close,
                    )
                break
            if cur is not item.cursor:
                return ContinueProductionEffect(frame.evolve(params=tuple(params), param_sep=psep), cursor=cur)
            if obs is not None and obs.kind is TokenKind.GUARDED_FIELD_VALUE:
                if frame.params and frame.params[-1] == obs.value:
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(
                    params=(*frame.params, obs.value), param_sep=True))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.PARAMS_ALT,
                    alternate_returns=frame.alternate_returns + 1,
                    params=(*frame.params, "*"),
                    param_sep=True,
                ))
            raise ValueError(f"unexpected token in procedure dummy list: {obs}")

        if frame.phase is UnitPhase.PARAMS_ALT:
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.PARAMS))

        if frame.phase is UnitPhase.SUFFIX:
            if frame.prefix_stage == "SUFFIX_RESULT_OPEN":
                if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "RESULT":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(prefix_stage="SUFFIX_RESULT"))
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "SUFFIX_RESULT":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.result_name:
                    return ContinueProductionEffect(frame.evolve(result_name=obs.value))
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and obs.value == frame.result_name:
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "SUFFIX_BIND":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    _, after_open = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(prefix_stage="SUFFIX_BIND_LANG"), cursor=after_open)
                if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(prefix_stage=""))
            if frame.prefix_stage == "SUFFIX_BIND_LANG":
                if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                        and obs.value.upper() == "C"):
                    _, after_lang = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(is_bind_c=True, prefix_stage="SUFFIX_BIND_SPEC"),
                        cursor=after_lang)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(is_bind_c=False, prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(is_bind_c=False, prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if frame.prefix_stage == "SUFFIX_BIND_SPEC":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    _, after_comma = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(prefix_stage="SUFFIX_BIND_SPEC_ITEM"), cursor=after_comma)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if frame.prefix_stage == "SUFFIX_BIND_SPEC_ITEM":
                if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                        and obs.value.upper() == "NAME"):
                    _, after_name = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(prefix_stage="SUFFIX_BIND_EQ"), cursor=after_name)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if frame.prefix_stage == "SUFFIX_BIND_EQ":
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "=":
                    _, after_eq = item.cursor.advance()
                    return ContinueProductionEffect(
                        frame.evolve(prefix_stage="SUFFIX_BIND_EXPR"), cursor=after_eq)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if frame.prefix_stage == "SUFFIX_BIND_EXPR":
                cur_b = item.cursor
                if cur_b.returns is None and obs is not None:
                    inp_b = cur_b.current.input
                    pos_b = cur_b.current.position
                    expr_res = _read_simple_expr_at(inp_b, pos_b)
                    if expr_res is not None:
                        expr_node, after_pos = expr_res
                        return ContinueProductionEffect(
                            frame.evolve(
                                bind_c_name=_bind_c_literal_name(expr_node),
                                bind_c_name_expr=expr_node,
                                prefix_stage="SUFFIX_BIND_AFTER_EXPR",
                            ),
                            cursor=cur_b.at_position(after_pos),
                        )
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if frame.prefix_stage == "SUFFIX_BIND_AFTER_EXPR":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""), cursor=after_close)
                if obs is not None and obs.kind in (TokenKind.EOL, TokenKind.EOF):
                    return ContinueProductionEffect(frame.evolve(prefix_stage=""))
                return ReadTokenEffect(consume=True)
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "BIND"):
                return ContinueProductionEffect(frame.evolve(is_bind_c=True, prefix_stage="SUFFIX_BIND"))
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "RESULT":
                return ContinueProductionEffect(frame.evolve(prefix_stage="SUFFIX_RESULT_OPEN"))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (")", "("):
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
            return self._dispatch_unit_body(machine, item, frame, item.cursor)

        if frame.phase is UnitPhase.AFTER_BODY_CHILD:
            if item.last_return is None:
                raise ValueError("unit body child return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                return self._dispatch_unit_body(
                    machine, item, frame.evolve(body=(*frame.body, res.value)), item.cursor)
            if res.kind is StatementResultKind.STATEMENT_SEGMENT:
                added = (
                    res.value.items if type(res.value) is SyntaxSequence else (res.value,)
                )
                return self._dispatch_unit_body(
                    machine, item, frame.evolve(body=(*frame.body, *added)), item.cursor)
            if res.kind is StatementResultKind.BOUNDARY:
                b = cast(SyntaxBoundary, res.value)
                if b.kind is BoundaryKind.CONTAINS:
                    return ContinueProductionEffect(frame.evolve(
                        phase=UnitPhase.CONTAINS_LOOP, in_contains=True))
                if b.kind in (BoundaryKind.UNIT_END, BoundaryKind.CONSTRUCT_END):
                    if b.label and b.label > 0:
                        cont_node = _node_stmt(
                            SourceSyntaxClass.ASTNODE,
                            (SyntaxField("node_type", SyntaxScalar("CONTINUE")),),
                            label=b.label,
                        )
                        if b.keyword_tokens:
                            cont_node = _stamp_node_loc(cont_node, b.keyword_tokens[0].line, b.keyword_tokens[0].col)
                        frame = frame.evolve(body=(*frame.body, cont_node))
                    return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE))
                raise ValueError(f"unexpected boundary {b.kind.value} inside {frame.unit_kind}")
            return self._dispatch_unit_body(machine, item, frame, item.cursor)

        if frame.phase is UnitPhase.CONTAINS_LOOP:
            if obs is not None and obs.kind in (TokenKind.CPP_DIRECTIVE, TokenKind.OMP_DIRECTIVE):
                return ReadTokenEffect(consume=True)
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
            if res.kind is StatementResultKind.STATEMENT_SEGMENT:
                added = (
                    res.value.items if type(res.value) is SyntaxSequence else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=UnitPhase.CONTAINS_LOOP,
                    contains=(*frame.contains, *added),
                ))
            return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CONTAINS_LOOP))

        if frame.phase is UnitPhase.CLOSE:
            if item.last_token is not None and item.last_token.kind is TokenKind.EOL:
                return _stmt_result(_build_unit_node(frame))
            cur = item.cursor
            while True:
                tok = cur.peek()
                if isinstance(tok, CanonicalTokenChoice):
                    return ContinueProductionEffect(frame, cursor=cur) if cur is not item.cursor else ReadTokenEffect(consume=False)
                if tok is None or tok.kind is TokenKind.EOF:
                    return _stmt_result(_build_unit_node(frame), cursor=cur)
                if tok.kind is TokenKind.EOL:
                    _, cur = cur.advance()
                    return _stmt_result(_build_unit_node(frame), cursor=cur)
                _, cur = cur.advance()

        raise NotImplementedError(f"unit phase {frame.phase.value}")

    @staticmethod
    def _dispatch_unit_body(
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: UnitFrame,
        cur: BranchCursor,
    ) -> ProductionEffect:
        cur = _consume_eols(cur)
        nxt = cur.peek()
        if isinstance(nxt, CanonicalTokenChoice):
            ident = machine.child_identity_at_cursor(
                item, ProductionID.PARSE_STATEMENT_BODY, CallSiteID.UNIT_BODY_STMT, cursor=cur)
            child_body = StatementBodyFrame(
                ident,
                StatementBodyPhase.NEXT_STMT,
                stop_at_return_depth=_cursor_return_depth(cur),
                choice_path_depth=len(item.source_paths[0]),
            )
            return CallProductionEffect(
                child_body, ident.return_port,
                frame.evolve(phase=UnitPhase.AFTER_BODY_CHILD), cursor=cur)
        if nxt is None or nxt.kind is TokenKind.EOF:
            if frame.unit_kind == "PROGRAM":
                return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE), cursor=cur)
            raise ValueError(f"unclosed {frame.unit_kind} unit at EOF")
        if (cur.returns is None and StatementKernel._step_simple_statement is _ORIG_STEP_SIMPLE_STMT
                and StatementKernel.step is _ORIG_STMT_STEP and ExpressionKernel.step is _ORIG_EXPR_STEP):
            batch: list[SyntaxBuildValue] = []
            inp = cur.current.input
            pos = cur.current.position
            while True:
                fast_res = _try_parse_body_stmt_fast_at(
                    inp, pos, ident=frame.identity, base_cur=cur)
                if fast_res is not None:
                    stmt_node, pos = fast_res
                else:
                    if not _dispatch_unit_body_decl_check(inp, pos):
                        break
                    decl_res = UnitKernel._try_parse_decl_stmt_fast_at(inp, pos, frame.identity, base_cur=cur)
                    if decl_res is None:
                        break
                    stmt_node, after_p = decl_res
                    pos = _consume_trailing_eols_pos(inp, after_p)
                batch.append(stmt_node)
                while True:
                    t = _peek_raw_at(inp, pos)
                    if t is not None and type(t) is not CanonicalTokenChoice and t.kind is TokenKind.EOL:
                        pos += 1
                        continue
                    nxt = t
                    break
                if nxt is None or type(nxt) is CanonicalTokenChoice or nxt.kind is TokenKind.EOF:
                    break
            if batch:
                cur = cur.at_position(pos)
                frame = frame.evolve(body=(*frame.body, *batch))
                if nxt is None or (type(nxt) is not CanonicalTokenChoice and nxt.kind is TokenKind.EOF):
                    if frame.unit_kind == "PROGRAM":
                        return ContinueProductionEffect(frame.evolve(phase=UnitPhase.CLOSE), cursor=cur)
                    raise ValueError(f"unclosed {frame.unit_kind} unit at EOF")
                if isinstance(nxt, CanonicalTokenChoice):
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_STATEMENT_BODY, CallSiteID.UNIT_BODY_STMT, cursor=cur)
                    child_body = StatementBodyFrame(
                        ident,
                        StatementBodyPhase.NEXT_STMT,
                        stop_at_return_depth=_cursor_return_depth(cur),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        child_body, ident.return_port,
                        frame.evolve(phase=UnitPhase.AFTER_BODY_CHILD), cursor=cur)
                if type(nxt) is not ReadToken:
                    nxt = _peek_at(inp, pos)
        if (cur.returns is None and isinstance(nxt, ReadToken)
                and nxt.kind is TokenKind.KEYWORD):
            wu = nxt.value.upper()
            inp0 = cur.current.input
            p0 = cur.current.position
            if wu == "CONTAINS":
                t1 = _peek_raw_at(inp0, p0 + 1)
                if t1 is None or (type(t1) is not CanonicalTokenChoice and (
                        t1.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                    end_p = _consume_trailing_eols_pos(inp0, p0 + 1)
                    return ContinueProductionEffect(
                        frame.evolve(phase=UnitPhase.CONTAINS_LOOP, in_contains=True),
                        cursor=cur.at_position(end_p))
            elif wu in ("ENDPROGRAM", "ENDSUBROUTINE", "ENDFUNCTION", "ENDMODULE", "ENDBLOCKDATA", "ENDSUBMODULE"):
                end_p = p0 + 1
                while True:
                    t_end = _peek_raw_at(inp0, end_p)
                    if t_end is None or type(t_end) is CanonicalTokenChoice:
                        break
                    if t_end.kind is TokenKind.EOF:
                        break
                    if t_end.kind is TokenKind.EOL:
                        end_p += 1
                        break
                    end_p += 1
                if t_end is None or type(t_end) is not CanonicalTokenChoice:
                    return _stmt_result(_build_unit_node(frame), cursor=cur.at_position(end_p))
            elif wu == "END":
                t1 = _peek_raw_at(inp0, p0 + 1)
                is_bare = (t1 is None or (type(t1) is not CanonicalTokenChoice and (
                    t1.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (t1.kind is TokenKind.KEYWORD and t1.value.upper() in (
                        "PROGRAM", "SUBROUTINE", "FUNCTION", "MODULE", "BLOCKDATA", "SUBMODULE")))))
                if is_bare:
                    end_p = p0 + 1
                    while True:
                        t_end = _peek_raw_at(inp0, end_p)
                        if t_end is None or type(t_end) is CanonicalTokenChoice:
                            break
                        if t_end.kind is TokenKind.EOF:
                            break
                        if t_end.kind is TokenKind.EOL:
                            end_p += 1
                            break
                        end_p += 1
                    if t_end is None or type(t_end) is not CanonicalTokenChoice:
                        return _stmt_result(_build_unit_node(frame), cursor=cur.at_position(end_p))
        assert isinstance(nxt, ReadToken)
        ident = machine.child_identity(
            item, ProductionID.PARSE_SIMPLE_STATEMENT, CallSiteID.UNIT_BODY_STMT, nxt, cursor=cur)
        stmt_child = SimpleStatementFrame(ident, SimpleStatementPhase.ENTER, consume_eol=True)
        return CallProductionEffect(
            stmt_child, ident.return_port,
            frame.evolve(phase=UnitPhase.AFTER_BODY_CHILD), cursor=cur)

    @staticmethod
    def _step_var_list_fast(
        frame: DeclarationFrame,
        cur: BranchCursor,
    ) -> ProductionEffect | None:
        if frame.current_var_name or frame.decl_kind in ("SAVE", "COMMON") or cur.returns is not None:
            return None
        new_vars: list[SyntaxBuildValue] = []
        dims_to_use = tuple(
            d if type(d) is SyntaxSequence else SyntaxSequence((d,))
            for d in frame.decl_dims
        )
        decl_dims_seq = SyntaxSequence(dims_to_use)
        char_len_scalar = SyntaxScalar(frame.length_val if frame.var_type == "CHARACTER" else 0)
        inp = cur.current.input
        start_pos = cur.current.position
        pos = start_pos
        while True:
            tok = _peek_raw_at(inp, pos)
            while (tok is not None and type(tok) is not CanonicalTokenChoice
                   and tok.kind is TokenKind.DELIMITER and tok.value in ("::", ":", ",")):
                pos += 1
                tok = _peek_raw_at(inp, pos)
            if tok is None or (type(tok) is not CanonicalTokenChoice and (
                    tok.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (tok.kind is TokenKind.DELIMITER and tok.value == ";"))):
                res_cur = cur.at_position(pos)
                if new_vars:
                    return _decl_result(frame.evolve(variables=(*frame.variables, *new_vars)), cursor=res_cur)
                return _decl_result(frame, cursor=res_cur)
            if type(tok) is CanonicalTokenChoice:
                break
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                lowered = frame.var_type == "" or tok.kind is TokenKind.KEYWORD
                vname = tok.value.lower() if lowered else tok.value
                item_pos = pos + 1
                item_nxt = _peek_raw_at(inp, item_pos)
                item_dims_val = decl_dims_seq
                item_init_val: SyntaxBuildValue = SyntaxAbsent()
                if (item_nxt is not None and type(item_nxt) is not CanonicalTokenChoice
                        and item_nxt.kind is TokenKind.DELIMITER and item_nxt.value == "("):
                    dims_res = _try_read_simple_dims_pos(inp, item_pos + 1)
                    if dims_res is not None:
                        parsed_dims, after_dim_pos = dims_res
                        item_dims_val = SyntaxSequence(tuple(
                            d if type(d) is SyntaxSequence else SyntaxSequence((d,))
                            for d in parsed_dims
                        ))
                        item_pos = after_dim_pos
                        item_nxt = _peek_raw_at(inp, item_pos)
                if (item_nxt is not None and type(item_nxt) is not CanonicalTokenChoice
                        and item_nxt.kind is TokenKind.OPERATOR and item_nxt.value == "="):
                    after_eq_pos = item_pos + 1
                    after_eq_tok = _peek_raw_at(inp, after_eq_pos)
                    if not (after_eq_tok is not None and type(after_eq_tok) is not CanonicalTokenChoice
                            and after_eq_tok.kind is TokenKind.OPERATOR and after_eq_tok.value == ">"):
                        init_res = _read_simple_expr_at(inp, after_eq_pos)
                        if init_res is not None:
                            init_expr, after_init_pos = init_res
                            after_init_tok = _peek_raw_at(inp, after_init_pos)
                            if after_init_tok is None or (type(after_init_tok) is not CanonicalTokenChoice and (
                                    after_init_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (after_init_tok.kind is TokenKind.DELIMITER and after_init_tok.value in (",", ";", ")")))):
                                item_init_val = init_expr
                                item_pos = after_init_pos
                                item_nxt = after_init_tok
                if item_nxt is None or (type(item_nxt) is not CanonicalTokenChoice and (
                        item_nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (item_nxt.kind is TokenKind.DELIMITER and item_nxt.value in (",", ";", ")")))):
                    vnode = _node(SourceSyntaxClass.VARIABLEINFO, (
                        SyntaxField("name", SyntaxScalar(vname)),
                        SyntaxField("dimension", item_dims_val),
                        SyntaxField("initial_value", item_init_val),
                        SyntaxField("char_len", char_len_scalar),
                        SyntaxField("fortran_type", SyntaxAbsent()),
                    ))
                    new_vars.append(vnode)
                    if item_nxt is not None and item_nxt.kind is TokenKind.DELIMITER and item_nxt.value == ",":
                        pos = item_pos + 1
                        continue
                    if item_nxt is not None and item_nxt.kind is TokenKind.DELIMITER and item_nxt.value == ")":
                        item_pos += 1
                    return _decl_result(
                        frame.evolve(variables=(*frame.variables, *new_vars)),
                        cursor=cur.at_position(item_pos))
                if new_vars or pos != start_pos:
                    return ContinueProductionEffect(
                        frame.evolve(phase=DeclarationPhase.VAR_LIST, variables=(*frame.variables, *new_vars)),
                        cursor=cur.at_position(pos))
                return None
            break
        if new_vars or pos != start_pos:
            return ContinueProductionEffect(
                frame.evolve(phase=DeclarationPhase.VAR_LIST, variables=(*frame.variables, *new_vars)),
                cursor=cur.at_position(pos))
        return None

    @staticmethod
    def _try_fast_common(frame: DeclarationFrame, cur: BranchCursor) -> ProductionEffect | None:
        _, cur = cur.advance()  # consume COMMON
        extra_decls: list[SyntaxBuildValue] = list(frame.extra_decls)
        common_name = ""
        vars_cur: list[SyntaxBuildValue] = []
        while True:
            tok = cur.peek()
            if isinstance(tok, CanonicalTokenChoice):
                return None
            if tok is None or tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    tok.kind is TokenKind.DELIMITER and tok.value == ";"):
                f = frame.evolve(
                    decl_kind="COMMON", var_type="COMMON",
                    common_name=common_name, variables=tuple(vars_cur),
                    extra_decls=tuple(extra_decls),
                )
                return _decl_result(f, cursor=cur)
            if tok.kind is TokenKind.DELIMITER and tok.value == ",":
                _, cur = cur.advance()
                continue
            if tok.kind is TokenKind.OPERATOR and tok.value == "//":
                if vars_cur:
                    extra_decls.append(_build_decl_node(frame.evolve(
                        decl_kind="COMMON", var_type="COMMON",
                        common_name=common_name, variables=tuple(vars_cur),
                    )))
                    vars_cur.clear()
                common_name = ""
                _, cur = cur.advance()
                continue
            if tok.kind is TokenKind.OPERATOR and tok.value == "/":
                _, after_s1 = cur.advance()
                t1 = after_s1.peek()
                if isinstance(t1, ReadToken) and t1.kind is TokenKind.OPERATOR and t1.value == "/":
                    if vars_cur:
                        extra_decls.append(_build_decl_node(frame.evolve(
                            decl_kind="COMMON", var_type="COMMON",
                            common_name=common_name, variables=tuple(vars_cur),
                        )))
                        vars_cur.clear()
                    common_name = ""
                    _, cur = after_s1.advance()
                    continue
                if isinstance(t1, ReadToken) and t1.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    _, after_n = after_s1.advance()
                    t2 = after_n.peek()
                    if isinstance(t2, ReadToken) and t2.kind is TokenKind.OPERATOR and t2.value == "/":
                        if vars_cur:
                            extra_decls.append(_build_decl_node(frame.evolve(
                                decl_kind="COMMON", var_type="COMMON",
                                common_name=common_name, variables=tuple(vars_cur),
                            )))
                            vars_cur.clear()
                        common_name = t1.value
                        _, cur = after_n.advance()
                        continue
                return None
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                vname = tok.value.lower() if tok.kind is TokenKind.KEYWORD else tok.value
                _, after_name = cur.advance()
                nxt = after_name.peek()
                vdims_val: SyntaxBuildValue = SyntaxSequence(())
                if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "(":
                    _, after_open = after_name.advance()
                    dims_res = _try_read_simple_dims(after_open)
                    if dims_res is None:
                        return None
                    parsed_dims, after_close = dims_res
                    vdims_val = SyntaxSequence(tuple(
                        d if type(d) is SyntaxSequence else SyntaxSequence((d,))
                        for d in parsed_dims
                    ))
                    after_name = after_close
                    nxt = after_name.peek()
                if nxt is None or (isinstance(nxt, ReadToken) and (
                        nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (nxt.kind is TokenKind.DELIMITER and nxt.value in (",", ";"))
                        or (nxt.kind is TokenKind.OPERATOR and nxt.value in ("/", "//")))):
                    vars_cur.append(_node(SourceSyntaxClass.VARIABLEINFO, (
                        SyntaxField("name", SyntaxScalar(vname)),
                        SyntaxField("dimension", vdims_val),
                        SyntaxField("initial_value", SyntaxAbsent()),
                        SyntaxField("char_len", SyntaxScalar(0)),
                        SyntaxField("fortran_type", SyntaxAbsent()),
                    )))
                    cur = after_name
                    continue
                return None
            return None

    @staticmethod
    def _try_fast_equivalence(frame: DeclarationFrame, cur: BranchCursor) -> ProductionEffect | None:
        _, cur = cur.advance()  # consume EQUIVALENCE
        groups: list[SyntaxBuildValue] = []
        while True:
            tok = cur.peek()
            if isinstance(tok, CanonicalTokenChoice):
                return None
            if tok is None or tok.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    tok.kind is TokenKind.DELIMITER and tok.value == ";"):
                return _stmt_result(_node_stmt(
                    SourceSyntaxClass.EQUIVALENCE,
                    (SyntaxField("groups", SyntaxSequence(tuple(groups))),),
                    label=frame.stmt_label,
                ), cursor=cur)
            if tok.kind is TokenKind.DELIMITER and tok.value == ",":
                _, cur = cur.advance()
                continue
            if not (tok.kind is TokenKind.DELIMITER and tok.value == "("):
                return None
            _, cur = cur.advance()
            grp_items: list[SyntaxBuildValue] = []
            while True:
                it_tok = cur.peek()
                if not isinstance(it_tok, ReadToken) or it_tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return None
                vname = it_tok.value
                _, cur = cur.advance()
                indices: list[SyntaxBuildValue] = []
                substr_start: SyntaxBuildValue | None = None
                substr_end: SyntaxBuildValue | None = None
                has_substr = False
                while True:
                    p_tok = cur.peek()
                    if not (isinstance(p_tok, ReadToken) and p_tok.kind is TokenKind.DELIMITER and p_tok.value == "("):
                        break
                    _, cur = cur.advance()
                    inner_tok = cur.peek()
                    if isinstance(inner_tok, ReadToken) and inner_tok.kind is TokenKind.DELIMITER and inner_tok.value == ":":
                        _, cur = cur.advance()
                        has_substr = True
                        end_tok = cur.peek()
                        if not (isinstance(end_tok, ReadToken) and end_tok.kind is TokenKind.DELIMITER and end_tok.value == ")"):
                            e_res = _try_read_simple_expr(cur)
                            if e_res is None:
                                return None
                            substr_end, cur = e_res
                        cl = cur.peek()
                        if not (isinstance(cl, ReadToken) and cl.kind is TokenKind.DELIMITER and cl.value == ")"):
                            return None
                        _, cur = cur.advance()
                        continue
                    while True:
                        val_res = _try_read_simple_expr(cur)
                        if val_res is None:
                            return None
                        ev, cur = val_res
                        sep = cur.peek()
                        if not isinstance(sep, ReadToken) or sep.kind is not TokenKind.DELIMITER:
                            return None
                        if sep.value == ":" and not indices:
                            substr_start = ev
                            has_substr = True
                            _, cur = cur.advance()
                            end_tok = cur.peek()
                            if not (isinstance(end_tok, ReadToken) and end_tok.kind is TokenKind.DELIMITER and end_tok.value == ")"):
                                e_res = _try_read_simple_expr(cur)
                                if e_res is None:
                                    return None
                                substr_end, cur = e_res
                            cl = cur.peek()
                            if not (isinstance(cl, ReadToken) and cl.kind is TokenKind.DELIMITER and cl.value == ")"):
                                return None
                            _, cur = cur.advance()
                            break
                        indices.append(ev)
                        if sep.value == ",":
                            _, cur = cur.advance()
                            continue
                        if sep.value == ")":
                            _, cur = cur.advance()
                            break
                        return None
                entries: list[tuple[str, SyntaxBuildValue]] = [
                    ("name", SyntaxScalar(vname)),
                    ("indices", SyntaxSequence(tuple(indices))),
                ]
                if has_substr:
                    entries.append(("substr_start", substr_start if substr_start is not None else SyntaxAbsent()))
                    entries.append(("substr_end", substr_end if substr_end is not None else SyntaxAbsent()))
                grp_items.append(SyntaxMapping(tuple(entries)))
                g_sep = cur.peek()
                if isinstance(g_sep, ReadToken) and g_sep.kind is TokenKind.DELIMITER:
                    if g_sep.value == ",":
                        _, cur = cur.advance()
                        continue
                    if g_sep.value == ")":
                        _, cur = cur.advance()
                        groups.append(SyntaxSequence(tuple(grp_items)))
                        break
                return None

    @classmethod
    def _try_parse_decl_stmt_fast(
        cls,
        cur: BranchCursor,
        ident: Any,
        stmt_label: int = 0,
    ) -> tuple[SyntaxNode, BranchCursor] | None:
        """Try parsing a simple non-choice declaration or USE/IMPLICIT NONE without frame hops."""
        if cur.returns is not None:
            return None
        res = cls._try_parse_decl_stmt_fast_at(
            cur.current.input, cur.current.position, ident, base_cur=cur, stmt_label=stmt_label)
        if res is None:
            return None
        return res[0], cur.at_position(res[1])

    @classmethod
    def _try_parse_decl_stmt_fast_at(
        cls,
        inp: Any,
        pos: int,
        ident: Any,
        *,
        base_cur: BranchCursor,
        stmt_label: int = 0,
    ) -> tuple[SyntaxNode, int] | None:
        """Try parsing a simple non-choice declaration or USE/IMPLICIT NONE at `(inp, pos)`."""
        obs = _peek_raw_at(inp, pos)
        if obs is None or type(obs) is CanonicalTokenChoice or obs.kind not in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
            return None
        first_tok = obs
        if ident.production is not ProductionID.PARSE_DECLARATION:
            ident = type(ident)(
                ProductionID.PARSE_DECLARATION,
                ident.activation,
                ident.lexical_scope,
                ident.parent,
                CallSiteID.STMT_BODY_CHILD,
                ident.source_occurrence,
                ReturnPortID.STATEMENT_RESULT,
            )
        w = obs.value.upper()
        if w == "USE":
            p = pos + 1
            if (dc_p := _match_double_colon_pos(inp, p)) >= 0:
                p = dc_p
            else:
                t1 = _peek_raw_at(inp, p)
                if t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and t1.value in ("::", ":"):
                    p += 1
            t1 = _peek_raw_at(inp, p)
            if t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                mod_p = p + 1
                t2 = _peek_raw_at(inp, mod_p)
                if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                        t2.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                    return _stamp_node_loc(_node_stmt(
                        SourceSyntaxClass.USESTMT,
                        (
                            SyntaxField("module_name", SyntaxScalar(t1.value.upper())),
                            SyntaxField("only_flag", SyntaxScalar(False)),
                            SyntaxField("rename_pairs", SyntaxSequence(())),
                            SyntaxField("module_nature", SyntaxScalar("")),
                        ),
                        label=stmt_label,
                    ), first_tok.line, first_tok.col), mod_p
                if t2 is not None and type(t2) is not CanonicalTokenChoice and t2.kind is TokenKind.DELIMITER and t2.value == ",":
                    t3 = _peek_raw_at(inp, mod_p + 1)
                    t4 = _peek_raw_at(inp, mod_p + 2)
                    if (t3 is not None and type(t3) is not CanonicalTokenChoice
                            and t3.kind is TokenKind.KEYWORD and t3.value.upper() == "ONLY"
                            and t4 is not None and type(t4) is not CanonicalTokenChoice
                            and t4.kind is TokenKind.DELIMITER and t4.value == ":"):
                        u_pos = mod_p + 3
                        u_pairs: list[SyntaxBuildValue] = []
                        u_ok = True
                        while True:
                            ut = _peek_raw_at(inp, u_pos)
                            if (ut is None or type(ut) is CanonicalTokenChoice
                                    or ut.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                                    or (ut.kind is TokenKind.KEYWORD and ut.value.upper() in ("OPERATOR", "ASSIGNMENT"))):
                                u_ok = False
                                break
                            u_nxt = _peek_raw_at(inp, u_pos + 1)
                            if u_nxt is not None and type(u_nxt) is not CanonicalTokenChoice and u_nxt.kind is TokenKind.OPERATOR and u_nxt.value in ("=", "=>", ">"):
                                u_ok = False
                                break
                            u_pairs.append(SyntaxSequence((SyntaxScalar(ut.value), SyntaxScalar(ut.value))))
                            u_pos += 1
                            if u_nxt is None or (type(u_nxt) is not CanonicalTokenChoice and (
                                    u_nxt.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (u_nxt.kind is TokenKind.DELIMITER and u_nxt.value == ";"))):
                                break
                            if u_nxt is not None and type(u_nxt) is not CanonicalTokenChoice and u_nxt.kind is TokenKind.DELIMITER and u_nxt.value == ",":
                                u_pos += 1
                                continue
                            u_ok = False
                            break
                        if u_ok and u_pairs:
                            return _stamp_node_loc(_node_stmt(
                                SourceSyntaxClass.USESTMT,
                                (
                                    SyntaxField("module_name", SyntaxScalar(t1.value.upper())),
                                    SyntaxField("only_flag", SyntaxScalar(True)),
                                    SyntaxField("rename_pairs", SyntaxSequence(tuple(u_pairs))),
                                    SyntaxField("module_nature", SyntaxScalar("")),
                                ),
                                label=stmt_label,
                            ), first_tok.line, first_tok.col), u_pos
            return None
        if w in ("PUBLIC", "PRIVATE"):
            p = pos + 1
            t1 = _peek_raw_at(inp, p)
            if t1 is None or (type(t1) is not CanonicalTokenChoice and (
                    t1.kind in (TokenKind.EOL, TokenKind.EOF)
                    or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                return _stamp_node_loc(_node_stmt(
                    SourceSyntaxClass.ACCESSIBILITYSTMT,
                    (
                        SyntaxField("access", SyntaxScalar(w)),
                        SyntaxField("names", SyntaxSequence(())),
                    ),
                    label=stmt_label,
                ), first_tok.line, first_tok.col), p
            if (dc_p := _match_double_colon_pos(inp, p)) >= 0:
                p = dc_p
            acc_names: list[SyntaxBuildValue] = []
            acc_ok = True
            while True:
                at = _peek_raw_at(inp, p)
                if (at is None or type(at) is CanonicalTokenChoice
                        or at.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                        or at.value.upper() in ("OPERATOR", "ASSIGNMENT")):
                    acc_ok = False
                    break
                acc_names.append(SyntaxScalar(at.value))
                p += 1
                sep = _peek_raw_at(inp, p)
                if sep is None or (type(sep) is not CanonicalTokenChoice and (
                        sep.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (sep.kind is TokenKind.DELIMITER and sep.value == ";"))):
                    break
                if sep is not None and type(sep) is not CanonicalTokenChoice and sep.kind is TokenKind.DELIMITER and sep.value == ",":
                    p += 1
                    continue
                acc_ok = False
                break
            if acc_ok and acc_names:
                return _stamp_node_loc(_node_stmt(
                    SourceSyntaxClass.ACCESSIBILITYSTMT,
                    (
                        SyntaxField("access", SyntaxScalar(w)),
                        SyntaxField("names", SyntaxSequence(tuple(acc_names))),
                    ),
                    label=stmt_label,
                ), first_tok.line, first_tok.col), p
            return None
        if w == "IMPLICIT":
            p = pos + 1
            t1 = _peek_raw_at(inp, p)
            if (t1 is not None and type(t1) is not CanonicalTokenChoice
                    and t1.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and t1.value.upper() == "NONE"):
                none_p = p + 1
                t2 = _peek_raw_at(inp, none_p)
                if t2 is None or (type(t2) is not CanonicalTokenChoice and (
                        t2.kind in (TokenKind.EOL, TokenKind.EOF)
                        or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                    return _stamp_node_loc(_implicit_node(DeclarationFrame(
                        ident, DeclarationPhase.IMPLICIT_STMT, stmt_label=stmt_label,
                        decl_kind="IMPLICIT", impl_stage="NONE",
                    )), first_tok.line, first_tok.col), none_p
            return None
        if w in ("PARAMETER", "DIMENSION", "EXTERNAL", "INTRINSIC"):
            vt_spec = "" if w == "DIMENSION" else w
            p = pos + 1
            t1 = _peek_raw_at(inp, p)
            if w == "PARAMETER" and t1 is not None and type(t1) is not CanonicalTokenChoice and t1.kind is TokenKind.DELIMITER and t1.value == "(":
                p += 1
            elif (dc_p := _match_double_colon_pos(inp, p)) >= 0:
                p = dc_p
            spec_f = DeclarationFrame(
                ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                decl_kind=w, var_type=vt_spec,
            )
            fast_eff = cls._step_var_list_fast(spec_f, base_cur.at_position(p))
            if isinstance(fast_eff, ReturnValueEffect):
                res = cast(StatementProductionResult, fast_eff.value)
                if res.kind is StatementResultKind.ONE_STATEMENT and fast_eff.cursor is not None:
                    end_p = fast_eff.cursor.current.position
                    end_tok = _peek_raw_at(inp, end_p)
                    if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                            end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                        return _stamp_node_loc(cast(SyntaxNode, res.value), first_tok.line, first_tok.col), end_p
            return None
        if w == "COMMON":
            common_f = DeclarationFrame(
                ident, DeclarationPhase.SPEC_STMT, stmt_label=stmt_label,
                decl_kind="COMMON", var_type="COMMON",
            )
            fast_c = cls._try_fast_common(common_f, base_cur.at_position(pos))
            if isinstance(fast_c, ReturnValueEffect):
                res = cast(StatementProductionResult, fast_c.value)
                if res.kind is StatementResultKind.ONE_STATEMENT and fast_c.cursor is not None:
                    end_p = fast_c.cursor.current.position
                    end_tok = _peek_raw_at(inp, end_p)
                    if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                            end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                        return _stamp_node_loc(cast(SyntaxNode, res.value), first_tok.line, first_tok.col), end_p
            return None
        if w in ("TYPE", "CLASS"):
            t_op = _peek_raw_at(inp, pos + 1)
            if t_op is not None and type(t_op) is not CanonicalTokenChoice and t_op.kind is TokenKind.DELIMITER and t_op.value == "(":
                t_nm = _peek_raw_at(inp, pos + 2)
                if t_nm is not None and type(t_nm) is not CanonicalTokenChoice and t_nm.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    t_cl = _peek_raw_at(inp, pos + 3)
                    if t_cl is not None and type(t_cl) is not CanonicalTokenChoice and t_cl.kind is TokenKind.DELIMITER and t_cl.value == ")":
                        after_cl_p = pos + 4
                        vt_drv = f"TYPE({t_nm.value})"
                        is_poly_drv = w == "CLASS"
                        vl_f_drv: DeclarationFrame | None = None
                        vl_p_drv = after_cl_p
                        if (dc_p := _match_double_colon_pos(inp, after_cl_p)) >= 0:
                            vl_p_drv = dc_p
                            vl_f_drv = DeclarationFrame(
                                ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                                var_type=vt_drv, is_polymorphic=is_poly_drv, has_double_colon=True,
                            )
                        else:
                            t_sep = _peek_raw_at(inp, after_cl_p)
                            if t_sep is not None and type(t_sep) is not CanonicalTokenChoice and t_sep.kind is TokenKind.DELIMITER and t_sep.value == ",":
                                t_attr = _peek_raw_at(inp, after_cl_p + 1)
                                if (t_attr is not None and type(t_attr) is not CanonicalTokenChoice
                                        and t_attr.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                                        and t_attr.value.upper() in ("POINTER", "ALLOCATABLE", "TARGET", "OPTIONAL", "SAVE")):
                                    if (dc_p := _match_double_colon_pos(inp, after_cl_p + 2)) >= 0:
                                        vl_p_drv = dc_p
                                        vl_f_drv = DeclarationFrame(
                                            ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                                            var_type=vt_drv, attributes=(t_attr.value.upper(),),
                                            is_polymorphic=is_poly_drv, has_double_colon=True,
                                        )
                        if vl_f_drv is not None:
                            fast_eff = cls._step_var_list_fast(vl_f_drv, base_cur.at_position(vl_p_drv))
                            if isinstance(fast_eff, ReturnValueEffect):
                                res = cast(StatementProductionResult, fast_eff.value)
                                if res.kind is StatementResultKind.ONE_STATEMENT and fast_eff.cursor is not None:
                                    end_p = fast_eff.cursor.current.position
                                    end_tok = _peek_raw_at(inp, end_p)
                                    if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                                            end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                            or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                                        return _stamp_node_loc(
                                            cast(SyntaxNode, res.value), first_tok.line, first_tok.col), end_p
            return None
        if w in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
                 "CHARACTER", "BYTE", "DOUBLECOMPLEX"):
            vt = (
                "DOUBLE PRECISION" if w in ("DOUBLE", "DOUBLEPRECISION")
                else ("DOUBLE COMPLEX" if w == "DOUBLECOMPLEX" else w)
            )
            after_vt_p = pos + 1
            if w == "DOUBLE":
                dnxt = _peek_raw_at(inp, after_vt_p)
                if (dnxt is not None and type(dnxt) is not CanonicalTokenChoice
                        and dnxt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and dnxt.value.upper() in ("PRECISION", "COMPLEX")):
                    after_vt_p += 1
                    vt = "DOUBLE PRECISION" if dnxt.value.upper() == "PRECISION" else "DOUBLE COMPLEX"
                else:
                    return None
            nxt = _peek_raw_at(inp, after_vt_p)
            if nxt is not None and type(nxt) is not CanonicalTokenChoice:
                vl_f: DeclarationFrame | None = None
                vl_p = after_vt_p
                if (dc_p := _match_double_colon_pos(inp, after_vt_p)) >= 0:
                    vl_p = dc_p
                    vl_f = DeclarationFrame(
                        ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                        var_type=vt, has_double_colon=True,
                    )
                elif nxt.kind is TokenKind.OPERATOR and nxt.value == "*" and vt != "CHARACTER":
                    ntok = _peek_raw_at(inp, after_vt_p + 1)
                    if ntok is not None and type(ntok) is not CanonicalTokenChoice and ntok.kind is TokenKind.INTEGER_LIT:
                        kv = int(ntok.value)
                        after_n_p = after_vt_p + 2
                        after_tok = _peek_raw_at(inp, after_n_p)
                        if (dc_p := _match_double_colon_pos(inp, after_n_p)) >= 0:
                            vl_p = dc_p
                            vl_f = DeclarationFrame(
                                ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                                var_type=vt, kind_val=kv, has_double_colon=True,
                            )
                        elif after_tok is not None and type(after_tok) is not CanonicalTokenChoice and after_tok.kind is TokenKind.IDENTIFIER and after_tok.value.upper() != "DIMENSION":
                            vl_p = after_n_p
                            vl_f = DeclarationFrame(
                                ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                                var_type=vt, kind_val=kv,
                            )
                elif nxt.kind is TokenKind.DELIMITER and nxt.value == ",":
                    vl_p = after_vt_p
                    vl_f = DeclarationFrame(
                        ident, DeclarationPhase.ATTRS, stmt_label=stmt_label,
                        var_type=vt,
                    )
                elif nxt.kind is TokenKind.IDENTIFIER and nxt.value.upper() != "DIMENSION":
                    vl_f = DeclarationFrame(
                        ident, DeclarationPhase.VAR_LIST, stmt_label=stmt_label,
                        var_type=vt,
                    )
                if vl_f is not None and vl_f.phase is DeclarationPhase.ATTRS:
                    attrs_res = _try_read_simple_decl_attrs_pos(inp, vl_p)
                    if attrs_res is not None:
                        attrs_acc, decl_dims_acc, vl_p = attrs_res
                        vl_f = vl_f.evolve(
                            phase=DeclarationPhase.VAR_LIST,
                            attributes=attrs_acc,
                            decl_dims=decl_dims_acc,
                            has_double_colon=True,
                        )
                    else:
                        vl_f = None
                if vl_f is not None:
                    fast_eff = cls._step_var_list_fast(vl_f, base_cur.at_position(vl_p))
                    if isinstance(fast_eff, ReturnValueEffect):
                        res = cast(StatementProductionResult, fast_eff.value)
                        if res.kind is StatementResultKind.ONE_STATEMENT and fast_eff.cursor is not None:
                            end_p = fast_eff.cursor.current.position
                            end_tok = _peek_raw_at(inp, end_p)
                            if end_tok is None or (type(end_tok) is not CanonicalTokenChoice and (
                                    end_tok.kind in (TokenKind.EOL, TokenKind.EOF)
                                    or (end_tok.kind is TokenKind.DELIMITER and end_tok.value == ";"))):
                                return _stamp_node_loc(
                                    cast(SyntaxNode, res.value), first_tok.line, first_tok.col), end_p
        return None

    def _step_declaration(
        self,
        machine: ProductionMachine,
        item: MachineWorkItem,
        frame: DeclarationFrame,
    ) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            if frame.phase is DeclarationPhase.VAR_LIST:
                if frame.current_var_name or (
                        item.last_token is not None
                        and item.last_token.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                    obs = None
                elif not (item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER and item.last_token.value == ","):
                    return _decl_result(frame)
                else:
                    return ReadTokenEffect(consume=False)
            else:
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
                    _, after_use = item.cursor.advance()
                    t1 = after_use.peek()
                    if isinstance(t1, ReadToken) and t1.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and t1.value in ("::", ":"):
                        _, after_use = after_use.advance()
                        t1 = after_use.peek()
                    if isinstance(t1, ReadToken) and t1.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        _, after_mod = after_use.advance()
                        t2 = after_mod.peek()
                        if t2 is None or (isinstance(t2, ReadToken) and (
                                t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                            return _stmt_result(_node_stmt(
                                SourceSyntaxClass.USESTMT,
                                (
                                    SyntaxField("module_name", SyntaxScalar(t1.value.upper())),
                                    SyntaxField("only_flag", SyntaxScalar(False)),
                                    SyntaxField("rename_pairs", SyntaxSequence(())),
                                    SyntaxField("module_nature", SyntaxScalar("")),
                                ),
                                label=frame.stmt_label,
                            ), cursor=after_mod)
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.USE_STMT))
                if w in ("PUBLIC", "PRIVATE"):
                    _, after_acc = item.cursor.advance()
                    t1 = after_acc.peek()
                    if t1 is None or (isinstance(t1, ReadToken) and (
                            t1.kind in (TokenKind.EOL, TokenKind.EOF)
                            or (t1.kind is TokenKind.DELIMITER and t1.value == ";"))):
                        return _stmt_result(_node_stmt(
                            SourceSyntaxClass.ACCESSIBILITYSTMT,
                            (
                                SyntaxField("access", SyntaxScalar(w)),
                                SyntaxField("names", SyntaxSequence(())),
                            ),
                            label=frame.stmt_label,
                        ), cursor=after_acc)
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.ACCESS_STMT, decl_kind=w))
                if w == "IMPORT":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.IMPORT_STMT))
                if w == "IMPLICIT":
                    _, after_imp = item.cursor.advance()
                    t1 = after_imp.peek()
                    if (isinstance(t1, ReadToken)
                            and t1.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                            and t1.value.upper() == "NONE"):
                        _, after_none = after_imp.advance()
                        t2 = after_none.peek()
                        if t2 is None or (isinstance(t2, ReadToken) and (
                                t2.kind in (TokenKind.EOL, TokenKind.EOF)
                                or (t2.kind is TokenKind.DELIMITER and t2.value == ";"))):
                            return _stmt_result(_implicit_node(frame.evolve(
                                decl_kind="IMPLICIT", impl_stage="NONE")), cursor=after_none)
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.IMPLICIT_STMT, decl_kind="IMPLICIT"))
                if w in _ATTRIBUTE_STATEMENTS:
                    if w != "INTENT":
                        _, after_kw = item.cursor.advance()
                        t1 = after_kw.peek()
                        if isinstance(t1, ReadToken) and t1.kind is TokenKind.DELIMITER and t1.value == "::":
                            _, after_kw = after_kw.advance()
                        attr_f = frame.evolve(
                            phase=DeclarationPhase.VAR_LIST, decl_kind=w, var_type="",
                            attributes=(w,))
                        fast_eff = self._step_var_list_fast(attr_f, after_kw)
                        if fast_eff is not None:
                            return fast_eff
                        return ContinueProductionEffect(attr_f, cursor=after_kw)
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind=w, var_type="",
                        attributes=(() if w == "INTENT" else (w,))))
                if w == "COMMON":
                    fast_c = self._try_fast_common(frame, item.cursor)
                    if fast_c is not None:
                        return fast_c
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind="COMMON", var_type="COMMON"))
                if w == "EQUIVALENCE":
                    fast_eq = self._try_fast_equivalence(frame, item.cursor)
                    if fast_eq is not None:
                        return fast_eq
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind="EQUIVALENCE", var_type="EQUIVALENCE"))
                if w in ("PARAMETER", "DIMENSION", "SAVE",
                         "EXTERNAL", "INTRINSIC", "NAMELIST", "DATA"):
                    vt_spec = "" if w == "DIMENSION" else w
                    if w in ("PARAMETER", "DIMENSION", "EXTERNAL", "INTRINSIC"):
                        _, after_kw = item.cursor.advance()
                        t1 = after_kw.peek()
                        if w == "PARAMETER" and isinstance(t1, ReadToken) and t1.kind is TokenKind.DELIMITER and t1.value == "(":
                            _, after_kw = after_kw.advance()
                        elif isinstance(t1, ReadToken) and t1.kind is TokenKind.DELIMITER and t1.value == "::":
                            _, after_kw = after_kw.advance()
                        spec_f = frame.evolve(
                            phase=DeclarationPhase.VAR_LIST, decl_kind=w, var_type=vt_spec)
                        fast_eff = self._step_var_list_fast(spec_f, after_kw)
                        if fast_eff is not None:
                            return fast_eff
                        return ContinueProductionEffect(spec_f, cursor=after_kw)
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind=w, var_type=vt_spec))
                if w.startswith("DIMENSION") and len(w) > 9:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT, decl_kind="DIMENSION", var_type=""))
                if w in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX", "LOGICAL",
                         "CHARACTER", "TYPE", "CLASS", "BYTE", "DOUBLECOMPLEX", "RECORD", "PROCEDURE"):
                    vt = (
                        "DOUBLE PRECISION" if w in ("DOUBLE", "DOUBLEPRECISION")
                        else ("DOUBLE COMPLEX" if w == "DOUBLECOMPLEX" else w)
                    )
                    _, cur = item.cursor.advance()
                    if w == "DOUBLE":
                        dnxt = cur.peek()
                        if (isinstance(dnxt, ReadToken)
                                and dnxt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                                and dnxt.value.upper() in ("PRECISION", "COMPLEX")):
                            _, cur = cur.advance()
                            vt = "DOUBLE PRECISION" if dnxt.value.upper() == "PRECISION" else "DOUBLE COMPLEX"
                    nxt = cur.peek()
                    if vt not in ("TYPE", "CLASS", "PROCEDURE", "RECORD") and isinstance(nxt, ReadToken):
                        if nxt.kind is TokenKind.DELIMITER and nxt.value == "::":
                            _, after_dc = cur.advance()
                            vl_f = frame.evolve(
                                phase=DeclarationPhase.VAR_LIST,
                                var_type=vt,
                                has_double_colon=True,
                            )
                            fast_eff = self._step_var_list_fast(vl_f, after_dc)
                            if fast_eff is not None:
                                return fast_eff
                            return ContinueProductionEffect(vl_f, cursor=after_dc)
                        if nxt.kind is TokenKind.OPERATOR and nxt.value == "*" and vt != "CHARACTER":
                            _, after_star = cur.advance()
                            ntok = after_star.peek()
                            if isinstance(ntok, ReadToken) and ntok.kind is TokenKind.INTEGER_LIT:
                                kv = int(ntok.value)
                                _, after_n = after_star.advance()
                                after_tok = after_n.peek()
                                if isinstance(after_tok, ReadToken) and after_tok.kind is TokenKind.DELIMITER and after_tok.value == "::":
                                    _, after_dc = after_n.advance()
                                    vl_f = frame.evolve(
                                        phase=DeclarationPhase.VAR_LIST,
                                        var_type=vt,
                                        kind_val=kv,
                                        has_double_colon=True,
                                    )
                                    fast_eff = self._step_var_list_fast(vl_f, after_dc)
                                    if fast_eff is not None:
                                        return fast_eff
                                    return ContinueProductionEffect(vl_f, cursor=after_dc)
                                if isinstance(after_tok, ReadToken) and after_tok.kind is TokenKind.IDENTIFIER and after_tok.value.upper() != "DIMENSION":
                                    vl_f = frame.evolve(
                                        phase=DeclarationPhase.VAR_LIST,
                                        var_type=vt,
                                        kind_val=kv,
                                    )
                                    fast_eff = self._step_var_list_fast(vl_f, after_n)
                                    if fast_eff is not None:
                                        return fast_eff
                                    return ContinueProductionEffect(vl_f, cursor=after_n)
                                return ContinueProductionEffect(frame.evolve(
                                    phase=DeclarationPhase.ATTRS,
                                    var_type=vt,
                                    kind_val=kv,
                                ), cursor=after_n)
                        if nxt.kind is TokenKind.IDENTIFIER and nxt.value.upper() != "DIMENSION":
                            vl_f = frame.evolve(
                                phase=DeclarationPhase.VAR_LIST,
                                var_type=vt,
                            )
                            fast_eff = self._step_var_list_fast(vl_f, cur)
                            if fast_eff is not None:
                                return fast_eff
                            return ContinueProductionEffect(vl_f, cursor=cur)
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_KIND,
                        var_type=vt,
                        is_polymorphic=(w == "CLASS"),
                    ), cursor=cur)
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
            return self._step_implicit_stmt(item, frame)

        if frame.phase is DeclarationPhase.IMPLICIT_RANGES:
            return self._step_implicit_ranges(item, frame)

        if frame.phase is DeclarationPhase.WAIT_KIND:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                sel_kw = (
                    {"length_selector": sel}
                    if sel.selector is SelectorResultKind.CHARACTER_LENGTH
                    else {"kind_selector": sel}
                )
                if frame.decl_kind != "IMPLICIT" and isinstance(obs, ReadToken):
                    if item.cursor.returns is None and (dc_p := _match_double_colon_pos(
                            item.cursor.current.input, item.cursor.current.position)) >= 0:
                        after_dc = item.cursor.at_position(dc_p)
                        vl_f = frame.evolve(
                            phase=DeclarationPhase.VAR_LIST, has_double_colon=True, **sel_kw)
                        fast_eff = self._step_var_list_fast(vl_f, after_dc)
                        if fast_eff is not None:
                            return fast_eff
                        return ContinueProductionEffect(vl_f, cursor=after_dc)
                    if obs.kind is TokenKind.DELIMITER and obs.value == "::":
                        _, after_dc = item.cursor.advance()
                        vl_f = frame.evolve(
                            phase=DeclarationPhase.VAR_LIST, has_double_colon=True, **sel_kw)
                        fast_eff = self._step_var_list_fast(vl_f, after_dc)
                        if fast_eff is not None:
                            return fast_eff
                        return ContinueProductionEffect(vl_f, cursor=after_dc)
                    if obs.kind is TokenKind.DELIMITER and obs.value == "," and item.cursor.returns is None:
                        attrs_res = _try_read_simple_decl_attrs_pos(
                            item.cursor.current.input, item.cursor.current.position, frame.decl_dims)
                        if attrs_res is not None:
                            attrs_acc, decl_dims_acc, dc_p = attrs_res
                            after_dc = item.cursor.at_position(dc_p)
                            vl_f = frame.evolve(
                                phase=DeclarationPhase.VAR_LIST,
                                attributes=(*frame.attributes, *attrs_acc),
                                decl_dims=decl_dims_acc,
                                has_double_colon=True,
                                **sel_kw,
                            )
                            fast_eff = self._step_var_list_fast(vl_f, after_dc)
                            if fast_eff is not None:
                                return fast_eff
                            return ContinueProductionEffect(vl_f, cursor=after_dc)
                    if obs.kind is TokenKind.IDENTIFIER and obs.value.upper() != "DIMENSION":
                        vl_f = frame.evolve(
                            phase=DeclarationPhase.VAR_LIST, **sel_kw)
                        fast_eff = self._step_var_list_fast(vl_f, item.cursor)
                        if fast_eff is not None:
                            return fast_eff
                        return ContinueProductionEffect(vl_f)
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.ATTRS, **sel_kw))
            _last_kw = (
                item.last_token.value.upper()
                if item.last_token is not None and item.last_token.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                else ""
            )
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and frame.length_selector is None and frame.kind_selector is None):
                _obs_u = obs.value.upper()
                if frame.var_type == "DOUBLE PRECISION" and _obs_u == "COMPLEX" and _last_kw == "DOUBLE":
                    return ContinueProductionEffect(frame.evolve(var_type="DOUBLE COMPLEX"))
                if (
                    (_obs_u == frame.var_type
                     and _obs_u in ("INTEGER", "REAL", "COMPLEX", "LOGICAL", "CHARACTER",
                                    "TYPE", "CLASS", "BYTE", "RECORD", "PROCEDURE")
                     and _last_kw != _obs_u)
                    or (frame.var_type == "DOUBLE PRECISION"
                        and _obs_u in ("DOUBLE", "DOUBLEPRECISION", "PRECISION")
                        and _last_kw != _obs_u)
                    or (frame.var_type == "DOUBLE COMPLEX"
                        and _obs_u in ("DOUBLE", "DOUBLECOMPLEX", "COMPLEX")
                        and _last_kw != _obs_u)
                ):
                    return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.var_type == "CHARACTER":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_CHARACTER_LENGTH,
                        CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                    return CallProductionEffect(
                        CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                        ident.return_port, frame)
                if frame.decl_kind != "IMPLICIT":
                    _, after_star = item.cursor.advance()
                    ntok = after_star.peek()
                    if isinstance(ntok, ReadToken) and ntok.kind is TokenKind.INTEGER_LIT:
                        kv = int(ntok.value)
                        _, after_n = after_star.advance()
                        after_tok = after_n.peek()
                        if isinstance(after_tok, ReadToken) and after_tok.kind is TokenKind.DELIMITER and after_tok.value == "::":
                            _, after_dc = after_n.advance()
                            return ContinueProductionEffect(frame.evolve(
                                phase=DeclarationPhase.VAR_LIST, kind_val=kv, has_double_colon=True), cursor=after_dc)
                        if isinstance(after_tok, ReadToken) and after_tok.kind is TokenKind.IDENTIFIER and after_tok.value.upper() != "DIMENSION":
                            return ContinueProductionEffect(frame.evolve(
                                phase=DeclarationPhase.VAR_LIST, kind_val=kv), cursor=after_n)
                        return ContinueProductionEffect(frame.evolve(
                            phase=DeclarationPhase.ATTRS, kind_val=kv), cursor=after_n)
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_STAR_SPEC))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.decl_kind == "IMPLICIT" and not _implicit_selector_ahead(item.cursor):
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
                if frame.var_type in ("TYPE", "CLASS", "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.WAIT_DERIVED_NAME))
                if frame.var_type == "CHARACTER":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_CHARACTER_LENGTH,
                        CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                    return CallProductionEffect(
                        CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                        ident.return_port, frame)
                ident = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND, CallSiteID.DECL_KIND_SELECTOR, obs)
                child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.var_type)
                return CallProductionEffect(child, ident.return_port, frame)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/" and frame.var_type == "RECORD":
                return ReadTokenEffect(consume=True)
            if (frame.var_type == "RECORD" and item.last_token is not None
                    and item.last_token.kind is TokenKind.OPERATOR and item.last_token.value == "/"
                    and obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)):
                return ContinueProductionEffect(frame.evolve(var_type=f"TYPE({obs.value})", attr_stage="RECORD_NAME"))
            if frame.attr_stage == "RECORD_NAME":
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                    return ContinueProductionEffect(frame.evolve(attr_stage="RECORD_CLOSE"))
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS, attr_stage=""))
            if frame.attr_stage == "RECORD_CLOSE":
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS, attr_stage=""))
            if frame.var_type == "PROCEDURE" and not frame.attributes:
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.ATTRS, attributes=("PROCEDURE()",)))
            if frame.decl_kind != "IMPLICIT" and isinstance(obs, ReadToken):
                if obs.kind is TokenKind.DELIMITER and obs.value == "::":
                    _, after_dc = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.VAR_LIST, has_double_colon=True), cursor=after_dc)
                if obs.kind is TokenKind.IDENTIFIER and obs.value.upper() != "DIMENSION":
                    return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST))
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))

        if frame.phase is DeclarationPhase.WAIT_STAR_SPEC:
            if (frame.decl_kind == "IMPLICIT" and item.last_token is not None
                    and item.last_token.kind is TokenKind.INTEGER_LIT):
                return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.ATTRS))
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
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                if sel.selector is SelectorResultKind.CHARACTER_LENGTH:
                    return ContinueProductionEffect(frame.evolve(length_selector=sel, attr_stage=""))
                return ContinueProductionEffect(frame.evolve(kind_selector=sel, attr_stage=""))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.var_type == "PROCEDURE" and frame.attr_stage.startswith("PROC_TYPE:"):
                    ptype = frame.attr_stage.split(":", 1)[1]
                    if ptype == "CHARACTER":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_CHARACTER_LENGTH,
                            CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                        return CallProductionEffect(
                            CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                            ident.return_port, frame.evolve(attr_stage=""))
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_TYPE_KIND, CallSiteID.DECL_KIND_SELECTOR, obs)
                    child = TypeKindFrame(ident, TypeKindPhase.ENTER, ptype)
                    return CallProductionEffect(child, ident.return_port, frame.evolve(attr_stage=""))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.var_type in ("TYPE", "CLASS"):
                    return ContinueProductionEffect(frame.evolve(var_type=f"{frame.var_type}(*)"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                if frame.var_type == "PROCEDURE":
                    wu = obs.value.upper()
                    if not frame.attributes and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        if wu in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX",
                                  "DOUBLECOMPLEX", "LOGICAL", "CHARACTER"):
                            pt = ("DOUBLE PRECISION" if wu in ("DOUBLE", "DOUBLEPRECISION")
                                  else ("DOUBLE COMPLEX" if wu == "DOUBLECOMPLEX" else wu))
                            return ContinueProductionEffect(frame.evolve(
                                attributes=("PROCEDURE()", f"PROCEDURE_TYPE({pt})"),
                                attr_stage=f"PROC_TYPE:{pt}",
                            ))
                        return ContinueProductionEffect(frame.evolve(
                            attributes=(f"PROCEDURE({obs.value})",),
                            attr_stage="PROC_IFACE",
                        ))
                    if wu in ("PRECISION", "COMPLEX") and frame.attr_stage == "PROC_TYPE:DOUBLE":
                        pt = f"DOUBLE {wu}"
                        return ContinueProductionEffect(frame.evolve(
                            attributes=("PROCEDURE()", f"PROCEDURE_TYPE({pt})"),
                            attr_stage=f"PROC_TYPE:{pt}",
                        ))
                    return ReadTokenEffect(consume=True)
                if frame.var_type in ("TYPE", "CLASS") and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return ContinueProductionEffect(frame.evolve(var_type=f"TYPE({obs.value})"))
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                _, nc = item.cursor.advance()
                nt = nc.peek()
                if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == ")":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.ATTRS, attr_stage=""))
            if obs is not None and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER) and obs.value in ("=", ","):
                return ReadTokenEffect(consume=True)
            raise ValueError(f"unexpected token in derived type spec: {obs}")

        if frame.phase is DeclarationPhase.ATTRS and frame.decl_kind == "IMPLICIT":
            return ContinueProductionEffect(frame.evolve(
                phase=DeclarationPhase.IMPLICIT_RANGES, impl_value=_implicit_rule_value(frame)))

        if frame.phase is DeclarationPhase.ATTRS:
            if frame.attr_stage == "INTENT_OPEN":
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "INTENT":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(attr_stage="INTENT_SPEC"))
                raise ValueError(f"expected '(' after INTENT, got {obs}")
            if frame.attr_stage == "INTENT_SPEC":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                    spec = obs.value.upper()
                    if spec in ("IN", "OUT", "INOUT"):
                        next_stage = "INTENT_IN" if spec == "IN" else "INTENT_CLOSE"
                        return ContinueProductionEffect(frame.evolve(
                            attributes=(*frame.attributes, f"INTENT({spec})"),
                            attr_stage=next_stage,
                        ))
                raise ValueError(f"expected INTENT specification, got {obs}")
            if frame.attr_stage == "INTENT_IN":
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "IN":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "OUT":
                    return ContinueProductionEffect(frame.evolve(
                        attributes=(*frame.attributes[:-1], "INTENT(INOUT)"),
                        attr_stage="INTENT_CLOSE",
                    ))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(attr_stage=""))
                return ContinueProductionEffect(frame.evolve(attr_stage="INTENT_CLOSE"))
            if frame.attr_stage == "INTENT_CLOSE":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(attr_stage=""))
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                    return ReadTokenEffect(consume=True)
                raise ValueError(f"expected ')' after INTENT specification, got {obs}")
            if frame.attr_stage == "BIND_PAREN":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(attr_stage=""))
                if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(attr_stage=""))
            if frame.attr_stage == "ATTR_COMMA":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ReadTokenEffect(consume=True)
                if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
                    kw_u = obs.value.upper()
                    if kw_u == "DIMENSION":
                        return ContinueProductionEffect(frame.evolve(
                            phase=DeclarationPhase.WAIT_DIM, dim_for_attr=True, attr_stage=""))
                    if kw_u == "INTENT":
                        return ContinueProductionEffect(frame.evolve(attr_stage="INTENT_OPEN"))
                    if kw_u == "BIND":
                        return ContinueProductionEffect(frame.evolve(
                            attributes=(*frame.attributes, "BIND(C)"), attr_stage="BIND_PAREN"))
                    if kw_u in (
                            "PARAMETER", "SAVE", "ALLOCATABLE", "POINTER", "TARGET",
                            "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                            "PUBLIC", "PRIVATE", "CONTIGUOUS", "VOLATILE",
                            "ASYNCHRONOUS", "PROTECTED"):
                        return ContinueProductionEffect(frame.evolve(
                            attributes=(*frame.attributes, kw_u), attr_stage="ATTR_CONSUMED"))
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.VAR_LIST, attr_stage=""))
            if frame.attr_stage == "ATTR_CONSUMED":
                if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and (
                        frame.attributes and obs.value.upper() == frame.attributes[-1]):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(attr_stage=""))
            if not frame.attr_stage and obs is not None:
                if obs.kind is TokenKind.DELIMITER and obs.value == "::":
                    _, after_dc = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.VAR_LIST, has_double_colon=True, attr_stage=""),
                        cursor=after_dc)
                if obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    if item.cursor.returns is None:
                        attrs_res = _try_read_simple_decl_attrs_pos(
                            item.cursor.current.input, item.cursor.current.position, frame.decl_dims)
                        if attrs_res is not None:
                            attrs_acc, decl_dims_acc, dc_p = attrs_res
                            after_dc = item.cursor.at_position(dc_p)
                            vl_f = frame.evolve(
                                phase=DeclarationPhase.VAR_LIST,
                                attributes=(*frame.attributes, *attrs_acc),
                                decl_dims=decl_dims_acc,
                                has_double_colon=True,
                            )
                            fast_eff = self._step_var_list_fast(vl_f, after_dc)
                            if fast_eff is not None:
                                return fast_eff
                            return ContinueProductionEffect(vl_f, cursor=after_dc)
                    _, after_c = item.cursor.advance()
                    nxt = after_c.peek()
                    if isinstance(nxt, ReadToken) and nxt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                        kw_u = nxt.value.upper()
                        if kw_u in (
                                "PARAMETER", "SAVE", "ALLOCATABLE", "POINTER", "TARGET",
                                "OPTIONAL", "VALUE", "EXTERNAL", "INTRINSIC",
                                "PUBLIC", "PRIVATE", "CONTIGUOUS", "VOLATILE",
                                "ASYNCHRONOUS", "PROTECTED"):
                            _, after_kw = after_c.advance()
                            return ContinueProductionEffect(frame.evolve(
                                attributes=(*frame.attributes, kw_u)), cursor=after_kw)
                        if kw_u == "DIMENSION":
                            _, after_dim = after_c.advance()
                            return ContinueProductionEffect(frame.evolve(
                                phase=DeclarationPhase.WAIT_DIM, dim_for_attr=True), cursor=after_dim)
                        if kw_u == "INTENT":
                            _, after_int = after_c.advance()
                            t_open = after_int.peek()
                            if isinstance(t_open, ReadToken) and t_open.kind is TokenKind.DELIMITER and t_open.value == "(":
                                _, after_open = after_int.advance()
                                t_spec = after_open.peek()
                                if isinstance(t_spec, ReadToken) and t_spec.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                                    spec = t_spec.value.upper()
                                    if spec in ("IN", "OUT", "INOUT"):
                                        _, after_spec = after_open.advance()
                                        t_close = after_spec.peek()
                                        if (spec == "IN" and isinstance(t_close, ReadToken)
                                                and t_close.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                                                and t_close.value.upper() == "OUT"):
                                            spec = "INOUT"
                                            _, after_spec = after_spec.advance()
                                            t_close = after_spec.peek()
                                        if isinstance(t_close, ReadToken) and t_close.kind is TokenKind.DELIMITER and t_close.value == ")":
                                            _, after_close = after_spec.advance()
                                            return ContinueProductionEffect(frame.evolve(
                                                attributes=(*frame.attributes, f"INTENT({spec})")),
                                                cursor=after_close)
                            return ContinueProductionEffect(frame.evolve(attr_stage="INTENT_OPEN"), cursor=after_c)
                    return ContinueProductionEffect(frame.evolve(attr_stage="ATTR_COMMA"), cursor=after_c)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ContinueProductionEffect(frame.evolve(attr_stage="ATTR_COMMA"))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.VAR_LIST, has_double_colon=True, attr_stage=""))
            if (obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                    and obs.value.upper() == "DIMENSION"):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.WAIT_DIM, dim_for_attr=True, attr_stage=""))
            return ContinueProductionEffect(frame.evolve(phase=DeclarationPhase.VAR_LIST, attr_stage=""))

        if frame.phase is DeclarationPhase.VAR_LIST:
            if frame.decl_kind == "SAVE" and not frame.current_var_name:
                is_slash = (obs is not None and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER)
                            and obs.value == "/")
                state = frame.pending_local_name
                if not state and is_slash:
                    return ContinueProductionEffect(frame.evolve(pending_local_name="OPEN"))
                if state == "OPEN":
                    if is_slash:
                        return ReadTokenEffect(consume=True)
                    return ContinueProductionEffect(frame.evolve(pending_local_name="NAME"))
                if state == "NAME":
                    if is_slash:
                        return ContinueProductionEffect(frame.evolve(pending_local_name="END"))
                    return ReadTokenEffect(consume=True)
                if state == "END":
                    if is_slash:
                        return ReadTokenEffect(consume=True)
                    return ContinueProductionEffect(frame.evolve(pending_local_name=""))
            if not frame.current_var_name and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ReadTokenEffect(consume=True)
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if (not frame.current_var_name and frame.decl_kind not in ("SAVE", "COMMON")
                    and obs is not None
                    and not (just_consumed and consumed is not None and consumed.kind in (
                        TokenKind.IDENTIFIER, TokenKind.KEYWORD))):
                fast_eff = self._step_var_list_fast(frame, item.cursor)
                if fast_eff is not None:
                    return fast_eff
            if not frame.current_var_name and just_consumed and consumed is not None and consumed.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                lowered = frame.var_type == "" or consumed.kind is TokenKind.KEYWORD
                return ContinueProductionEffect(frame.evolve(
                    current_var_name=consumed.value.lower() if lowered else consumed.value))
            if not frame.current_var_name and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if frame.current_var_name:
                if (item.last_return is not None
                        and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE):
                    sel = cast(SelectorProductionResult, item.last_return.value)
                    return ContinueProductionEffect(frame.evolve(
                        current_length_selector=sel, in_var_star_len=False))
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    if frame.var_type == "CHARACTER":
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_CHARACTER_LENGTH,
                            CallSiteID.TYPE_CHARACTER_LENGTH, obs)
                        return CallProductionEffect(
                            CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                            ident.return_port, frame)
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
                dims_to_use = tuple(
                    d if type(d) is SyntaxSequence else SyntaxSequence((d,))
                    for d in (frame.current_dims or frame.decl_dims)
                )
                if frame.decl_kind == "SAVE":
                    saved = SyntaxMapping((
                        ("name", SyntaxScalar(frame.current_var_name)),
                        ("dimension", SyntaxSequence(())),
                        ("initial_value", SyntaxAbsent()),
                        ("char_len", SyntaxScalar(0)),
                        ("var_type", SyntaxScalar("")),
                        ("is_saved", SyntaxScalar(True)),
                    ))
                    return ContinueProductionEffect(frame.evolve(
                        variables=(*frame.variables, saved), current_var_name="",
                        current_dims=(), current_init=None))
                vfields: list[SyntaxField] = [
                    SyntaxField("name", SyntaxScalar(frame.current_var_name)),
                    SyntaxField("dimension", SyntaxSequence(dims_to_use)),
                    SyntaxField("initial_value", SyntaxAbsent() if frame.current_init is None else frame.current_init),
                    SyntaxField("char_len", SyntaxScalar(frame.length_val if frame.var_type == "CHARACTER" else 0)),
                    SyntaxField("fortran_type", SyntaxAbsent()),
                ]
                if frame.current_length_selector is not None:
                    vfields.append(SyntaxField("length_selector", frame.current_length_selector))
                vnode = _node(SourceSyntaxClass.VARIABLEINFO, tuple(vfields))
                return ContinueProductionEffect(frame.evolve(
                    variables=(*frame.variables, vnode),
                    current_var_name="",
                    current_dims=(),
                    current_init=None,
                    current_length_selector=None,
                ))
            if frame.decl_kind in ("COMMON", "SAVE") and obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                if frame.decl_kind == "SAVE":
                    return ReadTokenEffect(consume=True)
                if frame.decl_kind == "COMMON" and frame.variables:
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.SPEC_STMT,
                        extra_decls=(*frame.extra_decls, _build_decl_node(frame)),
                        variables=(),
                        common_name="",
                    ))
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.SPEC_STMT, common_name=""))
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value in (";", ")")):
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                return _decl_result(frame)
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
                    _, after_colon = item.cursor.advance()
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.WAIT_DIM_HI, dim_low=dim_e, in_dim_range=True), cursor=after_colon)
                target_dims = frame.decl_dims if frame.dim_for_attr else frame.current_dims
                updated_frame = frame
                if not target_dims or target_dims[-1] is not dim_e:
                    if frame.dim_for_attr:
                        updated_frame = frame.evolve(decl_dims=(*frame.decl_dims, dim_e))
                    else:
                        updated_frame = frame.evolve(current_dims=(*frame.current_dims, dim_e))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    _, after_close = item.cursor.advance()
                    next_p = (
                        DeclarationPhase.SPEC_STMT if frame.decl_kind == "CRAY_POINTER"
                        else DeclarationPhase.ATTRS if frame.dim_for_attr
                        else DeclarationPhase.VAR_LIST
                    )
                    return ContinueProductionEffect(updated_frame.evolve(phase=next_p, dim_for_attr=False), cursor=after_close)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    _, after_comma = item.cursor.advance()
                    nxt = after_comma.peek()
                    if (isinstance(nxt, ReadToken)
                            and not (nxt.kind is TokenKind.DELIMITER and nxt.value in ("(", ")", ":", ","))
                            and not (nxt.kind is TokenKind.OPERATOR and nxt.value == "*")):
                        return _call_expression(
                            machine, item, updated_frame, nxt, CallSiteID.DECL_DIM_EXPR,
                            stop_at_logical=False, min_precedence=0, cursor=after_comma,
                        )
                    if not (isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value == "("):
                        return ContinueProductionEffect(updated_frame, cursor=after_comma)
                if updated_frame is not frame:
                    return ContinueProductionEffect(updated_frame)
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
                _, after_star = item.cursor.advance()
                nxt = after_star.peek()
                if isinstance(nxt, ReadToken) and nxt.kind is TokenKind.DELIMITER and nxt.value in (",", ")"):
                    star_dim = SyntaxScalar("*")
                    uf = (
                        frame.evolve(decl_dims=(*frame.decl_dims, star_dim))
                        if frame.dim_for_attr else frame.evolve(current_dims=(*frame.current_dims, star_dim))
                    )
                    if nxt.value == ")":
                        _, after_close = after_star.advance()
                        next_p = (
                            DeclarationPhase.SPEC_STMT if frame.decl_kind == "CRAY_POINTER"
                            else DeclarationPhase.ATTRS if frame.dim_for_attr
                            else DeclarationPhase.VAR_LIST
                        )
                        return ContinueProductionEffect(uf.evolve(phase=next_p, dim_for_attr=False), cursor=after_close)
                    _, after_comma = after_star.advance()
                    nxt2 = after_comma.peek()
                    if not (isinstance(nxt2, ReadToken) and nxt2.kind is TokenKind.DELIMITER and nxt2.value == "("):
                        return ContinueProductionEffect(uf, cursor=after_comma)
                    return ContinueProductionEffect(uf, cursor=after_star)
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
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")"):
                star_hi = (
                    item.last_token is not None
                    and item.last_token.kind is TokenKind.OPERATOR
                    and item.last_token.value == "*"
                )
                if star_hi and frame.in_dim_range:
                    lo_e = frame.dim_low if frame.dim_low is not None else SyntaxScalar(1)
                    deferred_dim: SyntaxBuildValue = SyntaxSequence((lo_e, SyntaxScalar("*")))
                elif (frame.in_dim_range and frame.dim_low is not None
                        and type(frame.dim_low) is not SyntaxAbsent):
                    deferred_dim = SyntaxSequence((frame.dim_low, SyntaxScalar(":")))
                else:
                    deferred_dim = (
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
                def _finish_inline_data() -> ContinueProductionEffect:
                    if len(frame.data_values) > 1:
                        init_val: SyntaxBuildValue | None = _node(
                            SourceSyntaxClass.ARRAYCONSTRUCTOR,
                            (
                                SyntaxField("values", SyntaxSequence(frame.data_values)),
                                SyntaxField("type_spec", SyntaxAbsent()),
                            ),
                            *frame.data_values,
                        )
                    elif len(frame.data_values) == 1:
                        init_val = frame.data_values[0]
                    else:
                        init_val = frame.current_init
                    return ContinueProductionEffect(frame.evolve(
                        phase=DeclarationPhase.VAR_LIST,
                        in_data_vals=False,
                        current_init=init_val,
                        data_values=(),
                        data_repeat_count=None,
                    ))

                if (item.last_token is not None and item.last_token.kind is TokenKind.OPERATOR
                        and item.last_token.value == "/" and (frame.data_values or frame.current_init is not None)):
                    return _finish_inline_data()
                if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                    ev = cast(SyntaxBuildValue, item.last_return.value)
                    if frame.data_repeat_count is not None:
                        expanded = _expand_data_repeat(frame.data_repeat_count, ev)
                        return ContinueProductionEffect(frame.evolve(
                            data_values=(*frame.data_values, *expanded),
                            data_repeat_count=None,
                        ))
                    if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                        return ContinueProductionEffect(frame.evolve(data_repeat_count=ev))
                    return ContinueProductionEffect(frame.evolve(
                        data_values=(*frame.data_values, ev),
                    ))
                if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                        obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                    return _finish_inline_data()
                if obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ReadTokenEffect(consume=True)
                if obs.kind is TokenKind.OPERATOR and obs.value == "/":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ReadTokenEffect(consume=True)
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

    def _step_implicit_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        """IMPLICIT NONE and the type-spec head of each IMPLICIT rule."""
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                obs.kind is TokenKind.DELIMITER and obs.value == ";"):
            return _stmt_result(_implicit_node(frame))
        word = obs.value.upper() if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) else ""
        if frame.impl_stage == "NONE":
            return ReadTokenEffect(consume=True)
        if word == "IMPLICIT":
            return ReadTokenEffect(consume=True)
        if word == "NONE" and not frame.impl_rules:
            return ContinueProductionEffect(frame.evolve(impl_stage="NONE"))
        if obs.kind is TokenKind.DELIMITER and obs.value == ",":
            return ReadTokenEffect(consume=True)
        if word in ("INTEGER", "REAL", "DOUBLE", "DOUBLEPRECISION", "COMPLEX",
                    "DOUBLECOMPLEX", "LOGICAL", "CHARACTER", "BYTE"):
            vt = (
                "DOUBLE PRECISION" if word in ("DOUBLE", "DOUBLEPRECISION")
                else ("DOUBLE COMPLEX" if word == "DOUBLECOMPLEX" else word)
            )
            return ContinueProductionEffect(frame.evolve(
                phase=DeclarationPhase.WAIT_KIND, var_type=vt))
        raise ValueError(f"unsupported IMPLICIT type specification: {obs}")

    def _step_implicit_ranges(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        """Letter-spec list ``(A-H, O-Z)`` of one IMPLICIT rule."""
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        is_close = (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")")
        if frame.impl_closed and not (is_close and item.last_token != obs):
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ","):
                return ContinueProductionEffect(frame.evolve(
                    phase=DeclarationPhase.IMPLICIT_STMT, impl_closed=False,
                    var_type="", kind_val=0, length_val=0, kind_selector=None,
                    length_selector=None, impl_value=None))
            return _stmt_result(_implicit_node(frame))
        if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF):
            raise ValueError("unclosed IMPLICIT letter-spec list")
        if obs.kind is TokenKind.DELIMITER and obs.value in ("(", ","):
            if obs.value == "," and frame.impl_pending:
                return ContinueProductionEffect(frame.commit_implicit_range())
            return ReadTokenEffect(consume=True)
        if is_close:
            if frame.impl_pending:
                return ContinueProductionEffect(frame.commit_implicit_range())
            if not frame.impl_closed:
                return ContinueProductionEffect(frame.evolve(impl_closed=True))
            return ReadTokenEffect(consume=True)
        if obs.kind is TokenKind.OPERATOR and obs.value == "-":
            if not frame.impl_dash:
                return ContinueProductionEffect(frame.evolve(impl_dash=True))
            return ReadTokenEffect(consume=True)
        if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            letter = obs.value.lower()
            if len(letter) != 1 or not letter.isalpha():
                raise ValueError(
                    f"IMPLICIT: expected a letter or letter range in the letter-spec list, got '{obs.value}'")
            if frame.impl_dash:
                if frame.impl_end != letter:
                    return ContinueProductionEffect(frame.evolve(impl_end=letter))
                return ReadTokenEffect(consume=True)
            if not frame.impl_pending:
                return ContinueProductionEffect(frame.evolve(impl_pending=letter))
            if frame.impl_pending != letter:
                raise ValueError("IMPLICIT: letters in a letter-spec list must be comma separated")
            return ReadTokenEffect(consume=True)
        raise ValueError(f"unexpected token in IMPLICIT letter-spec list: {obs}")

    def _step_use_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if isinstance(obs, CanonicalTokenChoice):
            return ReadTokenEffect(consume=False)
        stage = frame.attr_stage
        if not stage:
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "USE":
                return ContinueProductionEffect(frame.evolve(attr_stage="AFTER_USE"))
            raise ValueError(f"expected USE, got {obs}")
        if stage == "AFTER_USE":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "USE":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and nxt_t.value.upper() in ("INTRINSIC", "NON_INTRINSIC")):
                    return ContinueProductionEffect(frame.evolve(attr_stage="NATURE"))
                return ContinueProductionEffect(frame.evolve(attr_stage="AFTER_MOD"))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(
                    module_name=obs.value.upper(), attr_stage="MOD_CONSUMED"))
            return ContinueProductionEffect(frame.evolve(attr_stage="DONE"))
        if stage == "NATURE":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "::", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("INTRINSIC", "NON_INTRINSIC") and not frame.module_nature:
                    return ContinueProductionEffect(frame.evolve(module_nature=wu))
                if wu in ("INTRINSIC", "NON_INTRINSIC"):
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(
                    module_name=obs.value.upper(), attr_stage="MOD_CONSUMED"))
            return ContinueProductionEffect(frame.evolve(attr_stage="DONE"))
        if stage == "MOD_CONSUMED":
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value.upper() == frame.module_name):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(attr_stage="AFTER_MOD"))
        if stage == "AFTER_MOD":
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ContinueProductionEffect(frame.evolve(attr_stage="DONE"))
            if obs.kind is TokenKind.DELIMITER and obs.value == ",":
                return ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ONLY":
                return ContinueProductionEffect(frame.evolve(only_flag=True, attr_stage="ONLY_COLON"))
            return ContinueProductionEffect(frame.evolve(attr_stage="ITEM"))
        if stage == "ONLY_COLON":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() == "ONLY":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                return ContinueProductionEffect(frame.evolve(attr_stage="ITEM"))
            return ContinueProductionEffect(frame.evolve(attr_stage="ITEM"))
        if stage == "ITEM":
            if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                    obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                return ContinueProductionEffect(frame.evolve(attr_stage="DONE"))
            if obs.kind is TokenKind.DELIMITER and obs.value in (",", ":"):
                return ReadTokenEffect(consume=True)
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("OPERATOR", "ASSIGNMENT"):
                _, nc = item.cursor.advance()
                nt = nc.peek()
                if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == "(":
                    return ContinueProductionEffect(frame.evolve(
                        pending_local_name=obs.value.upper(), attr_stage="OP_SPEC"))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(
                    pending_local_name=obs.value, attr_stage="AFTER_NAME1"))
            return ReadTokenEffect(consume=True)
        if stage == "OP_SPEC":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("OPERATOR", "ASSIGNMENT"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(attr_stage="OP_CLOSE"))
            if obs is not None and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER, TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if frame.pending_local_name == "ASSIGNMENT":
                    op_str = f"assignment({obs.value.lower()})"
                else:
                    from alforce.lexer.lexer import operator_name
                    op_str = operator_name(obs.value)
                return ContinueProductionEffect(frame.evolve(
                    pending_local_name=op_str, attr_stage="OP_SKIP"))
            return ReadTokenEffect(consume=True)
        if stage == "OP_SKIP":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(attr_stage="OP_CLOSE"))
            return ReadTokenEffect(consume=True)
        if stage == "OP_CLOSE":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(attr_stage="AFTER_NAME1"))
        if stage == "AFTER_NAME1":
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and obs.value == frame.pending_local_name):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>", ">"):
                return ContinueProductionEffect(frame.evolve(attr_stage="ARROW"))
            return ContinueProductionEffect(frame.evolve(
                rename_pairs=(*frame.rename_pairs, (frame.pending_local_name, frame.pending_local_name)),
                pending_local_name="",
                attr_stage="ITEM",
            ))
        if stage == "ARROW":
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", "=>", ">"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("OPERATOR", "ASSIGNMENT"):
                _, nc = item.cursor.advance()
                nt = nc.peek()
                if nt is not None and not isinstance(nt, CanonicalTokenChoice) and nt.kind is TokenKind.DELIMITER and nt.value == "(":
                    return ContinueProductionEffect(frame.evolve(
                        common_name=obs.value.upper(), attr_stage="RENAME_OP_SPEC"))
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(
                    rename_pairs=(*frame.rename_pairs, (frame.pending_local_name, obs.value)),
                    pending_local_name="",
                    attr_stage="RENAME_CONSUMED",
                ))
            return ContinueProductionEffect(frame.evolve(attr_stage="ITEM", pending_local_name=""))
        if stage == "RENAME_OP_SPEC":
            if obs is not None and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("OPERATOR", "ASSIGNMENT"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(attr_stage="RENAME_OP_CLOSE"))
            if obs is not None and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER, TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if frame.common_name == "ASSIGNMENT":
                    op_str = f"assignment({obs.value.lower()})"
                else:
                    from alforce.lexer.lexer import operator_name
                    op_str = operator_name(obs.value)
                return ContinueProductionEffect(frame.evolve(
                    rename_pairs=(*frame.rename_pairs, (frame.pending_local_name, op_str)),
                    pending_local_name="",
                    common_name="",
                    attr_stage="RENAME_OP_SKIP",
                ))
            return ReadTokenEffect(consume=True)
        if stage == "RENAME_OP_SKIP":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ContinueProductionEffect(frame.evolve(attr_stage="RENAME_OP_CLOSE"))
            return ReadTokenEffect(consume=True)
        if stage == "RENAME_OP_CLOSE":
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(attr_stage="ITEM"))
        if stage == "RENAME_CONSUMED":
            if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and frame.rename_pairs and obs.value == frame.rename_pairs[-1][1]):
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(attr_stage="ITEM"))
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
        if (isinstance(obs, CanonicalTokenChoice)):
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
        if (isinstance(obs, CanonicalTokenChoice)):
            return ReadTokenEffect(consume=False)
        dk = frame.decl_kind
        if (not frame.spec_kw_consumed and obs is not None
                and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                and obs.value.upper() == dk):
            _, after_kw = item.cursor.advance()
            return ContinueProductionEffect(
                frame.evolve(spec_kw_consumed=True), cursor=after_kw)
        if dk == "ENUM":
            if obs is None or obs.kind is TokenKind.EOF:
                return _stmt_result(_build_decl_node(frame))
            if frame.attr_stage == "ENUM_EXPR":
                if obs.kind is TokenKind.OPERATOR and obs.value == "=":
                    return ReadTokenEffect(consume=True)
                if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                    ev = cast(SyntaxBuildValue, item.last_return.value)
                    next_kv = _eval_enum_int(ev, frame.kind_val)
                    vnode = _node(SourceSyntaxClass.VARIABLEINFO, (
                        SyntaxField("name", SyntaxScalar(frame.current_var_name)),
                        SyntaxField("dimension", SyntaxSequence(())),
                        SyntaxField("initial_value", ev),
                        SyntaxField("char_len", SyntaxScalar(0)),
                        SyntaxField("fortran_type", SyntaxAbsent()),
                    ))
                    return ContinueProductionEffect(frame.evolve(
                        variables=(*frame.variables, vnode),
                        current_var_name="", kind_val=next_kv, attr_stage=""))
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.DECL_INIT_EXPR,
                    stop_at_logical=False, min_precedence=0,
                )
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            in_list = frame.common_name == "ENUMERATOR"
            if (just_consumed and consumed is not None and not in_list
                    and consumed.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and consumed.value.upper() == "ENUMERATOR"):
                return ContinueProductionEffect(frame.evolve(common_name="ENUMERATOR"))
            if in_list and frame.current_var_name:
                if obs.kind is TokenKind.OPERATOR and obs.value == "=":
                    return ContinueProductionEffect(frame.evolve(attr_stage="ENUM_EXPR"))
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
            if dk == "INTENT" and obs is not None:
                spec = obs.value.upper() if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) else ""
                if obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                    return ReadTokenEffect(consume=True)
                if spec in ("IN", "INOUT") or (
                        spec == "OUT" and not (
                            item.last_token is not None and item.last_token.value.upper() == "IN")):
                    if not frame.attributes:
                        return ContinueProductionEffect(frame.evolve(attributes=(f"INTENT({spec})",)))
                    return ReadTokenEffect(consume=True)
                if spec == "OUT":
                    if frame.attributes == ("INTENT(IN)",):
                        return ContinueProductionEffect(frame.evolve(attributes=("INTENT(INOUT)",)))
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
                    if frame.data_repeat_count is not None:
                        expanded = _expand_data_repeat(frame.data_repeat_count, ev)
                        return ContinueProductionEffect(frame.evolve(
                            data_values=(*frame.data_values, *expanded),
                            data_repeat_count=None,
                        ))
                    if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                        return ContinueProductionEffect(frame.evolve(data_repeat_count=ev))
                    if not frame.data_values or frame.data_values[-1] is not ev:
                        return ContinueProductionEffect(frame.evolve(
                            data_values=(*frame.data_values, ev)))
                else:
                    ev_target = _data_target_node(ev)
                    if not frame.decl_dims or frame.decl_dims[-1] is not ev_target:
                        return ContinueProductionEffect(frame.evolve(
                            decl_dims=(*frame.decl_dims, ev_target)))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.in_data_vals and frame.data_repeat_count is not None:
                    return ReadTokenEffect(consume=True)
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                if frame.in_data_vals:
                    grp_n = len(frame.data_values) - sum(frame.data_value_groups)
                    return ContinueProductionEffect(frame.evolve(
                        in_data_vals=False,
                        data_value_groups=(*frame.data_value_groups, grp_n),
                        attr_stage="DATA_SLASH_CONSUMED",
                    )) if frame.attr_stage != "DATA_SLASH_CONSUMED" else ReadTokenEffect(consume=True)
                grp_n = len(frame.decl_dims) - sum(frame.data_target_groups)
                return ContinueProductionEffect(frame.evolve(
                    in_data_vals=True,
                    data_target_groups=(*frame.data_target_groups, grp_n),
                    attr_stage="DATA_SLASH_CONSUMED",
                )) if frame.attr_stage != "DATA_SLASH_CONSUMED" else ReadTokenEffect(consume=True)
            if frame.attr_stage == "DATA_SLASH_CONSUMED":
                return ContinueProductionEffect(frame.evolve(attr_stage=""))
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
                        SyntaxField("target_groups", SyntaxSequence(tuple(
                            SyntaxScalar(n) for n in frame.data_target_groups))),
                        SyntaxField("value_groups", SyntaxSequence(tuple(
                            SyntaxScalar(n) for n in frame.data_value_groups))),
                    ),
                    label=frame.stmt_label,
                ))
            return _call_expression(
                machine, item, frame, obs, CallSiteID.DECL_INIT_EXPR,
                stop_at_logical=False, min_precedence=10,
                allow_implied_do=(not frame.in_data_vals),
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
            stage = frame.attr_stage
            if not stage:
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(attr_stage="EQ_GRP"))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ReadTokenEffect(consume=True)
                if obs is None or obs.kind in (TokenKind.EOL, TokenKind.EOF) or (
                        obs.kind is TokenKind.DELIMITER and obs.value == ";"):
                    return _stmt_result(_node_stmt(
                        SourceSyntaxClass.EQUIVALENCE,
                        (SyntaxField("groups", SyntaxSequence(frame.data_values)),),
                        label=frame.stmt_label,
                    ))
                return ReadTokenEffect(consume=True)
            if stage == "EQ_GRP":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ","):
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    grp = SyntaxSequence(frame.decl_dims)
                    return ContinueProductionEffect(frame.evolve(
                        data_values=(*frame.data_values, grp),
                        decl_dims=(), attr_stage="EQ_GRP_CLOSE",
                    ))
                if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return ContinueProductionEffect(frame.evolve(
                        current_var_name=obs.value,
                        equiv_indices=(),
                        equiv_substr_start=None,
                        equiv_substr_end=None,
                        attr_stage="EQ_ITEM_NAME",
                    ))
                raise ValueError(f"unexpected token in EQUIVALENCE group: {obs}")
            if stage == "EQ_GRP_CLOSE":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(attr_stage=""))
            if stage == "EQ_ITEM_NAME":
                if (obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                        and obs.value == frame.current_var_name):
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_OPEN"))
                return ContinueProductionEffect(frame.evolve(attr_stage="EQ_FINISH_ITEM"))
            if stage == "EQ_PAREN_OPEN":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_VAL"))
            if stage == "EQ_PAREN_VAL":
                if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                    ev = cast(SyntaxBuildValue, item.last_return.value)
                    if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                        return ContinueProductionEffect(frame.evolve(
                            equiv_substr_start=ev, attr_stage="EQ_SUBSTR_COLON"))
                    return ContinueProductionEffect(frame.evolve(
                        equiv_indices=(*frame.equiv_indices, ev),
                        attr_stage="EQ_PAREN_SEP",
                    ))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(
                        equiv_substr_start=None, attr_stage="EQ_SUBSTR_COLON"))
                if obs is None:
                    raise ValueError("unexpected EOF in EQUIVALENCE subscript")
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.DECL_DIM_EXPR,
                    stop_at_logical=False, min_precedence=0,
                )
            if stage == "EQ_PAREN_SEP":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_NEXT"))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_CLOSE"))
                raise ValueError(f"unexpected token in EQUIVALENCE subscript list: {obs}")
            if stage == "EQ_PAREN_NEXT":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                    return ReadTokenEffect(consume=True)
                return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_VAL"))
            if stage == "EQ_SUBSTR_COLON":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ReadTokenEffect(consume=True)
                if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                    ev = cast(SyntaxBuildValue, item.last_return.value)
                    return ContinueProductionEffect(frame.evolve(
                        equiv_substr_end=ev, attr_stage="EQ_PAREN_CLOSE"))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(
                        equiv_substr_end=None, attr_stage="EQ_PAREN_CLOSE"))
                if obs is None:
                    raise ValueError("unexpected EOF in EQUIVALENCE substring")
                return _call_expression(
                    machine, item, frame, obs, CallSiteID.DECL_DIM_EXPR,
                    stop_at_logical=False, min_precedence=0,
                )
            if stage == "EQ_PAREN_CLOSE":
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")" and item.last_token is None:
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(attr_stage="EQ_PAREN_OPEN"))
                return ContinueProductionEffect(frame.evolve(attr_stage="EQ_FINISH_ITEM"))
            if stage == "EQ_FINISH_ITEM":
                entries: list[tuple[str, SyntaxBuildValue]] = [
                    ("name", SyntaxScalar(frame.current_var_name)),
                    ("indices", SyntaxSequence(frame.equiv_indices)),
                ]
                if frame.equiv_substr_start is not None or frame.equiv_substr_end is not None:
                    entries.append((
                        "substr_start",
                        frame.equiv_substr_start if frame.equiv_substr_start is not None else SyntaxAbsent(),
                    ))
                    entries.append((
                        "substr_end",
                        frame.equiv_substr_end if frame.equiv_substr_end is not None else SyntaxAbsent(),
                    ))
                item_map = SyntaxMapping(tuple(entries))
                return ContinueProductionEffect(frame.evolve(
                    decl_dims=(*frame.decl_dims, item_map),
                    current_var_name="",
                    equiv_indices=(),
                    equiv_substr_start=None,
                    equiv_substr_end=None,
                    attr_stage="EQ_GRP",
                ))
        raise NotImplementedError(f"spec statement {dk!r}")

    def _step_import_stmt(self, item: MachineWorkItem, frame: DeclarationFrame) -> ProductionEffect:
        obs = item.cursor.peek()
        if (isinstance(obs, CanonicalTokenChoice)):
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
        raw_obs = item.cursor.peek()
        if frame.phase is TypeDeclPhase.AFTER_BODY_SEGMENT:
            if item.last_return is None:
                raise ValueError("type-body choice segment return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.BODY_LOOP,
                    members=(*frame.members, *added),
                ))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BODY_LOOP))

        if frame.phase is TypeDeclPhase.AFTER_CONTAINS_SEGMENT:
            if item.last_return is None:
                raise ValueError("type-contains choice segment return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.CONTAINS_LOOP,
                    bindings=(*frame.bindings, *added),
                ))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.CONTAINS_LOOP))

        if (isinstance(raw_obs, CanonicalTokenChoice)
                and item.last_return is None
                and frame.phase not in (TypeDeclPhase.BODY_LOOP, TypeDeclPhase.CONTAINS_LOOP)
                and not (frame.phase is TypeDeclPhase.RETURN
                         and item.last_token is not None
                         and item.last_token.kind is TokenKind.EOL)):
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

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
            if frame.stop_at_return_depth >= 0:
                if (isinstance(raw_obs, CanonicalTokenChoice)
                        and frame.choice_path_depth >= 0
                        and len(item.source_paths[0]) <= frame.choice_path_depth
                        and not frame.members):
                    return ReadTokenEffect(consume=False)
                if (_cursor_return_depth(item.cursor) <= frame.stop_at_return_depth
                        or obs is None or obs.kind is TokenKind.EOF
                        or (obs.kind is TokenKind.KEYWORD
                            and obs.value.upper() in ("ENDTYPE", "ENDSTRUCTURE", "END", "CONTAINS"))):
                    return ReturnValueEffect(StatementProductionResult(
                        StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(frame.members)))
                if isinstance(raw_obs, CanonicalTokenChoice):
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.TYPE_BODY_SEGMENT)
                    seg_child = TypeDeclFrame(
                        ident, TypeDeclPhase.BODY_LOOP,
                        stop_at_return_depth=_cursor_return_depth(item.cursor),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        seg_child, ident.return_port,
                        frame.evolve(phase=TypeDeclPhase.AFTER_BODY_SEGMENT))
            elif isinstance(raw_obs, CanonicalTokenChoice):
                if not frame.is_structure:
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.TYPE_BODY_SEGMENT)
                    seg_child = TypeDeclFrame(
                        ident, TypeDeclPhase.BODY_LOOP,
                        stop_at_return_depth=_cursor_return_depth(item.cursor),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        seg_child, ident.return_port,
                        frame.evolve(phase=TypeDeclPhase.AFTER_BODY_SEGMENT))
                return ReadTokenEffect(consume=False)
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
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "SEQUENCE":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE, is_sequence=True))
            if obs.kind in (TokenKind.OMP_DIRECTIVE, TokenKind.CPP_DIRECTIVE):
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "TYPE", "CLASS", "PROCEDURE", "RECORD"):
                    return ContinueProductionEffect(frame.evolve(
                        phase=TypeDeclPhase.MEMBER_TYPE,
                        cur_var_type=("DOUBLE PRECISION" if wu == "DOUBLE" else wu),
                        cur_kind=0, cur_kind_name="", cur_char_len=0, cur_length_name="",
                        cur_length_expr=None, cur_attrs=(), cur_var_name="",
                        cur_dims=(), cur_attr_dims=(), cur_init=None, cur_nopass=False, cur_pass_arg="",
                        has_double_colon=False, cur_kind_selector=None, cur_length_selector=None,
                        dim_for_attr=False,
                    ))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.SKIP_LINE))

        if frame.phase is TypeDeclPhase.SKIP_LINE:
            if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                return ReadTokenEffect(consume=True)
            next_p = TypeDeclPhase.CONTAINS_LOOP if frame.in_contains else TypeDeclPhase.BODY_LOOP
            return ContinueProductionEffect(frame.evolve(phase=next_p))

        if frame.phase is TypeDeclPhase.MEMBER_TYPE:
            _mlast_kw = (
                item.last_token.value.upper()
                if item.last_token is not None and item.last_token.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                else ""
            )
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                _mobs_u = obs.value.upper()
                if frame.cur_var_type == "DOUBLE PRECISION" and _mobs_u == "COMPLEX" and _mlast_kw == "DOUBLE":
                    return ContinueProductionEffect(frame.evolve(cur_var_type="DOUBLE COMPLEX"))
                if (
                    (_mobs_u == frame.cur_var_type
                     and _mobs_u in ("INTEGER", "REAL", "COMPLEX", "LOGICAL", "CHARACTER",
                                     "TYPE", "CLASS", "PROCEDURE", "RECORD")
                     and _mlast_kw != _mobs_u)
                    or (frame.cur_var_type == "DOUBLE PRECISION"
                        and _mobs_u in ("DOUBLE", "PRECISION")
                        and _mlast_kw != _mobs_u)
                    or (frame.cur_var_type == "DOUBLE COMPLEX"
                        and _mobs_u in ("DOUBLE", "COMPLEX")
                        and _mlast_kw != _mobs_u)
                ):
                    return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                if frame.cur_var_type == "CHARACTER":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_CHARACTER_LENGTH, CallSiteID.TYPE_MEMBER_LEN, obs)
                    return CallProductionEffect(
                        CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                        ident.return_port, frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/" and frame.cur_var_type == "RECORD":
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_WAIT_DERIVED))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.cur_var_type in ("TYPE", "CLASS", "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_WAIT_DERIVED))
                if frame.cur_var_type == "CHARACTER":
                    ident = machine.child_identity(
                        item, ProductionID.PARSE_CHARACTER_LENGTH, CallSiteID.TYPE_MEMBER_LEN, obs)
                    return CallProductionEffect(
                        CharacterLengthFrame(ident, CharacterLengthPhase.ENTER),
                        ident.return_port, frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
                ident = machine.child_identity(
                    item, ProductionID.PARSE_TYPE_KIND, CallSiteID.TYPE_MEMBER_KIND, obs)
                child = TypeKindFrame(ident, TypeKindPhase.ENTER, frame.cur_var_type)
                return CallProductionEffect(
                    child, ident.return_port, frame.evolve(phase=TypeDeclPhase.MEMBER_KIND))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS))

        if frame.phase is TypeDeclPhase.MEMBER_KIND:
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.SELECTOR_VALUE:
                sel = cast(SelectorProductionResult, item.last_return.value)
                if sel.selector is SelectorResultKind.CHARACTER_LENGTH:
                    return ContinueProductionEffect(frame.evolve(
                        phase=TypeDeclPhase.MEMBER_ATTRS, cur_length_selector=sel))
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.MEMBER_ATTRS, cur_kind_selector=sel))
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
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "/":
                if frame.cur_var_type == "RECORD":
                    return ReadTokenEffect(consume=True)
                _, after_slash = item.cursor.advance()
                return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_ATTRS), cursor=after_slash)
            if obs is not None and obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if frame.cur_var_type in ("TYPE", "CLASS", "PROCEDURE", "RECORD"):
                    new_vt = f"TYPE({obs.value})" if frame.cur_var_type in ("TYPE", "CLASS", "RECORD") else f"PROCEDURE({obs.value})"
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
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_DIM, dim_for_attr=True))
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_VAR_LIST))

        if frame.phase is TypeDeclPhase.MEMBER_VAR_LIST:
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if not frame.cur_var_name and just_consumed and consumed is not None and consumed.kind in (
                    TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                return ContinueProductionEffect(frame.evolve(cur_var_name=consumed.value))
            if not frame.cur_var_name and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":", ",", ")"):
                return ReadTokenEffect(consume=True)
            if frame.cur_var_name:
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_STAR_LEN))
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_DIM))
                if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"):
                    return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.MEMBER_INIT))
                eff_dims = _dim_2d_syntax(frame.cur_dims or frame.cur_attr_dims)
                mfields: list[SyntaxField] = [
                    SyntaxField("name", SyntaxScalar(frame.cur_var_name)),
                    SyntaxField("var_type", SyntaxScalar(frame.cur_var_type)),
                    SyntaxField("kind", SyntaxScalar(frame.cur_kind)),
                    SyntaxField("kind_name", SyntaxScalar(frame.cur_kind_name)),
                    SyntaxField("char_len", SyntaxScalar(frame.cur_char_len)),
                    SyntaxField("length_name", SyntaxScalar(frame.cur_length_name)),
                    SyntaxField("length_inquiry", SyntaxScalar(False)),
                    SyntaxField("length_expr", SyntaxAbsent() if frame.cur_length_expr is None else frame.cur_length_expr),
                    SyntaxField("dimension", eff_dims),
                    SyntaxField("initial_value", SyntaxAbsent() if frame.cur_init is None else frame.cur_init),
                    SyntaxField("is_pointer", SyntaxScalar("POINTER" in frame.cur_attrs)),
                    SyntaxField("is_allocatable", SyntaxScalar("ALLOCATABLE" in frame.cur_attrs)),
                    SyntaxField("is_polymorphic", SyntaxScalar("POLYMORPHIC" in frame.cur_attrs)),
                    SyntaxField("nopass", SyntaxScalar(frame.cur_nopass)),
                    SyntaxField("pass_arg", SyntaxScalar(frame.cur_pass_arg)),
                ]
                if frame.cur_kind_selector is not None:
                    mfields.append(SyntaxField("kind_selector", frame.cur_kind_selector))
                if frame.cur_length_selector is not None:
                    mfields.append(SyntaxField("length_selector", frame.cur_length_selector))
                mnode = _node(SourceSyntaxClass.TYPEMEMBER, tuple(mfields))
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
            dest_key = "cur_attr_dims" if frame.dim_for_attr else "cur_dims"
            dest_seq = frame.cur_attr_dims if frame.dim_for_attr else frame.cur_dims
            if item.last_return is not None and item.last_return.return_port is ReturnPortID.EXPRESSION_PRIMARY:
                dim_e = cast(SyntaxBuildValue, item.last_return.value)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ":":
                    return ContinueProductionEffect(frame.evolve(dim_low=dim_e, in_dim_range=True))
                if frame.in_dim_range:
                    lo_val = frame.dim_low if frame.dim_low is not None else SyntaxScalar(1)
                    pair = SyntaxSequence((lo_val, dim_e))
                    return ContinueProductionEffect(frame.evolve(**{
                        dest_key: (*dest_seq, pair), "dim_low": None, "in_dim_range": False}))
                if not dest_seq or dest_seq[-1] is not dim_e:
                    return ContinueProductionEffect(frame.evolve(**{dest_key: (*dest_seq, dim_e)}))
            consumed = item.last_token
            just_consumed = consumed is not None and consumed != obs
            if (just_consumed and consumed is not None and not frame.in_dim_range
                    and consumed.value in (":", "*")
                    and consumed.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR)):
                return ContinueProductionEffect(frame.evolve(**{
                    dest_key: (*dest_seq, SyntaxSequence((SyntaxScalar(consumed.value),)))}))
            if (obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", ")")
                    and frame.in_dim_range):
                half = (SyntaxSequence((frame.dim_low, SyntaxScalar(":")))
                        if frame.dim_low is not None else SyntaxSequence((SyntaxScalar(":"),)))
                return ContinueProductionEffect(frame.evolve(**{
                    dest_key: (*dest_seq, half), "dim_low": None, "in_dim_range": False}))
            if (item.last_token is not None and item.last_token.kind is TokenKind.DELIMITER
                    and item.last_token.value == ")"):
                next_p = TypeDeclPhase.MEMBER_VAR_LIST if not frame.dim_for_attr else TypeDeclPhase.MEMBER_ATTRS
                return ContinueProductionEffect(frame.evolve(phase=next_p, dim_for_attr=False))
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("(", ",", ":", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value == "*":
                return ReadTokenEffect(consume=True)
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
            if frame.stop_at_return_depth >= 0:
                if (isinstance(raw_obs, CanonicalTokenChoice)
                        and frame.choice_path_depth >= 0
                        and len(item.source_paths[0]) <= frame.choice_path_depth
                        and not frame.bindings and not frame.final_entries):
                    return ReadTokenEffect(consume=False)
                if (_cursor_return_depth(item.cursor) <= frame.stop_at_return_depth
                        or obs is None or obs.kind is TokenKind.EOF
                        or (obs.kind is TokenKind.KEYWORD
                            and obs.value.upper() in ("ENDTYPE", "END"))):
                    final_nodes = tuple(
                        _node(
                            SourceSyntaxClass.TYPEBOUNDPROCEDURE,
                            (
                                SyntaxField("name", SyntaxScalar("")),
                                SyntaxField("target", SyntaxScalar(fn)),
                                SyntaxField("nopass", SyntaxScalar(False)),
                                SyntaxField("pass_arg", SyntaxScalar("")),
                                SyntaxField("generics", SyntaxSequence(())),
                                SyntaxField("deferred", SyntaxScalar(False)),
                                SyntaxField("non_overridable", SyntaxScalar(False)),
                                SyntaxField("iface", SyntaxScalar("")),
                                SyntaxField("is_final", SyntaxScalar(True)),
                            ),
                            tokens=(ftok,),
                        )
                        for fn, ftok in frame.final_entries
                    )
                    return ReturnValueEffect(StatementProductionResult(
                        StatementResultKind.STATEMENT_SEGMENT,
                        SyntaxSequence((*frame.bindings, *final_nodes)),
                    ))
                if isinstance(raw_obs, CanonicalTokenChoice):
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.TYPE_CONTAINS_SEGMENT)
                    seg_child = TypeDeclFrame(
                        ident, TypeDeclPhase.CONTAINS_LOOP,
                        in_contains=True,
                        stop_at_return_depth=_cursor_return_depth(item.cursor),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        seg_child, ident.return_port,
                        frame.evolve(phase=TypeDeclPhase.AFTER_CONTAINS_SEGMENT))
            elif isinstance(raw_obs, CanonicalTokenChoice):
                if not frame.is_structure:
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_TYPE_DECL, CallSiteID.TYPE_CONTAINS_SEGMENT)
                    seg_child = TypeDeclFrame(
                        ident, TypeDeclPhase.CONTAINS_LOOP,
                        in_contains=True,
                        stop_at_return_depth=_cursor_return_depth(item.cursor),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        seg_child, ident.return_port,
                        frame.evolve(phase=TypeDeclPhase.AFTER_CONTAINS_SEGMENT))
                return ReadTokenEffect(consume=False)
            if obs is not None and obs.kind in (TokenKind.CPP_DIRECTIVE, TokenKind.OMP_DIRECTIVE):
                return ReadTokenEffect(consume=True)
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
                    if not frame.single_binding:
                        ident = machine.child_identity(
                            item, ProductionID.PARSE_TYPE_DECL, CallSiteID.TYPE_BINDING_STMT, obs)
                        bind_child = TypeDeclFrame(
                            ident,
                            TypeDeclPhase.BINDING_SPEC,
                            in_contains=True,
                            single_binding=True,
                            cur_is_generic=(wu == "GENERIC"),
                        )
                        return CallProductionEffect(
                            bind_child, ident.return_port,
                            frame.evolve(phase=TypeDeclPhase.AFTER_CONTAINS_SEGMENT))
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
                    return ContinueProductionEffect(frame.evolve(
                        finals=(*frame.finals, fn),
                        final_entries=(*frame.final_entries, (fn, SyntaxTokenValue.from_read_token(obs))),
                    ))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.CONTAINS_LOOP))

        if frame.phase is TypeDeclPhase.BINDING_SPEC:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("PROCEDURE", "GENERIC"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in (",", "(", ")"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ContinueProductionEffect(frame.evolve(
                    phase=TypeDeclPhase.BINDING_TARGET,
                    cur_pass_arg="" if frame.cur_pass_arg == "*" else frame.cur_pass_arg,
                ))
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                wu = obs.value.upper()
                if wu in ("PUBLIC", "PRIVATE"):
                    return ReadTokenEffect(consume=True)
                if wu == "PASS" and not frame.cur_pass_arg:
                    return ContinueProductionEffect(frame.evolve(cur_pass_arg="*"))
                if wu == "NOPASS" and not frame.cur_nopass:
                    return ContinueProductionEffect(frame.evolve(cur_nopass=True))
                if wu == "DEFERRED" and not frame.cur_deferred:
                    return ContinueProductionEffect(frame.evolve(cur_deferred=True))
                if wu == "NON_OVERRIDABLE" and not frame.cur_non_overridable:
                    return ContinueProductionEffect(frame.evolve(cur_non_overridable=True))
                if item.last_token is not None and item.last_token.value == "(":
                    if frame.cur_pass_arg == "*":
                        return ContinueProductionEffect(frame.evolve(cur_pass_arg=obs.value.lower()))
                    if not frame.cur_iface and not frame.cur_pass_arg:
                        return ContinueProductionEffect(frame.evolve(cur_iface=obs.value.lower()))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=TypeDeclPhase.BINDING_TARGET))

        if frame.phase is TypeDeclPhase.BINDING_TARGET:
            if frame.cur_is_generic and "(" in frame.cur_bind_name and not frame.cur_bind_name.endswith(")"):
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                    return ReadTokenEffect(consume=True)
                if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                    return ContinueProductionEffect(frame.evolve(cur_bind_name=frame.cur_bind_name + ")"))
                if obs is not None and obs.kind not in (TokenKind.EOL, TokenKind.EOF):
                    if frame.cur_bind_name.endswith("("):
                        return ContinueProductionEffect(frame.evolve(
                            cur_bind_name=frame.cur_bind_name + obs.value.lower()))
                    return ReadTokenEffect(consume=True)
            if frame.cur_is_generic and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == "(":
                if frame.cur_bind_name in ("assignment", "operator"):
                    return ContinueProductionEffect(frame.evolve(cur_bind_name=frame.cur_bind_name + "("))
                return ReadTokenEffect(consume=True)
            if frame.cur_is_generic and obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ")":
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value in ("::", ":"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.OPERATOR and obs.value in ("=", ">"):
                return ReadTokenEffect(consume=True)
            if obs is not None and obs.kind is TokenKind.DELIMITER and obs.value == ",":
                if not frame.cur_is_generic and frame.cur_bind_name:
                    bnode = _node(
                        SourceSyntaxClass.TYPEBOUNDPROCEDURE,
                        (
                            SyntaxField("name", SyntaxScalar(frame.cur_bind_name)),
                            SyntaxField("target", SyntaxScalar(frame.cur_bind_target or frame.cur_bind_name)),
                            SyntaxField("nopass", SyntaxScalar(frame.cur_nopass)),
                            SyntaxField("pass_arg", SyntaxScalar(frame.cur_pass_arg)),
                            SyntaxField("generics", SyntaxSequence(())),
                            SyntaxField("deferred", SyntaxScalar(frame.cur_deferred)),
                            SyntaxField("non_overridable", SyntaxScalar(frame.cur_non_overridable)),
                            SyntaxField("iface", SyntaxScalar(frame.cur_iface)),
                        ),
                    )
                    return ContinueProductionEffect(frame.evolve(
                        bindings=(*frame.bindings, bnode),
                        cur_bind_name="",
                        cur_bind_target="",
                    ))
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
            if frame.single_binding:
                return ReturnValueEffect(StatementProductionResult(
                    StatementResultKind.STATEMENT_SEGMENT,
                    SyntaxSequence((*frame.bindings, bnode)),
                ))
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
        raw_obs = item.cursor.peek()
        if frame.phase is InterfacePhase.AFTER_BODY_SEGMENT:
            if item.last_return is None:
                raise ValueError("interface-body choice segment return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind in (StatementResultKind.ONE_STATEMENT, StatementResultKind.STATEMENT_SEGMENT):
                added = (
                    res.value.items
                    if res.kind is StatementResultKind.STATEMENT_SEGMENT
                    and type(res.value) is SyntaxSequence
                    else (res.value,)
                )
                return ContinueProductionEffect(frame.evolve(
                    phase=InterfacePhase.BODY_LOOP,
                    nested=(*frame.nested, *added),
                ))
            return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.BODY_LOOP))

        if frame.phase is InterfacePhase.AFTER_UNIT:
            if item.last_return is None:
                raise ValueError("INTERFACE unit return missing")
            res = cast(StatementProductionResult, item.last_return.value)
            if res.kind is StatementResultKind.ONE_STATEMENT:
                uval = res.value
                if type(uval) is SyntaxNode and uval.syntax_class is SourceSyntaxClass.INTERFACEBLOCK:
                    return ContinueProductionEffect(frame.evolve(
                        phase=InterfacePhase.BODY_LOOP,
                        nested=(*frame.nested, uval),
                    ))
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

        if (isinstance(raw_obs, CanonicalTokenChoice)
                and item.last_return is None
                and frame.phase is not InterfacePhase.BODY_LOOP
                and not (frame.phase is InterfacePhase.RETURN
                         and _is_stmt_sep(item.last_token))):
            return ReadTokenEffect(consume=False)
        obs = None if isinstance(raw_obs, CanonicalTokenChoice) else raw_obs

        if frame.phase is InterfacePhase.ENTER:
            if obs is not None and obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() in ("ABSTRACT", "INTERFACE"):
                if frame.first_token is None:
                    return ContinueProductionEffect(frame.evolve(
                        first_token=SyntaxTokenValue.from_read_token(obs)))
                return ReadTokenEffect(consume=True)
            return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.HEADER))

        if frame.phase is InterfacePhase.HEADER:
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError("unexpected EOF in INTERFACE header")
            if _is_stmt_sep(obs):
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.BODY_LOOP))
            if not frame.header_kind and obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("OPERATOR", "ASSIGNMENT"):
                return ContinueProductionEffect(frame.evolve(header_kind=obs.value.upper()))
            if frame.header_kind and obs.kind in (TokenKind.OPERATOR, TokenKind.DELIMITER, TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                if obs.kind is TokenKind.KEYWORD and obs.value.upper() == frame.header_kind:
                    return ReadTokenEffect(consume=True)
                if obs.kind is TokenKind.DELIMITER and obs.value in ("(", ")"):
                    return ReadTokenEffect(consume=True)
                if frame.header_kind == "ASSIGNMENT":
                    gname = f"assignment({obs.value.lower()})"
                else:
                    from alforce.lexer.lexer import operator_name
                    gname = operator_name(obs.value)
                return ContinueProductionEffect(frame.evolve(name=gname, header_kind=""))
            if obs.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not frame.name:
                return ContinueProductionEffect(frame.evolve(name=obs.value))
            return ReadTokenEffect(consume=True)

        if frame.phase is InterfacePhase.BODY_LOOP:
            if frame.stop_at_return_depth >= 0:
                if (isinstance(raw_obs, CanonicalTokenChoice)
                        and frame.choice_path_depth >= 0
                        and len(item.source_paths[0]) <= frame.choice_path_depth
                        and not (frame.procedures or frame.module_procedures or frame.proc_bodies or frame.nested)):
                    return ReadTokenEffect(consume=False)
                if (_cursor_return_depth(item.cursor) <= frame.stop_at_return_depth
                        or obs is None or obs.kind is TokenKind.EOF
                        or (obs.kind is TokenKind.KEYWORD
                            and obs.value.upper() in ("ENDINTERFACE", "END"))):
                    seg_items = (
                        (_build_interface_node(frame),)
                        if (frame.procedures or frame.module_procedures or frame.proc_bodies or frame.nested)
                        else ()
                    )
                    return ReturnValueEffect(StatementProductionResult(
                        StatementResultKind.STATEMENT_SEGMENT, SyntaxSequence(seg_items)))
                if isinstance(raw_obs, CanonicalTokenChoice):
                    ident = machine.child_identity_at_cursor(
                        item, ProductionID.PARSE_INTERFACE, CallSiteID.INTERFACE_BODY_SEGMENT)
                    seg_child = InterfaceFrame(
                        ident, InterfacePhase.BODY_LOOP,
                        name=frame.name,
                        is_abstract=frame.is_abstract,
                        stop_at_return_depth=_cursor_return_depth(item.cursor),
                        choice_path_depth=len(item.source_paths[0]),
                    )
                    return CallProductionEffect(
                        seg_child, ident.return_port,
                        frame.evolve(phase=InterfacePhase.AFTER_BODY_SEGMENT))
            elif isinstance(raw_obs, CanonicalTokenChoice):
                ident = machine.child_identity_at_cursor(
                    item, ProductionID.PARSE_INTERFACE, CallSiteID.INTERFACE_BODY_SEGMENT)
                seg_child = InterfaceFrame(
                    ident, InterfacePhase.BODY_LOOP,
                    name=frame.name,
                    is_abstract=frame.is_abstract,
                    stop_at_return_depth=_cursor_return_depth(item.cursor),
                    choice_path_depth=len(item.source_paths[0]),
                )
                return CallProductionEffect(
                    seg_child, ident.return_port,
                    frame.evolve(phase=InterfacePhase.AFTER_BODY_SEGMENT))
            if _is_stmt_sep(obs):
                return ReadTokenEffect(consume=True)
            if obs is None or obs.kind is TokenKind.EOF:
                raise ValueError(f"unclosed INTERFACE {frame.name} at EOF")
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("ENDINTERFACE", "END"):
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.RETURN))
            if frame.first_token is None:
                return ContinueProductionEffect(frame.evolve(
                    first_token=SyntaxTokenValue.from_read_token(obs)))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() == "MODULE":
                _, nxt_c = item.cursor.advance()
                nxt_t = nxt_c.peek()
                if (nxt_t is not None and not isinstance(nxt_t, CanonicalTokenChoice)
                        and nxt_t.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)
                        and nxt_t.value.upper() == "PROCEDURE"):
                    return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.MOD_PROC_LIST))
            if obs.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and obs.value.upper() == "PROCEDURE":
                return ContinueProductionEffect(frame.evolve(phase=InterfacePhase.MOD_PROC_LIST))
            if obs.kind is TokenKind.KEYWORD and obs.value.upper() in ("INTERFACE", "ABSTRACT"):
                ident = machine.child_identity(
                    item, ProductionID.PARSE_INTERFACE, CallSiteID.INTERFACE_UNIT, obs)
                child_if = InterfaceFrame(
                    ident, InterfacePhase.ENTER, is_abstract=(obs.value.upper() == "ABSTRACT"))
                return CallProductionEffect(
                    child_if, ident.return_port, frame.evolve(phase=InterfacePhase.AFTER_UNIT))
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

        if frame.phase is InterfacePhase.RETURN:
            eol_done = _is_stmt_sep(item.last_token)
            if not eol_done and obs is not None and obs.kind is not TokenKind.EOF:
                return ReadTokenEffect(consume=True)
            return _stmt_result(_build_interface_node(frame))

        raise NotImplementedError(f"interface phase {frame.phase.value}")


def _eval_enum_int(val: SyntaxBuildValue, default_next: int) -> int:
    if type(val) is SyntaxNode:
        fmap = {f.key: f.value for f in val.fields}
        if val.syntax_class is SourceSyntaxClass.LITERAL:
            lv = fmap.get("value")
            if isinstance(lv, SyntaxScalar) and isinstance(lv.value, (int, str)):
                try:
                    return int(lv.value) + 1
                except ValueError:
                    pass
        elif val.syntax_class is SourceSyntaxClass.UNARYOP:
            op = fmap.get("op")
            operand = fmap.get("operand")
            if isinstance(op, SyntaxScalar) and op.value == "-" and operand is not None:
                inner = _eval_enum_int(cast(SyntaxBuildValue, operand), 0) - 1
                return (-inner) + 1
    return default_next + 1


def _expand_data_repeat(count_val: SyntaxBuildValue, value: SyntaxBuildValue) -> tuple[SyntaxBuildValue, ...]:
    if type(count_val) is SyntaxNode:
        fmap = {f.key: f.value for f in count_val.fields}
        if count_val.syntax_class is SourceSyntaxClass.LITERAL:
            lv = fmap.get("value")
            if isinstance(lv, SyntaxScalar):
                try:
                    return (value,) * int(lv.value)
                except (TypeError, ValueError):
                    pass
        elif count_val.syntax_class is SourceSyntaxClass.IDENTIFIER:
            nm = fmap.get("name")
            name_str = (
                nm.token.value if isinstance(nm, SyntaxNameSyntax)
                else (str(nm.value) if isinstance(nm, SyntaxScalar) else "")
            )
            if name_str:
                return (_node(SourceSyntaxClass.DATAREPEATCOUNT, (
                    SyntaxField("count_name", SyntaxScalar(name_str)),
                    SyntaxField("value", value),
                )),)
    return (value,)


def _data_target_node(ev: SyntaxBuildValue) -> SyntaxBuildValue:
    if type(ev) is SyntaxNode and ev.syntax_class is SourceSyntaxClass.FUNCTIONCALL:
        fmap = {f.key: f.value for f in ev.fields}
        name_val = fmap.get("name", SyntaxAbsent())
        args_val = fmap.get("args", SyntaxSequence(()))
        if type(args_val) is SyntaxActualArgumentSequence:
            indices: SyntaxBuildValue = SyntaxSequence(tuple(a.expression for a in args_val.items))
        else:
            indices = cast(SyntaxBuildValue, args_val)
        return SyntaxNode(
            SourceSyntaxClass.ARRAYREF,
            (SyntaxField("name", name_val), SyntaxField("indices", indices)),
            ev.source_tokens,
            ev.projection_source_file,
        )
    return ev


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


def _decl_result(frame: DeclarationFrame, *, cursor: BranchCursor | None = None) -> ProductionEffect:
    node = _build_decl_node(frame)
    if frame.extra_decls:
        return ReturnValueEffect(StatementProductionResult(
            StatementResultKind.STATEMENT_SEGMENT,
            SyntaxSequence((*frame.extra_decls, node)),
        ), cursor=cursor)
    return _stmt_result(node, cursor=cursor)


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
        SyntaxField("dimension", _dim_2d_syntax(frame.decl_dims)),
    ]
    if frame.kind_selector is not None:
        fields.append(SyntaxField("kind_selector", frame.kind_selector))
    if frame.length_selector is not None:
        fields.append(SyntaxField("length_selector", frame.length_selector))
    return _node_stmt(SourceSyntaxClass.DECLARATION, tuple(fields), label=frame.stmt_label)


def _syntax_fields_map(node: SyntaxNode) -> dict[str, SyntaxBuildValue]:
    return {f.key: cast(SyntaxBuildValue, f.value) for f in node.fields}


def _collect_interface_specs(
    body: tuple[SyntaxBuildValue, ...],
) -> dict[str, tuple[SyntaxNode, SyntaxNode]]:
    """Map lowercase procedure name -> (interface_block, proc_unit_node)."""
    found: dict[str, tuple[SyntaxNode, SyntaxNode]] = {}
    for stmt in body:
        if type(stmt) is SyntaxNode and stmt.syntax_class is SourceSyntaxClass.INTERFACEBLOCK:
            fmap = _syntax_fields_map(stmt)
            pb = fmap.get("proc_bodies")
            if isinstance(pb, SyntaxSequence):
                for pnode in pb.items:
                    if type(pnode) is SyntaxNode:
                        pf = _syntax_fields_map(pnode)
                        nm = pf.get("name")
                        if isinstance(nm, SyntaxScalar) and isinstance(nm.value, str):
                            found[nm.value.lower()] = (stmt, pnode)
    return found


def _adopt_implied_type_blocks(
    units: tuple[SyntaxBuildValue, ...],
) -> tuple[SyntaxBuildValue, ...]:
    """Adopt file-scope TypeDeclarations into an implied Program when no explicit unit precedes/owns them."""
    has_only_types_or_implied = all(
        type(u) is SyntaxNode and (
            u.syntax_class is SourceSyntaxClass.TYPEDECLARATION
            or (u.syntax_class is SourceSyntaxClass.PROGRAM
                and not any(f.key == "line" for f in u.fields))
        )
        for u in units
    )
    if not has_only_types_or_implied or not any(
            type(u) is SyntaxNode and u.syntax_class is SourceSyntaxClass.TYPEDECLARATION
            for u in units):
        return units
    type_decls = [
        u for u in units
        if type(u) is SyntaxNode and u.syntax_class is SourceSyntaxClass.TYPEDECLARATION
    ]
    progs = [
        u for u in units
        if type(u) is SyntaxNode and u.syntax_class is SourceSyntaxClass.PROGRAM
    ]
    if not progs:
        return (_node_stmt(
            SourceSyntaxClass.PROGRAM,
            (SyntaxField("name", SyntaxScalar("main")),
             SyntaxField("body", SyntaxSequence(tuple(type_decls)))),
        ),)
    first_prog = progs[0]
    new_fields = tuple(
        SyntaxField("body", SyntaxSequence((*type_decls, *f.value.items)))
        if f.key == "body" and type(f.value) is SyntaxSequence
        else f
        for f in first_prog.fields
    )
    merged = SyntaxNode(
        first_prog.syntax_class, new_fields,
        first_prog.source_tokens, first_prog.projection_source_file,
    )
    return (merged, *progs[1:])


def _resolve_submodule_file_units(
    units: tuple[SyntaxBuildValue, ...],
) -> tuple[SyntaxBuildValue, ...]:
    """Resolve SUBMODULE MODULE PROCEDURE bodies against earlier MODULE/SUBMODULE units in the file."""
    units = _adopt_implied_type_blocks(units)
    unit_by_name: dict[str, SyntaxNode] = {}
    iface_by_module: dict[str, dict[str, tuple[SyntaxNode, SyntaxNode]]] = {}
    for u in units:
        if type(u) is SyntaxNode and u.syntax_class in (
                SourceSyntaxClass.MODULE, SourceSyntaxClass.SUBMODULE):
            uf = _syntax_fields_map(u)
            nm = uf.get("name")
            body = uf.get("body")
            if isinstance(nm, SyntaxScalar) and isinstance(nm.value, str) and isinstance(body, SyntaxSequence):
                key = nm.value.lower()
                unit_by_name[key] = u
                iface_by_module[key] = _collect_interface_specs(body.items)
    out: list[SyntaxBuildValue] = []
    for u in units:
        if type(u) is SyntaxNode and u.syntax_class is SourceSyntaxClass.SUBMODULE:
            uf = _syntax_fields_map(u)
            anc = uf.get("ancestor_module")
            par = uf.get("parent_submodule")
            anc_body: list[SyntaxBuildValue] = []
            for key_val in (par, anc):
                if isinstance(key_val, SyntaxScalar) and isinstance(key_val.value, str) and key_val.value:
                    mod_node = unit_by_name.get(key_val.value.lower())
                    if mod_node is not None:
                        mb = _syntax_fields_map(mod_node).get("body")
                        if isinstance(mb, SyntaxSequence):
                            anc_body.extend(mb.items)
            if anc_body:
                cont = uf.get("contains")
                cont_items = cont.items if isinstance(cont, SyntaxSequence) else ()
                resolved = _resolve_module_procedures(cont_items, tuple(anc_body))
                new_fields = tuple(
                    SyntaxField("contains", SyntaxSequence(resolved)) if f.key == "contains" else f
                    for f in u.fields
                )
                out.append(SyntaxNode(u.syntax_class, new_fields, u.source_tokens, u.projection_source_file))
                continue
        out.append(u)
    return tuple(out)


def _resolve_module_procedures(
    contains: tuple[SyntaxBuildValue, ...],
    body: tuple[SyntaxBuildValue, ...],
) -> tuple[SyntaxBuildValue, ...]:
    if not contains:
        return contains
    ifaces = _collect_interface_specs(body)
    if not ifaces:
        return contains
    out: list[SyntaxBuildValue] = []
    for item in contains:
        if type(item) is SyntaxNode:
            fmap = _syntax_fields_map(item)
            if fmap.get("is_module_proc") == SyntaxScalar(True):
                nm = fmap.get("name")
                low = nm.value.lower() if isinstance(nm, SyntaxScalar) and isinstance(nm.value, str) else ""
                match = ifaces.get(low)
                if match is not None:
                    _iface, spec_unit = match
                    sf = _syntax_fields_map(spec_unit)
                    spec_body = sf.get("body")
                    injected_decls = tuple(
                        d for d in (spec_body.items if isinstance(spec_body, SyntaxSequence) else ())
                        if type(d) is SyntaxNode and d.syntax_class is SourceSyntaxClass.DECLARATION
                    )
                    cur_body = fmap.get("body")
                    cur_items = cur_body.items if isinstance(cur_body, SyntaxSequence) else ()
                    merged_body = SyntaxSequence((*injected_decls, *cur_items))
                    cls = spec_unit.syntax_class
                    fields_list: list[SyntaxField] = [
                        SyntaxField("name", fmap["name"]),
                        SyntaxField("params", sf.get("params", SyntaxSequence(()))),
                        SyntaxField("body", merged_body),
                        SyntaxField("contains", fmap.get("contains", SyntaxSequence(()))),
                    ]
                    if cls is SourceSyntaxClass.FUNCTION:
                        for k in ("return_type", "return_kind", "result_name",
                                  "return_kind_selector", "return_length_selector",
                                  "is_elemental", "is_pure", "is_bind_c", "bind_c_name",
                                  "bind_c_name_expr"):
                            if k in sf:
                                fields_list.append(SyntaxField(k, sf[k]))
                    else:
                        for k in ("alternate_returns", "is_elemental", "is_pure",
                                  "is_bind_c", "bind_c_name", "bind_c_name_expr"):
                            if k in sf:
                                fields_list.append(SyntaxField(k, sf[k]))
                    for loc_k in ("label", "line", "col"):
                        if loc_k in fmap:
                            fields_list.append(SyntaxField(loc_k, fmap[loc_k]))
                    out.append(SyntaxNode(cls, tuple(fields_list), item.source_tokens, item.projection_source_file))
                    continue
        out.append(item)
    return tuple(out)


def _dim_2d_syntax(dim_items: tuple[SyntaxBuildValue, ...]) -> SyntaxSequence:
    rows: list[SyntaxBuildValue] = []
    for d in dim_items:
        if type(d) is SyntaxSequence:
            rows.append(d)
        else:
            rows.append(SyntaxSequence((d,)))
    return SyntaxSequence(tuple(rows))


def _build_interface_node(frame: InterfaceFrame) -> SyntaxNode:
    proc_params: list[tuple[str, SyntaxBuildValue]] = []
    proc_param_types: list[tuple[str, SyntaxBuildValue]] = []
    proc_param_ranks: list[tuple[str, SyntaxBuildValue]] = []
    proc_param_lengths: list[tuple[str, SyntaxBuildValue]] = []
    proc_param_dims: list[tuple[str, SyntaxBuildValue]] = []
    proc_return_types: list[tuple[str, SyntaxBuildValue]] = []
    proc_result_names: list[tuple[str, SyntaxBuildValue]] = []
    bind_c_names: list[tuple[str, SyntaxBuildValue]] = []
    bind_c_name_exprs: list[tuple[str, SyntaxBuildValue]] = []
    uses_list: list[str] = []

    for pnode in frame.proc_bodies:
        if type(pnode) is not SyntaxNode:
            continue
        pf = _syntax_fields_map(pnode)
        nm_val = pf.get("name")
        if not (isinstance(nm_val, SyntaxScalar) and isinstance(nm_val.value, str) and nm_val.value):
            continue
        pname = nm_val.value.lower()
        params_seq = pf.get("params")
        dummy_names = [
            p.value.lower()
            for p in (params_seq.items if isinstance(params_seq, SyntaxSequence) else ())
            if isinstance(p, SyntaxScalar) and isinstance(p.value, str)
        ]
        if pnode.syntax_class is SourceSyntaxClass.FUNCTION:
            rt = pf.get("return_type")
            if isinstance(rt, SyntaxScalar) and isinstance(rt.value, str) and rt.value:
                proc_return_types.append((pname, rt))
            rn = pf.get("result_name")
            if isinstance(rn, SyntaxScalar) and isinstance(rn.value, str) and rn.value:
                proc_result_names.append((pname, SyntaxScalar(rn.value.lower())))

        bc = pf.get("is_bind_c")
        bcn = pf.get("bind_c_name")
        bexpr = pf.get("bind_c_name_expr")
        if bc == SyntaxScalar(True):
            bind_c_names.append((pname, bcn if isinstance(bcn, SyntaxScalar) else SyntaxScalar("")))
        if isinstance(bexpr, SyntaxNode):
            bind_c_name_exprs.append((pname, bexpr))

        ptypes: list[tuple[str, SyntaxBuildValue]] = []
        pranks: list[tuple[str, SyntaxBuildValue]] = []
        plens: list[tuple[str, SyntaxBuildValue]] = []
        pdims: list[tuple[str, SyntaxBuildValue]] = []
        pattrs: dict[str, list[str]] = {}
        pbody = pf.get("body")
        for stmt in (pbody.items if isinstance(pbody, SyntaxSequence) else ()):
            if type(stmt) is not SyntaxNode:
                continue
            if stmt.syntax_class is SourceSyntaxClass.USESTMT:
                uf = _syntax_fields_map(stmt)
                mn = uf.get("module_name")
                if isinstance(mn, SyntaxScalar) and isinstance(mn.value, str) and mn.value:
                    uses_list.append(mn.value)
                continue
            if stmt.syntax_class is not SourceSyntaxClass.DECLARATION:
                continue
            df = _syntax_fields_map(stmt)
            vt = df.get("var_type")
            vt_str = vt.value if isinstance(vt, SyntaxScalar) and isinstance(vt.value, str) else ""
            attrs_seq = df.get("attributes")
            attr_strs = [
                a.value for a in (attrs_seq.items if isinstance(attrs_seq, SyntaxSequence) else ())
                if isinstance(a, SyntaxScalar) and isinstance(a.value, str)
            ]
            decl_dim = df.get("dimension")
            decl_dim_items = decl_dim.items if isinstance(decl_dim, SyntaxSequence) else ()
            vars_seq = df.get("variables")
            for vnode in (vars_seq.items if isinstance(vars_seq, SyntaxSequence) else ()):
                if type(vnode) is not SyntaxNode:
                    continue
                vf = _syntax_fields_map(vnode)
                vn = vf.get("name")
                if not (isinstance(vn, SyntaxScalar) and isinstance(vn.value, str)):
                    continue
                dname = vn.value.lower()
                if vt_str:
                    ptypes.append((dname, SyntaxScalar(vt_str)))
                pattrs.setdefault(dname, []).extend(attr_strs)
                vdim = vf.get("dimension")
                vdim_items = vdim.items if isinstance(vdim, SyntaxSequence) else ()
                eff_dims = vdim_items or decl_dim_items
                if eff_dims:
                    pranks.append((dname, SyntaxScalar(len(eff_dims))))
                    pdims.append((dname, _dim_2d_syntax(eff_dims)))
                clen = vf.get("char_len")
                if isinstance(clen, SyntaxScalar) and isinstance(clen.value, int) and clen.value > 0:
                    plens.append((dname, clen))
        proc_params.append((pname, SyntaxSequence(tuple(
            SyntaxSequence((
                SyntaxScalar(dn),
                SyntaxSequence(tuple(SyntaxScalar(a) for a in pattrs.get(dn, ()))),
            ))
            for dn in dummy_names
        ))))
        if ptypes:
            proc_param_types.append((pname, SyntaxMapping(tuple(ptypes))))
        if pranks:
            proc_param_ranks.append((pname, SyntaxMapping(tuple(pranks))))
        if plens:
            proc_param_lengths.append((pname, SyntaxMapping(tuple(plens))))
        if pdims:
            proc_param_dims.append((pname, SyntaxMapping(tuple(pdims))))

    fields: list[SyntaxField] = [
        SyntaxField("name", SyntaxScalar(frame.name)),
        SyntaxField("is_abstract", SyntaxScalar(frame.is_abstract)),
        SyntaxField("procedures", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.procedures))),
        SyntaxField("module_procedures", SyntaxSequence(tuple(SyntaxScalar(p) for p in frame.module_procedures))),
        SyntaxField("proc_bodies", SyntaxSequence(frame.proc_bodies)),
        SyntaxField("nested", SyntaxSequence(frame.nested)),
        SyntaxField("proc_params", SyntaxMapping(tuple(proc_params))),
        SyntaxField("proc_param_types", SyntaxMapping(tuple(proc_param_types))),
        SyntaxField("proc_param_ranks", SyntaxMapping(tuple(proc_param_ranks))),
        SyntaxField("proc_param_lengths", SyntaxMapping(tuple(proc_param_lengths))),
        SyntaxField("proc_param_dims", SyntaxMapping(tuple(proc_param_dims))),
        SyntaxField("proc_return_types", SyntaxMapping(tuple(proc_return_types))),
        SyntaxField("proc_result_names", SyntaxMapping(tuple(proc_result_names))),
        SyntaxField("bind_c_names", SyntaxMapping(tuple(bind_c_names))),
        SyntaxField("bind_c_name_exprs", SyntaxMapping(tuple(bind_c_name_exprs))),
        SyntaxField("uses", SyntaxSequence(tuple(SyntaxScalar(u) for u in dict.fromkeys(uses_list)))),
    ]

    return _node(
        SourceSyntaxClass.INTERFACEBLOCK,
        (SyntaxField._fast("label", SyntaxScalar(frame.stmt_label)), *fields),
        *(cast(SyntaxBuildValue, f.value) for f in fields),
        leading_tokens=(frame.first_token,) if frame.first_token is not None else (),
    )


def _bind_c_literal_name(expr: Any) -> str:
    """Return the decoded string when *expr* is a plain CHARACTER literal, else ''."""
    if type(expr) is not SyntaxNode or expr.syntax_class is not SourceSyntaxClass.LITERAL:
        return ""
    fmap = {f.key: f.value for f in expr.fields}
    lt = fmap.get("lit_type")
    val = fmap.get("value")
    if (type(lt) is SyntaxScalar and isinstance(lt.value, str)
            and lt.value.upper() in ("CHARACTER", "STRING")
            and type(val) is SyntaxScalar and isinstance(val.value, str)):
        raw = val.value
        if len(raw) >= 2 and raw[0] in ("'", '"') and raw[-1] == raw[0]:
            return raw[1:-1].replace(raw[0] * 2, raw[0])
        return raw
    return ""


def _build_unit_node(frame: UnitFrame) -> SyntaxNode:
    loc = (
        *((SyntaxField("line", SyntaxScalar(frame.header_line)),) if frame.header_line > 0 else ()),
        *((SyntaxField("col", SyntaxScalar(frame.header_col)),) if frame.header_col > 0 else ()),
    )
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
        resolved_contains = _resolve_module_procedures(frame.contains, frame.body)
        return _node_stmt(
            SourceSyntaxClass.MODULE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(resolved_contains)),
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
    if k in ("SUBROUTINE", "MODULE_PROCEDURE"):
        extra = (
            *((SyntaxField("is_module_proc", SyntaxScalar(True)),) if frame.is_module_proc else ()),
        )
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
                *((SyntaxField("bind_c_name_expr", frame.bind_c_name_expr),)
                  if frame.bind_c_name_expr is not None else ()),
                *extra,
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
        resolved_contains = _resolve_module_procedures(frame.contains, frame.body)
        return _node_stmt(
            SourceSyntaxClass.SUBMODULE,
            (
                SyntaxField("name", SyntaxScalar(frame.name)),
                SyntaxField("ancestor_module", SyntaxScalar(frame.ancestor_module)),
                SyntaxField("parent_submodule", SyntaxScalar(frame.parent_submodule)),
                SyntaxField("body", SyntaxSequence(frame.body)),
                SyntaxField("contains", SyntaxSequence(resolved_contains)),
                *loc,
            ),
            label=frame.stmt_label,
        )
    if k == "FUNCTION":
        extra_fn: list[SyntaxField] = []
        if frame.return_kind_selector is not None:
            extra_fn.append(SyntaxField("return_kind_selector", frame.return_kind_selector))
        if frame.return_length_selector is not None:
            extra_fn.append(SyntaxField("return_length_selector", frame.return_length_selector))
        if frame.name_token is not None:
            extra_fn.append(SyntaxField("name_token", frame.name_token))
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
                *((SyntaxField("bind_c_name_expr", frame.bind_c_name_expr),)
                  if frame.bind_c_name_expr is not None else ()),
                SyntaxField("result_name", SyntaxScalar(frame.result_name)),
                *extra_fn,
                *loc,
            ),
            label=frame.stmt_label,
        )
    raise ValueError(f"unsupported unit kind {k!r}")


_UNIT_DISPATCH: dict[type[Any], Callable[[UnitKernel, ProductionMachine, MachineWorkItem, Any], ProductionEffect]] = {
    DeclarationFrame: UnitKernel._step_declaration,
    UnitFrame: UnitKernel._step_unit,
    ProgramFileFrame: UnitKernel._step_program_file,
    TypeDeclFrame: UnitKernel._step_type_decl,
    InterfaceFrame: UnitKernel._step_interface,
}
_FLAT_UNIT_DISPATCH: dict[type[Any], tuple[int, Callable[..., ProductionEffect]]] = {
    **{k: (0, v) for k, v in _EXPR_DISPATCH.items()},
    **{k: (1, v) for k, v in _STMT_DISPATCH.items()},
    **{k: (2, v) for k, v in _UNIT_DISPATCH.items()},
}

_ORIG_UNIT_STEP = UnitKernel.step
_ORIG_STMT_STEP = StatementKernel.step
_ORIG_STEP_SIMPLE_STMT = StatementKernel._step_simple_statement
_ORIG_STEP_IO_STMT = StatementKernel._step_io_stmt
_ORIG_EXPR_STEP = ExpressionKernel.step


__all__ = ["UnitKernel"]
