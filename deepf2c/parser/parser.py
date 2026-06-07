"""
Fortran 77/90 recursive-descent parser.

Takes a token stream from the lexer and produces an AST
using the node types defined in ast_nodes.py.
"""

from typing import List, Optional
from deepf2c.lexer.lexer import Token, TokenKind
from deepf2c.ast_nodes import (
    Program, Subroutine, Function, BlockData, Module,
    Declaration, VariableInfo, Assignment, Call, IfBlock,
    DoLoop, Goto, ComputedGoto, ArithmeticIf, Return,
    Stop, IoStatement, Format, DataStmt, SelectCase,
    WhereConstruct, ForallConstruct,
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    SubstringRef, ImpliedDo,
    ASTNode, NodeType
)


class ParseError(Exception):
    def __init__(self, msg: str, token: Optional[Token] = None):
        if token:
            msg = f"{msg} at line {token.line}, col {token.col}: '{token.value}'"
        super().__init__(msg)


class FortranParser:
    """Recursive descent parser for Fortran 77/90."""

    def __init__(self, tokens: List[Token], source_file: str = ""):
        self.tokens = tokens
        self.source_file = source_file
        self.pos = 0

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
            raise ParseError(f"Expected {kind.name}", tok)
        if value is not None and tok.value.upper() != value.upper():
            raise ParseError(f"Expected '{value}'", tok)
        return tok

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
        """Skip EOL tokens."""
        while self.peek().kind == TokenKind.EOL:
            self.advance()

    def skip_to_eol(self):
        """Skip tokens until EOL or EOF."""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            self.advance()

    # ── Top-level parsing ──────────────────────────────────────

    def parse(self) -> List[ASTNode]:
        """Parse the token stream into a list of top-level program units."""
        units = []
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            # Check for LABEL
            stmt_label = 0
            if self.peek().kind == TokenKind.LABEL:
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

            if keyword == "PROGRAM":
                units.append(self.parse_program())
            elif keyword == "SUBROUTINE":
                units.append(self.parse_subroutine())
            elif keyword in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL",
                           "CHARACTER", "DIMENSION", "COMMON", "PARAMETER",
                           "IMPLICIT", "SAVE", "EXTERNAL", "INTRINSIC", "DATA",
                           "EQUIVALENCE", "POINTER"):
                # Statement in implied program context
                stmt = self.parse_statement()
                prog = Program(name="implied_program", source_file=self.source_file)
                prog.body.append(stmt)
                self._parse_remaining_into_body(prog.body)
                units.append(prog)
            elif keyword == "FUNCTION":
                units.append(self.parse_function())
            elif keyword == "BLOCK":
                # Could be BLOCK DATA or just BLOCK
                self.advance()
                if self.peek().value.upper() == "DATA":
                    self.advance()
                    units.append(self.parse_block_data())
                else:
                    raise ParseError("Expected BLOCK DATA", tok)
            elif keyword == "MODULE":
                units.append(self.parse_module())
            elif keyword == "END":
                self.advance()  # skip END at top level (implied program end)
                break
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

    def _parse_remaining_into_body(self, body: list):
        """Parse remaining statements into a body list."""
        while self.peek().kind != TokenKind.EOF:
            self.skip_eol()
            if self.peek().kind == TokenKind.EOF:
                break

            # Check for END
            if self.match(TokenKind.KEYWORD, "END"):
                self.advance()
                # Could be END PROGRAM, END SUBROUTINE, etc. - just break
                if self.peek().kind == TokenKind.KEYWORD:
                    self.advance()
                break

            # Check for LABEL
            label = 0
            if self.peek().kind == TokenKind.LABEL:
                label = int(self.advance().value)

            stmt = self.parse_statement()
            if stmt is not None:
                if label:
                    stmt.label = label
                body.append(stmt)
            else:
                self.skip_to_eol()

    # ── Program units ──────────────────────────────────────────

    def parse_program(self) -> Program:
        self.advance()  # PROGRAM
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        self.skip_eol()

        prog = Program(name=name, source_file=self.source_file)
        self._parse_remaining_into_body(prog.body)
        return prog

    def parse_subroutine(self) -> Subroutine:
        self.advance()  # SUBROUTINE
        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value
        else:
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
                elif self.peek().kind == TokenKind.IDENTIFIER:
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
        return sub

    def parse_function(self) -> Function:
        self.advance()  # FUNCTION

        # Handle type prefix: INTEGER FUNCTION, REAL FUNCTION, etc.
        return_type = ""
        if self.peek().value.upper() in ("INTEGER", "REAL", "DOUBLE", "COMPLEX",
                                          "LOGICAL", "CHARACTER"):
            return_type = self.advance().value.upper()
            if return_type == "DOUBLE" and self.match(TokenKind.KEYWORD, "PRECISION"):
                self.advance()
                return_type = "DOUBLE PRECISION"

        name = ""
        if self.peek().kind == TokenKind.IDENTIFIER:
            name = self.advance().value

        # Parse parameters
        params = []
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.peek().kind == TokenKind.IDENTIFIER:
                    params.append({"type": "variable", "name": self.advance().value})
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
            if self.match(TokenKind.DELIMITER, ")"):
                self.advance()

        self.skip_eol()

        func = Function(name=name, params=params, return_type=return_type,
                       source_file=self.source_file)
        self._parse_remaining_into_body(func.body)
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
        self._parse_remaining_into_body(mod.body)
        return mod

    # ── Statements ─────────────────────────────────────────────

    def parse_statement(self) -> Optional[ASTNode]:
        """Parse a single statement."""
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

        # Assignments
        if tok.kind == TokenKind.IDENTIFIER:
            return self.parse_assignment_or_call()

        # Keyword statements
        if value in ("INTEGER", "REAL", "DOUBLE", "COMPLEX", "LOGICAL", "CHARACTER"):
            return self.parse_declaration()
        elif value == "DIMENSION":
            return self.parse_dimension()
        elif value == "COMMON":
            return self.parse_common()
        elif value == "PARAMETER":
            return self.parse_parameter()
        elif value == "IMPLICIT":
            return self.parse_implicit()
        elif value == "SAVE":
            return self.parse_save()
        elif value == "EXTERNAL":
            return self.parse_external()
        elif value == "INTRINSIC":
            return self.parse_intrinsic()
        elif value == "DATA":
            return self.parse_data()
        elif value == "EQUIVALENCE":
            return self.parse_equivalence()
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
        elif value == "CONTINUE":
            self.advance()
            return ASTNode(NodeType.CONTINUE)
        elif value == "CYCLE":
            self.advance()
            return ASTNode(NodeType.CYCLE)
        elif value == "EXIT":
            self.advance()
            return ASTNode(NodeType.EXIT)
        elif value in ("READ", "WRITE", "PRINT", "OPEN", "CLOSE", "REWIND",
                      "BACKSPACE", "ENDFILE", "INQUIRE"):
            return self.parse_io()
        elif value == "FORMAT":
            return self.parse_format()
        elif value == "ENTRY":
            return self.parse_entry()
        elif value == "ASSIGN":
            return self.parse_assign()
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
        """Parse type declaration: INTEGER, REAL, DOUBLE PRECISION, etc."""
        type_token = self.advance()
        var_type = type_token.value.upper()

        # Handle DOUBLE PRECISION
        if var_type == "DOUBLE" and self.match(TokenKind.KEYWORD, "PRECISION"):
            self.advance()
            var_type = "DOUBLE PRECISION"

        # Handle CHARACTER*n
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
                            self.advance()  # (*) assumed length
                            length = -1
                    elif self.peek().kind == TokenKind.IDENTIFIER:
                        length = -1  # variable length
                        self.advance()
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()

        # Handle *kind: INTEGER*4, REAL*8, etc.
        kind = 0
        if self.match(TokenKind.OPERATOR, "*"):
            self.advance()
            if self.peek().kind == TokenKind.INTEGER_LIT:
                kind = int(self.advance().value)

        decl = Declaration(var_type=var_type, kind=kind, length=length)

        # Parse variable list
        self._parse_variable_list(decl)

        # Handle :: syntax (F90) - skip for now
        if self.match(TokenKind.OPERATOR, ":"):
            self.advance()
            self.advance()  # second :

        return decl

    def _parse_variable_list(self, decl: Declaration):
        """Parse comma-separated variable list with optional dimensions."""
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue

            tok = self.peek()
            if tok.kind == TokenKind.IDENTIFIER:
                name = self.advance().value
                dims = []
                # Check for array dimensions: name(dim1, dim2, ...)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    while not self.match(TokenKind.DELIMITER, ")"):
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            continue
                        if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                            self.advance()
                            dims.append(["*"])
                        elif self.peek().kind == TokenKind.IDENTIFIER:
                            dims.append([self.advance().value])
                        elif self.peek().kind == TokenKind.INTEGER_LIT:
                            dims.append([int(self.advance().value)])
                        elif self.peek().kind == TokenKind.DELIMITER and self.peek().value == ":":
                            # Assumed shape (:)
                            self.advance()
                            dims.append([":"])
                        else:
                            break
                    if self.match(TokenKind.DELIMITER, ")"):
                        self.advance()

                # Check for *length on individual variable: var*len
                var_len = decl.length
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        var_len = int(self.advance().value)

                vi = VariableInfo(name=name, dimension=dims, char_len=var_len)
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

    def parse_common(self) -> ASTNode:
        """Parse COMMON statement."""
        self.advance()  # COMMON
        common_name = ""
        if self.match(TokenKind.OPERATOR, "/"):
            self.advance()
            if self.peek().kind == TokenKind.IDENTIFIER:
                common_name = self.advance().value
            self.expect(TokenKind.OPERATOR, "/")

        decl = Declaration(var_type="COMMON")
        decl.common_name = common_name
        self._parse_variable_list(decl)
        return decl

    def parse_parameter(self) -> Declaration:
        """Parse PARAMETER statement."""
        self.advance()  # PARAMETER
        # Skip for now - treat as declaration
        decl = Declaration(var_type="PARAMETER")
        return decl

    def parse_implicit(self) -> ASTNode:
        """Parse IMPLICIT statement."""
        self.advance()  # IMPLICIT
        if self.match(TokenKind.KEYWORD, "NONE"):
            self.advance()
        return ASTNode(NodeType.DECLARATION)

    def parse_save(self) -> ASTNode:
        """Parse SAVE statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.DECLARATION)

    def parse_external(self) -> ASTNode:
        """Parse EXTERNAL statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.DECLARATION)

    def parse_intrinsic(self) -> ASTNode:
        """Parse INTRINSIC statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.DECLARATION)

    def parse_equivalence(self) -> ASTNode:
        """Parse EQUIVALENCE statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.DECLARATION)

    def parse_entry(self) -> ASTNode:
        """Parse ENTRY statement."""
        self.advance()
        self.skip_to_eol()
        return ASTNode(NodeType.ENTRY)

    # ── DATA ───────────────────────────────────────────────────

    def parse_data(self) -> DataStmt:
        """Parse DATA statement."""
        self.advance()  # DATA
        ds = DataStmt()
        # Parse: DATA nlist/clist/ ...
        # nlist is a list of variable names (or implied-DO)
        # clist is a list of values enclosed in //
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            # Parse variable list
            targets = []
            while self.peek().kind == TokenKind.IDENTIFIER:
                targets.append(Identifier(name=self.advance().value))
                if self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                else:
                    break
            if targets:
                ds.targets.extend(targets)
            # Parse value list: /val1, val2, .../
            if (self.match(TokenKind.DELIMITER, "/") or
                self.match(TokenKind.OPERATOR, "/")):
                self.advance()
                while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
                    if (self.match(TokenKind.DELIMITER, "/") or
                        self.match(TokenKind.OPERATOR, "/")):
                        self.advance()
                        break
                    if self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                        continue
                    if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                             TokenKind.STRING_LIT, TokenKind.DOUBLE_LIT):
                        ds.values.append(self.parse_literal())
                    elif self.match(TokenKind.OPERATOR, "-"):
                        # Negative number: -0.49 → negate literal value
                        self.advance()
                        if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                                 TokenKind.DOUBLE_LIT):
                            lit = self.parse_literal()
                            lit.value = -lit.value
                            ds.values.append(lit)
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

        # Check for array reference: name(...)
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            indices = self._parse_expression_list()
            self.expect(TokenKind.DELIMITER, ")")

            target = ArrayRef(name=name, indices=indices)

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
                target = SubstringRef(target=target, start=start, end=end)

            # Check for assignment: target = expr
            if self.match(TokenKind.OPERATOR, "="):
                self.advance()
                value = self.parse_expression()
                return Assignment(target=target, value=value)
            else:
                # Function call (no assignment after)
                return FunctionCall(name=name, args=indices)

        # Check for assignment: name = expr
        if self.match(TokenKind.OPERATOR, "="):
            self.advance()
            value = self.parse_expression()
            return Assignment(target=Identifier(name=name), value=value)

        # Just a bare identifier
        return Identifier(name=name)

    # ── CALL ───────────────────────────────────────────────────

    def parse_call(self) -> Call:
        """Parse CALL statement."""
        self.advance()  # CALL
        name = self.advance().value

        args = []
        alt_labels = []

        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            while not self.match(TokenKind.DELIMITER, ")"):
                if self.match(TokenKind.OPERATOR, "*"):
                    self.advance()
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        alt_labels.append(int(self.advance().value))
                    else:
                        alt_labels.append(-1)  # placeholder
                elif self.peek().kind == TokenKind.IDENTIFIER:
                    args.append(Identifier(name=self.advance().value))
                elif self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT):
                    args.append(self.parse_literal())
                elif self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    continue
                else:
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

    # ── Control flow ───────────────────────────────────────────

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
                # Block IF
                if_block = IfBlock(condition=condition)
                self._parse_remaining_into_body(if_block.then_body)
                # Check for ELSEIF / ELSE
                # Simplified: parse remaining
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
            self._parse_remaining_into_body(loop.body)
            return loop

        # DO label var = start, end [, step]
        label = 0
        if self.peek().kind == TokenKind.INTEGER_LIT:
            label = int(self.advance().value)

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
            self._parse_remaining_into_body(loop.body)
            return loop

        # DO with no variable (infinite loop or DO label)
        loop = DoLoop()
        self._parse_remaining_into_body(loop.body)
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
            if self.peek().kind == TokenKind.IDENTIFIER:
                expr = Identifier(name=self.advance().value)
                return ComputedGoto(labels=labels, expression=expr)
            elif self.peek().kind == TokenKind.INTEGER_LIT:
                expr = self.parse_literal()
                return ComputedGoto(labels=labels, expression=expr)

        # Assigned GOTO: GOTO var
        if self.peek().kind == TokenKind.IDENTIFIER:
            var = self.advance().value
            return Goto(target_label=0, is_assigned=True, label_variable=var)

        # Regular GOTO: GOTO label
        if self.peek().kind == TokenKind.INTEGER_LIT:
            label = int(self.advance().value)
            return Goto(target_label=label)

        return Goto(target_label=0)

    def parse_return(self) -> Return:
        """Parse RETURN statement."""
        self.advance()
        alt = 0
        if self.peek().kind == TokenKind.INTEGER_LIT:
            alt = int(self.advance().value)
        return Return(alternate_index=alt)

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
        return ASTNode(NodeType.PAUSE)

    def parse_assign(self) -> ASTNode:
        """Parse ASSIGN statement."""
        self.advance()  # ASSIGN
        self.skip_to_eol()
        return ASTNode(NodeType.ASSIGNED_GOTO)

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

            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                io.io_list = self._parse_io_list()

        elif kw in ("READ", "WRITE"):
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                # Check for internal file write: write(char_var, fmt) items
                internal_file = None
                if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    expr = self.parse_expression()
                    if self.match(TokenKind.DELIMITER, ","):
                        internal_file = expr
                        self.advance()  # skip ,
                    else:
                        internal_file = expr

                # Parse specifiers
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
                        io.fmt = "*"
                        self.advance()
                    elif self.peek().kind == TokenKind.INTEGER_LIT:
                        io.unit = int(self.advance().value)
                    elif self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                        spec = self.advance().value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_io_specifier_value(io, spec)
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
                        spec = self.advance().value.upper()
                        if self.match(TokenKind.OPERATOR, "="):
                            self.advance()
                            self._parse_io_specifier_value(io, spec)
                    elif self.match(TokenKind.DELIMITER, ","):
                        self.advance()
                    else:
                        self.advance()
                self.expect(TokenKind.DELIMITER, ")")

        elif kw in ("REWIND", "BACKSPACE", "ENDFILE"):
            if self.peek().kind == TokenKind.INTEGER_LIT:
                io.unit = int(self.advance().value)
            elif self.match(TokenKind.DELIMITER, "("):
                self.advance()
                while not self.match(TokenKind.DELIMITER, ")"):
                    if self.peek().kind == TokenKind.INTEGER_LIT:
                        io.unit = int(self.advance().value)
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

    def _parse_io_specifier_value(self, io: IoStatement, spec: str):
        """Parse the value of an I/O specifier."""
        if self.peek().kind == TokenKind.STRING_LIT:
            val = self.advance().value.strip("'\"")
        elif self.peek().kind == TokenKind.INTEGER_LIT:
            val = int(self.advance().value)
        elif self.peek().kind == TokenKind.IDENTIFIER:
            val = self.advance().value
        elif self.peek().kind == TokenKind.OPERATOR and self.peek().value == "*":
            val = "*"
            self.advance()
        else:
            val = self.advance().value

        spec_map = {
            "UNIT": "unit", "FMT": "fmt", "REC": "rec", "END": "end_label",
            "ERR": "err_label", "IOSTAT": "iostat_var", "FILE": "file",
            "STATUS": "status", "ACCESS": "access", "FORM": "form",
            "RECL": "recl", "BLANK": "blank", "POSITION": "position",
            "ACTION": "action", "DELIM": "delim", "PAD": "pad",
            "ADVANCE": "advance", "NML": "nml_group",
        }
        attr = spec_map.get(spec, spec.lower())
        setattr(io, attr, val)

    def _parse_io_list(self) -> list:
        """Parse I/O list items, including function calls and implied-DO."""
        items = []
        while self.peek().kind not in (TokenKind.EOL, TokenKind.EOF):
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                continue
            # Implied-DO: (expr-list, i=1,10) or (expr, i=1,10,2)
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()  # (
                # Try to parse as implied-DO: collect comma-separated expressions,
                # then check for var=start,end[,step]
                exprs = [self.parse_expression()]
                while self.match(TokenKind.DELIMITER, ","):
                    self.advance()
                    # Check if next is var=... pattern (implied-DO control)
                    if (self.peek().kind == TokenKind.IDENTIFIER and
                        self.pos + 1 < len(self.tokens) and
                        self.tokens[self.pos + 1].kind == TokenKind.OPERATOR and
                        self.tokens[self.pos + 1].value == "="):
                        # Implied-DO control: var=start, end [, step]
                        do_var = self.advance().value
                        self.advance()  # =
                        do_start = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ",")
                        do_end = self.parse_expression()
                        do_step = None
                        if self.match(TokenKind.DELIMITER, ","):
                            self.advance()
                            do_step = self.parse_expression()
                        self.expect(TokenKind.DELIMITER, ")")
                        items.append(ImpliedDo(
                            body=exprs[0] if len(exprs)==1 else exprs,
                            var=do_var,
                            start=do_start,
                            end=do_end,
                            step=do_step
                        ))
                        break
                    else:
                        exprs.append(self.parse_expression())
                else:
                    # No implied-DO found, just expressions in parens
                    self.expect(TokenKind.DELIMITER, ")")
                    items.extend(exprs)
                continue
            if self.peek().kind == TokenKind.IDENTIFIER:
                name = self.advance().value
                # Check for function call: name(args)
                if self.match(TokenKind.DELIMITER, "("):
                    self.advance()
                    args = self._parse_expression_list()
                    self.expect(TokenKind.DELIMITER, ")")
                    items.append(FunctionCall(name=name, args=args))
                else:
                    items.append(Identifier(name=name))
            elif self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                       TokenKind.STRING_LIT, TokenKind.DOUBLE_LIT):
                items.append(self.parse_literal())
            elif self.match(TokenKind.OPERATOR, "-"):
                # Negative number: -1.d111
                self.advance()
                if self.peek().kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                                         TokenKind.DOUBLE_LIT):
                    lit = self.parse_literal()
                    lit.value = -lit.value
                    items.append(lit)
            else:
                break
        return items

    def parse_format(self) -> Format:
        """Parse FORMAT statement."""
        self.advance()  # FORMAT
        self.skip_to_eol()
        return Format()

    # ── Expressions ────────────────────────────────────────────

    def parse_expression(self) -> Optional[ASTNode]:
        """Parse an expression (handles binary operators)."""
        left = self.parse_primary()
        if left is None:
            return None

        # Check for binary operator
        while self.peek().kind == TokenKind.OPERATOR:
            op_tok = self.peek()
            op_val = op_tok.value.upper()
            # Only consume if it's a known binary operator
            if op_val in (".EQ.", ".NE.", ".LT.", ".LE.", ".GT.", ".GE.",
                         ".AND.", ".OR.", ".EQV.", ".NEQV.", "//",
                         "+", "-", "*", "/", "**",
                         "==", "/=", "<=", ">=", "<", ">"):
                self.advance()
                right = self.parse_primary()
                if right:
                    left = BinaryOp(op=op_val, left=left, right=right)
                else:
                    break
            else:
                break

        return left

    def parse_primary(self) -> Optional[ASTNode]:
        """Parse a primary expression."""
        tok = self.peek()
        if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT):
            return self.parse_literal()
        elif tok.kind == TokenKind.IDENTIFIER:
            name = self.advance().value
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                args = self._parse_expression_list()
                self.expect(TokenKind.DELIMITER, ")")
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
            return Identifier(name=name)
        return None

    def parse_literal(self) -> Literal:
        """Parse a literal value."""
        tok = self.advance()
        lit_type = {
            TokenKind.INTEGER_LIT: "INTEGER",
            TokenKind.REAL_LIT: "REAL",
            TokenKind.DOUBLE_LIT: "DOUBLE",
            TokenKind.STRING_LIT: "CHARACTER",
        }.get(tok.kind, "UNKNOWN")

        if lit_type == "INTEGER":
            try:
                return Literal(value=int(tok.value), lit_type=lit_type)
            except ValueError:
                return Literal(value=tok.value, lit_type=lit_type)
        elif lit_type in ("REAL", "DOUBLE"):
            try:
                clean = tok.value.replace("D", "E").replace("d", "E")
                return Literal(value=float(clean), lit_type=lit_type)
            except ValueError:
                return Literal(value=tok.value, lit_type=lit_type)
        else:
            return Literal(value=tok.value, lit_type=lit_type)

    def _parse_expression_list(self) -> list:
        """Parse a list of expressions separated by commas, stopping at ) or EOL."""
        exprs = []
        depth = 0
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value == ")" and depth == 0:
                break
            if tok.kind == TokenKind.DELIMITER and tok.value == "(":
                depth += 1
                self.advance()
                continue
            if tok.kind == TokenKind.DELIMITER and tok.value == ")" and depth > 0:
                depth -= 1
                self.advance()
                continue
            if tok.kind == TokenKind.DELIMITER and tok.value == "," and depth == 0:
                self.advance()
                continue
            # Handle dotted operators as values (not expression separators)
            if tok.kind == TokenKind.OPERATOR:
                exprs.append(self.parse_expression())
            elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.INTEGER_LIT,
                            TokenKind.REAL_LIT, TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT):
                exprs.append(self.parse_primary())
            else:
                break
        return exprs
