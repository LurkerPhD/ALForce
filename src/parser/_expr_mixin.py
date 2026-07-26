"""
Expression parsing mixin for FortranParser.

Contains Pratt-style expression parser with precedence climbing,
literal parsing, and expression list parsing.  Extracted from the
monolithic parser.py as part of P0-C2a (architecture audit).

Mixed into ``FortranParser`` via multiple inheritance.
"""

from typing import Optional, List
from src.lexer.lexer import Token, TokenKind
from src.ast_nodes import (
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    SubstringRef, ImpliedDo, ArrayConstructor, MemberAccess,
    ASTNode,
)


class _ExprMixin:
    """Expression parsing mixin — Pratt precedence climbing.

    Requires the host class to provide:
      - self.peek(), self.advance(), self.match(), self.expect()
      - self._try_parse_implied_do()
    """

    # Operator precedence (higher = tighter binding)
    # Fortran: ** > * / > + - (binary) > // > comparisons > .NOT. > .AND. > .OR. > .EQV./.NEQV.
    _PREC = {
        "**": 10,
        "*": 9, "/": 9,
        "+": 8, "-": 8,
        "//": 7,
        ".EQ.": 6, ".NE.": 6, ".LT.": 6, ".LE.": 6, ".GT.": 6, ".GE.": 6,
        "==": 6, "/=": 6, "<=": 6, ">=": 6, "<": 6, ">": 6,
        ".NOT.": 5,
        ".AND.": 4,
        ".OR.": 3,
        ".EQV.": 2, ".NEQV.": 2,
        "=": 1,
    }

    _LOGICAL_OPS = {".AND.", ".OR.", ".EQV.", ".NEQV."}

    _CMP_OPS = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                "==", "/=", "<=", ">=", "<", ">"}

    def _get_prec(self, op: str) -> int:
        return self._PREC.get(op.upper(), 0)

    def parse_expression(self, *, stop_at_logical: bool = False,
                         min_prec: int = 0) -> Optional[ASTNode]:
        """Parse an expression using precedence climbing."""
        tok = self.peek()
        # Handle parenthesized expression
        if tok.kind == TokenKind.DELIMITER and tok.value == "(":
            self.advance()
            left = self.parse_expression(stop_at_logical=stop_at_logical)
            if left is None:
                return None
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                right = self.parse_expression(stop_at_logical=stop_at_logical)
                self.expect(TokenKind.DELIMITER, ")")
                return Literal(value=(left, right), lit_type="COMPLEX")
            self.expect(TokenKind.DELIMITER, ")")
        elif tok.kind == TokenKind.OPERATOR and tok.value in ("-", "+"):
            self.advance()
            unary_min_prec = max(min_prec, self._get_prec("**"))
            operand = self.parse_expression(min_prec=unary_min_prec)
            if operand is None:
                return None
            left = UnaryOp(op=tok.value, operand=operand)
        elif tok.kind == TokenKind.OPERATOR and tok.value.upper() == ".NOT.":
            self.advance()
            operand = self.parse_expression(min_prec=self._get_prec(".NOT."))
            if operand is None:
                return None
            left = UnaryOp(op=".NOT.", operand=operand)
        else:
            left = self.parse_primary()

        if left is None:
            return None

        while True:
            while self.peek().kind == TokenKind.OPERATOR:
                op_tok = self.peek()
                op_val = op_tok.value.upper()
                prec = self._get_prec(op_val)
                if prec < min_prec:
                    break
                if stop_at_logical and op_val in self._LOGICAL_OPS:
                    break
                if prec == 0:
                    break
                self.advance()
                next_min_prec = prec if op_val == "**" else prec + 1
                right_stop = op_val in self._CMP_OPS
                right = self.parse_expression(stop_at_logical=right_stop,
                                              min_prec=next_min_prec)
                if right:
                    left = BinaryOp(op=op_val, left=left, right=right)
                else:
                    break
                continue

            if not self.match(TokenKind.DELIMITER, "%") and not self.match(TokenKind.DELIMITER, "."):
                break
            self.advance()  # consume % or .
            member_name = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                member_name = self.advance().value
            member_name = member_name.lower()
            left = MemberAccess(target=left, member=member_name)

            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                indices = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")
                base_name = member_name
                if isinstance(left, MemberAccess):
                    t = left.target
                    while isinstance(t, MemberAccess):
                        t = t.target
                    if hasattr(t, 'name'):
                        base_name = t.name
                left = {
                    "__type__": "MemberArrayRef",
                    "member": member_name,
                    "indices": indices,
                    "target_name": base_name,
                }

        return left

    def parse_primary(self) -> Optional[ASTNode]:
        """Parse a primary expression."""
        tok = self.peek()
        if tok.kind == TokenKind.OPERATOR and tok.value.upper() in (".TRUE.", ".FALSE."):
            self.advance()
            return Literal(value=tok.value.upper() == ".TRUE.", lit_type="LOGICAL")
        if tok.kind == TokenKind.HOLLERITH:
            self.advance()
            return Literal(value=tok.value, lit_type="HOLLERITH")
        if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT,
                        TokenKind.HEX_LIT):
            return self.parse_literal()
        elif tok.kind == TokenKind.DELIMITER and tok.value == "[":
            self.advance()
            values = self._parse_expression_list()
            if self.match(TokenKind.DELIMITER, "]"):
                self.advance()
            return ArrayConstructor(values=values)
        elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name_tok = self.advance()
            name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
            while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                _next = self.advance()
                _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
                name += _part
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()  # consume ':'
                    # Fortran section shorthand: B(:j1) or B(:) or B(::stride)
                    # Always produces a range pair [lo, hi{, stride}] for proper
                    # substring/slice handling downstream.
                    indices = []
                    range_pair = [Literal(value=1, lit_type="INTEGER")]  # lo=1
                    second = self.parse_expression()
                    if second is not None:
                        range_pair.append(second)  # hi
                    else:
                        range_pair.append(None)
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        third = self.parse_expression()
                        range_pair.append(third if third is not None else None)  # stride
                    indices.append(range_pair)
                    self.expect(TokenKind.DELIMITER, ")")
                    return ArrayRef(name=name, indices=indices)
                first = self.parse_expression()
                if first is None:
                    self.expect(TokenKind.DELIMITER, ")")
                    return FunctionCall(name=name, args=[])
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    indices = []
                    first_range = [first if first is not None else Literal(value=1, lit_type="INTEGER")]
                    second = self.parse_expression()
                    if second is not None:
                        first_range.append(second)
                    else:
                        first_range.append(None)
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        third = self.parse_expression()
                        if third is not None:
                            first_range.append(third)
                    indices.append(first_range)
                    while self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        dim_lo = self.parse_expression()
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            dim_hi = self.parse_expression()
                            dim_range = [dim_lo if dim_lo is not None else Literal(value=1, lit_type="INTEGER")]
                            dim_range.append(dim_hi if dim_hi is not None else None)
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                step = self.parse_expression()
                                if step is not None:
                                    dim_range.append(step)
                            indices.append(dim_range)
                        else:
                            indices.append(dim_lo if dim_lo is not None else Literal(value=1, lit_type="INTEGER"))
                    self.expect(TokenKind.DELIMITER, ")")
                    return ArrayRef(name=name, indices=indices)
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    rest = self._parse_expression_list()
                    args = [first] + rest
                    self.expect(TokenKind.DELIMITER, ")")
                    has_range = any(isinstance(a, list) for a in args)
                    if has_range:
                        return ArrayRef(name=name, indices=args)
                    result = FunctionCall(name=name, args=args)
                    if self.match(TokenKind.DELIMITER, "("):
                        self.advance()
                        start = self.parse_expression()
                        end = start
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            end = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                        result = SubstringRef(target=result, start=start, end=end)
                    return result
                else:
                    self.expect(TokenKind.DELIMITER, ")")
                    result = FunctionCall(name=name, args=[first])
                    if self.match(TokenKind.DELIMITER, "("):
                        self.advance()
                        start = self.parse_expression()
                        end = start
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            end = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                        result = SubstringRef(target=result, start=start, end=end)
                    return result
            return Identifier(name=name)
        if tok.kind == TokenKind.DELIMITER and tok.value == "(/":
            self.advance()
            values = []
            while not (self.peek().kind == TokenKind.DELIMITER and self.peek().value == "/)"):
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
                    ido = self._try_parse_implied_do()
                    if ido is not None:
                        values.append(ido)
                    else:
                        self.advance()
                        expr = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                        if expr is not None:
                            values.append(expr)
                else:
                    expr = self.parse_expression()
                    if expr is not None:
                        values.append(expr)
                    else:
                        break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, "/)"):
                self.advance()
            return ArrayConstructor(values=values)
        return None

    def parse_literal(self) -> Literal:
        """Parse a literal value."""
        tok = self.advance()
        lit_type = {
            TokenKind.INTEGER_LIT: "INTEGER",
            TokenKind.REAL_LIT: "REAL",
            TokenKind.DOUBLE_LIT: "DOUBLE",
            TokenKind.STRING_LIT: "CHARACTER",
            TokenKind.HEX_LIT: "INTEGER",
            TokenKind.OCTAL_LIT: "INTEGER",
            TokenKind.BINARY_LIT: "INTEGER",
        }.get(tok.kind, "UNKNOWN")

        if lit_type == "INTEGER":
            try:
                if tok.kind == TokenKind.HEX_LIT:
                    hex_raw = tok.value
                    if hex_raw[0] in "'\"":
                        hex_raw = hex_raw.rstrip("xX").strip("'\"")
                    else:
                        hex_raw = hex_raw[1:].strip("'\"")
                    return Literal(value=int(hex_raw, 16), lit_type=lit_type, raw=f"0x{hex_raw}")
                if tok.kind == TokenKind.OCTAL_LIT:
                    oct_raw = tok.value[2:].strip("'\"")
                    return Literal(value=int(oct_raw, 8), lit_type=lit_type, raw=f"0o{oct_raw}")
                if tok.kind == TokenKind.BINARY_LIT:
                    bin_raw = tok.value[2:].strip("'\"")
                    return Literal(value=int(bin_raw, 2), lit_type=lit_type, raw=f"0b{bin_raw}")
                return Literal(value=int(tok.value), lit_type=lit_type)
            except ValueError:
                return Literal(value=tok.value, lit_type=lit_type)
        elif lit_type in ("REAL", "DOUBLE"):
            parts = tok.value.split("_", 1)
            clean = parts[0].replace("D", "E").replace("d", "e")
            if len(parts) > 1:
                clean = clean + "_" + parts[1]
                ks = parts[1].lower()
                if ks in ("dp", "r8", "d", "q", "dk", "rd", "dble"):
                    lit_type = "DOUBLE"
            return Literal(value=clean, lit_type=lit_type)
        else:
            return Literal(value=tok.value, lit_type=lit_type)

    def _parse_expression_list(self) -> list:
        """Parse a list of expressions separated by commas, stopping at ) or EOL."""
        exprs = []
        depth = 0
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value in (")", "]") and depth == 0:
                break
            if tok.kind == TokenKind.DELIMITER and tok.value == "," and depth == 0:
                self.advance()
                continue
            if tok.kind == TokenKind.DELIMITER and tok.value == ":" and depth == 0:
                self.advance()
                lo = exprs[-1] if exprs else None
                if exprs:
                    exprs.pop()
                if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                   or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                    hi = self.parse_expression()
                else:
                    hi = None
                exprs.append([lo, hi])
                continue
            if tok.kind == TokenKind.OPERATOR:
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                            TokenKind.INTEGER_LIT,
                            TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
                            TokenKind.STRING_LIT, TokenKind.HEX_LIT):
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            elif tok.kind == TokenKind.DELIMITER and tok.value in ("(/", "["):
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            elif tok.kind == TokenKind.DELIMITER and tok.value == "(":
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            else:
                break
        return exprs
