"""
Fortran 77/90 recursive-descent parser.

Takes a token stream from the lexer and produces an AST
using the node types defined in ast_nodes.py.
"""

from typing import Dict, List, Optional
from src.lexer.lexer import Token, TokenKind
from src.ast_nodes import (
    Program, Subroutine, Function, BlockData, Module,
    Declaration, VariableInfo, Assignment, PointerAssignment, Call, IfBlock,
    DoLoop, Goto, ComputedGoto, ArithmeticIf, Return,
    Stop, IoStatement, Format, DataStmt, SelectCase,
    WhereConstruct, ForallConstruct,
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    SubstringRef, ImpliedDo, Allocate, Deallocate, NullifyStmt, ArrayConstructor, UseStmt,
    MemberAccess, TypeDeclaration, TypeMember,
    StructureDeclaration,
    FortranType,
    ASTNode, NodeType
)


class ParseError(Exception):
    def __init__(self, msg: str, token: Optional[Token] = None):
        if token:
            msg = f"{msg} at line {token.line}, col {token.col}: '{token.value}'"
        super().__init__(msg)


class FortranParser:
    """Recursive descent parser for Fortran 77/90."""

    def __init__(self, tokens: List[Token], source_file: str = "",
                 diagnostics: 'DiagnosticCollector' = None):
        self.tokens = tokens
        self.pos = 0
        self.source_file = source_file
        self.errors: list = []  # non-fatal parse errors from error recovery
        # Lazy import to avoid circular dependency
        if diagnostics is None:
            from src.diagnostics import DiagnosticCollector
            diagnostics = DiagnosticCollector()
        self.diagnostics = diagnostics
        # Accumulated PARAMETER values: name.lower() -> int
        self._param_values: Dict[str, int] = {}
        # Accumulated NAMELIST group names: group_name.lower() -> bool
        self._namelist_groups: set = set()

    def _eval_param_expr(self, expr) -> Optional[int]:
        """Recursively evaluate a PARAMETER value expression to an integer.

        Handles Literal, Identifier (looked up in _param_values), BinaryOp (+, -, *, /),
        UnaryOp (-), and select intrinsic function calls (kind(), selected_int_kind()).
        Returns None if the expression cannot be resolved.
        """
        if isinstance(expr, Literal) and expr.lit_type == "INTEGER":
            try:
                return int(expr.value)
            except (ValueError, TypeError):
                return None
        if isinstance(expr, Identifier):
            return self._param_values.get(expr.name.lower())
        if isinstance(expr, UnaryOp):
            operand = self._eval_param_expr(expr.operand)
            if operand is not None and expr.op == "-":
                return -operand
            return None
        if isinstance(expr, BinaryOp):
            left = self._eval_param_expr(expr.left)
            right = self._eval_param_expr(expr.right)
            if left is not None and right is not None:
                if expr.op == "+": return left + right
                if expr.op == "-": return left - right
                if expr.op == "*": return left * right
                if expr.op == "/":
                    # Fortran integer division truncates toward zero, same as Python //
                    if right != 0:
                        return left // right
            return None
        if isinstance(expr, FunctionCall):
            name = expr.name.upper()
            args = expr.args
            if name == "KIND":
                # kind(1.0) → 4, kind(1.0d0) → 8, kind(1) → 4, kind('a') → 1
                if args:
                    a0 = args[0]
                    if isinstance(a0, Literal):
                        lt = a0.lit_type.upper()
                        if lt == "DOUBLE":
                            return 8  # double precision
                        elif lt == "REAL":
                            return 4  # single precision
                        elif lt == "INTEGER":
                            return 4  # default integer kind
                        elif lt == "CHARACTER":
                            return 1  # default character kind
                    elif isinstance(a0, Identifier):
                        pass
                return None
            elif name == "SELECTED_INT_KIND":
                # selected_int_kind(P): returns 4 for P <= 9, 8 for P <= 18
                if args:
                    a0 = args[0]
                    P = None
                    if isinstance(a0, Literal):
                        try:
                            P = int(a0.value)
                        except (ValueError, TypeError):
                            pass
                    elif isinstance(a0, Identifier):
                        P = self._param_values.get(a0.name.lower())
                    if P is not None:
                        if P <= 9:
                            return 4
                        elif P <= 18:
                            return 8
                return None
            elif name == "SELECTED_REAL_KIND":
                # selected_real_kind(P): returns 4 for P <= 6, 8 for P <= 15
                if args:
                    a0 = args[0]
                    P = None
                    if isinstance(a0, Literal):
                        try:
                            P = int(a0.value)
                        except (ValueError, TypeError):
                            pass
                    elif isinstance(a0, Identifier):
                        P = self._param_values.get(a0.name.lower())
                    if P is not None:
                        if P <= 6:
                            return 4
                        elif P <= 15:
                            return 8
                return None
        return None

    def peek(self) -> Token:
        if self.pos < len(self.tokens):
            return self.tokens[self.pos]
        return Token(TokenKind.EOF, "", 0, 0)

    def advance(self) -> Token:
        tok = self.peek()
        self.pos += 1
        return tok

    def expect(self, kind: TokenKind, value: Optional[str] = None) -> Token:
        tok = self.advance()
        if tok.kind != kind:
            self._emit_parse_error(f"Expected {kind.name}, got {tok.kind.name}", tok)
            raise ParseError(f"Expected {kind.name}", tok)
        if value is not None and tok.value.upper() != value.upper():
            self._emit_parse_error(f"Expected '{value}', got '{tok.value}'", tok)
            raise ParseError(f"Expected '{value}'", tok)
        return tok

    def _token_location(self, token: Token) -> 'SourceLocation':
        """Create a SourceLocation from a Token."""
        from src.diagnostics import SourceLocation
        return SourceLocation(
            file=self.source_file,
            line=token.line,
            col=token.col,
        )

    def _emit_parse_error(self, message: str, token: Token):
        """Emit a parse error to the DiagnosticCollector."""
        from src.diagnostics import Diagnostic
        loc = self._token_location(token)
        self.diagnostics.emit(Diagnostic.error("E010", message, loc))

    def match(self, kind: TokenKind, value: Optional[str] = None) -> bool:
        tok = self.peek()
        if tok.kind != kind:
            return False
        if value is not None and tok.value.upper() != value.upper():
            return False
        return True

    def _peek_next_kind(self) -> Optional[TokenKind]:
        """Peek at the token after the current one."""
        if self.pos + 1 < len(self.tokens):
            return self.tokens[self.pos + 1].kind
        return None

    def _peek_next_value(self) -> Optional[str]:
        """Peek at the value of the token after the current one."""
        if self.pos + 1 < len(self.tokens):
            return self.tokens[self.pos + 1].value
        return None

    def skip_eol(self):
        """Skip EOL tokens and semicolons (statement separators)."""
        while self.peek().kind == TokenKind.EOL or \
              (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ";"):
            self.advance()

    def skip_to_eol(self):
        """Skip tokens until EOL or EOF."""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            self.advance()

    def _try_parse_construct_name(self) -> str:
        """Try to parse a F90 construct name (e.g. 'outer:' in 'outer: do ...').
        Returns the name if found, empty string otherwise. Does not consume
        tokens if no construct name is detected."""
        if self.peek().kind == TokenKind.IDENTIFIER:
            saved = self.pos
            name = self.advance().value
            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                self.advance()  # consume ':'
                return name
            self.pos = saved  # not a construct name, restore
        return ""

    # ── Top-level parsing ──────────────────────────────────────

    def parse(self) -> List[ASTNode]:
        """Parse the token stream into a list of top-level program units."""
        units = []
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            # Check for LABEL (fixed-format LABEL or free-format INTEGER_LIT)
            stmt_label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                stmt_label = int(self.advance().value)

            tok = self.peek()
            if tok.kind != TokenKind.KEYWORD:
                # Could be an assignment statement or implied program
                stmt = self.parse_statement()
                if stmt is not None:
                    if stmt_label:
                        stmt.label = stmt_label
                    # Wrap in implied program
                    prog = Program(name="implied_program", source_file=self.source_file)
                    prog.body.append(stmt)
                    # Parse remaining statements into this program
                    self._parse_remaining_into_body(prog.body)
                    units.append(prog)
                else:
                    self.advance()  # skip
                continue

            keyword = tok.value.upper()

            # Handle ELEMENTAL/PURE/RECURSIVE prefixes at top level
            if keyword in ("ELEMENTAL", "PURE", "RECURSIVE"):
                is_elemental, is_recursive = self._skip_func_prefixes()
                if self.peek().kind != TokenKind.KEYWORD:
                    continue
                keyword = self.peek().value.upper()
                # Handle the function/subroutine after the prefix
                if keyword in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE"):
                    save_pos = self.pos
                    self.advance()
                    if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                        self.advance()
                        if self.peek().kind == TokenKind.INTEGER_LIT:
                            self.advance()
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                        self.pos = save_pos
                        func = self._try_parse_unit(self._parse_typed_function)
                        if func:
                            func.is_elemental = is_elemental
                            func.is_recursive = func.is_recursive or is_recursive
                            units.append(func)
                            continue
                        self.skip_to_eol()
                        continue
                    self.pos = save_pos
                elif keyword == "FUNCTION":
                    func = self._try_parse_unit(self.parse_function)
                    if func:
                        func.is_elemental = is_elemental
                        func.is_recursive = func.is_recursive or is_recursive
                        units.append(func)
                        continue
                    self.skip_to_eol()
                    continue
                elif keyword == "SUBROUTINE":
                    sub = self._try_parse_unit(self.parse_subroutine)
                    if sub:
                        sub.is_elemental = is_elemental
                        sub.is_recursive = sub.is_recursive or is_recursive
                        units.append(sub)
                        continue
                    self.skip_to_eol()
                    continue
                else:
                    continue

            # Check for type-prefixed FUNCTION (e.g., CHARACTER*4 FUNCTION, REAL FUNCTION, etc.)
            if keyword in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE"):
                # Look ahead: scan forward to find FUNCTION keyword, skipping
                # type suffix like *N, *(N), *(*), (LEN=N), etc.
                save_pos = self.pos
                self.advance()  # skip type keyword
                found_function = False
                while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                        found_function = True
                        break
                    self.advance()
                if found_function:
                    # It's a type-prefixed FUNCTION — restore and parse type info
                    self.pos = save_pos
                    unit = self._try_parse_unit(self._parse_typed_function)
                    if unit:
                        units.append(unit)
                    continue
                self.pos = save_pos  # restore, not a function; fall through

            if keyword == "PROGRAM":
                unit = self._try_parse_unit(self.parse_program)
                if unit:
                    units.append(unit)
            elif keyword == "SUBROUTINE":
                unit = self._try_parse_unit(self.parse_subroutine)
                if unit:
                    units.append(unit)
            elif keyword in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL",
                           "CHARACTER", "BYTE",
                           "DIMENSION", "COMMON", "PARAMETER",
                           "IMPLICIT", "SAVE", "EXTERNAL", "INTRINSIC", "DATA",
                           "EQUIVALENCE", "POINTER"):
                # Statement in implied program context
                stmt = self.parse_statement()
                prog = Program(name="implied_program", source_file=self.source_file)
                prog.body.append(stmt)
                self._parse_remaining_into_body(prog.body)
                units.append(prog)
            elif keyword == "FUNCTION":
                unit = self._try_parse_unit(self.parse_function)
                if unit:
                    units.append(unit)
            elif keyword == "BLOCK":
                # Could be BLOCK DATA program unit, BLOCK construct, or BLOCK as identifier
                # Check next token to decide.
                _next_kind = self.tokens[self.pos + 1].kind if self.pos + 1 < len(self.tokens) else TokenKind.EOF
                _next_val = self.tokens[self.pos + 1].value.upper() if _next_kind == TokenKind.KEYWORD else ""
                if _next_val == "DATA":
                    self.advance()  # consume BLOCK
                    self.advance()  # consume DATA
                    unit = self._try_parse_unit(self.parse_block_data)
                    if unit:
                        units.append(unit)
                else:
                    # BLOCK used as identifier — parse as statement in implied program
                    stmt = self.parse_assignment_or_call()
                    prog = Program(name="implied_program", source_file=self.source_file)
                    prog.body.append(stmt)
                    self._parse_remaining_into_body(prog.body)
                    units.append(prog)
            elif keyword == "MODULE":
                unit = self._try_parse_unit(self.parse_module)
                if unit:
                    units.append(unit)
            elif keyword == "TYPE":
                # TYPE :: name ... END TYPE  vs  TYPE(name) :: v (type declaration)
                save = self.pos
                self.advance()  # skip TYPE
                has_dcolon = (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":")
                self.pos = save
                if has_dcolon:
                    unit = self._try_parse_unit(self.parse_type_block)
                    if unit:
                        units.append(unit)
                else:
                    # TYPE(name) :: var — fall through to parse_statement
                    stmt = self.parse_statement()
                    prog = Program(name="implied_program", source_file=self.source_file)
                    prog.body.append(stmt)
                    self._parse_remaining_into_body(prog.body)
                    units.append(prog)
            elif keyword == "END":
                # Check if END is used as a variable name (assignment: END = expr)
                saved_pos = self.pos
                self.advance()  # consume END
                # Skip EOLs between END and =
                look = self.pos
                while look < len(self.tokens) and self.tokens[look].kind == TokenKind.EOL:
                    look += 1
                is_assignment = (look < len(self.tokens)
                                 and self.tokens[look].kind == TokenKind.OPERATOR
                                 and self.tokens[look].value == "=")
                self.pos = saved_pos
                if is_assignment:
                    # Parse assignment as an implied-program statement
                    stmt = self.parse_statement()
                    if stmt is not None:
                        if stmt_label:
                            stmt.label = stmt_label
                        prog = Program(name="implied_program", source_file=self.source_file)
                        prog.body.append(stmt)
                        self._parse_remaining_into_body(prog.body)
                        units.append(prog)
                    else:
                        self.advance()
                else:
                    self.advance()  # skip END at top level (implied program end)
                    break
                continue
            elif keyword == "CALL":
                stmt = self.parse_statement()
                prog = Program(name="implied_program", source_file=self.source_file)
                prog.body.append(stmt)
                self._parse_remaining_into_body(prog.body)
                units.append(prog)
            else:
                stmt = self.parse_statement()
                if stmt is not None:
                    prog = Program(name="implied_program", source_file=self.source_file)
                    prog.body.append(stmt)
                    self._parse_remaining_into_body(prog.body)
                    units.append(prog)
                else:
                    self.advance()
        return units

    def _try_parse_unit(self, parse_method):
        """Try parsing a unit; on error, record and skip to EOL."""
        try:
            return parse_method()
        except ParseError as e:
            self.errors.append(str(e))
            # Emit to DiagnosticCollector if a token context is available
            tok = self.peek()
            self._emit_parse_error(str(e), tok)
            self.skip_to_eol()
            return None

    def _parse_remaining_into_body(self, body: list):
        """Parse remaining statements into a body list."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            # Check for END
            if self.match(TokenKind.KEYWORD, "END"):
                # Peek ahead: if END is followed by =, it's a variable assignment
                # (e.g., "END = 3") not an END statement. Fortran allows keywords
                # as variable names.
                saved_pos = self.pos
                self.advance()  # consume END
                # Skip EOLs that might be between END and =
                while self.peek().kind == TokenKind.EOL:
                    self.advance()
                is_assignment = (self.peek().kind == TokenKind.OPERATOR
                                 and self.peek().value == "=")
                self.pos = saved_pos  # restore

                if is_assignment:
                    # END = ... is an assignment — fall through to parse_statement below
                    pass
                else:
                    self.advance()  # consume END
                    # Skip END PROGRAM / END SUBROUTINE etc.
                    if self.peek().kind == TokenKind.KEYWORD:
                        self.advance()
                    # Skip optional program name
                    if self.peek().kind == TokenKind.IDENTIFIER:
                        self.advance()
                    self.skip_to_eol()
                    # After END, skip any stray identifier/whitespace at unit boundary
                    while self.peek().kind == TokenKind.IDENTIFIER:
                        self.advance()
                    break

            # Check for CONTAINS — stop body parsing; subroutine/function parser handles it
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "CONTAINS":
                break

            # New program unit keywords terminate the current implied program body
            # so they can be properly handled by the main parse() loop.
            # BLOCK only terminates when followed by DATA (BLOCK DATA program unit).
            # EXCEPTION: MODULE immediately followed by `(` is an array subscription,
            # not a MODULE statement (e.g. MODULE(3) = JBEGN uses MODULE as variable).
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() in (
                "SUBROUTINE", "FUNCTION", "PROGRAM",
            ):
                break
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "MODULE":
                # Check if MODULE is followed by `(` or an identifier name
                saved_p = self.pos
                self.advance()
                after_mod = self.peek() if self.pos < len(self.tokens) else None
                self.pos = saved_p
                if after_mod and after_mod.kind == TokenKind.IDENTIFIER:
                    break  # MODULE name → module statement
                # MODULE(expr) → array variable, fall through to parse_statement
            if (self.peek().kind == TokenKind.KEYWORD and
                self.peek().value.upper() == "BLOCK"):
                # Only break for BLOCK DATA, not for BLOCK used as variable name
                if (self.pos + 1 < len(self.tokens) and
                    self.tokens[self.pos + 1].kind == TokenKind.KEYWORD and
                    self.tokens[self.pos + 1].value.upper() == "DATA"):
                    break

            # Check for TYPE :: name ... END TYPE block inside body
            if (self.peek().kind == TokenKind.KEYWORD and
                self.peek().value.upper() == "TYPE"):
                saved_pos = self.pos
                self.advance()  # consume TYPE
                if (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":"):
                    # TYPE :: name — it's a type block
                    self.pos = saved_pos
                    tdecl = self.parse_type_block()
                    body.append(tdecl)
                    continue
                # Not TYPE ::, restore and fall through to parse_statement
                self.pos = saved_pos

            # Check for LABEL (fixed-format LABEL or free-format INTEGER_LIT)
            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)

            # Check for F90 construct name: "outer: do ..."
            construct_name = self._try_parse_construct_name()

            stmt = self.parse_statement()
            if stmt is not None:
                if label:
                    stmt.label = label
                if construct_name:
                    # Set construct_name on the parsed construct (DoLoop, etc.)
                    if isinstance(stmt, DoLoop):
                        stmt.construct_name = construct_name
                body.append(stmt)
            else:
                self.skip_to_eol()

    def _parse_do_body(self, body: list, end_label: int = 0):
        """Parse a DO body until ENDDO/END DO or a labeled terminal statement."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            if self.match(TokenKind.KEYWORD, "ENDDO"):
                self.advance()
                self.skip_to_eol()
                break
            if self.match(TokenKind.KEYWORD, "END"):
                next_val = (self._peek_next_value() or "").upper()
                if next_val == "DO":
                    self.advance()
                    self.advance()
                    self.skip_to_eol()
                    break
                # This is the enclosing program unit END; leave it for caller.
                break

            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)

            # Check for F90 construct name: "inner: do ..."
            construct_name = self._try_parse_construct_name()

            stmt = self.parse_statement()
            if stmt is not None:
                if label:
                    if isinstance(stmt, DoLoop) and stmt.label:
                        # Distinct statement label before a DO -- insert a
                        # labeled CONTINUE so GOTOs have a target before
                        # the loop, and don't overwrite the DO's label.
                        # (e.g. "55 DO 56 I = 1, N": 55 is a statement label,
                        #  56 is the DO's termination label).
                        if stmt.label != label:
                            cont = ASTNode(NodeType.CONTINUE)
                            cont.label = label
                            body.append(cont)
                    else:
                        stmt.label = label
                if construct_name:
                    if isinstance(stmt, DoLoop):
                        stmt.construct_name = construct_name
                body.append(stmt)
                # Terminate when we hit the end label, either as a standalone
                # LABEL token or as a nested DO loop's label (e.g. shared-label
                # pattern: "do 20 … do 20 … 20 continue" — the inner DO's label
                # matches the outer loop's termination label).
                stmt_label = getattr(stmt, 'label', 0) or 0
                if end_label and (label == end_label or stmt_label == end_label):
                    break
            else:
                self.skip_to_eol()

    # ── Program units ──────────────────────────────────────────

    def _skip_func_prefixes(self):
        """Consume ELEMENTAL, PURE, RECURSIVE prefixes before FUNCTION/SUBROUTINE.
        Returns (is_elemental, is_recursive).
        """
        is_elemental = False
        is_recursive = False
        while self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() in ("ELEMENTAL", "PURE", "RECURSIVE"):
            kw = self.peek().value.upper()
            if kw == "ELEMENTAL":
                is_elemental = True
                self.advance()
            elif kw == "RECURSIVE":
                is_recursive = True
                self.advance()
            else:  # PURE: just consume, no flag yet
                self.advance()
        return is_elemental, is_recursive

    def parse_program(self) -> Program:
        self.advance()  # PROGRAM
        name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value
        self.skip_eol()

        prog = Program(name=name, source_file=self.source_file)
        self._parse_remaining_into_body(prog.body)
        return prog

    def _read_spaced_name(self) -> str:
        """Read an identifier that may contain spaces (Fortran ignores
        spaces within names). Reads consecutive tokens that could form
        part of a name until a DELIMITER ( or ) or end-of-line."""
        parts = []
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                            TokenKind.INTEGER_LIT):
                parts.append(self.advance().value)
            elif tok.kind == TokenKind.DELIMITER and tok.value == "(":
                break
            elif tok.kind == TokenKind.DELIMITER and tok.value == ")":
                break
            else:
                break
        return "".join(parts).upper() if parts else ""

    def parse_subroutine(self) -> Subroutine:
        self.advance()  # SUBROUTINE
        name = self._read_spaced_name()
        if not name:
            raise ParseError("Expected subroutine name", self.peek())

        # Parse parameters
        params = []
        alt_returns = 0
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()
                    alt_returns += 1
                    params.append({"type": "alt_return", "index": alt_returns})
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    params.append({"type": "variable", "name": self.advance().value})
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        self.skip_eol()

        sub = Subroutine(name=name, params=params, alternate_returns=alt_returns,
                        source_file=self.source_file)
        self._parse_remaining_into_body(sub.body)
        # Handle CONTAINS section (F90 nested subprograms)
        if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "CONTAINS":
            self.advance()
            self.skip_to_eol()
            self.skip_eol()
            while self.peek().kind not in (TokenKind.EOF,):
                if self.match(TokenKind.KEYWORD, "END"):
                    # CONTAINS section ends here — parent END is consumed below
                    break
                if self.peek().kind != TokenKind.KEYWORD:
                    self.skip_to_eol()
                    self.skip_eol()
                    continue
                # Skip ELEMENTAL/PURE/RECURSIVE prefixes
                is_elemental, is_recursive = self._skip_func_prefixes()
                if self.peek().kind != TokenKind.KEYWORD:
                    continue
                kw = self.peek().value.upper()
                if kw == "SUBROUTINE":
                    child = self.parse_subroutine()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    sub.contains.append(child)
                    self.skip_eol()
                elif kw == "FUNCTION":
                    child = self.parse_function()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    sub.contains.append(child)
                    self.skip_eol()
                elif kw in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX"):
                    # Type-prefixed function: INTEGER FUNCTION foo(...)
                    # Peek past the type to check for FUNCTION
                    save = self.pos
                    self.advance()
                    is_func = False
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                        is_func = True
                    self.pos = save
                    if is_func:
                        # Parse as a type-prefixed function
                        child = self._parse_typed_function()
                        child.is_elemental = is_elemental
                        child.is_recursive = child.is_recursive or is_recursive
                        sub.contains.append(child)
                        self.skip_eol()
                    else:
                        self.advance()
                        self.skip_to_eol()
                        self.skip_eol()
                else:
                    self.advance()
                    self.skip_to_eol()
                    self.skip_eol()
            # Consume the END [SUBROUTINE/FUNCTION] [name]
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                while self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
        self._extract_entries(sub)
        return sub

    def _extract_entries(self, unit):
        """Post-process body to extract ENTRY nodes into the entries list.
        
        ENTRY statements are parsed as Subroutine nodes in the body.
        This method moves them to unit.entries.
        
        - Entries WITH params (e.g., 'entry bar(*, *, a)'): their trailing body
          statements (until next label or entry) are extracted into the entry's
          body and removed from the parent.
        - Entries WITHOUT params (e.g., 'entry foo2'): they are just aliases.
          No body is extracted; the parent body stays intact. The entry wrapper
          will call the parent function.
        """
        body = unit.body
        new_body = []
        entries = []
        i = 0
        while i < len(body):
            stmt = body[i]
            if isinstance(stmt, Subroutine) and stmt.name and stmt.source_file == "":
                has_params = bool(stmt.params and 
                    any(p.get("type") != "alt_return" for p in stmt.params))
                if has_params:
                    # Entry WITH params: extract body statements.
                    # The extracted statements remain in the parent body so
                    # fall-through from the main entry point works correctly.
                    # FORMAT and FORMAT-labeled statements are included in the
                    # entry body (they are I/O format specs, not branch targets).
                    # body_pos records the original body index (before Subroutine
                    # node removal) for codegen's shared-body computation.
                    stmt.body_pos = i
                    entry_body = []
                    i += 1
                    while i < len(body):
                        next_stmt = body[i]
                        if isinstance(next_stmt, Subroutine) and next_stmt.name and next_stmt.source_file == "":
                            break
                        if hasattr(next_stmt, 'label') and next_stmt.label and not isinstance(next_stmt, Format):
                            break
                        entry_body.append(next_stmt)
                        i += 1
                    stmt.body = entry_body
                    # Add extracted statements back to parent body for fall-through
                    new_body.extend(entry_body)
                else:
                    # Store body position (before Subroutine node removal) so codegen
                    # can determine which parent body statements follow this entry.
                    stmt.body_pos = i
                    i += 1
                entries.append(stmt)
            else:
                new_body.append(stmt)
                i += 1
        unit.body = new_body
        unit.entries = entries

    def parse_function(self) -> Function:
        self.advance()  # FUNCTION

        # Handle type prefix: INTEGER FUNCTION, REAL FUNCTION, etc.
        return_type = ""
        if self.peek().value.upper() in ("INTEGER", "REAL", "DOUBLE", "COMPLEX",
                                          "LOGICAL", "CHARACTER", "BYTE"):
            return_type = self.advance().value.upper()
            if return_type == "DOUBLE" and self.match(TokenKind.KEYWORD, "PRECISION"):
                self.advance()
                return_type = "DOUBLE PRECISION"

        name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value

        # Parse parameters
        params = []
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    params.append({"type": "variable", "name": self.advance().value})
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        # Parse RESULT(name) clause
        result_name = ""
        if self.match(TokenKind.KEYWORD, "RESULT"):
            self.advance()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    result_name = self.advance().value
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()

        self.skip_eol()

        func = Function(name=name, params=params, return_type=return_type,
                       source_file=self.source_file, result_name=result_name)
        self._parse_remaining_into_body(func.body)
        self._extract_entries(func)
        # Handle CONTAINS section (F90 nested subprograms)
        has_contains = False
        if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "CONTAINS":
            has_contains = True
            self.advance()
            self.skip_to_eol()
            self.skip_eol()
            while self.peek().kind not in (TokenKind.EOF,):
                if self.match(TokenKind.KEYWORD, "END"):
                    break
                if self.peek().kind != TokenKind.KEYWORD:
                    self.skip_to_eol()
                    self.skip_eol()
                    continue
                is_elemental, is_recursive = self._skip_func_prefixes()
                if self.peek().kind != TokenKind.KEYWORD:
                    continue
                kw = self.peek().value.upper()
                if kw == "SUBROUTINE":
                    child = self.parse_subroutine()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    func.contains.append(child)
                    self.skip_eol()
                elif kw == "FUNCTION":
                    child = self.parse_function()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    func.contains.append(child)
                    self.skip_eol()
                elif kw in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX"):
                    save = self.pos
                    self.advance()
                    is_func = False
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                        is_func = True
                    self.pos = save
                    if is_func:
                        child = self._parse_typed_function()
                        child.is_elemental = is_elemental
                        child.is_recursive = child.is_recursive or is_recursive
                        func.contains.append(child)
                        self.skip_eol()
                    else:
                        self.advance()
                        self.skip_to_eol()
                        self.skip_eol()
                else:
                    self.advance()
                    self.skip_to_eol()
                    self.skip_eol()
            # Consume the END [FUNCTION] [name]
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                while self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
        if has_contains:
            self._extract_entries(func)
        return func

    def _parse_typed_function(self) -> Function:
        """Parse a FUNCTION with a type prefix, e.g., CHARACTER*4 FUNCTION name(args)."""
        # Cursor is at the type keyword (CHARACTER, INTEGER, REAL, etc.)
        return_type = self.advance().value.upper()  # e.g., "CHARACTER"
        return_kind = 0
        return_length = 0

        # Handle *n suffix (e.g., CHARACTER*4, CHARACTER*(*), CHARACTER*(N))
        if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
            self.advance()  # skip *
            if self.peek().kind == TokenKind.INTEGER_LIT:
                val = int(self.advance().value)
                if return_type == "CHARACTER":
                    return_length = val
                else:
                    return_kind = val
            elif self.match(TokenKind.DELIMITER, "("):
                self.advance()  # skip (
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()  # skip * → assumed length
                    if return_type == "CHARACTER":
                        return_length = -1  # -1 means assumed length
                elif self.peek().kind == TokenKind.INTEGER_LIT:
                    val = int(self.advance().value)
                    if return_type == "CHARACTER":
                        return_length = val
                    else:
                        return_kind = val
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()  # skip )
        elif self.match(TokenKind.KEYWORD, "PRECISION") and return_type == "DOUBLE":
            self.advance()
            return_type = "DOUBLE PRECISION"

        # Now expect FUNCTION keyword
        if not (self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION"):
            raise ParseError("Expected FUNCTION after type prefix", self.peek())
        self.advance()  # skip FUNCTION

        name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self.advance().value

        # Parse parameters
        params = []
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    params.append({"type": "variable", "name": self.advance().value})
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        # Parse RESULT(name) clause
        result_name = ""
        if self.match(TokenKind.KEYWORD, "RESULT"):
            self.advance()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    result_name = self.advance().value
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()

        self.skip_eol()

        func = Function(name=name, params=params, return_type=return_type,
                       return_kind=return_kind, source_file=self.source_file,
                       result_name=result_name)
        # Store character length if applicable
        if return_length > 0:
            func.return_type = f"CHARACTER*{return_length}"
        elif return_length == -1:
            func.return_type = "CHARACTER*(*)"
        self._parse_remaining_into_body(func.body)
        # Handle CONTAINS section (F90 nested subprograms)
        if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "CONTAINS":
            self.advance()
            self.skip_to_eol()
            self.skip_eol()
            while self.peek().kind not in (TokenKind.EOF,):
                if self.match(TokenKind.KEYWORD, "END"):
                    break
                if self.peek().kind != TokenKind.KEYWORD:
                    self.skip_to_eol()
                    self.skip_eol()
                    continue
                is_elemental, is_recursive = self._skip_func_prefixes()
                if self.peek().kind != TokenKind.KEYWORD:
                    continue
                kw = self.peek().value.upper()
                if kw == "SUBROUTINE":
                    child = self.parse_subroutine()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    func.contains.append(child)
                    self.skip_eol()
                elif kw == "FUNCTION":
                    child = self.parse_function()
                    child.is_elemental = is_elemental
                    child.is_recursive = child.is_recursive or is_recursive
                    func.contains.append(child)
                    self.skip_eol()
                elif kw in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX"):
                    save = self.pos
                    self.advance()
                    is_func = False
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                        is_func = True
                    self.pos = save
                    if is_func:
                        child = self._parse_typed_function()
                        child.is_elemental = is_elemental
                        child.is_recursive = child.is_recursive or is_recursive
                        func.contains.append(child)
                        self.skip_eol()
                    else:
                        self.advance()
                        self.skip_to_eol()
                        self.skip_eol()
                else:
                    self.advance()
                    self.skip_to_eol()
                    self.skip_eol()
            # Consume the END [FUNCTION] [name]
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                while self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
        return func

    def parse_block_data(self) -> BlockData:
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        self.skip_eol()

        bd = BlockData(name=name, source_file=self.source_file)
        self._parse_remaining_into_body(bd.body)
        return bd

    def parse_module(self) -> Module:
        self.advance()  # MODULE
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        self.skip_eol()

        mod = Module(name=name, source_file=self.source_file)

        # Parse module body, handling F90 CONTAINS section manually.
        # This is similar to _parse_remaining_into_body but also extracts
        # contained subprograms after CONTAINS.
        body = mod.body
        contains = []
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            # Check for END MODULE (not END INTERFACE, END TYPE, etc.)
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                # If followed by INTERFACE, TYPE, IF, SELECT, DO, WHERE, FORALL, BLOCK,
                # or other block-end keywords, this is NOT the module's END
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() in \
                   ("INTERFACE", "TYPE", "IF", "SELECT", "DO", "WHERE", "FORALL", "BLOCK",
                    "FUNCTION", "SUBROUTINE"):
                    # This is END INTERFACE, END TYPE, etc. — not the module end.
                    # Skip the keyword and continue module body parsing.
                    self.advance()
                    self.skip_to_eol()
                    continue
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                while self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                break

            # Check for CONTAINS
            if self.match(TokenKind.KEYWORD, "CONTAINS"):
                self.advance()
                self.skip_to_eol()
                self.skip_eol()
                while self.peek().kind not in (TokenKind.EOF,):
                    if self.match(TokenKind.KEYWORD, "END"):
                        break
                    if self.peek().kind != TokenKind.KEYWORD:
                        self.skip_to_eol()
                        self.skip_eol()
                        continue
                    # Skip ELEMENTAL/PURE/RECURSIVE prefixes
                    is_elemental, is_recursive = self._skip_func_prefixes()
                    if self.peek().kind != TokenKind.KEYWORD:
                        continue
                    kw = self.peek().value.upper()
                    if kw == "SUBROUTINE":
                        sub = self.parse_subroutine()
                        sub.is_elemental = is_elemental
                        sub.is_recursive = sub.is_recursive or is_recursive
                        contains.append(sub)
                        self.skip_eol()
                    elif kw == "FUNCTION":
                        func = self.parse_function()
                        func.is_elemental = is_elemental
                        func.is_recursive = func.is_recursive or is_recursive
                        contains.append(func)
                        self.skip_eol()
                    elif kw in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "DOUBLECOMPLEX"):
                        # Type-prefixed FUNCTION: INTEGER FUNCTION foo(...)
                        save = self.pos
                        self.advance()
                        is_func = False
                        if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "FUNCTION":
                            is_func = True
                        self.pos = save
                        if is_func:
                            func = self._parse_typed_function()
                            func.is_elemental = is_elemental
                            func.is_recursive = func.is_recursive or is_recursive
                            contains.append(func)
                            self.skip_eol()
                        else:
                            self.advance()
                            self.skip_to_eol()
                            self.skip_eol()
                    else:
                        self.advance()
                        self.skip_to_eol()
                        self.skip_eol()
                continue

            # Check for TYPE :: name ... END TYPE block inside module
            if (self.peek().kind == TokenKind.KEYWORD and
                self.peek().value.upper() == "TYPE"):
                saved_pos = self.pos
                self.advance()  # consume TYPE
                if (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":"):
                    self.pos = saved_pos
                    tdecl = self.parse_type_block()
                    body.append(tdecl)
                    continue
                self.pos = saved_pos

            # Check for LABEL (fixed-format LABEL or free-format INTEGER_LIT)
            label = 0
            if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                label = int(self.advance().value)

            stmt = self.parse_statement()
            if stmt is not None:
                if label:
                    stmt.label = label
                body.append(stmt)
            else:
                self.skip_to_eol()

        mod.contains = contains
        return mod

    def parse_type_block(self) -> ASTNode:
        """Parse TYPE :: name ... END TYPE block."""
        self.advance()  # consume TYPE
        # Skip :: 
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
        # Read type name
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        self.skip_to_eol()

        tdecl = TypeDeclaration(name=name, source_file=self.source_file)
        is_sequence = False

        # Parse members until END TYPE
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            # Check for END TYPE
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "TYPE":
                    self.advance()
                # Skip optional type name
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                break
            # Check for SEQUENCE
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "SEQUENCE":
                self.advance()
                is_sequence = True
                self.skip_to_eol()
                continue
            # PRIVATE / PUBLIC members (F90)
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() in ("PRIVATE", "PUBLIC"):
                self.advance()
                self.skip_to_eol()
                continue
            # CONTAINS (type-bound procedures)
            if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "CONTAINS":
                # Skip the remaining type body
                while self.peek().kind != TokenKind.EOF:
                    if self.match(TokenKind.KEYWORD, "END"):
                        break
                    self.skip_to_eol()
                    self.skip_eol()
                break
            # Parse member declaration (INTEGER, REAL, etc.)
            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD and tok.value.upper() in (
                "INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
                "DOUBLECOMPLEX", "TYPE"
            ):
                mem_decl = self.parse_declaration()
                if mem_decl is not None:
                    is_pointer = "POINTER" in getattr(mem_decl, "attributes", [])
                    for vi in getattr(mem_decl, "variables", []):
                        member = TypeMember(
                            name=vi.name,
                            var_type=mem_decl.var_type,
                            kind=mem_decl.kind,
                            char_len=vi.char_len or mem_decl.length,
                            dimension=list(vi.dimension) if vi.dimension else [],
                            initial_value=vi.initial_value,
                            is_pointer=is_pointer,
                        )
                        tdecl.members.append(member)
            else:
                self.skip_to_eol()

        tdecl.is_sequence = is_sequence
        return tdecl

    def parse_structure_block(self) -> ASTNode:
        """Parse DEC STRUCTURE /name/ ... END STRUCTURE block."""
        self.advance()  # consume STRUCTURE
        # Read /name/ 
        name = ""
        if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
            self.advance()  # consume /
            if self.peek().kind == TokenKind.IDENTIFIER:
                name = self.advance().value
            if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
                self.advance()  # consume /
        self.skip_to_eol()

        sdecl = StructureDeclaration(name=name, source_file=self.source_file)

        # Parse members until END STRUCTURE
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            # Check for END STRUCTURE
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "STRUCTURE":
                    self.advance()
                self.skip_to_eol()
                break
            # Check for nested RECORD (e.g., record /point_st/ top_left)
            if self.match(TokenKind.KEYWORD, "RECORD"):
                self.advance()
                rec_name = ""
                if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
                    self.advance()  # consume /
                    if self.peek().kind == TokenKind.IDENTIFIER:
                        rec_name = self.advance().value
                    if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
                        self.advance()  # consume /
                # Read variable names
                rec_vars = self._parse_identifier_list()
                for rv in rec_vars:
                    member = TypeMember(
                        name=rv,
                        var_type=f"TYPE({rec_name})",
                        kind=0,
                        char_len=0,
                        dimension=[],
                        initial_value=None,
                        is_pointer=False,
                    )
                    sdecl.members.append(member)
                continue
            # Parse member declaration (INTEGER, REAL, etc.)
            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD and tok.value.upper() in (
                "INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
                "DOUBLECOMPLEX"
            ):
                mem_decl = self.parse_declaration()
                if mem_decl is not None:
                    for vi in getattr(mem_decl, "variables", []):
                        member = TypeMember(
                            name=vi.name,
                            var_type=mem_decl.var_type,
                            kind=mem_decl.kind,
                            char_len=vi.char_len or mem_decl.length,
                            dimension=list(vi.dimension) if vi.dimension else [],
                            initial_value=vi.initial_value,
                            is_pointer=False,
                        )
                        sdecl.members.append(member)
            else:
                self.skip_to_eol()

        return sdecl

    def parse_record_declaration(self) -> Declaration:
        """Parse DEC RECORD declaration: RECORD /type_name/ var1, var2, ..."""
        self.advance()  # consume RECORD
        # Read /type_name/
        type_name = ""
        if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
            self.advance()  # consume /
            if self.peek().kind == TokenKind.IDENTIFIER:
                type_name = self.advance().value
            if self.match(TokenKind.OPERATOR, "/") or self.match(TokenKind.DELIMITER, "/"):
                self.advance()  # consume /

        decl = Declaration(
            var_type=f"TYPE({type_name})",
            source_file=self.source_file,
        )

        # Parse variable list (e.g., pt, pts(3))
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self.peek().kind == TokenKind.IDENTIFIER:
                var_name = self.advance().value
                dim = []
                # Check for array dimension: name(dim)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    # Read dimension expression (simplified: expect integer literal)
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        dim.append(int(self.advance().value))
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        dim.append(self.advance().value)
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                vi = VariableInfo(name=var_name, dimension=dim)
                vi.fortran_type = FortranType.from_decl(
                    f"TYPE({type_name})", 0, 0, dim,
                )
                decl.variables.append(vi)
            else:
                break
        self.skip_to_eol()
        decl.fortran_type = FortranType.from_decl(
            f"TYPE({type_name})", 0, 0, None,
        )
        return decl

    def _parse_identifier_list(self) -> list:
        """Parse a comma-separated list of identifiers."""
        result = []
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self.peek().kind == TokenKind.IDENTIFIER:
                result.append(self.advance().value)
            else:
                break
        self.skip_to_eol()
        return result

    def parse_interface(self) -> ASTNode:
        """Parse INTERFACE [name] ... END INTERFACE block."""
        self.advance()  # consume INTERFACE
        name = ""
        # Check for named interface (INTERFACE name)
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        elif (self.peek().kind == TokenKind.KEYWORD and
              self.peek().value.upper() in ("OPERATOR", "ASSIGNMENT")):
            # interface operator(+) or interface assignment(=)
            kind = self.advance().value.upper()  # OPERATOR or ASSIGNMENT
            name = kind.lower()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # consume (
                op_tok = self.peek()
                if op_tok.kind == TokenKind.OPERATOR:
                    self.advance()
                    name = f"{kind.lower()}({op_tok.value})"
                self.expect(TokenKind.DELIMITER, ")")
        self.skip_to_eol()

        from src.ast_nodes import InterfaceBlock
        iface = InterfaceBlock(name=name, source_file=self.source_file)

        # Parse body until END INTERFACE
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            # Check for END [INTERFACE]
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "INTERFACE":
                    self.advance()
                    if self.peek().kind == TokenKind.IDENTIFIER:
                        self.advance()
                    self.skip_to_eol()
                    break
                # Otherwise this is END of a contained subroutine/function —
                # skip END [SUBROUTINE/FUNCTION] [name] and continue
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                if self.peek().kind == TokenKind.IDENTIFIER:
                    self.advance()
                self.skip_to_eol()
                continue
            # MODULE PROCEDURE name
            if (self.match(TokenKind.KEYWORD, "MODULE") and
                self.pos + 1 < len(self.tokens) and
                self.tokens[self.pos + 1].kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and
                self.tokens[self.pos + 1].value.upper() == "PROCEDURE"):
                self.advance()  # MODULE
                self.advance()  # PROCEDURE
                if self.peek().kind == TokenKind.IDENTIFIER:
                    proc_name = self.advance().value
                    iface.procedures.append(proc_name)
                self.skip_to_eol()
            else:
                self.skip_to_eol()
        return iface

    # ── USE statement ─────────────────────────────────────────

    def parse_use(self) -> UseStmt:
        """Parse USE statement.
        
        Syntax:
            USE module_name
            USE module_name, rename_list
            USE module_name, ONLY: only_list
        
        where rename_list/only_list items:
            name
            local_name => original_name
        """
        self.advance()  # consume USE
        self.skip_eol()
        
        module_name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            module_name = self.advance().value.upper()
        
        only_flag = False
        rename_pairs = []
        
        # Check for comma-separated clauses
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()  # consume ','
            self.skip_eol()
            
            # Check for ONLY:
            if self.match(TokenKind.KEYWORD, "ONLY"):
                self.advance()  # consume ONLY
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()  # consume ':'
                only_flag = True
            
            self.skip_eol()
            
            # Parse rename/only list
            while True:
                if self.peek().kind in (TokenKind.EOL, TokenKind.EOF):
                    break
                # Check for end of statement
                if self.match(TokenKind.KEYWORD, "END"):
                    break
                    
                # Parse next item: name or local_name => original_name
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    name1 = self.advance().value
                    
                    # Check for => (rename)
                    if (self.match(TokenKind.OPERATOR, "=") and 
                        self._peek_next_kind() == TokenKind.OPERATOR and 
                        self._peek_next_value() == ">"):
                        self.advance()  # consume '='
                        self.advance()  # consume '>'
                        original_name = ""
                        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                            original_name = self.advance().value
                        rename_pairs.append((name1, original_name))
                    else:
                        # Simple name, no rename
                        rename_pairs.append((name1, name1))
                
                # Check for comma separator (consume and continue)
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()  # consume ','
                    continue
                else:
                    break
        
        self.skip_to_eol()
        
        node = UseStmt(
            module_name=module_name,
            only_flag=only_flag,
            rename_pairs=rename_pairs
        )
        return node

    # ── Statements ─────────────────────────────────────────────

    def parse_statement(self) -> Optional[ASTNode]:
        """Parse a single statement."""
        # Drain any pending declarations from multi-block COMMON
        if hasattr(self, '_pending_decls') and self._pending_decls:
            return self._pending_decls.pop(0)

        tok = self.peek()

        if tok.kind == TokenKind.EOF:
            return None

        # Handle labeled statements
        label = None
        if tok.kind == TokenKind.LABEL:
            label = int(self.advance().value)
            tok = self.peek()

        if tok.kind != TokenKind.KEYWORD and tok.kind != TokenKind.IDENTIFIER:
            # Not a statement we recognize
            return None

        value = tok.value.upper() if tok.kind == TokenKind.KEYWORD else ""

        # Assignments: handle both IDENTIFIER and KEYWORD-as-identifier (e.g., FMT, UNIT, STAT)
        if tok.kind == TokenKind.IDENTIFIER:
            return self.parse_assignment_or_call()

        # Handle INTERFACE blocks
        if value == "INTERFACE":
            return self.parse_interface()

        if tok.kind == TokenKind.KEYWORD and value not in (
            "INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE",
            "DIMENSION", "COMMON", "PARAMETER", "IMPLICIT", "SAVE",
            "EXTERNAL", "INTRINSIC", "DATA", "EQUIVALENCE", "POINTER",
            "IF", "DO", "GOTO", "GO", "CALL", "RETURN", "STOP", "PAUSE",
            "CONTINUE", "CYCLE", "EXIT", "END", "PROGRAM", "SUBROUTINE",
            "FUNCTION", "MODULE", "READ", "WRITE", "PRINT",
            "OPEN", "CLOSE", "REWIND", "BACKSPACE", "ENDFILE", "INQUIRE",
            "FORMAT", "WHERE", "FORALL", "SELECT", "ALLOCATE", "DEALLOCATE",
            "NULLIFY", "ASSIGN", "ENTRY", "NAMELIST", "ELSE", "ELSEIF", "ENDIF",
            "ENDDO", "CASE", "CONTAINS", "USE", "INCLUDE", "TYPE",
            "DOUBLECOMPLEX", "STRUCTURE", "RECORD",
        ):
            return self.parse_assignment_or_call()

        # Fortran allows keywords as variable names (e.g., `if = expr` with implicit typing).
        # If a keyword is immediately followed by `=`, treat it as an assignment.
        saved = self.pos
        self.advance()  # peek past the keyword to check what follows
        after_keyword = self.peek() if self.pos < len(self.tokens) else None
        self.pos = saved
        if after_keyword and after_keyword.kind == TokenKind.OPERATOR and after_keyword.value == "=":
            return self.parse_assignment_or_call()
        # Also check for `(` after certain keywords that can be used as variable names.
        # E.g. MODULE(3) = expr is an array assignment (MODULE is a variable), not a
        # MODULE statement.  MODULE never takes `(` syntactically as a keyword statement.
        if after_keyword and after_keyword.kind == TokenKind.DELIMITER and after_keyword.value == "(":
            if value == "MODULE":
                return self.parse_assignment_or_call()

        # Keyword statements
        if value == "STRUCTURE":
            return self.parse_structure_block()
        elif value == "RECORD":
            return self.parse_record_declaration()
        elif value in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER", "BYTE", "TYPE", "DOUBLECOMPLEX"):
            return self.parse_declaration()
        elif value == "DIMENSION":
            return self.parse_dimension()
        elif value == "COMMON":
            return self.parse_common()  # returns list; callers must handle
        elif value == "ENTRY":
            return self.parse_entry()
        elif value == "NAMELIST":
            return self.parse_namelist()
        elif value == "PARAMETER":
            return self.parse_parameter()
        elif value == "IMPLICIT":
            return self.parse_implicit()
        elif value == "SAVE":
            # Look ahead to distinguish:
            #   SAVE a, b, c        → SAVE statement (attribute)
            #   SAVE(1, I) = expr   → array assignment (user variable named SAVE)
            toks = self.tokens
            if (self.pos + 2 < len(toks) and
                toks[self.pos + 1].kind == TokenKind.DELIMITER and
                toks[self.pos + 1].value == "("):
                depth = 1
                scan = self.pos + 2
                while depth > 0 and scan < len(toks):
                    t = toks[scan]
                    if t.kind == TokenKind.DELIMITER:
                        if t.value == "(": depth += 1
                        elif t.value == ")": depth -= 1
                    scan += 1
                # After ), look for =
                if depth == 0 and scan < len(toks) and toks[scan].kind == TokenKind.OPERATOR and toks[scan].value == "=":
                    return self.parse_assignment_or_call()
            return self.parse_save()
        elif value == "EXTERNAL":
            return self.parse_external()
        elif value == "INTRINSIC":
            return self.parse_intrinsic()
        elif value == "DATA":
            # Look ahead to distinguish:
            #   DATA (vars, i=1,N) /vals/  → implied-DO (DATA statement)
            #   data(i,j) = expr           → array assignment
            saved = self.pos
            self.advance()  # consume DATA
            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
                # Scan forward to find matching ')' and check what follows
                depth = 1
                look_pos = self.pos + 1
                while depth > 0 and look_pos < len(self.tokens):
                    t = self.tokens[look_pos]
                    if t.kind == TokenKind.DELIMITER:
                        if t.value == "(":
                            depth += 1
                        elif t.value == ")":
                            depth -= 1
                    look_pos += 1
                if depth == 0 and look_pos < len(self.tokens):
                    after = self.tokens[look_pos]
                    # )/ → DATA implied-DO; )= → array assignment data(i,j)=...
                    if after.kind in (TokenKind.DELIMITER, TokenKind.OPERATOR) and after.value == "/":
                        self.pos = saved
                        return self.parse_data()
                    if after.kind == TokenKind.OPERATOR and after.value == "=":
                        self.pos = saved
                        return self.parse_assignment_or_call()
            self.pos = saved
            return self.parse_data()
        elif value == "EQUIVALENCE":
            return self.parse_equivalence()
        elif value == "POINTER":
            return self.parse_pointer()
        elif value == "IF":
            return self.parse_if()
        elif value == "DO":
            return self.parse_do()
        elif value == "GOTO" or value == "GO":
            return self.parse_goto()
        elif value == "CALL":
            return self.parse_call()
        elif value == "RETURN":
            return self.parse_return()
        elif value == "STOP":
            return self.parse_stop()
        elif value == "PAUSE":
            return self.parse_pause()
        elif value == "ALLOCATE":
            return self.parse_allocate()
        elif value == "DEALLOCATE":
            return self.parse_deallocate()
        elif value == "NULLIFY":
            return self.parse_nullify()
        elif value == "CONTINUE":
            self.advance()
            stmt = ASTNode(NodeType.CONTINUE)
            if label:
                stmt.label = label
            return stmt
        elif value == "CYCLE":
            self.advance()
            stmt = ASTNode(NodeType.CYCLE)
            if label:
                stmt.label = label
            # Optional construct name: "CYCLE outer"
            if self.peek().kind == TokenKind.IDENTIFIER:
                stmt.loop_name = self.advance().value
            return stmt
        elif value == "EXIT":
            self.advance()
            stmt = ASTNode(NodeType.EXIT)
            if label:
                stmt.label = label
            # Optional construct name: "EXIT outer"
            if self.peek().kind == TokenKind.IDENTIFIER:
                name = self.advance().value
                stmt.loop_name = name
            return stmt
        elif value in ("READ", "WRITE", "PRINT", "OPEN", "CLOSE", "REWIND",
                      "BACKSPACE", "ENDFILE", "INQUIRE"):
            return self.parse_io()
        elif value == "FORMAT":
            return self.parse_format()
        elif value == "ENTRY":
            return self.parse_entry()
        elif value == "ASSIGN":
            return self.parse_assign()
        elif value == "USE":
            return self.parse_use()
        elif value == "WHERE":
            return self.parse_where()
        elif value == "FORALL":
            return self.parse_forall()
        elif value == "SELECT":
            return self._parse_select()
        elif value == "WRITE":
            return self.parse_io()
        elif value == "READ":
            return self.parse_io()
        else:
            # Unknown statement, skip
            self.advance()
            self.skip_to_eol()
            return None

    # ── Declarations ───────────────────────────────────────────

    def parse_declaration(self) -> Declaration:
        """Parse type declaration: INTEGER, REAL, DOUBLE PRECISION, TYPE(name), etc."""
        type_token = self.advance()
        var_type = type_token.value.upper()

        # Handle DOUBLE PRECISION / DOUBLE COMPLEX
        if var_type == "DOUBLE":
            if self.match(TokenKind.KEYWORD, "PRECISION"):
                self.advance()
                var_type = "DOUBLE PRECISION"
            elif self.match(TokenKind.KEYWORD, "COMPLEX"):
                self.advance()
                var_type = "DOUBLE COMPLEX"
        elif var_type == "DOUBLECOMPLEX":
            var_type = "DOUBLE COMPLEX"

        # Handle TYPE(name) — parse the type name and reset var_type
        if var_type == "TYPE" and self.match(TokenKind.DELIMITER, "("):
            self.advance()  # consume (
            type_name = ""
            if self.peek().kind == TokenKind.IDENTIFIER:
                type_name = self.advance().value
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
            var_type = f"TYPE({type_name})"

        # Handle CHARACTER*n or CHARACTER(LEN=N, KIND=N, ...)
        length = 0
        if var_type == "CHARACTER":
            if self.match(TokenKind.OPERATOR, "*"):
                self.advance()
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    length = int(self.advance().value)
                elif self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
                    self.advance()  # (
                    if self.peek().value.upper() == "LEN":
                        self.advance()  # LEN
                        if self.match(TokenKind.DELIMITER, "="):
                            self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        length = int(self.advance().value)
                    elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                        self.advance()
                        if self.peek().kind == TokenKind.IDENTIFIER:
                            self.advance()  # (*) with variable name
                            length = -1
                        elif self.peek().kind == TokenKind.DELIMITER and self.peek().value == ")":
                            # CHARACTER*(*) without variable name — assumed length
                            length = -1
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        ident = self.advance().value
                        # Try to resolve from PARAMETER values
                        if ident.lower() in self._param_values:
                            length = self._param_values[ident.lower()]
                        else:
                            length = -1  # variable length
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
            elif self.match(TokenKind.DELIMITER, "("):
                # Handle character(len=N, kind=M) or character(kind=M, len=N) without *
                self.advance()  # consume (
                char_kind = None
                char_len = None
                # Parse kind/len specifiers in any order, separated by commas
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind in (TokenKind.EOF, TokenKind.EOL):
                        break
                    if self.peek().value.upper() in ("KIND", "LEN"):
                        spec_name = self.advance().value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()  # consume =
                        if self.peek().kind == TokenKind.INTEGER_LIT:
                            val = int(self.advance().value)
                        elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == '*':
                            self.advance()  # consume *
                            val = -1  # assumed length: LEN=*
                        elif self.peek().kind == TokenKind.IDENTIFIER:
                            ident = self.advance().value
                            if ident.lower() in self._param_values:
                                val = self._param_values[ident.lower()]
                            else:
                                val = ident  # Keep as string for later resolution
                        else:
                            val = 0
                        if spec_name == "KIND":
                            char_kind = val
                        else:
                            char_len = val
                    elif self.peek().kind == TokenKind.INTEGER_LIT:
                        # CHARACTER(N) shorthand without LEN= or KIND=
                        char_len = int(self.advance().value)
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        ident = self.advance().value
                        if ident.lower() in self._param_values:
                            char_len = self._param_values[ident.lower()]
                        else:
                            char_len = -1  # variable length
                    else:
                        self.advance()  # skip unexpected token
                    # Consume comma separator (but not closing paren)
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    # Check for closing paren after comma
                    if self.match(TokenKind.DELIMITER, ")"):
                        break
                # Consume the ')'
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                if char_kind is not None:
                    if isinstance(char_kind, int):
                        kind = char_kind
                if char_len is not None:
                    if isinstance(char_len, int):
                        length = char_len
                    else:
                        length = -1  # variable/unresolved length

        # Handle *kind: INTEGER*4, REAL*8, etc.
        kind = 0
        # Handle type(kind=N): REAL(kind=4), INTEGER(kind=8), etc.
        # Skip for TYPE(name) — already consumed the (name) part above
        if not var_type.startswith("TYPE(") and self.match(TokenKind.DELIMITER, "("):
            self.advance()  # consume '('
            if self.peek().value.upper() == "KIND":
                self.advance()  # KIND
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()  # =
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    kind = int(self.advance().value)
                elif self.peek().kind == TokenKind.IDENTIFIER:
                    ident = self.advance().value
                    if ident.lower() in self._param_values:
                        kind = self._param_values[ident.lower()]
                    # else: leave kind=0 (unresolved)
            # Skip to ')'
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind in (TokenKind.EOF, TokenKind.EOL):
                    break
                self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
        elif self.match(TokenKind.OPERATOR, "*"):
            self.advance()
            if self.peek().kind == TokenKind.INTEGER_LIT:
                kind = int(self.advance().value)
                # COMPLEX*N: N is total storage bytes, component kind = N/2
                # (e.g., COMPLEX*8 = 8 total bytes = 2 × 4-byte components → kind=4)
                if var_type == "COMPLEX":
                    kind = kind // 2

        decl = Declaration(var_type=var_type, kind=kind, length=length)

        # Handle F90 attributes before :: 
        captured_attrs = []
        while self.match(TokenKind.DELIMITER, ","):
            self.advance()  # consume ','
            # Capture attribute like intent(in), dimension(:), allocatable, parameter, etc.
            if self.peek().kind == TokenKind.IDENTIFIER or self.peek().kind == TokenKind.KEYWORD:
                attr_name = self.advance().value
                attr_upper = attr_name.upper()
                # Capture ALLOCATABLE attribute
                if attr_upper == "ALLOCATABLE":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "OPTIONAL":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "POINTER":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "TARGET":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "SAVE":
                    captured_attrs.append(attr_upper)
                elif attr_upper == "PARAMETER":
                    captured_attrs.append(attr_upper)
                elif attr_upper in ("INTENT",):
                    captured_attrs.append(attr_upper)
                # Capture DIMENSION attribute: dimension(d1, d2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    if attr_upper == "DIMENSION":
                        # Parse dimension bounds
                        dims = []
                        while not self.match(TokenKind.DELIMITER, ")"):
                            if self.match(TokenKind.DELIMITER, ","):
                                self.advance()
                                continue
                            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                                self.advance()
                                dims.append([":"])
                            else:
                                bound = self.parse_expression()
                                if bound is not None:
                                    if self.match(TokenKind.DELIMITER, ":"):
                                        self.advance()
                                        upper = self.parse_expression()
                                        dims.append([bound, upper if upper is not None else ":"])
                                    else:
                                        dims.append([bound])
                                else:
                                    break
                            if self.match(TokenKind.DELIMITER, ","):
                                self.advance()
                        self.expect(TokenKind.DELIMITER, ")")
                        if dims:
                            decl.dimension = dims
                    else:
                        # Skip attribute args for non-dimension attributes
                        depth = 1
                        while depth > 0 and self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                            t = self.peek()
                            if t.kind == TokenKind.DELIMITER and t.value == "(":
                                depth += 1
                            elif t.kind == TokenKind.DELIMITER and t.value == ")":
                                depth -= 1
                            self.advance()
        if captured_attrs:
            decl.attributes = captured_attrs

        # Handle :: syntax (F90)
        # Colon is tokenized as DELIMITER, not OPERATOR
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()  # second ':'

        # Parse variable list
        self._parse_variable_list(decl)

        # Store PARAMETER values for later KIND resolution
        if "PARAMETER" in captured_attrs:
            for _vi in decl.variables:
                if _vi.initial_value is not None and isinstance(_vi.initial_value, (Literal, UnaryOp, BinaryOp, FunctionCall)):
                    _resolved = self._eval_param_expr(_vi.initial_value)
                    if _resolved is not None:
                        self._param_values[_vi.name.lower()] = _resolved

        # Populate structured type info for real type declarations
        _meta_types = {"COMMON", "NAMELIST", "PARAMETER", "IMPLICIT", "EXTERNAL", ""}
        if var_type not in _meta_types:
            decl.fortran_type = FortranType.from_decl(
                var_type, kind, length, decl.dimension,
            )
            # Also annotate each variable with the declaration-level type
            decl_base = var_type
            decl_kind = kind
            decl_len = length
            for _vi in decl.variables:
                _vi.fortran_type = FortranType.from_decl(
                    decl_base, decl_kind, _vi.char_len or decl_len, _vi.dimension,
                )

        return decl

    def _parse_variable_list(self, decl: Declaration):
        """Parse comma-separated variable list with optional dimensions."""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.KEYWORD, "CALL"):
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue

            tok = self.peek()
            # Stop at initialization operators (=, =>)
            if tok.kind == TokenKind.OPERATOR and tok.value in ("=", ">"):
                break
            # Skip :: (F90 double-colon separator)
            if tok.kind == TokenKind.DELIMITER and tok.value == ":":
                self.advance()
                if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                    self.advance()
                continue
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name_tok = self.advance()
                name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
                # Fortran ignores spaces within identifiers: merge consecutive
                # IDENTIFIER/KEYWORD/INTEGER_LIT tokens into a single name.
                # BUT: two adjacent bare IDENTIFIER tokens are separate vars,
                # e.g. "real*8 uvect0 sfdamvect1" has two variables.
                _is_ident_name = name_tok.kind == TokenKind.IDENTIFIER
                while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                    if _is_ident_name and self.peek().kind == TokenKind.IDENTIFIER:
                        break  # two bare identifiers = separate variables
                    _next = self.advance()
                    _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
                    name += _part
                    if _next.kind == TokenKind.KEYWORD:
                        _is_ident_name = False
                dims = []
                # Helper to read a dimension bound expression until a delimiter
                def _read_dim_expr():
                    """Read tokens of a dimension bound expression until a delimiter
                    (',' ')' ':') is encountered. Returns int for integer values,
                    str for compound expressions like 'sz-2'."""
                    parts = []
                    while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                        tok = self.peek()
                        if tok.kind == TokenKind.DELIMITER and tok.value in (",", ")", ":"):
                            break
                        parts.append(self.advance().value)
                    if not parts:
                        return None
                    combined = "".join(parts)
                    try:
                        return int(combined)
                    except ValueError:
                        return combined
                # Check for array dimensions: name(dim1, dim2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                            # assumed-shape dimension (no explicit lower bound)
                            self.advance()
                            dims.append([":"])
                        else:
                            bound = _read_dim_expr()
                            if bound is None:
                                break
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                upper = _read_dim_expr()
                                dims.append([bound, upper if upper is not None else ":"])
                            else:
                                dims.append([bound])
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()

                # Check for *length on individual variable: var*len
                var_len = decl.length
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        var_len = int(self.advance().value)
                    elif (self.peek().kind == TokenKind.DELIMITER and
                          self.peek().value == "("):
                        # CHARACTER*(*) assumed-length or CHARACTER*(var) variable-length
                        # e.g., character str2*(*), character strings*(size)(dim)
                        self.advance()  # consume (
                        if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                            self.advance()  # consume * — assumed-length
                            var_len = -1  # sentinel for assumed-length
                        elif self.peek().kind == TokenKind.IDENTIFIER:
                            ident = self.advance().value  # consume the variable name
                            # Try to resolve from PARAMETER values
                            if ident.lower() in self._param_values:
                                var_len = self._param_values[ident.lower()]
                            else:
                                var_len = -1  # assumed-length
                        if self.match(TokenKind.DELIMITER, ")"):
                            self.advance()  # consume )

                # Check for array dimensions after *len: name*len(dim1, dim2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                            self.advance()
                            dims.append([":"])
                        else:
                            bound = _read_dim_expr()
                            if bound is None:
                                break
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                upper = _read_dim_expr()
                                dims.append([bound, upper if upper is not None else ":"])
                            else:
                                dims.append([bound])
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                vi = VariableInfo(name=name, dimension=dims, char_len=var_len)
                # Check for inline DATA initializer: name / value /
                if (self.match(TokenKind.DELIMITER, "/") or
                    self.match(TokenKind.OPERATOR, "/")):
                    self.advance()
                    # Parse the initializer value
                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                             TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT):
                        val_node = self.parse_literal()
                        vi.initial_value = val_node
                    elif self.peek().kind == TokenKind.HOLLERITH:
                        h_val = self.advance().value
                        vi.initial_value = Literal(value=h_val, lit_type="HOLLERITH")
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        name_val = self.advance().value
                        vi.initial_value = name_val
                    # Expect closing /
                    if (self.match(TokenKind.DELIMITER, "/") or
                        self.match(TokenKind.OPERATOR, "/")):
                        self.advance()
                # Check for F90 inline initializer: name = value
                # (e.g., TYPE(config) :: cfg2 = config(mode=2, ...))
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()  # consume =
                    val_node = self.parse_expression()
                    if val_node is not None:
                        vi.initial_value = val_node
                decl.variables.append(vi)
            else:
                break

    def _parse_common_variable_list(self, decl: Declaration):
        """Parse COMMON variable list, stopping at /blockname/ delimiters.

        Like _parse_variable_list, but before consuming a '/' as an inline
        DATA initializer, checks whether it begins a /blockname/ pattern
        (keyword or identifier followed by '/').  If so, returns immediately
        so the caller (parse_common) can start the next COMMON block.
        """
        def _is_blockname_at(pos):
            """Check if tokens at pos start a /name/ COMMON block delimiter."""
            return (pos + 2 < len(self.tokens)
                    and self.tokens[pos].kind == TokenKind.OPERATOR and self.tokens[pos].value == "/"
                    and self.tokens[pos + 1].kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD)
                    and self.tokens[pos + 2].kind == TokenKind.OPERATOR and self.tokens[pos + 2].value == "/")

        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.KEYWORD, "CALL"):
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue

            tok = self.peek()
            # Stop at initialization operators (=, =>)
            if tok.kind == TokenKind.OPERATOR and tok.value in ("=", ">"):
                break
            # Skip :: (F90 double-colon separator)
            if tok.kind == TokenKind.DELIMITER and tok.value == ":":
                self.advance()
                if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                    self.advance()
                continue
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name_tok = self.advance()
                name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
                # Fortran ignores spaces within identifiers: merge consecutive
                # IDENTIFIER/KEYWORD/INTEGER_LIT tokens into a single name.
                # BUT: two adjacent bare IDENTIFIER tokens are separate vars,
                # e.g. "real*8 uvect0 sfdamvect1" has two variables.
                _is_ident_name = name_tok.kind == TokenKind.IDENTIFIER
                while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                    if _is_ident_name and self.peek().kind == TokenKind.IDENTIFIER:
                        break  # two bare identifiers = separate variables
                    _next = self.advance()
                    _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
                    name += _part
                    if _next.kind == TokenKind.KEYWORD:
                        _is_ident_name = False
                dims = []
                # Helper to read a dimension bound expression until a delimiter
                def _read_dim_expr():
                    """Read tokens of a dimension bound expression until a delimiter
                    (',' ')' ':') is encountered. Returns int for integer values,
                    str for compound expressions like 'sz-2'."""
                    parts = []
                    while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                        tok = self.peek()
                        if tok.kind == TokenKind.DELIMITER and tok.value in (",", ")", ":"):
                            break
                        parts.append(self.advance().value)
                    if not parts:
                        return None
                    combined = "".join(parts)
                    try:
                        return int(combined)
                    except ValueError:
                        return combined
                # Check for array dimensions: name(dim1, dim2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                            # assumed-shape dimension (no explicit lower bound)
                            self.advance()
                            dims.append([":"])
                        else:
                            bound = _read_dim_expr()
                            if bound is None:
                                break
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                upper = _read_dim_expr()
                                dims.append([bound, upper if upper is not None else ":"])
                            else:
                                dims.append([bound])
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()

                # Check for *length on individual variable: var*len
                var_len = decl.length
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        var_len = int(self.advance().value)
                    elif (self.peek().kind == TokenKind.DELIMITER and
                          self.peek().value == "("):
                        # CHARACTER*(*) assumed-length or CHARACTER*(var) variable-length
                        # e.g., character str2*(*), character strings*(size)(dim)
                        self.advance()  # consume (
                        if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                            self.advance()  # consume * — assumed-length
                            var_len = -1  # sentinel for assumed-length
                        elif self.peek().kind == TokenKind.IDENTIFIER:
                            ident = self.advance().value  # consume the variable name
                            # Try to resolve from PARAMETER values
                            if ident.lower() in self._param_values:
                                var_len = self._param_values[ident.lower()]
                            else:
                                var_len = -1  # assumed-length
                        if self.match(TokenKind.DELIMITER, ")"):
                            self.advance()  # consume )

                # Check for array dimensions after *len: name*len(dim1, dim2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                            self.advance()
                            dims.append([":"])
                        else:
                            bound = _read_dim_expr()
                            if bound is None:
                                break
                            if self.match(TokenKind.DELIMITER, ":"):
                                self.advance()
                                upper = _read_dim_expr()
                                dims.append([bound, upper if upper is not None else ":"])
                            else:
                                dims.append([bound])
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
                vi = VariableInfo(name=name, dimension=dims, char_len=var_len)
                # Before treating '/' as inline DATA init, check if it's a
                # COMMON block delimiter like /SYSTEM/.
                if _is_blockname_at(self.pos):
                    decl.variables.append(vi)
                    return  # let parse_common() start the next block
                # Check for inline DATA initializer: name / value /
                if (self.match(TokenKind.DELIMITER, "/") or
                    self.match(TokenKind.OPERATOR, "/")):
                    self.advance()
                    # ... but also re-check for /blockname/ that the initial
                    # '/' match may have consumed.  This happens when a
                    # COMMON like /BLANK/ a,b has the blockname /BLANK/
                    # parsed as a variable name followed by inline DATA init.
                    # After consuming the / after a variable, peek ahead to
                    # see if it's a /blockname/ pattern.
                    if _is_blockname_at(self.pos):
                        # Oops — this wasn't inline DATA, it was a block delimiter.
                        # Discard the initial_value and return.
                        vi.initial_value = None
                        decl.variables.append(vi)
                        return
                    # Parse the initializer value
                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                             TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT):
                        val_node = self.parse_literal()
                        vi.initial_value = val_node
                    elif self.peek().kind == TokenKind.HOLLERITH:
                        h_val = self.advance().value
                        vi.initial_value = Literal(value=h_val, lit_type="HOLLERITH")
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        name_val = self.advance().value
                        vi.initial_value = name_val
                    # Expect closing /
                    if (self.match(TokenKind.DELIMITER, "/") or
                        self.match(TokenKind.OPERATOR, "/")):
                        self.advance()
                    else:
                        # No closing '/'. This means the '/' was NOT inline DATA.
                        # Restore initial_value — the value we consumed was the
                        # start of a variable name in the next block.
                        vi.initial_value = None
                # Check for F90 inline initializer: name = value
                # (e.g., TYPE(config) :: cfg2 = config(mode=2, ...))
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()  # consume =
                    val_node = self.parse_expression()
                    if val_node is not None:
                        vi.initial_value = val_node
                decl.variables.append(vi)
            else:
                break

    def parse_dimension(self) -> Declaration:
        """Parse DIMENSION statement."""
        self.advance()  # DIMENSION
        decl = Declaration(var_type="")
        self._parse_variable_list(decl)
        # For DIMENSION, we just record dimension info
        return decl

    def _read_slash_name(self) -> str:
        """Read a name between two /'s (COMMON block name, NAMELIST group name).
        Fortran ignores spaces within a //-delimited name, so /L15 L8/ is /L15L8/."""
        self.advance()  # consume opening /
        name_parts = []
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            if self.match(TokenKind.OPERATOR, "/"):
                self.advance()  # consume closing /
                break
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name_parts.append(self.advance().value)
            else:
                self.advance()  # skip unexpected tokens
        return "".join(name_parts)

    def parse_common(self) -> ASTNode:
        """Parse COMMON statement (possibly multi-block).

        Handles multi-block COMMON:
          COMMON /BLANK/ a,b /SYSTEM/ c,d   → 2 Declaration nodes

        Returns the first Declaration.  Additional blocks are stored
        in self._pending_decls (list) for parse_statement to drain.
        """
        self.advance()  # COMMON
        first_decl = None
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            common_name = None
            is_blank = False
            if self.match(TokenKind.OPERATOR, "/"):
                common_name = self._read_slash_name()
            elif self.match(TokenKind.OPERATOR, "//"):
                # Blank COMMON: common // name
                self.advance()
                common_name = ""  # blank COMMON
                is_blank = True
            else:
                # No /blockname/ — this is a blank COMMON without //,
                # e.g. "COMMON nums(2)" (the block itself is unnamed).
                common_name = ""
                is_blank = True

            decl = Declaration(var_type="COMMON")
            decl.common_name = common_name
            self._parse_common_variable_list(decl)
            if first_decl is None:
                first_decl = decl
            else:
                # Add extra blocks to the pending list
                if not hasattr(self, '_pending_decls'):
                    self._pending_decls = []
                self._pending_decls.append(decl)

            if is_blank:
                # Blank COMMON without //: all variables read, no more blocks.
                break
        return first_decl

    def parse_namelist(self) -> Declaration:
        """Parse NAMELIST statement: namelist /group_name/ var1, var2, ..."""
        self.advance()  # NAMELIST
        # Expect /group_name/ (with possible spaces in name)
        nml_name = ""
        if self.match(TokenKind.OPERATOR, "/"):
            nml_name = self._read_slash_name()
        decl = Declaration(var_type="NAMELIST")
        decl.common_name = nml_name
        if nml_name:
            self._namelist_groups.add(nml_name.lower())
        self._parse_variable_list(decl)
        return decl

    def parse_parameter(self) -> Declaration:
        """Parse PARAMETER statement."""
        self.advance()  # PARAMETER
        decl = Declaration(var_type="PARAMETER")
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            if self.peek().kind != TokenKind.IDENTIFIER:
                self.advance()
                continue
            name = self.advance().value
            if self.match(TokenKind.OPERATOR, "="):
                self.advance()
                value = self.parse_expression()
            else:
                value = None
            # Store numeric PARAMETER values for CHARACTER length resolution
            if isinstance(value, Literal) and value.lit_type == "INTEGER":
                try:
                    self._param_values[name.lower()] = int(value.value)
                except (ValueError, TypeError):
                    pass
            else:
                # Try to recursively resolve compound expressions (e.g., size=base-1)
                resolved = self._eval_param_expr(value)
                if resolved is not None:
                    self._param_values[name.lower()] = resolved
            decl.variables.append(VariableInfo(name=name, initial_value=value))
        return decl

    def parse_implicit(self) -> Declaration:
        """Parse IMPLICIT statement.  Returns a Declaration node with
        implicit_rules populated: {first_letter: Fortran_type}.

        Examples:
            IMPLICIT NONE                    → implicit_rules = {}   (marker)
            IMPLICIT DOUBLE PRECISION (A-Z)  → {'a':'DOUBLE PRECISION', ...}
            IMPLICIT INTEGER (I-N), REAL (A-H, O-Z)
        """
        self.advance()  # IMPLICIT
        if self.match(TokenKind.KEYWORD, "NONE"):
            self.advance()
            # IMPLICIT NONE is a special marker — empty dict means "strict"
            return Declaration(var_type="IMPLICIT", implicit_rules={})

        rules: dict = {}
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            # Parse type: INTEGER, REAL, DOUBLE PRECISION, etc.
            type_tok = self.advance()
            var_type = type_tok.value.upper()
            if var_type == "DOUBLE":
                if self.match(TokenKind.KEYWORD, "PRECISION"):
                    self.advance()
                    var_type = "DOUBLE PRECISION"
                elif self.match(TokenKind.KEYWORD, "COMPLEX"):
                    self.advance()
                    var_type = "DOUBLE COMPLEX"

            # Parse optional kind: *4, *8
            kind = 0
            if self.match(TokenKind.OPERATOR, "*"):
                self.advance()
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    kind = int(self.advance().value)

            # Parse letter range(s) in parens: (A-Z) or (A-H, O-Z)
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    tok = self.advance()
                    letter1 = tok.value.lower()
                    if self.match(TokenKind.OPERATOR, "-"):
                        self.advance()
                        letter2 = self.advance().value.lower()
                    else:
                        letter2 = letter1
                    for c in range(ord(letter1), ord(letter2) + 1):
                        rules[chr(c)] = var_type
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()

            # Next rule or end
            if not self.match(TokenKind.DELIMITER, ","):
                break
            self.advance()  # consume ','

        return Declaration(var_type="IMPLICIT", implicit_rules=rules)

    def parse_save(self) -> ASTNode:
        """Parse SAVE statement.
        Returns a Declaration node with is_saved flag on each variable.
        """
        self.advance()
        if self.match(TokenKind.EOL) or self.match(TokenKind.EOF):
            self.skip_to_eol()
            # SAVE without list means save all eligible variables
            return ASTNode(NodeType.DECLARATION)
        # SAVE with list: save a, b, c
        from src.ast_nodes import Declaration as DeclNode
        vars_list = []
        while not self.match(TokenKind.EOL) and not self.match(TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            tok = self.peek()
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                self.advance()
                var_name = tok.value.lower() if tok.kind == TokenKind.KEYWORD else tok.value
                vars_list.append({"name": var_name, "dimension": [],
                                  "initial_value": None, "char_len": 0,
                                  "var_type": "", "is_saved": True})
            else:
                break
        node = DeclNode()
        node.__dict__["__type__"] = "Declaration"
        node.__dict__["var_type"] = "SAVE"
        node.__dict__["variables"] = vars_list
        return node

    def parse_external(self) -> ASTNode:
        """Parse EXTERNAL statement.
        Returns a Declaration node with var_type='EXTERNAL' and variables
        containing the names of external subroutines/functions."""
        self.advance()  # EXTERNAL
        decl = Declaration(var_type="EXTERNAL")
        # Parse comma-separated list of external names (no dimensions)
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            tok = self.peek()
            if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name_tok = self.advance()
                name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
                vi = VariableInfo(name=name)
                decl.variables.append(vi)
            else:
                self.advance()  # skip unexpected tokens
        return decl

    def parse_intrinsic(self) -> ASTNode:
        """Parse INTRINSIC statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.DECLARATION)

    def parse_equivalence(self) -> dict:
        """Parse EQUIVALENCE statement.

        Fortran:  EQUIVALENCE (a, b), (c(9), d), ...
        Each parenthesized group contains variables sharing memory.
        Returns dict with __type__="Equivalence" and groups=[...].
        """
        self.advance()  # consume EQUIVALENCE keyword
        groups = []
        while not self.match(TokenKind.EOL) and not self.match(TokenKind.EOF):
            # Expect '(' to start a group
            if not self.match(TokenKind.DELIMITER, "("):
                break
            self.advance()  # consume '('
            group_vars = []
            # Parse variables within this group until ')'
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                # Parse a variable name (could be IDENTIFIER or KEYWORD like OUT)
                tok = self.peek()
                if tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    self.advance()
                    vname = tok.value
                    indices = []
                    substr_start = None
                    substr_end = None
                    # Check for array indices: name(idx1, idx2, ...)
                    if self.match(TokenKind.DELIMITER, "("):
                        self.advance()  # consume '('
                        # Parse index expressions
                        depth = 1
                        idx_tokens = []
                        while depth > 0 and not self.match(TokenKind.EOF):
                            t = self.peek()
                            if t.kind == TokenKind.DELIMITER and t.value == "(":
                                depth += 1
                                idx_tokens.append(t)
                                self.advance()
                            elif t.kind == TokenKind.DELIMITER and t.value == ")":
                                depth -= 1
                                if depth > 0:
                                    idx_tokens.append(t)
                                self.advance()
                            elif t.kind == TokenKind.EOL:
                                break
                            else:
                                idx_tokens.append(t)
                                self.advance()
                        # Check if the content inside parentheses is a character
                        # substring reference (contains ':') rather than array indices.
                        has_colon = any(t.kind == TokenKind.DELIMITER and t.value == ":" for t in idx_tokens)
                        substr_start = None
                        substr_end = None
                        if has_colon:
                            # Character substring: name(start:end) or name(start:)
                            # Extract start and end from idx_tokens
                            start_val = None
                            end_val = None
                            for i, t in enumerate(idx_tokens):
                                if t.kind == TokenKind.DELIMITER and t.value == ":":
                                    # Token before ':' is start
                                    if i > 0:
                                        st = idx_tokens[i - 1]
                                        if st.kind == TokenKind.INTEGER_LIT:
                                            start_val = {"__type__": "Literal", "value": st.value, "lit_type": "INTEGER"}
                                        else:
                                            start_val = {"__type__": "Identifier", "name": st.value}
                                    # Token after ':' is end
                                    if i + 1 < len(idx_tokens):
                                        et = idx_tokens[i + 1]
                                        if et.kind == TokenKind.INTEGER_LIT:
                                            end_val = {"__type__": "Literal", "value": et.value, "lit_type": "INTEGER"}
                                        else:
                                            end_val = {"__type__": "Identifier", "name": et.value}
                                    break
                            if start_val is not None:
                                substr_start = start_val
                                substr_end = end_val if end_val is not None else start_val
                            indices = []  # No array indices, it's a substring reference
                        else:
                            # For now, parse simple integer indices from the tokens
                            # and leave complex expressions as raw values
                            current = ""
                            for t in idx_tokens:
                                if t.kind == TokenKind.DELIMITER and t.value == ",":
                                    try:
                                        indices.append(int(current.strip()))
                                    except ValueError:
                                        indices.append(current.strip())
                                    current = ""
                                else:
                                    current += t.value
                            if current.strip():
                                try:
                                    indices.append(int(current.strip()))
                                except ValueError:
                                    indices.append(current.strip())
                            # After parsing array indices like s1(1), check for
                            # a following substring reference like (1:1) or (start:end)
                            if self.match(TokenKind.DELIMITER, "("):
                                self.advance()  # consume '('
                                sub_tokens = []
                                while not self.match(TokenKind.DELIMITER, ")") and not self.match(TokenKind.EOF) and not self.match(TokenKind.EOL):
                                    sub_tokens.append(self.advance())
                                self.expect(TokenKind.DELIMITER, ")")
                                # Parse substring start:end from sub_tokens
                                has_colon2 = any(t.kind == TokenKind.DELIMITER and t.value == ":" for t in sub_tokens)
                                if has_colon2:
                                    start_val = None
                                    end_val = None
                                    for i, t in enumerate(sub_tokens):
                                        if t.kind == TokenKind.DELIMITER and t.value == ":":
                                            if i > 0:
                                                st = sub_tokens[i - 1]
                                                if st.kind == TokenKind.INTEGER_LIT:
                                                    start_val = {"__type__": "Literal", "value": st.value, "lit_type": "INTEGER"}
                                                else:
                                                    start_val = {"__type__": "Identifier", "name": st.value}
                                            if i + 1 < len(sub_tokens):
                                                et = sub_tokens[i + 1]
                                                if et.kind == TokenKind.INTEGER_LIT:
                                                    end_val = {"__type__": "Literal", "value": et.value, "lit_type": "INTEGER"}
                                                else:
                                                    end_val = {"__type__": "Identifier", "name": et.value}
                                            break
                                    if start_val is not None:
                                        substr_start = start_val
                                        substr_end = end_val if end_val is not None else start_val
                    entry = {"name": vname, "indices": indices}
                    if substr_start is not None:
                        entry["substr_start"] = substr_start
                        entry["substr_end"] = substr_end
                    group_vars.append(entry)
                else:
                    break
            self.expect(TokenKind.DELIMITER, ")")
            if group_vars:
                groups.append(group_vars)
            # Expect ',' or EOL after ')'
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        self.skip_to_eol()
        return {
            "__type__": "Equivalence",
            "groups": groups,
            "line": self.peek().line,
            "col": self.peek().col,
        }

    def parse_pointer(self) -> dict:
        """Parse POINTER statement: POINTER (ptr, pointee(dims)) [, (ptr, pointee(dims)) ...]."""
        self.advance()  # consume POINTER keyword
        pairs = []
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            # Parse (ptr_var, pointee_var(dim1, dim2, ...))
            if not self.match(TokenKind.DELIMITER, "("):
                break
            self.advance()  # consume (
            ptr_name = self.advance().value  # pointer variable name
            self.expect(TokenKind.DELIMITER, ",")  # consumes ,
            pointee_name = self.advance().value
            dims = []
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # consume (
                # Parse dimension list
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                        self.advance()
                        dims.append(["*"])
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        lower = self.advance().value
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            if self.match(TokenKind.DELIMITER, ",") or self.match(TokenKind.DELIMITER, ")"):
                                dims.append([lower, ":"])
                            else:
                                upper = self.advance().value
                                dims.append([lower, upper])
                        else:
                            dims.append([lower])
                    elif self.peek().kind == TokenKind.INTEGER_LIT:
                        lower = int(self.advance().value)
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            upper = self.advance().value if self.peek().kind == TokenKind.INTEGER_LIT else None
                            dims.append([lower, upper])
                        else:
                            dims.append([lower])
                    elif self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                        self.advance()
                        dims.append([":"])
                    else:
                        break
                self.expect(TokenKind.DELIMITER, ")")  # consumes inner )
            self.expect(TokenKind.DELIMITER, ")")  # consumes outer )
            pairs.append({
                "pointer": ptr_name,
                "pointee": pointee_name,
                "dims": dims,
            })
        self.skip_to_eol()
        return {"__type__": "PointerStmt", "pairs": pairs}

    def parse_entry(self) -> ASTNode:
        """Parse ENTRY statement with optional parameters and alternate returns."""
        self.advance()  # consume ENTRY keyword
        name = ""
        params = []
        alt_returns = 0
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self._read_spaced_name()
        if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
            self.advance()  # consume (
            params, alt_returns = self._parse_entry_params(")")
            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == ")":
                self.advance()
        self.skip_to_eol()
        entry = Subroutine(
            name=name,
            params=params,
            alternate_returns=alt_returns,
        )
        return entry

    def _parse_entry_params(self, closing_delim):
        """Parse parameter list with alternate return * markers.
        Returns (params_list, alt_return_count)."""
        params = []
        alt_returns = 0
        while self.peek().kind != TokenKind.EOF and self.peek().value != closing_delim:
            if self.peek().value == "*" and self.peek().kind == TokenKind.OPERATOR:
                alt_returns += 1
                params.append({"type": "alt_return", "name": ""})
                self.advance()
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                params.append({"type": "param", "name": self.advance().value})
            elif self.peek().value == ",":
                self.advance()
            else:
                self.advance()
        return params, alt_returns

    # ── DATA ───────────────────────────────────────────────────

    def parse_data(self) -> DataStmt:
        """Parse DATA statement."""
        self.advance()  # DATA
        ds = DataStmt()
        # Parse: DATA nlist/clist/ ...
        # nlist is a list of variable names (or implied-DO)
        # clist is a list of values enclosed in //
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            # Parse variable list: handles identifiers, array subscripts, and implied-DO
            targets = []
            while True:
                if self.match(TokenKind.DELIMITER, "("):
                    # Try implied-DO: (numsi(i), i=1,2)
                    ido = self._try_parse_implied_do()
                    if ido is not None:
                        targets.append(ido)
                    else:
                        # Not an implied-DO, skip the (
                        break
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    name = self.advance().value
                    # Check for array subscript: numsj(1)
                    if self.match(TokenKind.DELIMITER, "("):
                        self.advance()  # consume (
                        indices = []
                        while True:
                            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                     TokenKind.DOUBLE_LIT):
                                val = self.parse_literal()
                                # Check for colon range: lo:hi
                                if self.match(TokenKind.DELIMITER, ":"):
                                    self.advance()  # consume :
                                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                             TokenKind.DOUBLE_LIT):
                                        end_val = self.parse_literal()
                                        indices.append([val, end_val])
                                    elif self.peek().kind == TokenKind.IDENTIFIER:
                                        end_val = {"__type__": "Identifier", "name": self.advance().value}
                                        indices.append([val, end_val])
                                    else:
                                        indices.append([val, None])
                                else:
                                    indices.append(val)
                            elif self.peek().kind == TokenKind.IDENTIFIER:
                                id_name = self.advance().value
                                # Check for colon range: id_lo:id_hi
                                if self.match(TokenKind.DELIMITER, ":"):
                                    self.advance()  # consume :
                                    id_node = {"__type__": "Identifier", "name": id_name}
                                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                             TokenKind.DOUBLE_LIT):
                                        end_val = self.parse_literal()
                                        indices.append([id_node, end_val])
                                    elif self.peek().kind == TokenKind.IDENTIFIER:
                                        id_end = self.advance().value
                                        indices.append([id_node, {"__type__": "Identifier", "name": id_end}])
                                    else:
                                        indices.append([id_node, None])
                                else:
                                    indices.append({"__type__": "Identifier", "name": id_name})
                            elif self.match(TokenKind.DELIMITER, ","):
                                self.advance()
                                continue
                            elif self.match(TokenKind.DELIMITER, ")"):
                                self.advance()
                                break
                            else:
                                break
                        targets.append({"__type__": "ArrayRef", "name": name, "indices": indices})
                        # Check for character substring after array subscript: arr(idx)(lo:hi)
                        if self.match(TokenKind.DELIMITER, "("):
                            saved_pos = self.pos
                            self.advance()  # consume (
                            if (self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER)
                                    and self.pos + 1 < len(self.tokens)
                                    and self.tokens[self.pos + 1].kind == TokenKind.DELIMITER
                                    and self.tokens[self.pos + 1].value == ":"):
                                lo = self.parse_literal()
                                if self.match(TokenKind.DELIMITER, ":"):
                                    self.advance()  # consume :
                                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.IDENTIFIER):
                                        hi = self.parse_literal() if self.peek().kind == TokenKind.INTEGER_LIT else {"__type__": "Identifier", "name": self.advance().value}
                                        if self.match(TokenKind.DELIMITER, ")"):
                                            self.advance()  # consume )
                                            arr_ref = targets[-1]
                                            targets[-1] = {
                                                "__type__": "SubstringRef",
                                                "target": arr_ref,
                                                "start": lo,
                                                "end": hi
                                            }
                            else:
                                self.pos = saved_pos
                    else:
                        targets.append(Identifier(name=name))
                else:
                    break
                # Comma between targets: DATA a, b, c /...
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    # Peek ahead: if next is /, end of target list
                    if (self.match(TokenKind.DELIMITER, "/") or
                        self.match(TokenKind.OPERATOR, "/")):
                        self.pos -= 1  # un-consume /
                        break
                else:
                    break
            if targets:
                ds.targets.extend(targets)
                ds.target_groups.append(len(targets))
            # Parse value list: /val1, val2, .../
            if (self.match(TokenKind.DELIMITER, "/") or
                self.match(TokenKind.OPERATOR, "/")):
                self.advance()
                _vstart = len(ds.values)
                while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                    if (self.match(TokenKind.DELIMITER, "/") or
                        self.match(TokenKind.OPERATOR, "/")):
                        self.advance()
                        _vcount = len(ds.values) - _vstart
                        ds.value_groups.append(_vcount)
                        break
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    # Handle repeat count: n*val
                    repeat_count = 1
                    repeat_count_param = None  # PARAMETER name for repeat count
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        saved_pos = self.pos
                        lit = self.advance()
                        if self.match(TokenKind.OPERATOR, "*"):
                            self.advance()
                            repeat_count = int(lit.value)
                        else:
                            self.pos = saved_pos  # not a repeat count
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        saved_pos = self.pos
                        id_tok = self.advance()
                        if self.match(TokenKind.OPERATOR, "*"):
                            self.advance()
                            # PARAMETER-based repeat count: param*value
                            repeat_count_param = id_tok.value
                        else:
                            self.pos = saved_pos  # not a repeat count
                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                             TokenKind.STRING_LIT, TokenKind.DOUBLE_LIT,
                                             TokenKind.HEX_LIT):
                        val_node = self.parse_literal()
                        if repeat_count_param:
                            ds.values.append({"__type__": "DataRepeatCount", "count_name": repeat_count_param, "value": val_node})
                        else:
                            for _ in range(repeat_count):
                                ds.values.append(val_node)
                    elif self.peek().kind == TokenKind.HOLLERITH:
                        h_val = self.advance().value
                        if repeat_count_param:
                            ds.values.append({"__type__": "DataRepeatCount", "count_name": repeat_count_param, "value": Literal(value=h_val, lit_type="HOLLERITH")})
                        else:
                            for _ in range(repeat_count):
                                ds.values.append(Literal(value=h_val, lit_type="HOLLERITH"))
                    elif self.match(TokenKind.OPERATOR, "-"):
                        # Negative number: -0.49 or -(1, -2) → negate literal/complex value
                        self.advance()
                        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                 TokenKind.DOUBLE_LIT):
                            lit = self.parse_literal()
                            if isinstance(lit.value, str):
                                lit.value = "-" + lit.value
                            else:
                                lit.value = -lit.value
                            if repeat_count_param:
                                ds.values.append({"__type__": "DataRepeatCount", "count_name": repeat_count_param, "value": lit})
                            else:
                                for _ in range(repeat_count):
                                    ds.values.append(lit)
                        elif self.match(TokenKind.DELIMITER, "("):
                            # -(real, imag): negated complex literal in DATA
                            self.advance()  # consume (
                            re_val, im_val = None, None
                            re_sign = ""
                            if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
                                re_sign = self.advance().value
                            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                     TokenKind.DOUBLE_LIT):
                                re_lit = self.parse_literal()
                                re_val = (re_sign + str(re_lit.value)) if re_sign else re_lit.value
                            elif self.peek().kind == TokenKind.IDENTIFIER:
                                re_val = self.advance().value
                            if re_val is not None and self.match(TokenKind.DELIMITER, ","):
                                self.advance()  # consume ,
                                im_sign = ""
                                if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
                                    im_sign = self.advance().value
                                if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                         TokenKind.DOUBLE_LIT):
                                    im_lit = self.parse_literal()
                                    im_val = (im_sign + str(im_lit.value)) if im_sign else im_lit.value
                                elif self.peek().kind == TokenKind.IDENTIFIER:
                                    im_val = self.advance().value
                                if im_val is not None and self.match(TokenKind.DELIMITER, ")"):
                                    self.advance()  # consume )
                                    # Negate both real and imaginary parts
                                    if isinstance(re_val, str):
                                        if re_val.startswith("-"):
                                            re_val = re_val[1:]
                                        elif re_val.startswith("+"):
                                            re_val = "-" + re_val[1:]
                                        else:
                                            re_val = "-" + re_val
                                    else:
                                        re_val = -re_val
                                    if isinstance(im_val, str):
                                        if im_val.startswith("-"):
                                            im_val = im_val[1:]
                                        elif im_val.startswith("+"):
                                            im_val = "-" + im_val[1:]
                                        else:
                                            im_val = "-" + im_val
                                    else:
                                        im_val = -im_val
                                    lit_type = "DOUBLE_COMPLEX" if ("d" in str(re_val).lower() or "d" in str(im_val).lower()) else "COMPLEX"
                                    for _ in range(repeat_count):
                                        ds.values.append(Literal(
                                            value=(re_val, im_val),
                                            lit_type=lit_type
                                        ))
                                    continue
                            # If we get here it wasn't a complex literal — skip rest of (..)
                            self._skip_paren_block()
                    elif self.peek().kind == TokenKind.OPERATOR and self.peek().value.upper() in (".TRUE.", ".FALSE.", ".T.", ".F."):
                        # Logical constant in DATA statement: .true. / .false.
                        tok = self.advance()
                        val = 1 if tok.value.upper() in (".TRUE.", ".T.") else 0
                        lit = Literal(value=val, lit_type="LOGICAL")
                        if repeat_count_param:
                            ds.values.append({"__type__": "DataRepeatCount", "count_name": repeat_count_param, "value": lit})
                        else:
                            for _ in range(repeat_count):
                                ds.values.append(lit)
                    elif self.match(TokenKind.DELIMITER, "("):
                        # Complex literal: (real, imag) in DATA statement
                        # real/imag may be numeric literals or identifiers (PARAMETER refs)
                        self.advance()  # consume ( already matched
                        re_val, im_val = None, None
                        # Handle optional sign before real part: (+1.2, ...) or (-1.2, ...)
                        re_sign = ""
                        if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
                            re_sign = self.advance().value
                        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                 TokenKind.DOUBLE_LIT):
                            re_lit = self.parse_literal()
                            re_val = (re_sign + str(re_lit.value)) if re_sign else re_lit.value
                        elif self.peek().kind == TokenKind.IDENTIFIER:
                            re_val = self.advance().value  # PARAMETER name
                        if re_val is not None and self.match(TokenKind.DELIMITER, ","):
                            self.advance()  # consume ,
                            # Handle optional sign before imag part: (..., +3.4) or (..., -3.4)
                            im_sign = ""
                            if self.match(TokenKind.OPERATOR, "+") or self.match(TokenKind.OPERATOR, "-"):
                                im_sign = self.advance().value
                            if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                     TokenKind.DOUBLE_LIT):
                                im_lit = self.parse_literal()
                                im_val = (im_sign + str(im_lit.value)) if im_sign else im_lit.value
                            elif self.peek().kind == TokenKind.IDENTIFIER:
                                im_val = self.advance().value  # PARAMETER name
                            if im_val is not None and self.match(TokenKind.DELIMITER, ")"):
                                self.advance()  # consume )
                                lit_type = "DOUBLE_COMPLEX" if ("d" in str(re_val).lower() or "d" in str(im_val).lower()) else "COMPLEX"
                                for _ in range(repeat_count):
                                    ds.values.append(Literal(
                                        value=(re_val, im_val),
                                        lit_type=lit_type
                                    ))
                                continue
                        # If we get here it wasn't a complex literal — skip rest of (..)
                        self._skip_paren_block()
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        # PARAMETER name as value: data x /param_name/
                        id_val = self.advance().value
                        if repeat_count_param:
                            # Repeat count (PARAMETER) * another PARAMETER value
                            ds.values.append({"__type__": "DataRepeatCount", "count_name": repeat_count_param, "value": {"__type__": "Identifier", "name": id_val}})
                        else:
                            for _ in range(repeat_count):
                                ds.values.append({"__type__": "Identifier", "name": id_val})
                    else:
                        self.advance()  # skip unrecognized
                continue
            # If not /, move on
            if self.peek().kind in (TokenKind.DELIMITER, TokenKind.EOL, TokenKind.EOF):
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                break
            self.advance()
        return ds

    # ── Assignments and CALL ───────────────────────────────────

    def parse_assignment_or_call(self) -> ASTNode:
        """Parse an assignment or CALL statement."""
        name = self.advance().value  # variable or function name
        # Fortran ignores spaces: merge consecutive IDENTIFIER/KEYWORD tokens
        while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
            _next = self.advance()
            _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
            name += _part
        target = None

        # Build initial target (Identifier or MemberAccess chain)
        # Fortran TYPE uses %; DEC STRUCTURE uses . for member access
        if self.match(TokenKind.DELIMITER, "%"):
            # name%member — F90 member access
            self.advance()  # consume %
            member = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                member = self.advance().value
            member = member.lower()  # Fortran is case-insensitive
            cur = MemberAccess(target=Identifier(name=name), member=member)
            # Handle chained member access: a%b%c
            while self.match(TokenKind.DELIMITER, "%"):
                self.advance()
                m = ""
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    m = self.advance().value
                m = m.lower()
                cur = MemberAccess(target=cur, member=m)
            target = cur
        elif self.match(TokenKind.DELIMITER, "."):
            # name.member — DEC STRUCTURE member access
            self.advance()  # consume .
            member = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                member = self.advance().value
            member = member.lower()
            cur = MemberAccess(target=Identifier(name=name), member=member)
            # Handle chained member access: a.b.c
            while self.match(TokenKind.DELIMITER, "."):
                self.advance()
                m = ""
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    m = self.advance().value
                m = m.lower()
                cur = MemberAccess(target=cur, member=m)
            target = cur
        else:
            target = Identifier(name=name)

        # Check for array reference: target(...) — also applies to member access like s%flags(1)
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            indices = self._parse_expression_list()
            self.expect(TokenKind.DELIMITER, ")")

            # Create appropriate target based on type
            target_type = type(target).__name__
            if target_type == "Identifier":
                target = ArrayRef(name=name, indices=indices)
            elif target_type == "MemberAccess":
                # Build a dict-based representation for member array access
                target = {
                    "__type__": "MemberArrayRef",
                    "member": target.member,
                    "indices": indices,
                    "target_name": name,
                }

            # Handle %member or .member after array subscript: o%items(1)%value or pts(i).x
            while self.match(TokenKind.DELIMITER, "%") or self.match(TokenKind.DELIMITER, "."):
                delim = self.advance().value  # consume % or .
                m = ""
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    m = self.advance().value
                m = m.lower()
                target = MemberAccess(target=target, member=m)

            # Check for substring reference: name(indices)(start:end)
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                start = self.parse_expression()
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    end = self.parse_expression()
                else:
                    end = start  # single char: (i:i)
                self.expect(TokenKind.DELIMITER, ")")
                if isinstance(target, dict):
                    target["__type__"] = "SubstringRef"
                    target["start"] = start
                    target["end"] = end

            # Check for assignment: target = expr
            if self.match(TokenKind.OPERATOR, "="):
                self.advance()
                value = self.parse_expression()
                return Assignment(target=target, value=value)
            else:
                # Function call (no assignment after)
                if isinstance(target, dict) and target.get("__type__") == "ArrayRef":
                    return FunctionCall(name=name, args=indices)
                return target

        # Check for assignment: target = expr
        if self.match(TokenKind.OPERATOR, "="):
            self.advance()
            # Check for => (Fortran pointer assignment)
            if self.match(TokenKind.OPERATOR, ">"):
                self.advance()
                value = self.parse_expression()
                return PointerAssignment(target=target, value=value)
            value = self.parse_expression()
            return Assignment(target=target, value=value)

        # Just a bare identifier/member-access
        return target

    # ── CALL ───────────────────────────────────────────────────

    def parse_call(self) -> Call:
        """Parse CALL statement."""
        self.advance()  # CALL
        name_token = self.advance()
        name = name_token.value
        # Fortran ignores spaces in subroutine names: merge consecutive
        # IDENTIFIER/KEYWORD/INTEGER_LIT tokens (e.g. "A4 2 K8" → "A42K8").
        while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
            _next = self.advance()
            name += _next.value

        args = []
        alt_labels = []

        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                # Alternate return: CALL sub(*label)
                if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                    save = self.pos
                    self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        lbl = int(self.advance().value)
                        if self.peek().kind == TokenKind.DELIMITER and \
                           self.peek().value in (")", ","):
                            alt_labels.append(lbl)
                            # Consume optional comma after alternate return label
                            if self.peek().kind == TokenKind.DELIMITER and \
                               self.peek().value == ",":
                                self.advance()
                            continue
                    self.pos = save
                # Regular argument: use parse_expression to handle
                # identifiers, literals, binary ops (2*5-4), etc.
                expr = self.parse_expression()
                if expr is not None:
                    args.append(expr)
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        return Call(name=name, args=args, alternate_return_labels=alt_labels)

    # ── ALLOCATE / DEALLOCATE ──────────────────────────────────

    def parse_allocate(self) -> Allocate:
        """Parse ALLOCATE statement: ALLOCATE(var(sizes), ... [, STAT=status])"""
        self.advance()  # consume ALLOCATE
        self.expect(TokenKind.DELIMITER, "(")
        allocations = []
        stat_var = ""
        while not self.match(TokenKind.DELIMITER, ")"):
            # Check for STAT=
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and \
               self.peek().value.upper() == "STAT":
                self.advance()  # STAT
                self.expect(TokenKind.OPERATOR, "=")
                stat_tok = self.advance()
                stat_var = str(stat_tok.value)
                break
            # Parse allocation expression: varname or varname(size_expr) or v%name(size_expr)
            alloc_name = ""
            alloc_shape = []
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                alloc_name = self.advance().value
                # Handle member access: v%data
                while self.match(TokenKind.DELIMITER, "%"):
                    self.advance()
                    if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        alloc_name += "%" + self.advance().value
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        expr = self.parse_expression()
                        if expr is not None:
                            alloc_shape.append(expr)
                        else:
                            break
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()
            else:
                # Unknown token in allocate list — skip to next comma or )
                while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
                    if self.match(TokenKind.DELIMITER, ")") or self.match(TokenKind.DELIMITER, ","):
                        break
                    self.advance()
                # Re-check what we stopped at
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                continue
            allocations.append({"name": alloc_name, "shape": alloc_shape})
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return Allocate(allocations=allocations, stat_var=stat_var)

    def parse_deallocate(self) -> Deallocate:
        """Parse DEALLOCATE statement: DEALLOCATE(var, ... [, STAT=status])"""
        self.advance()  # consume DEALLOCATE
        self.expect(TokenKind.DELIMITER, "(")
        allocations = []
        stat_var = ""
        while not self.match(TokenKind.DELIMITER, ")"):
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and \
               self.peek().value.upper() == "STAT":
                self.advance()
                self.expect(TokenKind.OPERATOR, "=")
                stat_var = self.parse_expression()
                break
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name = self.advance().value
                # Handle member access: v%data
                while self.match(TokenKind.DELIMITER, "%"):
                    self.advance()
                    if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        name += "%" + self.advance().value
                allocations.append(name)
            else:
                # Unknown token — skip it to avoid infinite loop
                self.advance()
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
        if self.match(TokenKind.DELIMITER, ")"):
            self.advance()
        return Deallocate(allocations=allocations, stat_var=stat_var)

    def parse_nullify(self) -> ASTNode:
        """Parse NULLIFY statement: NULLIFY(pointer [, pointer ...])"""
        self.advance()  # consume NULLIFY
        # NULLIFY always has a parenthesized list. But handle the case
        # where it might be parsed without parens (just skip to end of statement).
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # Read the first pointer name
            name = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                name = self.advance().value
            # Skip any remaining arguments (comma-separated)
            while self.match(TokenKind.DELIMITER, ","):
                self.advance()
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    self.advance()
            self.expect(TokenKind.DELIMITER, ")")
            return NullifyStmt(name=name)
        else:
            # No parens — just consume remaining tokens until EOL
            self.skip_to_eol()
            return NullifyStmt(name="")

    # ── Control flow ───────────────────────────────────────────

    def _match_if_block_kw(self, keyword):
        """Match block IF keyword (ENDIF/ELSE/ELSEIF/END) possibly preceded by a label.
        Also matches 'END IF' (two tokens).
        Returns (True, label_value) and consumes tokens on match, or (False, 0) without consuming."""
        tok = self.peek()
        if not tok:
            return False, 0

        label_val = 0
        # If current token is a label, peek ahead
        if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
            label_val = int(tok.value)
            saved = self.pos
            self.pos += 1
            next_tok = self.peek() if self.pos < len(self.tokens) else None
            self.pos = saved
            if next_tok and next_tok.kind == TokenKind.KEYWORD:
                nkw = next_tok.value.upper()
                if nkw == keyword:
                    self.advance()  # consume label
                    self.advance()  # consume keyword
                    return True, label_val
                # Handle "label END IF"
                if keyword == "ENDIF" and nkw == "END":
                    saved2 = self.pos + 1  # skip label, at END
                    self.pos = saved2 + 1
                    after_end = self.peek() if self.pos < len(self.tokens) else None
                    self.pos = saved
                    if after_end and after_end.kind == TokenKind.KEYWORD and after_end.value.upper() == "IF":
                        self.advance()  # consume label
                        self.advance()  # consume END
                        self.advance()  # consume IF
                        return True, label_val
                # Handle "label ELSE IF"
                if keyword == "ELSEIF" and nkw == "ELSE":
                    saved2 = self.pos + 1
                    self.pos = saved2 + 1
                    after_else = self.peek() if self.pos < len(self.tokens) else None
                    self.pos = saved
                    if after_else and after_else.kind == TokenKind.KEYWORD and after_else.value.upper() == "IF":
                        self.advance()  # consume label
                        self.advance()  # consume ELSE
                        self.advance()  # consume IF
                        return True, label_val
            return False, 0

        # Direct keyword match (no label prefix)
        if tok.kind == TokenKind.KEYWORD:
            kw = tok.value.upper()
            if kw == keyword:
                self.advance()
                return True, 0
            # Handle END IF
            if keyword == "ENDIF" and kw == "END":
                saved = self.pos
                self.pos += 1
                next_tok = self.peek() if self.pos < len(self.tokens) else None
                self.pos = saved
                if next_tok and next_tok.kind == TokenKind.KEYWORD and next_tok.value.upper() == "IF":
                    self.advance()  # consume END
                    self.advance()  # consume IF
                    return True, 0
            # Handle ELSE IF
            if keyword == "ELSEIF" and kw == "ELSE":
                saved = self.pos
                self.pos += 1
                next_tok = self.peek() if self.pos < len(self.tokens) else None
                self.pos = saved
                if next_tok and next_tok.kind == TokenKind.KEYWORD and next_tok.value.upper() == "IF":
                    self.advance()  # consume ELSE
                    self.advance()  # consume IF
                    return True, 0
        return False, 0

    def parse_if(self) -> ASTNode:
        """Parse IF statement (arithmetic, logical, or block)."""
        self.advance()  # IF

        if self.match(TokenKind.DELIMITER, "("):
            # IF (condition) THEN / IF (condition) stmt / Arithmetic IF
            self.advance()
            condition = self.parse_expression()
            self.expect(TokenKind.DELIMITER, ")")

            if self.match(TokenKind.KEYWORD, "THEN"):
                self.advance()
                # Block IF: IF (cond) THEN ... [ELSEIF ...] [ELSE ...] ENDIF
                if_block = IfBlock(condition=condition)

                def _peek_if_end():
                    """Peek (don't consume) for ENDIF/ELSE/ELSEIF possibly with label.
                    Returns (keyword, label_value) or (None, 0). Keyword is 'ENDIF', 'ELSE', 'ELSEIF', or None."""
                    tok = self.peek()
                    if not tok:
                        return None, 0
                    if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                        lbl = int(tok.value)
                        saved = self.pos
                        self.pos += 1
                        nt = self.peek() if self.pos < len(self.tokens) else None
                        self.pos = saved
                        if nt and nt.kind == TokenKind.KEYWORD:
                            nkw = nt.value.upper()
                            if nkw == "ENDIF":
                                return 'ENDIF', lbl
                            if nkw == "ELSEIF":
                                return 'ELSEIF', lbl
                            if nkw == "ELSE":
                                # Check if followed by IF (ELSE IF = ELSEIF)
                                saved2 = self.pos + 1
                                self.pos = saved2 + 1
                                nt2 = self.peek() if self.pos < len(self.tokens) else None
                                self.pos = saved
                                if nt2 and nt2.kind == TokenKind.KEYWORD and nt2.value.upper() == "IF":
                                    return 'ELSEIF', lbl
                                return 'ELSE', lbl
                            if nkw == "END":
                                saved2 = self.pos + 1
                                self.pos = saved2 + 1
                                nt2 = self.peek() if self.pos < len(self.tokens) else None
                                self.pos = saved
                                if nt2 and nt2.kind == TokenKind.KEYWORD and nt2.value.upper() == "IF":
                                    return 'ENDIF', lbl
                        return None, 0
                    if tok.kind == TokenKind.KEYWORD:
                        kw = tok.value.upper()
                        if kw == "ENDIF":
                            return 'ENDIF', 0
                        if kw == "ELSEIF":
                            return 'ELSEIF', 0
                        if kw == "ELSE":
                            # Check if followed by IF (ELSE IF = ELSEIF)
                            saved = self.pos
                            self.pos += 1
                            nt = self.peek() if self.pos < len(self.tokens) else None
                            self.pos = saved
                            if nt and nt.kind == TokenKind.KEYWORD and nt.value.upper() == "IF":
                                return 'ELSEIF', 0
                            return 'ELSE', 0
                        if kw == "END":
                            saved = self.pos
                            self.pos += 1
                            nt = self.peek() if self.pos < len(self.tokens) else None
                            self.pos = saved
                            if nt and nt.kind == TokenKind.KEYWORD and nt.value.upper() == "IF":
                                return 'ENDIF', 0
                    return None, 0

                def _consume_end_if(label_val, tgt_block):
                    """Consume ENDIF (possibly with label prefix) and set label on IfBlock."""
                    tok = self.peek()
                    if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                        self.advance()  # consume label
                    self.advance()  # consume ENDIF or END
                    if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "IF":
                        self.advance()  # consume IF after END
                    if label_val:
                        tgt_block.endif_label = label_val

                # Parse THEN body (until ELSEIF, ELSE, or ENDIF)
                while self.peek().kind != TokenKind.EOF:
                    self.skip_eol()
                    if self.peek().kind == TokenKind.EOF:
                        break
                    kw, lbl = _peek_if_end()
                    if kw == "ELSE":
                        # Consume ELSE (possibly with label prefix)
                        if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                            self.advance()  # consume label
                        self.advance()  # consume ELSE
                        # Parse ELSE body
                        while self.peek().kind != TokenKind.EOF:
                            self.skip_eol()
                            if self.peek().kind == TokenKind.EOF:
                                break
                            ekw, elbl = _peek_if_end()
                            if ekw in ("ENDIF", "ELSE"):
                                if ekw == "ELSE":
                                    break  # Allow ELSE (nested ELSE) - unusual but valid
                                _consume_end_if(elbl, if_block)
                                break
                            stmt = self.parse_statement()
                            if stmt: if_block.else_body.append(stmt)
                        break
                    if kw == "ELSEIF":
                        # Consume ELSEIF keyword (possibly with label prefix, possibly "ELSE IF")
                        if self.peek().kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                            self.advance()  # consume label
                        kw_tok = self.peek().value.upper()
                        if kw_tok == "ELSEIF":
                            self.advance()  # consume ELSEIF
                        elif kw_tok == "ELSE":
                            self.advance()  # consume ELSE
                            self.advance()  # consume IF
                        # Parse ELSEIF condition
                        self.expect(TokenKind.DELIMITER, "(")
                        econd = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                        self.expect(TokenKind.KEYWORD, "THEN")
                        eblock = IfBlock(condition=econd)
                        if_block.else_if_blocks.append(eblock)
                        # Parse this ELSEIF's body
                        while self.peek().kind != TokenKind.EOF:
                            self.skip_eol()
                            if self.peek().kind == TokenKind.EOF:
                                break
                            ekw2, _ = _peek_if_end()
                            if ekw2 in ("ELSE", "ELSEIF", "ENDIF"):
                                break
                            stmt = self.parse_statement()
                            if stmt: eblock.then_body.append(stmt)
                        # Don't break here — continue to ELSE/ELSEIF/ENDIF
                    elif kw == "ENDIF":
                        _consume_end_if(lbl, if_block)
                        self.skip_to_eol()
                        break
                    else:
                        stmt = self.parse_statement()
                        if stmt: if_block.then_body.append(stmt)

                return if_block
            else:
                # Logical IF: IF (cond) stmt
                # Check for arithmetic IF pattern: IF (expr) label1, label2, label3
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    l1 = int(self.advance().value)
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        l2 = int(self.advance().value)
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                        if self.peek().kind == TokenKind.INTEGER_LIT:
                            l3 = int(self.advance().value)
                            return ArithmeticIf(expression=condition,
                                              neg_label=l1, zero_label=l2, pos_label=l3)
                # Logical IF - parse the single statement
                stmt = self.parse_statement()
                # Wrap in if-then
                if_block = IfBlock(condition=condition)
                if stmt:
                    if_block.then_body.append(stmt)
                return if_block
        else:
            raise ParseError("Expected ( after IF", self.peek())

    def _parse_select(self) -> SelectCase:
        """Parse SELECT CASE construct."""
        self.advance()  # consume SELECT
        # CASE can be KEYWORD or IDENTIFIER (soft keyword)
        tok = self.peek()
        if not tok or tok.value.upper() != "CASE":
            self.error(f"Expected 'CASE' after SELECT, got '{tok.value if tok else 'EOF'}'")
        self.advance()
        self.expect(TokenKind.DELIMITER, "(")
        expr = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")
        self.skip_to_eol()

        select_node = SelectCase(expression=expr)

        def _peek_case_or_end():
            """Peek for CASE, DEFAULT, ENDSELECT, or END SELECT.
            Returns ('CASE', None), ('DEFAULT', None), ('ENDSELECT', lbl), or (None, 0)."""
            tok = self.peek()
            if not tok or tok.kind == TokenKind.EOF:
                return None, 0
            if tok.kind in (TokenKind.LABEL, TokenKind.INTEGER_LIT):
                lbl = int(tok.value)
                saved = self.pos
                self.pos += 1
                nt = self.peek() if self.pos < len(self.tokens) else None
                self.pos = saved
                if nt and (nt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER)):
                    nkw = nt.value.upper()
                    if nkw == "CASE":
                        return 'CASE', lbl
                    if nkw == "DEFAULT":
                        return 'DEFAULT', lbl
                    if nkw == "ENDSELECT":
                        return 'ENDSELECT', lbl
                    if nkw == "END" and self.pos + 2 < len(self.tokens):
                        saved2 = self.pos + 1
                        nt2 = self.tokens[saved2] if saved2 < len(self.tokens) else None
                        self.pos = saved
                        if nt2 and nt2.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and nt2.value.upper() == "SELECT":
                            return 'ENDSELECT', lbl
                return None, 0
            if tok.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER):
                kw = tok.value.upper()
                if kw == "CASE":
                    return 'CASE', 0
                if kw == "DEFAULT":
                    return 'DEFAULT', 0
                if kw == "ENDSELECT":
                    return 'ENDSELECT', 0
                if kw == "END":
                    saved = self.pos
                    self.pos += 1
                    nt = self.peek() if self.pos < len(self.tokens) else None
                    self.pos = saved
                    if nt and nt.kind in (TokenKind.KEYWORD, TokenKind.IDENTIFIER) and nt.value.upper() == "SELECT":
                        return 'ENDSELECT', 0
            return None, 0

        def _parse_case_selector():
            """Parse case selector value(s). Returns a list of selector dicts, each:
            {'low': expr_or_None, 'high': expr_or_None}
            or [{'is_default': True}] for CASE DEFAULT."""
            if self.match(TokenKind.KEYWORD, "DEFAULT"):
                self.advance()
                return [{'is_default': True}]
            self.expect(TokenKind.DELIMITER, "(")
            selectors = []
            while True:
                if self.match(TokenKind.DELIMITER, ":"):
                    # case(:hi) - upper bound only
                    self.advance()
                    hi = self.parse_expression()
                    selectors.append({'low': None, 'high': hi})
                elif self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                    break
                else:
                    lo = self.parse_expression()
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        if self.match(TokenKind.DELIMITER, ")"):
                            # case(lo:) - lower bound only
                            selectors.append({'low': lo, 'high': None})
                            self.advance()
                            break
                        hi = self.parse_expression()
                        selectors.append({'low': lo, 'high': hi})
                    else:
                        # single value (exact match)
                        selectors.append({'low': lo, 'high': lo})
                if self.match(TokenKind.DELIMITER, ")"):
                    self.advance()
                    break
                # expect() already calls advance(), no extra advance() needed
                self.expect(TokenKind.DELIMITER, ",")
            return selectors

        # Parse case branches
        current_body = []
        current_selectors = None
        is_default = False

        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break
            kw, lbl = _peek_case_or_end()
            if kw == "CASE":
                if current_selectors is not None:
                    if is_default:
                        select_node.default_body = current_body
                    else:
                        select_node.cases.append((current_selectors, current_body))
                if lbl:
                    self.advance()  # consume label
                self.advance()  # consume CASE
                current_selectors = _parse_case_selector()
                current_body = []
                is_default = len(current_selectors) == 1 and current_selectors[0].get('is_default', False)
                self.skip_to_eol()
            elif kw == "DEFAULT":
                if current_selectors is not None:
                    if is_default:
                        select_node.default_body = current_body
                    else:
                        select_node.cases.append((current_selectors, current_body))
                if lbl:
                    self.advance()
                self.advance()  # consume DEFAULT
                current_selectors = [{'is_default': True}]
                current_body = []
                is_default = True
                self.skip_to_eol()
            elif kw == "ENDSELECT":
                # Flush last case body
                if current_selectors is not None:
                    if is_default:
                        select_node.default_body = current_body
                    else:
                        select_node.cases.append((current_selectors, current_body))
                if lbl:
                    self.advance()
                # Consume ENDSELECT or END SELECT
                if self.peek().kind == TokenKind.KEYWORD and self.peek().value.upper() == "ENDSELECT":
                    self.advance()
                else:
                    self.advance()  # END
                    self.expect(TokenKind.KEYWORD, "SELECT")
                self.skip_to_eol()
                break
            else:
                stmt = self.parse_statement()
                if stmt:
                    current_body.append(stmt)

        return select_node

    def parse_where(self) -> ASTNode:
        """Parse WHERE statement or WHERE construct.

        WHERE statement:  WHERE (mask) assignment
        WHERE construct:  WHERE (mask) ... END WHERE  [with ELSEWHERE branches]
        """
        self.advance()  # consume WHERE

        self.expect(TokenKind.DELIMITER, "(")
        mask_expr = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")

        # Distinguish WHERE statement from WHERE construct:
        # Statement: assignment follows on same line (next token is not EOL)
        # Construct: body follows on subsequent lines (next token is EOL)
        if self.peek().kind != TokenKind.EOL:
            # WHERE statement: parse the single assignment on the same line
            stmt = self.parse_statement()
            return WhereConstruct(mask_expr=mask_expr, body=[stmt] if stmt else [])

        # WHERE construct
        self.advance()  # consume EOL
        node = WhereConstruct(mask_expr=mask_expr)
        in_elsewhere = False  # True when parsing an ELSEWHERE branch

        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD:
                kw = tok.value.upper()
                if kw == "ELSEWHERE":
                    self.advance()  # consume ELSEWHERE
                    # Check for optional mask: ELSEWHERE (mask)
                    cond = None
                    if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
                        self.advance()
                        cond = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                    self.skip_to_eol()
                    node.elsewhere_body.append((cond, []))
                    in_elsewhere = True
                    continue
                elif kw == "END":
                    saved = self.pos
                    self.advance()
                    if (self.peek().kind == TokenKind.KEYWORD
                            and self.peek().value.upper() == "WHERE"):
                        self.advance()  # consume WHERE
                        break
                    else:
                        self.pos = saved  # not END WHERE, restore

            # Parse a regular statement
            stmt = self.parse_statement()
            if stmt:
                if in_elsewhere and node.elsewhere_body:
                    node.elsewhere_body[-1][1].append(stmt)
                else:
                    node.body.append(stmt)

        return node

    def parse_forall(self) -> ASTNode:
        """Parse FORALL statement or FORALL construct.

        FORALL statement:  FORALL (var=start:end[:step] [, var2=...] [, mask]) assignment
        FORALL construct:  FORALL (var=start:end[:step] [, ...]) ... END FORALL
        """
        self.advance()  # consume FORALL

        self.expect(TokenKind.DELIMITER, "(")

        indices = []
        mask = None

        # Parse index specifications until we hit ')'
        while not (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ")"):
            # Try to parse index triplet: var = start : end [: step]
            if self.peek().kind == TokenKind.IDENTIFIER:
                saved_pos = self.pos
                var_name = self.advance().value
                if self.match(TokenKind.OPERATOR, "="):
                    self.advance()  # consume =
                    start = self.parse_expression()
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()  # consume :
                        end = self.parse_expression()
                        step = None
                        if self.match(TokenKind.DELIMITER, ":"):
                            self.advance()
                            step = self.parse_expression()
                        indices.append((var_name, start, end, step))
                        # After triplet, check for comma
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        else:
                            break  # no more indices, expect ')' next
                    else:
                        # Not a triplet — restore and treat rest as mask
                        self.pos = saved_pos
                        break
                else:
                    self.pos = saved_pos
                    break
            else:
                break

        # If we haven't hit ')', the remaining is the mask expression
        if not (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ")"):
            mask = self.parse_expression()

        self.expect(TokenKind.DELIMITER, ")")

        # Distinguish FORALL statement from FORALL construct:
        # Statement: body follows on same line (next token is not EOL)
        # Construct: body follows on subsequent lines (next token is EOL)
        if self.peek().kind != TokenKind.EOL:
            # FORALL statement: parse the single assignment on the same line
            stmt = self.parse_statement()
            return ForallConstruct(indices=indices, mask=mask, body=[stmt] if stmt else [])

        # FORALL construct
        self.advance()  # consume EOL
        node = ForallConstruct(indices=indices, mask=mask)

        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            tok = self.peek()
            if tok.kind == TokenKind.KEYWORD:
                kw = tok.value.upper()
                if kw == "END":
                    saved = self.pos
                    self.advance()
                    if (self.peek().kind == TokenKind.KEYWORD
                            and self.peek().value.upper() == "FORALL"):
                        self.advance()  # consume FORALL
                        break
                    else:
                        self.pos = saved  # not END FORALL, restore

            # Parse a regular statement
            stmt = self.parse_statement()
            if stmt:
                node.body.append(stmt)

        return node

    def parse_do(self) -> ASTNode:
        """Parse DO loop."""
        self.advance()  # DO

        # DO WHILE
        if self.match(TokenKind.KEYWORD, "WHILE"):
            self.advance()
            self.expect(TokenKind.DELIMITER, "(")
            condition = self.parse_expression()
            self.expect(TokenKind.DELIMITER, ")")
            loop = DoLoop(is_do_while=True, while_condition=condition)
            self._parse_do_body(loop.body)
            return loop

        # DO label WHILE (condition)
        if self.peek().kind == TokenKind.INTEGER_LIT:
            label = int(self.advance().value)
            if self.match(TokenKind.KEYWORD, "WHILE"):
                self.advance()
                self.expect(TokenKind.DELIMITER, "(")
                condition = self.parse_expression()
                self.expect(TokenKind.DELIMITER, ")")
                loop = DoLoop(is_do_while=True, while_condition=condition, label=label)
                self._parse_do_body(loop.body, label)
                return loop
        else:
            label = 0

        # DO label var = start, end [, step]
        if self.peek().kind == TokenKind.IDENTIFIER:
            var_name = self.advance().value
            self.expect(TokenKind.OPERATOR, "=")
            start = self.parse_expression()

            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
            end = self.parse_expression()

            step = None
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                step = self.parse_expression()

            loop = DoLoop(var_name=var_name, start=start, end=end, step=step, label=label)
            self._parse_do_body(loop.body, label)
            return loop

        # DO with no variable (infinite loop or DO label)
        loop = DoLoop()
        self._parse_do_body(loop.body, label)
        return loop

    def parse_goto(self) -> ASTNode:
        """Parse GOTO statement."""
        self.advance()  # GOTO or GO

        if self.match(TokenKind.KEYWORD, "TO"):
            self.advance()  # GO TO

        # Computed GOTO: GOTO (l1, l2, ...) expr
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            labels = []
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    labels.append(int(self.advance().value))
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
            self.expect(TokenKind.DELIMITER, ")")
            # Consume the expression after )
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                expr = Identifier(name=self.advance().value)
                return ComputedGoto(labels=labels, expression=expr)
            elif self.peek().kind == TokenKind.INTEGER_LIT:
                expr = self.parse_literal()
                return ComputedGoto(labels=labels, expression=expr)

        # Assigned GOTO: GOTO var [, (l1, l2, ...)]
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            var = self.advance().value
            # Fixed-format Fortran: spaces in identifiers are ignored
            # (e.g., GO BACK == GOBACK). Concatenate consecutive tokens.
            while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                var += self.advance().value
            allowed_labels = []
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while self.peek().kind == TokenKind.INTEGER_LIT:
                        allowed_labels.append(int(self.advance().value))
                        if not self.match(TokenKind.DELIMITER, ","):
                            break
                        self.advance()
                    self.expect(TokenKind.DELIMITER, ")")
            return Goto(target_label=0, is_assigned=True, label_variable=var, allowed_labels=allowed_labels)

        # Regular GOTO: GOTO label
        if self.peek().kind == TokenKind.INTEGER_LIT:
            label = int(self.advance().value)
            return Goto(target_label=label)

        return Goto(target_label=0)

    def parse_return(self) -> Return:
        """Parse RETURN statement.
        
        Supports:
          RETURN              → normal return
          RETURN 1            → alternate return with integer literal index
          RETURN var          → alternate return with variable expression
        """
        self.advance()
        alt = 0
        alt_var = ""
        if self.peek().kind == TokenKind.INTEGER_LIT:
            alt = int(self.advance().value)
        elif self.peek().kind == TokenKind.IDENTIFIER:
            alt_var = self.advance().value
        return Return(alternate_index=alt, alternate_var=alt_var)

    def parse_stop(self) -> Stop:
        """Parse STOP statement."""
        self.advance()
        msg = ""
        if self.peek().kind == TokenKind.STRING_LIT:
            msg = self.advance().value.strip("'\"")
        elif self.peek().kind == TokenKind.INTEGER_LIT:
            msg = self.advance().value
        return Stop(message=msg)

    def parse_pause(self) -> ASTNode:
        """Parse PAUSE statement."""
        self.advance()
        self.skip_to_eol()
        node = ASTNode(NodeType.PAUSE)
        node.__dict__["__type__"] = "PAUSE"
        return node

    def parse_assign(self) -> ASTNode:
        """Parse ASSIGN statement: ASSIGN label TO var"""
        self.advance()  # ASSIGN
        label_num = 0
        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.LABEL):
            label_num = int(self.advance().value)
        if self.peek().value.upper() == "TO":
            self.advance()
        var_name = ""
        # Accept both IDENTIFIER and KEYWORD tokens (fixed-format Fortran
        # ignores spaces in identifiers, e.g. GO BACK == GOBACK).
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            var_name = self.advance().value
            # Concatenate consecutive keyword/identifier tokens
            while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                var_name += self.advance().value
        self.skip_to_eol()
        target = Identifier(name=var_name)
        value = Literal(value=label_num, lit_type="INTEGER")
        return Assignment(target=target, value=value, is_assign_stmt=True)

    # ── I/O ────────────────────────────────────────────────────

    def parse_io(self) -> IoStatement:
        """Parse I/O statements (READ, WRITE, PRINT, OPEN, etc.)."""
        kw = self.advance().value.upper()
        io = IoStatement(io_type=kw)

        if kw == "PRINT":
            # PRINT fmt, io_list
            if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                io.fmt = "*"
                self.advance()
            elif self.peek().kind == TokenKind.INTEGER_LIT:
                io.fmt_label = int(self.advance().value)
            elif self.peek().kind == TokenKind.STRING_LIT:
                io.fmt = self.advance().value
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # Check if identifier is followed by '(' → function call as format
                save_pos = self.pos
                fmt_name = self.advance().value
                if self.match(TokenKind.DELIMITER, "("):
                    # Function call as format: print func(args), items
                    self.pos = save_pos
                    expr = self.parse_expression()
                    # Serialize to JSON-compatible dict
                    io.fmt_expr = {
                        "__type__": "FunctionCall",
                        "name": getattr(expr, "name", fmt_name),
                        "args": [{"__type__": "Identifier", "name": a.name} 
                                 if hasattr(a, "name") else {"__type__": "Literal", "value": a.value}
                                 for a in getattr(expr, "args", [])]
                    }
                    io.fmt = getattr(expr, "name", fmt_name)
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        io.io_list = self._parse_io_list()
                else:
                    # Variable format: print varname, items
                    io.fmt = fmt_name

            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                io.io_list = self._parse_io_list()

        elif kw == "INQUIRE":
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # First argument: unit number (bare integer, no unit=)
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    io.unit = int(self.advance().value)
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    saved = self.pos
                    ident = self.advance().value
                    if self.match(TokenKind.OPERATOR, "="):
                        self.advance()
                        self._parse_inquire_specifier_value(io, ident.upper())
                    else:
                        io.unit = int(ident) if ident.isdigit() else ident
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        spec = self.advance().value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_inquire_specifier_value(io, spec)
                    elif self.peek().kind == TokenKind.INTEGER_LIT:
                        if io.unit is None:
                            io.unit = int(self.advance().value)
                        else:
                            self.advance()
                    elif self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    else:
                        self.advance()
                self.expect(TokenKind.DELIMITER, ")")
            return io

        elif kw in ("READ", "WRITE"):
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # Check for internal file write: write(char_var, fmt) items
                internal_file = None
                if (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and
                    not (self.pos + 1 < len(self.tokens) and
                         self.tokens[self.pos + 1].kind == TokenKind.OPERATOR and
                         self.tokens[self.pos + 1].value == "=")):
                    expr = self.parse_expression()
                    if self.match(TokenKind.DELIMITER, ","):
                        internal_file = expr
                        if isinstance(expr, Identifier):
                            io.unit = expr.name
                        elif isinstance(expr, Literal):
                            io.unit = expr.value
                        self.advance()  # skip ,
                    else:
                        internal_file = expr
                        if isinstance(expr, Identifier):
                            io.unit = expr.name
                        elif isinstance(expr, Literal):
                            io.unit = expr.value

                # Parse specifiers
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                        io.fmt = "*"
                        if io.unit is None:
                            io.unit = "*"   # mark unit as handled (default = 6)
                        self.advance()
                    elif self.peek().kind == TokenKind.INTEGER_LIT:
                        value = int(self.advance().value)
                        if io.unit is None:
                            io.unit = value
                        else:
                            io.fmt_label = value
                    elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        ident_value = self.advance().value
                        spec = ident_value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_io_specifier_value(io, spec)
                        elif internal_file is not None:
                            io.fmt = ident_value  # second bare identifier = format variable
                        elif ident_value.lower() in self._namelist_groups:
                            # F77-style namelist group: write(unit, groupname)
                            io.nml_group = ident_value
                    elif self.peek().kind == TokenKind.STRING_LIT:
                        io.fmt = self.advance().value
                    elif self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    else:
                        self.advance()
                self.expect(TokenKind.DELIMITER, ")")

                if internal_file is not None:
                    io.internal_file = internal_file

            # Parse I/O list
            if self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                io.io_list = self._parse_io_list()

        elif kw in ("OPEN", "CLOSE"):
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        io.unit = int(self.advance().value)
                    elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        saved = self.pos
                        name = self.advance().value
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_io_specifier_value(io, name.upper())
                        else:
                            # Bare name without = is the unit value
                            self.pos = saved
                            io.unit = self.advance().value
                    elif self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    else:
                        self.advance()
                self.expect(TokenKind.DELIMITER, ")")

        elif kw in ("REWIND", "BACKSPACE", "ENDFILE"):
            # REWIND unit or REWIND(unit) or REWIND(unit=expr)
            if self.peek().kind == TokenKind.INTEGER_LIT:
                io.unit = int(self.advance().value)
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and not self.match(TokenKind.DELIMITER, "("):
                io.unit = self.advance().value
            elif self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # First arg may be unit expression without 'unit='
                if self.peek().kind == TokenKind.INTEGER_LIT:
                    io.unit = int(self.advance().value)
                elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    saved = self.pos
                    name = self.advance().value
                    if self.match(TokenKind.OPERATOR, "="):
                        # it's a specifier like unit=
                        self.advance()
                        self._parse_io_specifier_value(io, name.upper())
                    else:
                        # it's a unit expression
                        io.unit = int(name) if name.isdigit() else name
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        if io.unit is None:
                            io.unit = int(self.advance().value)
                        else:
                            self.advance()
                    elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        spec = self.advance().value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_io_specifier_value(io, spec)
                    elif self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    else:
                        self.advance()
                self.expect(TokenKind.DELIMITER, ")")

        return io

    def _io_expr_to_dict(self, expr) -> dict:
        """Convert an AST expression node to a JSON-compatible dict for IoStatement storage."""
        if isinstance(expr, Identifier):
            return {"__type__": "Identifier", "name": expr.name}
        elif isinstance(expr, ArrayRef):
            idx_dicts = []
            for idx in expr.indices:
                if isinstance(idx, (Identifier, ArrayRef, Literal, BinaryOp, UnaryOp, FunctionCall)):
                    idx_dicts.append(self._io_expr_to_dict(idx))
                else:
                    idx_dicts.append(idx)
            return {"__type__": "ArrayRef", "name": expr.name, "indices": idx_dicts}
        elif isinstance(expr, Literal):
            return {"__type__": "Literal", "value": expr.value, "lit_type": expr.lit_type,
                    "raw": getattr(expr, "raw", "")}
        elif isinstance(expr, BinaryOp):
            return {"__type__": "BinaryOp", "op": expr.op,
                    "left": self._io_expr_to_dict(expr.left),
                    "right": self._io_expr_to_dict(expr.right)}
        elif isinstance(expr, UnaryOp):
            return {"__type__": "UnaryOp", "op": expr.op,
                    "operand": self._io_expr_to_dict(expr.operand)}
        elif isinstance(expr, FunctionCall):
            return {"__type__": "FunctionCall", "name": expr.name,
                    "args": [self._io_expr_to_dict(a) if isinstance(a, (Identifier, ArrayRef, Literal, BinaryOp, UnaryOp, FunctionCall)) else a for a in expr.args]}
        return str(expr)

    def _parse_io_specifier_value(self, io: IoStatement, spec: str):
        """Parse the value of an I/O specifier (OPEN, CLOSE, REWIND, etc.)."""
        spec_map = {
            "UNIT": "unit", "FMT": "fmt", "REC": "rec", "END": "end_label",
            "ERR": "err_label", "IOSTAT": "iostat_var", "FILE": "file",
            "STATUS": "status", "ACCESS": "access", "FORM": "form",
            "RECL": "recl", "BLANK": "blank", "POSITION": "position",
            "ACTION": "action", "DELIM": "delim", "PAD": "pad",
            "ADVANCE": "advance", "NML": "nml_group",
            "POS": "pos",
        }
        attr = spec_map.get(spec, spec.lower())
        if self.peek().kind == TokenKind.STRING_LIT:
            val = self.advance().value
            # For FILE/NAME, preserve Fortran quotes to distinguish string
            # literals from variable references.
            if attr not in ("file", "name"):
                val = val.strip("'\"")
        elif self.peek().kind == TokenKind.INTEGER_LIT:
            val = int(self.advance().value)
        elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            saved_pos = self.pos
            name_token = self.advance()
            val = name_token.value.lower()
            # Check if identifier is followed by '(' → array subscript or function call.
            # If so, parse as a full expression to preserve the subscript.
            if self.peek().kind == TokenKind.DELIMITER and self.peek().value == "(":
                self.pos = saved_pos
                expr = self.parse_expression()
                val = self._io_expr_to_dict(expr)
        elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
            val = "*"
            self.advance()
        else:
            val = self.advance().value

        setattr(io, attr, val)

    def _parse_inquire_specifier_value(self, io: IoStatement, spec: str):
        """Parse the value of an INQUIRE specifier (may be variable references)."""
        # Remember the token kind before consuming it
        token_kind = self.peek().kind

        if token_kind == TokenKind.STRING_LIT:
            val = self.advance().value.strip("'\"")
        elif token_kind == TokenKind.INTEGER_LIT:
            val = int(self.advance().value)
        elif token_kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            val = self.advance().value.lower()
        elif token_kind == TokenKind.OPERATOR and self.peek().value == "*":
            val = "*"
            self.advance()
        else:
            val = self.advance().value

        spec_map = {
            "UNIT": "unit", "FMT": "fmt", "END": "end_label",
            "ERR": "err_label", "IOSTAT": "iostat_var", "FILE": "file",
            "REC": "rec", "FORM": "form_var",
            # INQUIRE variable-returning specifiers
            "NAME": "name_var", "EXIST": "exist_var", "OPENED": "opened_var",
            "NAMED": "named_var", "SEQUENTIAL": "sequential_var",
            "DIRECT": "direct_var", "NUMBER": "number_var",
            "ACCESS": "access_var", "BLANK": "blank_var",
            "RECL": "recl_var", "NEXTREC": "nextrec_var",
            "FORMATTED": "formatted_var",
        }
        attr = spec_map.get(spec, spec.lower())
        # FILE can be a literal string or a variable — distinguish by token kind
        if attr == "file":
            if token_kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                # Variable reference: store as Identifier dict (no quotes in codegen)
                setattr(io, attr, {"__type__": "Identifier", "name": val})
            else:
                # String literal or other: keep as plain string (quoted in codegen)
                setattr(io, attr, val)
        # INQUIRE variable specifiers: store as Identifier dict
        elif attr in ("name_var", "exist_var", "opened_var", "named_var",
                     "sequential_var", "direct_var", "number_var",
                     "access_var", "blank_var", "recl_var", "nextrec_var",
                     "formatted_var", "form_var"):
            if isinstance(val, str) and not val.startswith("'"):
                setattr(io, attr, {"__type__": "Identifier", "name": val})
            else:
                setattr(io, attr, val)
        else:
            setattr(io, attr, val)

    def _parse_io_list(self) -> list:
        """Parse I/O list items, including function calls and implied-DO."""
        items = []
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.KEYWORD, "CALL") or (
                self.peek().kind == TokenKind.IDENTIFIER and self.peek().value.upper() == "CALL"
            ):
                break
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            # Try implied-DO first: (expr-list, var=start, end [, step])
            if self.match(TokenKind.DELIMITER, "("):
                result = self._try_parse_implied_do()
                if result is not None:
                    items.append(result)
                    continue
                # Not implied-DO: could be I/O grouping or parenthesized expression
                saved_pos = self.pos  # position at '('
                self.advance()  # consume '('
                inner_items = self._parse_io_list()
                self.expect(TokenKind.DELIMITER, ")")
                # Check if next token is a binary operator (expression continues)
                next_tok = self.peek()
                next_op = next_tok.value.upper() if next_tok.kind == TokenKind.OPERATOR else ""
                if next_op in self._PREC and self._PREC[next_op] > 0:
                    # Parentheses are part of a larger expression, not I/O grouping
                    self.pos = saved_pos  # rewind to '('
                    expr = self.parse_expression()
                    if expr is not None:
                        items.append(expr)
                        continue
                    break
                items.extend(inner_items)
                continue
            expr = self.parse_expression()
            if expr is not None:
                items.append(expr)
            else:
                break
        return items

    def _skip_paren_block(self):
        """Skip balanced parentheses from current position."""
        depth = 1
        while depth > 0 and self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                depth += 1
            elif self.match(TokenKind.DELIMITER, ")"):
                self.advance()
                depth -= 1
            else:
                self.advance()

    def _try_parse_implied_do(self) -> Optional[ImpliedDo]:
        """Try to parse (expr-list, var=start, end [, step]) as implied-DO.
        Assumes '(' already matched. Returns None if not an implied-DO."""
        saved_pos = self.pos  # position at '('
        self.advance()  # consume '('

        # Parse the I/O items inside (could be expressions or nested implied-DOs)
        body_items = []
        while True:
            # Try nested implied-DO
            if self.match(TokenKind.DELIMITER, "("):
                inner = self._try_parse_implied_do()
                if inner is not None:
                    body_items.append(inner)
                else:
                    # Not implied-DO, restore and treat as paren expr
                    self.pos = saved_pos
                    return None
            elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT,
                                       TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
                                       TokenKind.STRING_LIT):
                body_items.append(self.parse_expression())
            elif self.match(TokenKind.OPERATOR, "-"):
                self.advance()
                if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                         TokenKind.DOUBLE_LIT):
                    lit = self.parse_literal()
                    if isinstance(lit.value, str):
                        lit.value = "-" + lit.value
                    else:
                        lit.value = -lit.value
                    body_items.append(lit)
                else:
                    self.pos = saved_pos
                    return None
            else:
                # Unexpected token, not an implied-DO
                self.pos = saved_pos
                return None

            # After each item, check for ',' or 'var=...' (implied-DO control)
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()  # consume ','
                # Check if next is 'var=...' — implied-DO control
                if (self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD) and
                    self.pos + 1 < len(self.tokens) and
                    self.tokens[self.pos + 1].kind == TokenKind.OPERATOR and
                    self.tokens[self.pos + 1].value == "="):
                    do_tok = self.advance()
                    do_var = do_tok.value.lower() if do_tok.kind == TokenKind.KEYWORD else do_tok.value
                    self.advance()  # '='
                    do_start = self.parse_expression()
                    self.expect(TokenKind.DELIMITER, ",")
                    do_end = self.parse_expression()
                    do_step = None
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        do_step = self.parse_expression()
                    self.expect(TokenKind.DELIMITER, ")")
                    body_expr = body_items[0] if len(body_items) == 1 else body_items
                    return ImpliedDo(body=body_expr, var=do_var,
                                     start=do_start, end=do_end, step=do_step)
                # Continue parsing more body items
                continue
            elif self.match(TokenKind.DELIMITER, ")"):
                # Just a parenthesized expression list, not implied-DO
                self.advance()  # consume ')'
                self.pos = saved_pos
                return None
            else:
                self.pos = saved_pos
                return None

    def parse_format(self) -> Format:
        """Parse FORMAT statement."""
        self.advance()  # FORMAT
        tokens = []
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            tokens.append(self.advance())
        self.skip_to_eol()
        # Reconstruct format string, preserving space between adjacent
        # STRING_LIT tokens so that 'abc' 'def' stays as 'abc' 'def'
        # instead of being joined into 'abc''def' (which would be
        # interpreted as an escaped quote by the format converter).
        parts = []
        str_lits = [str(t.value) for t in tokens if t.kind == TokenKind.STRING_LIT]
        for i, tok in enumerate(tokens):
            parts.append(str(tok.value))
            if (tok.kind == TokenKind.STRING_LIT
                    and i + 1 < len(tokens)
                    and tokens[i + 1].kind == TokenKind.STRING_LIT):
                parts.append(" ")
        fmt = Format(format_string="".join(parts))
        if len(str_lits) >= 2:
            fmt._string_lits = str_lits
        return fmt

    # ── Expressions ────────────────────────────────────────────

    # Operator precedence (higher = tighter binding)
    # Fortran: ** > * / > + - (binary) > // > comparisons > .NOT. > .AND. > .OR. > .EQV./.NEQV.
    # = at lowest precedence for keyword=value in struct constructors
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

    # Logical operators that stop_at_logical should break on
    _LOGICAL_OPS = {".AND.", ".OR.", ".EQV.", ".NEQV."}

    # Comparison operators
    _CMP_OPS = {".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                "==", "/=", "<=", ">=", "<", ">"}

    def _get_prec(self, op: str) -> int:
        return self._PREC.get(op.upper(), 0)

    def parse_expression(self, *, stop_at_logical: bool = False,
                         min_prec: int = 0) -> Optional[ASTNode]:
        """Parse an expression using precedence climbing.
        When stop_at_logical=True, stops before consuming .AND./.OR./.EQV./.NEQV.
        """
        tok = self.peek()
        # Handle parenthesized expression
        if tok.kind == TokenKind.DELIMITER and tok.value == "(":
            self.advance()
            left = self.parse_expression(stop_at_logical=stop_at_logical)
            if left is None:
                return None
            # Check for complex literal: (real, imag) in assignment/expression context
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()  # consume ,
                right = self.parse_expression(stop_at_logical=stop_at_logical)
                self.expect(TokenKind.DELIMITER, ")")
                # Both parts may be literals or expressions, store as tuple for codegen
                return Literal(value=(left, right), lit_type="COMPLEX")
            self.expect(TokenKind.DELIMITER, ")")
        # Handle unary operators
        elif tok.kind == TokenKind.OPERATOR and tok.value in ("-", "+"):
            self.advance()
            # In Fortran, ** binds tighter than unary -/+:  -1.3**2 = -(1.3**2)
            # But unary -/+ binds tighter than * and +:  -A*B+C = ((-A)*B)+C
            # Use min_prec = prec("**") so only ** binds inside the operand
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

        # ── Loop: interleave binary operators and % member access ──
        while True:
            # ── Precedence climbing for binary operators ──
            while self.peek().kind == TokenKind.OPERATOR:
                op_tok = self.peek()
                op_val = op_tok.value.upper()
                prec = self._get_prec(op_val)

                # Stop if precedence too low for this context
                if prec < min_prec:
                    break

                # In comparator context, stop at logical operators
                if stop_at_logical and op_val in self._LOGICAL_OPS:
                    break

                # Only consume if it's a known binary operator
                if prec == 0:
                    break

                self.advance()

                # Right-associative for **, left for everything else
                next_min_prec = prec if op_val == "**" else prec + 1

                # Comparisons: right operand stops at .AND./.OR.
                right_stop = op_val in self._CMP_OPS
                right = self.parse_expression(stop_at_logical=right_stop,
                                              min_prec=next_min_prec)
                if right:
                    left = BinaryOp(op=op_val, left=left, right=right)
                else:
                    break
                continue  # stay in binary-operator loop for chaining

            # Handle Fortran % or DEC STRUCTURE . member access (repeated for chaining)
            if not self.match(TokenKind.DELIMITER, "%") and not self.match(TokenKind.DELIMITER, "."):
                break  # no % or . → done

            delim = self.advance().value  # consume % or .
            member_name = ""
            if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                member_name = self.advance().value
            # Lowercase member names (Fortran is case-insensitive, but C++ struct members
            # use lowercase from the declaration). Keywords like IN are tokenized uppercase.
            member_name = member_name.lower()
            left = MemberAccess(target=left, member=member_name)

            # Check for array subscript after %member: o%member(1) or o%member(1:3)
            # This handles both single indices and array slices with ':'
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # consume (
                indices = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")

                # Extract the original base variable name from the MemberAccess chain
                base_name = member_name
                if isinstance(left, MemberAccess):
                    t = left.target
                    while isinstance(t, MemberAccess):
                        t = t.target
                    if hasattr(t, 'name'):
                        base_name = t.name
                # Convert to MemberArrayRef dict (same pattern as parse_assignment_or_call)
                left = {
                    "__type__": "MemberArrayRef",
                    "member": member_name,
                    "indices": indices,
                    "target_name": base_name,
                }
                # After MemberArrayRef, further %member chaining possible:
                # o%items(1:3)%value — loop will handle the trailing %value

        return left

    def parse_primary(self) -> Optional[ASTNode]:
        """Parse a primary expression."""
        tok = self.peek()
        # Logical literals: .TRUE., .FALSE.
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
        if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT,
                        TokenKind.HEX_LIT):
            return self.parse_literal()
        elif tok.kind == TokenKind.DELIMITER and tok.value == "[":
            # F90 array constructor: [val, val, ...]
            self.advance()
            values = self._parse_expression_list()
            if self.match(TokenKind.DELIMITER, "]"):
                self.advance()
            return ArrayConstructor(values=values)
        elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name_tok = self.advance()
            name = name_tok.value.lower() if name_tok.kind == TokenKind.KEYWORD else name_tok.value
            # Fortran ignores spaces within identifiers: merge consecutive
            # IDENTIFIER/KEYWORD/INTEGER_LIT tokens into a single name.
            while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD, TokenKind.INTEGER_LIT):
                _next = self.advance()
                _part = _next.value.lower() if _next.kind == TokenKind.KEYWORD else _next.value
                name += _part
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # consume (
                if self.match(TokenKind.DELIMITER, ":"):
                    # name(:hi) — lower bound omitted, treat as whole range
                    indices = [Literal(value=1, lit_type="INTEGER")]
                    second = self.parse_expression()
                    if second is not None:
                        indices.append(second)
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        third = self.parse_expression()
                        if third is not None:
                            indices.append(third)
                    self.expect(TokenKind.DELIMITER, ")")
                    return ArrayRef(name=name, indices=indices)
                # Check for substring/array-slice: name(start:end) or name(start:end:stride)
                # First, parse the first expression
                first = self.parse_expression()
                if first is None:
                    self.expect(TokenKind.DELIMITER, ")")
                    return FunctionCall(name=name, args=[])
                # Check if this is a range (substring/slice) or function call
                if self.match(TokenKind.DELIMITER, ":"):
                    # Substring or array slice: name(lo:hi) or name(lo:hi:step)
                    # or name(lo:hi, j) — multi-dimensional array slice
                    self.advance()  # consume ':'
                    indices = []
                    # Wrap first-dim range in a list [lo, hi] to match convention
                    # used by subsequent dimensions (line 3591)
                    first_range = [first if first is not None else Literal(value=1, lit_type="INTEGER")]
                    second = self.parse_expression()
                    if second is not None:
                        first_range.append(second)
                    else:
                        first_range.append(None)
                    # Check for stride: name(lo:hi:step)
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        third = self.parse_expression()
                        if third is not None:
                            first_range.append(third)
                    indices.append(first_range)
                    # Handle multi-dimensional slices: name(lo:hi, j) or name(lo:hi, j:k)
                    while self.match(TokenKind.DELIMITER, ","):
                        self.advance()  # consume ','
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
                    # Multi-arg: could be function call or array ref with slices
                    self.advance()  # consume ','
                    rest = self._parse_expression_list()
                    args = [first] + rest
                    self.expect(TokenKind.DELIMITER, ")")
                    # Check if any arg is a range (list) → ArrayRef
                    has_range = any(isinstance(a, list) for a in args)
                    if has_range:
                        return ArrayRef(name=name, indices=args)
                    result = FunctionCall(name=name, args=args)
                    # Check for substring: name(args)(start:end)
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
                    # Single arg function call or array ref: name(expr)
                    self.expect(TokenKind.DELIMITER, ")")
                    # Single expression could be function call or array element
                    # The semantic analyzer will disambiguate
                    result = FunctionCall(name=name, args=[first])
                    # Check for substring: name(arg)(start:end)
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
        # Array constructor: (/1, 2, 3, 4, 5/)
        if tok.kind == TokenKind.DELIMITER and tok.value == "(/":
            self.advance()  # consume (/
            values = []
            while not (self.peek().kind == TokenKind.DELIMITER and self.peek().value == "/)"):
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                # Try implied-DO first: (expr-list, var=start, end [, step])
                if (self.peek().kind == TokenKind.DELIMITER and
                    self.peek().value == "("):
                    ido = self._try_parse_implied_do()
                    if ido is not None:
                        values.append(ido)
                    else:
                        # Not an implied-DO, parse as parenthesized expression
                        self.advance()  # consume (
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
        }.get(tok.kind, "UNKNOWN")

        if lit_type == "INTEGER":
            try:
                if tok.kind == TokenKind.HEX_LIT:
                    # Hex literal: e.g. Z'1a', X'1a' or '1a'x → strip prefix/suffix and quotes → parse hex
                    hex_raw = tok.value
                    if hex_raw[0] in "'\"":
                        # Suffix form: 'fe'x
                        hex_raw = hex_raw.rstrip("xX").strip("'\"")
                    else:
                        # Prefix form: Z'fe' or X'fe'
                        hex_raw = hex_raw[1:].strip("'\"")
                    return Literal(value=int(hex_raw, 16), lit_type=lit_type, raw=f"0x{hex_raw}")
                return Literal(value=int(tok.value), lit_type=lit_type)
            except ValueError:
                return Literal(value=tok.value, lit_type=lit_type)
        elif lit_type in ("REAL", "DOUBLE"):
            # Keep original string — converting to Python float would truncate.
            # Fortran D/d exponents → C++ E/e for compatibility.
            # Only replace d/D in the portion before any '_' (kind suffix).
            parts = tok.value.split("_", 1)
            clean = parts[0].replace("D", "E").replace("d", "e")
            if len(parts) > 1:
                clean = clean + "_" + parts[1]
                # REAL*8 kind suffix: promote lit_type to DOUBLE so generator
                # emits the literal without the single-precision 'f' suffix.
                ks = parts[1].lower()
                # Known double-precision kind suffixes
                if ks in ("dp", "r8", "d", "q", "dk", "rd", "dble"):
                    lit_type = "DOUBLE"
            return Literal(value=clean, lit_type=lit_type)
        else:
            return Literal(value=tok.value, lit_type=lit_type)

    def _parse_expression_list(self) -> list:
        """Parse a list of expressions separated by commas, stopping at ) or EOL.
        Also handles ':' for array slice ranges."""
        exprs = []
        depth = 0
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value in (")", "]") and depth == 0:
                break
            if tok.kind == TokenKind.DELIMITER and tok.value == "," and depth == 0:
                self.advance()
                continue
            # Handle ':' as array slice range separator
            if tok.kind == TokenKind.DELIMITER and tok.value == ":" and depth == 0:
                self.advance()
                # ':' indicates this is an array slice, not a function call.
                # Replace the last entry (lower bound) with a range pair [lo, hi]
                lo = exprs[-1] if exprs else None
                if exprs:
                    exprs.pop()
                # Parse the upper bound (may be omitted for whole dimension)
                if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                   or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                    hi = self.parse_expression()
                else:
                    hi = None  # omitted bound, meaning whole dimension
                exprs.append([lo, hi])  # Store range as a pair
                continue
            # Handle dotted operators as values (not expression separators)
            if tok.kind == TokenKind.OPERATOR:
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break  # avoid infinite loop on unparseable operators
            elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                            TokenKind.INTEGER_LIT,
                            TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT,
                            TokenKind.STRING_LIT, TokenKind.HEX_LIT):
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            # Handle array constructor starters: (/ ... /) and [ ... ]
            elif (tok.kind == TokenKind.DELIMITER and
                  tok.value in ("(/", "[")):
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            # Handle parenthesized sub-expression — delegate to parse_expression
            # which correctly handles (expr) * const via Pratt precedence climbing.
            elif tok.kind == TokenKind.DELIMITER and tok.value == "(":
                expr = self.parse_expression()
                if expr is not None:
                    exprs.append(expr)
                else:
                    break
            else:
                break
        return exprs
