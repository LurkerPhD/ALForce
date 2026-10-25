"""
Expression parsing mixin for FortranParser.

Contains Pratt-style expression parser with precedence climbing,
literal parsing, and expression list parsing.  Extracted from the
monolithic parser.py as part of P0-C2a (architecture audit).

Mixed into ``FortranParser`` via multiple inheritance.
"""

from typing import TYPE_CHECKING, Any, List, Optional
from src.lexer.lexer import TokenKind, is_defined_operator
from src.kind_defaults import KIND_SINGLE_REAL
from src.ast_nodes import (
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    SubstringRef, ArrayConstructor, MemberAccess,
    ASTNode,
)

if TYPE_CHECKING:
    from src.lexer.lexer import Token


def _literal_is_double(part: Any) -> bool:
    """True when *part* is a DOUBLE PRECISION literal constant."""
    return isinstance(part, Literal) and (
        getattr(part, 'lit_type', '') == "DOUBLE"
        or int(getattr(part, 'kind', 0) or 0) > 4)


def _complex_literal_type(left: Any, right: Any) -> str:
    """The type a ``(re, im)`` primary denotes: COMPLEX or DOUBLE_COMPLEX.

    F2018 7.6: a complex literal's kind is that of its parts — ``(1.2d0,
    -4.d0)`` is DOUBLE COMPLEX, ``(1.2, -4.)`` is default COMPLEX.  Reading
    it off the components is what keeps ``lit_type`` (the one field the
    literal's lowering and typing consult) from overriding the source's own
    kind and emitting a single-precision constructor for a double literal.
    """
    return ("DOUBLE_COMPLEX"
            if _literal_is_double(left) or _literal_is_double(right)
            else "COMPLEX")


class _ExprHost:
    """The host contract this mixin requires — declared, not just documented.

    The docstring below used to describe these methods in prose ("the host
    class must provide ..."), which no checker could verify: mypy saw
    ``self.peek()`` on a class that never defines ``peek`` and reported 88
    missing attributes.  Declaring them here makes the requirement
    machine-checked — a host that stops providing one fails at the type level,
    and the mixin's own body type-checks against this contract.

    The bodies are unreachable: ``_ExprMixin`` is only ever used as a mixin
    (``FortranParser(_ExprMixin, ...)``), so the concrete methods on the host
    win by MRO and these are never called.  They exist for the type checker.
    """

    def peek(self) -> "Token":
        raise NotImplementedError

    def advance(self) -> "Token":
        raise NotImplementedError

    def expect(self, kind: TokenKind, value: Optional[str] = None) -> "Token":
        raise NotImplementedError

    def match(self, kind: TokenKind, value: Optional[str] = None) -> bool:
        raise NotImplementedError

    def _peek_next_kind(self) -> Optional[TokenKind]:
        raise NotImplementedError

    # The token stream and its cursor.  ``_try_consume_keyword_arg`` below
    # reads ONE token past the cursor (is the next token a bare ``=``?), which
    # ``peek()``/``advance()`` cannot express without consuming.
    tokens: List[Any]
    pos: int

    def _try_parse_implied_do(self) -> Optional[Any]:
        raise NotImplementedError

    # Folded PARAMETER values, ``name.lower() -> int``.  A literal's named
    # KIND suffix is looked up here: ``WP = KIND(1.D0)`` puts 8 under "wp",
    # and that is what makes ``0._wp`` a DOUBLE PRECISION literal rather than
    # a default real.  Declared (not just documented) so the requirement is
    # machine-checked like the methods above.
    _param_values: dict

    def _make_member_array_ref(self, target: Any, member: str,
                               args: Any,
                               keyword_args: Optional[list] = None) -> Any:
        raise NotImplementedError

    # The parser's own type-spec readers (R702/R703/R704).  An array
    # constructor's optional ``type-spec ::`` is read at an EXPRESSION
    # position, but it is a specification, so its kind and CHARACTER-length
    # parts must come from the same readers a declaration uses rather than a
    # second copy of the rules (see ``_parse_type_spec_tokens``).  Declared
    # here on the same contract-by-type basis as the methods above.
    source_file: str

    def _parse_type_kind(self, var_type: str) -> Any:
        raise NotImplementedError

    def _parse_character_length(self, var_type: str) -> Any:
        raise NotImplementedError


# F2018 R702 ``intrinsic-type-spec`` bases.  A ``type-spec`` whose first token
# is NOT one of these names a DERIVED type (see
# ``_ExprMixin._parse_type_spec_tokens``), so this set is what tells the two
# arms of R702 apart — it is the intrinsic half of the rule, not a filter.
_INTRINSIC_TYPE_SPEC_BASES = frozenset({
    "INTEGER", "REAL", "DOUBLE PRECISION", "DOUBLE COMPLEX",
    "DOUBLEPRECISION", "DOUBLECOMPLEX", "COMPLEX", "LOGICAL", "CHARACTER",
    "BYTE",
})


class _ExprMixin(_ExprHost):
    """Expression parsing mixin — Pratt precedence climbing.

    Requires the host class to provide:
      - self.peek(), self.advance(), self.match(), self.expect()
      - self._try_parse_implied_do(), self._make_member_array_ref()

    This contract is declared as ``_ExprHost`` above so the type checker
    enforces it; the names are listed here for a human reader.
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

    #: Precedence of a DEFINED operator used infix.  F2018 R1022 spells it
    #: ``expr -> [expr defined-binary-op] level-5-expr``: it sits at the very
    #: BOTTOM of the expression grammar, looser than every intrinsic operator
    #: (level-5-expr is the whole ``.EQV./.NEQV.``-and-tighter chain), and it is
    #: left-recursive, so it associates to the left.  Both facts are visible in
    #: the source: ``a .JOIN. b + c`` is ``a .JOIN. (b + c)``.
    _DEFINED_OP_PREC = 1

    def _get_prec(self, op: str) -> int:
        prec = self._PREC.get(op.upper())
        if prec is not None:
            return prec
        # A defined operator is not in the table — its NAME is the program's to
        # choose — so it is recognized by its shape (``.name.``, not one of the
        # intrinsic spellings) and takes the precedence the standard gives it.
        if is_defined_operator(op):
            return self._DEFINED_OP_PREC
        return 0

    def parse_expression(self, *, stop_at_logical: bool = False,
                         min_prec: int = 0) -> Optional[ASTNode]:
        """Parse an expression using precedence climbing."""
        left = self._parse_expression_primary(stop_at_logical, min_prec)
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

            if self.match(TokenKind.DELIMITER, "%") \
                    or self.match(TokenKind.DELIMITER, "."):
                left = self._parse_member_suffix(left)
                continue

            # A ``(lo:hi)`` suffix makes a completed primary a SUBSTRING
            # reference: F2018 R908/R909 make the parent-string a
            # scalar-variable-name, an array-element, a
            # scalar-structure-component (a ``%`` chain), an array section or a
            # scalar-character-LITERAL-constant.  The suffix is therefore a
            # postfix of ANY primary, and this loop is the one point every
            # primary reaches.  ``_parse_paren_call_or_ref`` already applies it
            # to its own call / ``A(:)`` / single-subscript exits, so
            # re-applying it there is a no-op; the exits missing it (a literal,
            # a ``%`` member chain, and the section forms whose lower bound is
            # an EXPRESSION, e.g. ``a(1:2)(2:4)``) used to return the bare
            # primary and leave ``(lo:hi)`` to the enclosing parser.  That
            # raised "Expected ')'" and the ENCLOSING UNIT was dropped whole —
            # every name in it then fell back to IMPLICIT typing (measured on
            # gfortran.dg's actual_array_substr_1 / actual_array_subref /
            # string_array_constructor_4, where a ``character(len=…) :: a(4)``
            # arrived as scalar REAL and the downstream error named an innocent
            # construct).  The attach must stay INSIDE this loop: a substring is
            # itself an operand, so ``e(1:1)(1:1) == x`` still owes the ``==``
            # to the operator loop above.
            sub = self._maybe_substring_suffix(left)
            if sub is left:
                break
            left = sub

        return left

    def _parse_expression_primary(self, stop_at_logical: bool,
                                  min_prec: int) -> Optional[ASTNode]:
        """Parse the leading primary (or parenthesized/unary expression)."""
        tok = self.peek()
        if tok.kind == TokenKind.DELIMITER and tok.value == "(":
            self.advance()
            left = self.parse_expression(stop_at_logical=stop_at_logical)
            if left is None:
                return None
            if self.match(TokenKind.DELIMITER, ","):
                self.advance()
                right = self.parse_expression(stop_at_logical=stop_at_logical)
                self.expect(TokenKind.DELIMITER, ")")
                return Literal(value=(left, right),
                               lit_type=_complex_literal_type(left, right))
            self.expect(TokenKind.DELIMITER, ")")
            # A parenthesized primary is an EXPRESSION, not the designator it
            # encloses (F2018 R1001/R1002, 9.4.2): ``(x)`` has a value but no
            # variable identity, so it is not a whole array and cannot be
            # defined.  Recording that here is what lets a consumer that must
            # tell the two apart ask, instead of reading the same node either
            # way.  The attribute survives AST serialization (step3 walks
            # ``__dict__``), so it reaches the HIR bridge as a plain key.
            if hasattr(left, "__dict__"):
                left.__dict__["parenthesized"] = True
            return left
        if tok.kind == TokenKind.OPERATOR and tok.value in ("-", "+"):
            self.advance()
            unary_min_prec = max(min_prec, self._get_prec("**"))
            operand = self.parse_expression(min_prec=unary_min_prec)
            if operand is None:
                return None
            return UnaryOp(op=tok.value, operand=operand)
        if tok.kind == TokenKind.OPERATOR and tok.value.upper() == ".NOT.":
            self.advance()
            operand = self.parse_expression(min_prec=self._get_prec(".NOT."))
            if operand is None:
                return None
            return UnaryOp(op=".NOT.", operand=operand)
        # DEFINED UNARY operator — F2018 R1002 ``level-1-expr ->
        # [defined-unary-op] primary``.  Its operand is a PRIMARY, not an
        # expression, so it binds tighter than ``**``: ``.TWICE. a ** 2`` is
        # ``(.TWICE. a) ** 2`` (unlike unary minus, which is ``-(a**2)``).
        # The token is one OPERATOR spelled ``.NAME.`` — the lexer hands a
        # defined name through in that form so this branch can recognize it
        # the same way a reference to it does, and so a dotted name can never
        # be read as a structure-component selector here.
        if tok.kind == TokenKind.OPERATOR and is_defined_operator(tok.value):
            self.advance()
            operand = self._parse_expression_primary(stop_at_logical,
                                                    min_prec)
            if operand is None:
                return None
            # The OPERAND is a primary, and a part-ref / substring suffix
            # belongs to it — ``.TR. this%base`` is ``.TR.(this%base)``, not
            # ``(.TR. this)%base`` (measured: gfortran rejects
            # ``.tw. a%v`` when ``.tw.`` takes the whole object, i.e. it
            # reads the component as the operand).  Leaving the suffix to the
            # enclosing expression loop attached it to the UnaryOp instead,
            # and the member's base then had no type (H008 on
            # gap_dg_typebound_operator_15).  Everything looser than the
            # operator (``**`` and up) is still left to the caller, which is
            # what makes ``.TWICE. a ** 2`` mean ``(.TWICE. a) ** 2``.
            while True:
                if self.match(TokenKind.DELIMITER, "%") \
                        or self.match(TokenKind.DELIMITER, "."):
                    operand = self._parse_member_suffix(operand)
                    continue
                sub = self._maybe_substring_suffix(operand)
                if sub is operand:
                    break
                operand = sub
            return UnaryOp(op=tok.value.upper(), operand=operand)
        return self.parse_primary()

    def _parse_member_suffix(self, left: ASTNode) -> ASTNode:
        """Parse a ``%``/``.`` member-access chain with optional array suffix."""
        self.advance()  # consume % or .
        member_name = ""
        if self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            member_name = self.advance().value
        member_name = member_name.lower()
        left = MemberAccess(target=left, member=member_name)
        if self.match(TokenKind.DELIMITER, "("):
            self.advance()
            # ``o%binding(dummy=value)`` is the member-access spelling of the
            # SAME reference ``call o%binding(dummy=value)`` writes as a
            # statement (F2018 R1031/R1033), so the parenthesized list
            # associates keywords exactly like a call's — see
            # ``_try_consume_keyword_arg``.  For a genuine array subscript the
            # association is empty and nothing changes.
            keyword_args: list = []
            indices = self._parse_expression_list(keywords=keyword_args)
            self.expect(TokenKind.DELIMITER, ")")
            # Keep the FULL target chain so arr(i)%member(j) does not lose
            # the outer subscript (a bare target_name cannot express it).
            return self._make_member_array_ref(left.target, member_name,
                                               indices, keyword_args)
        return left

    def _try_kind_prefixed_char_literal(self) -> Optional[Literal]:
        """Recognize ``kind_'...'`` — a CHARACTER literal with a KIND prefix.

        F2018 R724: ``char-literal-constant`` is ``[kind-param _] '...'`` or
        ``[kind-param _] "..."``, and ``kind-param`` is an integer kind
        parameter written either as a digit-string or as a name
        (``integer, parameter :: ck = kind('a')`` ... ``ck_'()'``).

        The lexer necessarily delivers this as TWO tokens: the kind-param plus
        its trailing ``_`` is scanned as one word (``ck_``, ``1_``) and the
        quoted run as a separate STRING_LIT.  Nothing else in the grammar
        places a name ending in ``_`` directly before a string literal, so the
        token pair identifies the construct on its own — and it must, because
        a blank between ``ck_`` and the quote is *free-form illegal* (gfortran:
        ``ck_ 'a'`` → "Unclassifiable statement") while being *fixed-form
        insignificant* (``ck_ 'a'`` and ``ck_'a'`` are the same program
        there, and both reach the parser as this same token pair).

        The kind selects the CHARACTER representation; the VALUE is the string
        itself.  Every character kind the project can represent is the default
        one (kind 1), which is exactly what the existing emitted
        ``f2c_string`` is — so this returns the plain CHARACTER literal and
        introduces no new runtime representation.

        Leaving the pair unrecognized was not merely a wrong value: the
        expression ended at the kind word, stranding the string literal as the
        next "statement" inside the enclosing construct body, where
        ``parse_statement`` refuses it without consuming — see
        ``_require_progress`` and
        tests/e2e_single/gap_kind_prefixed_char_literal.f90.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.INTEGER_LIT):
            return None
        if not tok.value.endswith("_"):
            return None
        if self._peek_next_kind() is not TokenKind.STRING_LIT:
            return None
        self.advance()  # the kind-param and its '_' (e.g. ck_ / 1_)
        return Literal(value=self.advance().value, lit_type="CHARACTER")

    def _try_consume_keyword_arg(self) -> Optional[str]:
        """Recognize ``NAME = ...`` at an argument-list position.

        F2018 R1520 ``actual-arg-spec`` is either ``actual-arg`` or
        ``keyword = actual-arg``, and a keyword names the DUMMY the value
        binds to (F2018 15.5.2.4).  The parser must therefore record the
        association — the callee is unknown here, so only the NAME can be
        carried and the caller resolves it against the callee's dummies.

        The test is exactly the one ``parse_call`` applies to a CALL
        statement's keyword: a NAME immediately followed by a bare ``=``.
        There is no ambiguity to guard against, because FORTRAN HAS NO ``=``
        OPERATOR IN AN EXPRESSION — ``==`` / ``/=`` / ``<=`` / ``>=`` / the
        dotted comparisons are single tokens the lexer produces, and the
        ``"=": 1`` precedence entry exists only so the pre-existing readers
        (structure constructors, intrinsic ``KIND=`` selectors) can spell an
        association as an assignment-shaped node.  So any number of keyword
        actuals may follow one another (``kv(r = 2.0, i = 7)``) in any order,
        and there is no "after the first keyword" state to keep.

        Returns the lower-cased name and consumes the name and the ``=`` when
        it matched, else ``None`` with the cursor untouched.
        """
        tok = self.peek()
        if tok.kind not in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            return None
        if self.pos + 1 >= len(self.tokens):
            return None
        nxt = self.tokens[self.pos + 1]
        if nxt.kind is not TokenKind.OPERATOR or nxt.value != "=":
            return None
        name = str(tok.value).lower()
        self.advance()  # the name
        self.advance()  # '='
        return name

    def parse_primary(self) -> Optional[ASTNode]:
        """Parse a primary expression."""
        tok = self.peek()
        kind_char = self._try_kind_prefixed_char_literal()
        if kind_char is not None:
            return kind_char
        if tok.kind == TokenKind.OPERATOR \
                and tok.value.upper().startswith((".TRUE.", ".FALSE.")):
            self.advance()
            return self._logical_literal(tok.value)
        if tok.kind == TokenKind.HOLLERITH:
            self.advance()
            return Literal(value=tok.value, lit_type="HOLLERITH")
        if tok.kind in (TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                        TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT,
                        TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
                        TokenKind.BINARY_LIT):
            return self.parse_literal()
        elif tok.kind == TokenKind.DELIMITER and tok.value == "[":
            # ``[ ac-value-list ]`` is one of the two spellings of an array
            # constructor (F2018 R769), so its value list is the same
            # production the old ``(/ ... /)`` spelling parses — including
            # the ``ac-implied-do`` (R771) it must therefore accept too.
            self.advance()
            type_spec = self._try_array_constructor_type_spec()
            values = self._parse_expression_list(implied_do=True)
            if self.match(TokenKind.DELIMITER, "]"):
                self.advance()
            return ArrayConstructor(values=values, type_spec=type_spec)
        elif tok.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
            name = self._parse_primary_name()
            if self.match(TokenKind.DELIMITER, "("):
                self.advance()
                return self._parse_paren_call_or_ref(name)
            return Identifier(name=name)
        if tok.kind == TokenKind.DELIMITER and tok.value == "(/":
            return self._parse_slash_array_constructor()
        return None

    def _parse_primary_name(self) -> str:
        """Parse a (possibly space-merged) identifier name."""
        name_tok = self.advance()
        name = name_tok.value.lower() \
            if name_tok.kind == TokenKind.KEYWORD else name_tok.value
        while self.peek().kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                                   TokenKind.INTEGER_LIT):
            _next = self.advance()
            _part = _next.value.lower() \
                if _next.kind == TokenKind.KEYWORD else _next.value
            name += _part
        return name

    def _maybe_substring_suffix(self, result: ASTNode) -> ASTNode:
        """Wrap *result* in a SubstringRef when a ``(lo:hi)`` suffix follows."""
        if not self.match(TokenKind.DELIMITER, "("):
            return result
        self.advance()
        start = self.parse_expression()
        end = start
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()
            end = self.parse_expression()
        self.expect(TokenKind.DELIMITER, ")")
        return SubstringRef(target=result, start=start, end=end)

    def _parse_multi_dim_range(self, name: str,
                               first: Optional[ASTNode]) -> ASTNode:
        """Parse ``name(first:second[, dim...])`` multi-dim range array ref."""
        self.advance()  # consume ':'
        # Heterogeneous by construction and by the AST contract
        # (``ArrayRef.indices: list``): each element is either a single
        # subscript expression or a nested bound list ``[lo, hi(, step)]``
        # whose entries are expressions or None for a bare ':'.  ``Any`` is
        # the accurate element type for that union of shapes.
        indices: List[Any] = []
        # A bare ':' lower bound stays None (not a fabricated literal 1): the
        # array's OWN declared lower bound must resolve it — a non-1-lb array
        # A(0:9,3), A(:,k) reads rows 0..9 (audit round 12 F5).  A fabricated
        # 1 is indistinguishable from an explicit ``1:`` at lowering time.
        first_range = [first if first is not None else None]
        second = self.parse_expression()
        first_range.append(second if second is not None else None)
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
                dim_range = [dim_lo if dim_lo is not None else None]
                dim_range.append(dim_hi if dim_hi is not None else None)
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    step = self.parse_expression()
                    if step is not None:
                        dim_range.append(step)
                indices.append(dim_range)
            else:
                indices.append(dim_lo if dim_lo is not None
                               else Literal(value=1, lit_type="INTEGER"))
        self.expect(TokenKind.DELIMITER, ")")
        return ArrayRef(name=name, indices=indices)

    def _parse_paren_call_or_ref(self, name: str) -> ASTNode:
        """Parse a parenthesized primary: call, array ref, or section range."""
        if self.match(TokenKind.DELIMITER, ":"):
            self.advance()  # consume ':'
            # Fortran section shorthand: B(:j1) / B(:) / B(::stride),
            # and multi-dim sections like B(:,2) / B(:,:,1).  A bare ':'
            # lower bound is None (resolved to the array's own lbound at
            # lowering — audit round 12 F5); a bare scalar dim with no ':'
            # keeps the fabricated 1 (it is an invalid ``A(,j)`` anyway).
            indices: List[Any] = [[None]]  # bare ':' lower bound → None
            second = self.parse_expression()
            indices[0].append(second if second is not None else None)
            if self.match(TokenKind.DELIMITER, ":"):
                self.advance()
                third = self.parse_expression()
                if third is not None:
                    indices[0].append(third)
            while self.match(TokenKind.DELIMITER, ","):
                self.advance()
                dim_lo = self.parse_expression()
                if self.match(TokenKind.DELIMITER, ":"):
                    self.advance()
                    dim_hi = self.parse_expression()
                    dim_range = [dim_lo if dim_lo is not None else None]
                    dim_range.append(dim_hi if dim_hi is not None else None)
                    if self.match(TokenKind.DELIMITER, ":"):
                        self.advance()
                        step = self.parse_expression()
                        if step is not None:
                            dim_range.append(step)
                    indices.append(dim_range)
                else:
                    indices.append(dim_lo if dim_lo is not None
                                   else Literal(value=1, lit_type="INTEGER"))
            self.expect(TokenKind.DELIMITER, ")")
            # A section reference is a string-valued PARENT like any other, so
            # a following ``(lo:hi)`` is its SUBSTRING suffix — the same rule
            # the two exits below apply (``a(1)(2:3)``, ``f(x)(1:2)``).  This
            # exit used to return the bare ArrayRef, so ``a(:)(m:m+5)`` left
            # the ``(m:m+5)`` to the enclosing expression parser, which failed
            # with "Expected ')'": the whole unit was then dropped and every
            # name in it fell back to IMPLICIT typing — measured on
            # gfortran.dg's actual_array_substr_2, whose
            # ``character(len=12) :: a(2)`` arrived as a scalar REAL.
            return self._maybe_substring_suffix(
                ArrayRef(name=name, indices=indices))
        keyword_args: list = []
        paren_args: list = []
        first = self._parse_actual_arg(keyword_args, paren_args)
        if first is None:
            self.expect(TokenKind.DELIMITER, ")")
            return FunctionCall(name=name, args=[])
        if self.match(TokenKind.DELIMITER, ":"):
            return self._parse_multi_dim_range(name, first)
        if self.match(TokenKind.DELIMITER, ","):
            self.advance()
            # The leading actual may itself have been a keyword, and the
            # association is counted among THIS list's actuals — hence the
            # out-list is threaded through rather than returned.
            rest = self._parse_expression_list(keywords=keyword_args,
                                               keyword_offset=1,
                                               parens=paren_args)
            args = [first] + rest
            self.expect(TokenKind.DELIMITER, ")")
            if any(isinstance(a, list) for a in args):
                return ArrayRef(name=name, indices=args)
            return self._maybe_substring_suffix(
                FunctionCall(name=name, args=args,
                             keyword_args=keyword_args,
                             paren_args=paren_args))
        self.expect(TokenKind.DELIMITER, ")")
        return self._maybe_substring_suffix(
            FunctionCall(name=name, args=[first],
                         keyword_args=keyword_args,
                         paren_args=paren_args))

    def _parse_actual_arg(self, keywords: List[Any],
                          parens: Optional[List[int]] = None
                          ) -> Optional[ASTNode]:
        """One actual at the HEAD of an argument list, appending its keyword.

        The head is parsed by ``parse_expression`` directly (it is what tells
        a call from a range subscript), so the ``NAME = value`` recognition
        the rest of the list gets from ``_parse_expression_list`` has to be
        applied here too — otherwise ``kv(r = 2.0, i = 7)`` records a keyword
        for the second actual only, and the first one is lost as a comparison.

        *parens* records that the head was written as a parenthesized group
        — see ``_parse_expression_list``.
        """
        kw_name = self._try_consume_keyword_arg()
        _paren = (parens is not None
                  and self.peek().kind == TokenKind.DELIMITER
                  and self.peek().value == "(")
        expr = self.parse_expression()
        if kw_name is not None and expr is not None:
            keywords.append((kw_name, 0))   # the head IS actual 0
        if parens is not None and expr is not None and _paren:
            parens.append(0)
        return expr

    def _parse_slash_array_constructor(self) -> ArrayConstructor:
        """Parse an old-style ``(/ values /)`` array constructor."""
        self.advance()  # consume (/
        # ``(/ ... /)`` and ``[ ... ]`` are the two spellings of ONE
        # production (F2018 R769), so both open with the same optional
        # ``type-spec ::`` of R770 — ``(/ real :: data60 /)`` is exactly as
        # legal as ``[real :: data60]``, and this spelling is what the
        # gfortran.dg MAXLOC/MINLOC-with-DIM fixtures use.  Sharing the
        # scanner keeps the two spellings parsing one ac-spec, not two.
        type_spec = self._try_array_constructor_type_spec()
        # The value list is built by the SAME routine the ``[ ... ]`` spelling
        # uses.  Both spellings are one production (F2018 R769), and
        # ``_parse_expression_list(implied_do=True)`` is the only one that
        # knows an ac-value is ``expr`` OR ``ac-implied-do``.  The hand-rolled
        # loop that used to sit here consumed the '(' of a parenthesized
        # ac-value itself and then parsed a SINGLE expression, so the two
        # shapes that group spans more than one token both died with
        # "Expected ')'" on the group's own comma — a complex literal
        # ``(/ (1.0,2.0) /)`` and a group the expression continues,
        # ``(/ (a+b)*c /)``.  Each of those dropped the ENCLOSING UNIT.
        values = self._parse_expression_list(implied_do=True)
        if self.match(TokenKind.DELIMITER, "/)"):
            self.advance()
        return ArrayConstructor(values=values, type_spec=type_spec)

    def _logical_literal(self, spelling: str) -> Literal:
        """Build the Literal for a ``.TRUE.`` / ``.FALSE.`` token.

        R1022 spells ``logical-literal-constant`` as ``.TRUE. [ _ kind-param ]``,
        so a kind suffix is part of the literal and the token carries it
        (``.TRUE._1``).  It is split off and resolved exactly as
        ``parse_literal`` splits it off a numeric literal — same suffix, same
        ``kind`` / ``kind_name`` treatment — so a LOGICAL literal is never
        silently widened to the build default, and a NAMED kind resolves the
        same way for both literal classes.
        """
        text = spelling.upper()
        kind = 0
        kind_name = ""
        if "_" in text:
            text, _, kind_suffix = text.partition("_")
            try:
                kind = int(kind_suffix)
            except ValueError:
                kv = self._param_values.get(kind_suffix.lower())
                if kv is not None:
                    kind = kv
                else:
                    kind_name = kind_suffix.lower()
        return Literal(value=text == ".TRUE.", lit_type="LOGICAL",
                       kind=kind, kind_name=kind_name)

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
                # ``2_8`` — an INTEGER literal with a KIND suffix (F2018
                # 7.1.5.1).  int("2_8") would yield 28 (Python 3.6+ treats
                # '_' as a digit separator inside int()), so the KIND suffix
                # must be split off first — exactly like the REAL/DOUBLE
                # branch below.  The suffix is carried on ``kind`` so the
                # typed-HIR passes can size the literal (INTEGER(8) literal →
                # 8-byte C++ value, e.g. ``2_8**40`` must not overflow a
                # 4-byte int).
                int_raw = tok.value
                kind = 0
                kind_name = ""
                if "_" in int_raw:
                    int_raw, _, kind_suffix = int_raw.partition("_")
                    try:
                        kind = int(kind_suffix)
                    except ValueError:
                        # A NAMED kind suffix (``2_wp``): resolved by value
                        # when this unit declares the parameter, otherwise
                        # carried by name for the type-resolution pass — the
                        # same treatment the REAL/DOUBLE branch below gives
                        # it, so the literal's width is not silently the
                        # build default.
                        kv = self._param_values.get(kind_suffix.lower())
                        if kv is not None:
                            kind = kv
                        else:
                            kind_name = kind_suffix.lower()
                return Literal(value=int(int_raw), lit_type=lit_type, kind=kind,
                               kind_name=kind_name)
            except ValueError:
                return Literal(value=tok.value, lit_type=lit_type)
        elif lit_type in ("REAL", "DOUBLE"):
            parts = tok.value.split("_", 1)
            clean = parts[0].replace("D", "E").replace("d", "e")
            kind = 0
            kind_name = ""
            if len(parts) > 1:
                clean = clean + "_" + parts[1]
                ks = parts[1].lower()
                # A DIGIT suffix is the kind itself (``1.0_8``); it is kept on
                # ``kind`` for the downstream width check.  Lowering's
                # ``_lower_literal`` documents the division of labour: a
                # digit suffix selects the C++ literal's width, while every
                # NAMED suffix is folded into ``lit_type`` HERE.
                if ks.isdigit():
                    kind = int(ks)
                elif ks in ("dp", "r8", "d", "q", "dk", "rd", "dble"):
                    lit_type = "DOUBLE"
                else:
                    # A user-defined kind PARAMETER (``REAL(WP) :: X`` with
                    # ``WP = KIND(1.D0)``).  ``self._param_values`` holds the
                    # parser's already-folded KIND() value, and a literal
                    # written with that name IS that kind — so resolve it by
                    # VALUE, exactly as the whitelist above resolves the
                    # standard spellings by NAME.
                    #
                    # Leaving it at the default width was a silent
                    # mis-scaling, not a cosmetic difference: `dnrm2.f90`'s
                    # ``tsml/tbig/ssml/sbig`` (the scaling thresholds of the
                    # BLAS norm) folded to the SINGLE-precision machine
                    # parameters, because ``0._wp`` looked like a default
                    # real.  ``DNRM2`` then returned 0 for any entry below
                    # ~1e-19 until the squaring underflowed, ``DGEQP3``'s QR
                    # got an all-zero R, ``DGESVDQ`` produced garbage, and
                    # ``DDRVBD`` bailed out with INFO=2 — one driver short of
                    # 74,100 checks, and the same shape in 22 more files.
                    #
                    # ``KIND_SINGLE_REAL`` is the default real kind, so the
                    # ``lit_type`` stays REAL for it and only a wider value
                    # promotes — a ``_sp`` literal must remain single.
                    #
                    # A parameter this unit does not declare (a USE-imported
                    # one) is NOT resolvable here — ``_param_values`` is
                    # unit-scoped — and used to be dropped on the floor,
                    # leaving the literal at the file's DEFAULT width.  Under
                    # a build whose default is wider that silently widens a
                    # single-precision literal: ``3.3_sp`` became a plain
                    # double under ``-r8``, so the single-precision CMPLX it
                    # fed was built from a narrowed double
                    # (gap_cmplx_kind_name, i8-gfortran).  Carry the NAME on
                    # ``kind_name`` so the type-resolution pass, which has the
                    # symbol table, can resolve it by value.
                    kv = self._param_values.get(ks)
                    if kv is not None:
                        kind = kv
                        if kv > KIND_SINGLE_REAL:
                            lit_type = "DOUBLE"
                    else:
                        kind_name = ks
            return Literal(value=clean, lit_type=lit_type, kind=kind,
                           kind_name=kind_name)
        else:
            return Literal(value=tok.value, lit_type=lit_type)

    def _try_array_constructor_type_spec(self) -> Optional[ASTNode]:
        """Optional ``type-spec ::`` at the head of an ``ac-spec`` (F2018 R770).

        ``[real :: (3.0+4.0)]`` states the ELEMENT type the values are
        converted to.  A ``::`` at the constructor's own paren/bracket depth,
        before any ``]`` or ``,``, is unambiguous evidence of this form —
        Fortran has no other meaning for ``::`` inside an expression — so the
        scan settles whether the form is present and the type-spec is then
        read by the R702 rule alone, never by ``parse_declaration``: that
        would consume the value list as a variable list and would report
        spurious parse errors while doing it.
        """
        end = self._array_constructor_type_spec_end()
        if end is None:
            return None
        return self._parse_type_spec_tokens(end)

    def _array_constructor_type_spec_end(self) -> Optional[int]:
        """Index of the ``::`` closing an ``ac-spec``'s type-spec, or None."""
        depth = 0
        i = self.pos
        while i < len(self.tokens):
            t = self.tokens[i]
            if t.kind in (TokenKind.EOF, TokenKind.EOL):
                return None
            if t.kind != TokenKind.DELIMITER:
                i += 1
                continue
            if t.value in ("(", "["):
                depth += 1
            elif t.value in (")", "]"):
                if depth == 0:
                    return None
                depth -= 1
            elif depth == 0:
                if t.value != ":":
                    return None
                nxt = self.tokens[i + 1] if i + 1 < len(self.tokens) else None
                if nxt is not None and nxt.kind == TokenKind.DELIMITER \
                        and nxt.value == ":":
                    return i
                return None
            i += 1
        return None

    def _parse_type_spec_tokens(self, end: int) -> ASTNode:
        """Read the ``[self.pos, end)`` tokens as an F2018 R702 type-spec.

        The kind and CHARACTER-length parts are read by the SAME parsers a
        declaration uses (``_parse_type_kind`` / ``_parse_character_length``):
        they read forward from the cursor and touch nothing else, so
        positioning the cursor just past the base keyword and then jumping to
        the ``::`` reuses one implementation of R703/R704 rather than adding a
        second (AGENTS Rule #8).  Nothing here rewinds ``self.tokens`` or
        reports diagnostics, so a rejected candidate cannot leave a trace.
        """
        from src.ast_nodes import Declaration
        start = self.pos
        base = str(self.tokens[start].value).upper()
        after = start + 1
        if base == "DOUBLE" and after < end \
                and str(self.tokens[after].value).upper() in ("PRECISION",
                                                              "COMPLEX"):
            base = f"DOUBLE {str(self.tokens[after].value).upper()}"
            after += 1
        if base not in _INTRINSIC_TYPE_SPEC_BASES:
            # Not a type keyword: the base NAMES A DERIVED TYPE.  R702 spells
            # that ``TYPE(name)``, but gfortran also accepts the bare name
            # (``[dt :: t0]``, gfortran.dg/zero_sized_14.f90) and the bare
            # name is what a NAME at this position can only mean — the whole
            # preceding scan is what established that a type-spec is here.
            # Normalized to the ``TYPE(name)`` spelling so a derived-type
            # type-spec is one shape wherever the resolver meets it.
            name = base
            i = after
            if i < end and self.tokens[i].kind == TokenKind.DELIMITER \
                    and self.tokens[i].value == "(":
                # ``dt(k)`` — a parameterized derived type.  The FIRST
                # identifier is the type name; the rest is its type-param
                # spec, which this position does not carry.
                i += 1
                if i < end and self.tokens[i].kind in (TokenKind.IDENTIFIER,
                                                       TokenKind.KEYWORD):
                    name = str(self.tokens[i].value).upper()
            self.pos = end + 2  # past the '::'
            return Declaration(var_type=f"TYPE({name.lower()})",
                               source_file=self.source_file)
        if base in ("TYPE", "CLASS"):
            name = ""
            i = after
            if i < end and self.tokens[i].kind == TokenKind.DELIMITER \
                    and self.tokens[i].value == "(":
                i += 1
                if i < end and self.tokens[i].kind in (TokenKind.IDENTIFIER,
                                                       TokenKind.KEYWORD):
                    name = str(self.tokens[i].value)
            self.pos = end + 2  # past the '::'
            return Declaration(var_type=f"TYPE({name.lower()})",
                               source_file=self.source_file)

        self.pos = after
        if base == "CHARACTER":
            # Whether a LEN was WRITTEN, asked BEFORE the suffix is consumed —
            # ``length == 0`` afterwards cannot tell ``character(0)`` from a
            # bare ``CHARACTER`` (whose default LEN is 1, F2018 7.4.4.2), and
            # the type-spec is what types every ac-value in the constructor
            # (measured: ``[character(0) :: 'a','b','c']`` in
            # gap_dg_allocate_with_source_32 came out fstring<1>).
            _len_specified = (
                (self.peek().kind == TokenKind.OPERATOR
                 and self.peek().value == "*")
                or (self.peek().kind == TokenKind.DELIMITER
                    and self.peek().value == "("))
            (length, length_name, length_inquiry,
             length_expr, kind, kind_name) = \
                self._parse_character_length("CHARACTER")
            decl = Declaration(var_type="CHARACTER", length=length,
                               length_name=length_name,
                               length_inquiry=length_inquiry,
                               length_expr=length_expr, kind=kind,
                               kind_name=kind_name,
                               length_specified=_len_specified,
                               source_file=self.source_file)
        else:
            # The INQUIRY rides along like every other selector fact: a
            # type-spec inside an array constructor may spell
            # ``real(len(s))`` / ``real(kind(x))``, and the two answer
            # different numbers (see ``Declaration.kind_inquiry``).
            kind, kind_name, kind_inquiry, kind_expr = \
                self._parse_type_kind(base)
            decl = Declaration(var_type=base, kind=kind, kind_name=kind_name,
                               kind_inquiry=kind_inquiry,
                               kind_expr=kind_expr,
                               source_file=self.source_file)
        self.pos = end + 2  # past the '::'
        return decl

    def _parse_expression_list(self, implied_do: bool = False,
                               keywords: Optional[List[Any]] = None,
                               keyword_offset: int = 0,
                               parens: Optional[List[int]] = None) -> list:
        """Parse a list of expressions separated by commas, stopping at ) or EOL.

        *implied_do* admits an implied-DO element (F2018 R771
        ``ac-implied-do``).  Only an array constructor's value list does: the
        same list shape is also used for subscripts and argument lists, where
        an implied-DO is not part of the grammar, so the capability is opt-in
        rather than always on.

        *keywords* opts an ARGUMENT list in to ``NAME = value`` association
        (F2018 R1520/15.5.2.4): each recognized keyword appends its
        ``(name_lower, actual_index)`` pair — the same shape ``parse_call``
        records for a CALL statement — so the caller can carry it on the
        ``FunctionCall``.  *keyword_offset* is how many actuals of that call
        precede this list, because the index is counted over the CALL's whole
        argument list while this function numbers only its own.  A list that
        passes no *keywords* (a subscript, an array constructor, an I/O list)
        keeps reading ``=`` as the expression parser does.

        *parens*, also an argument-list capability, collects the indices of
        actuals written as a parenthesized group (``foo((x), x)``): the
        parentheses make the actual an EXPRESSION rather than a designator
        (F2018 R1520), and the expression parser drops them, so the fact
        must be captured here.  An actual that merely STARTS with a group
        (``(a+b)*c``) is collected too — it is a value either way, so the
        temporary the consumer materializes is correct for it as well.
        """
        exprs: list = []
        depth = 0
        # True right after a top-level ',' — the next ':' opens a NEW
        # subscript triplet and must not swallow the preceding comma-separated
        # element as its lo (A(1,:) → [1, [None, None]], NOT A(1:) =
        # [[1, None]]).  A ':' directly following an element (no comma) is
        # that element's own triplet bound (A(1:3) → [[1, 3]]).
        just_comma = False
        _EXPR_START = (TokenKind.IDENTIFIER, TokenKind.KEYWORD,
                       TokenKind.INTEGER_LIT, TokenKind.REAL_LIT,
                       TokenKind.DOUBLE_LIT, TokenKind.STRING_LIT,
                       TokenKind.HEX_LIT, TokenKind.OCTAL_LIT,
                       TokenKind.BINARY_LIT)
        while self.peek().kind not in (TokenKind.EOF, TokenKind.EOL):
            tok = self.peek()
            if tok.kind == TokenKind.DELIMITER and tok.value in (")", "]") and depth == 0:
                break
            if tok.kind == TokenKind.DELIMITER and tok.value == "," and depth == 0:
                self.advance()
                just_comma = True
                continue
            if tok.kind == TokenKind.DELIMITER and tok.value == ":" and depth == 0:
                self.advance()
                prev = exprs[-1] if exprs else None
                if just_comma or prev is None:
                    # ':' starts a new subscript triplet whose lo is None:
                    # the previous element is a complete subscript separated
                    # by ',' (A(1,:) → [1, [None, None]]), or this is the
                    # list head (A(:, 2) → [[None, None], 2]) — either way
                    # the existing element stays untouched.
                    if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                       or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                        hi = self.parse_expression()
                    else:
                        hi = None
                    exprs.append([None, hi])
                    just_comma = False
                    continue
                if isinstance(prev, list):
                    # The previous element is an already-closed range, so
                    # this ':' cannot rebind it as its lo: it is either the
                    # stride of that range (G(1:3:2) → append) or the start
                    # of a NEW section range whose lo is None (G(1:3, :) /
                    # G(:,:)) — the previous subscript stays complete.
                    if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                       or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                        prev.append(self.parse_expression())
                    else:
                        if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                           or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                            hi = self.parse_expression()
                        else:
                            hi = None
                        exprs.append([None, hi])
                    just_comma = False
                    continue
                lo = prev
                if exprs:
                    exprs.pop()
                if self.peek().kind not in (TokenKind.DELIMITER, TokenKind.EOF, TokenKind.EOL) \
                   or (self.peek().kind == TokenKind.DELIMITER and self.peek().value not in (")", ",", ":")):
                    hi = self.parse_expression()
                else:
                    hi = None
                exprs.append([lo, hi])
                just_comma = False
                continue
            # An ac-value may be an implied-DO.  Attempted ONLY where the
            # caller says the grammar admits one, and only at a '(';
            # ``_try_parse_implied_do`` rewinds to the '(' when the group is
            # not one, so every construct this list parsed before — a
            # parenthesised sub-expression included, e.g. ``[ (a+b)*c ]`` —
            # still takes the general expression branch below unchanged.
            if implied_do and tok.kind == TokenKind.DELIMITER \
                    and tok.value == "(":
                ido = self._try_parse_implied_do()
                if ido is not None:
                    exprs.append(ido)
                    just_comma = False
                    continue
            if tok.kind == TokenKind.OPERATOR or tok.kind in _EXPR_START or \
               (tok.kind == TokenKind.DELIMITER and tok.value in ("(/", "[", "(")):
                kw_name = None
                if keywords is not None:
                    kw_name = self._try_consume_keyword_arg()
                # Peeked AFTER the keyword: ``k = (i)`` puts the group behind
                # the association, not at the argument's first token.
                _paren = (parens is not None
                          and self.peek().kind == TokenKind.DELIMITER
                          and self.peek().value == "(")
                expr = self.parse_expression()
                if expr is not None:
                    if kw_name is not None and keywords is not None:
                        keywords.append((kw_name,
                                         keyword_offset + len(exprs)))
                    if parens is not None and _paren:
                        parens.append(keyword_offset + len(exprs))
                    exprs.append(expr)
                    just_comma = False
                else:
                    break
            else:
                break
        return exprs
