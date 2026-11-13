"""
Expression parsing mixin for FortranParser.

Contains Pratt-style expression parser with precedence climbing,
literal parsing, and expression list parsing.  Extracted from the
monolithic parser.py as part of P0-C2a (architecture audit).

Mixed into ``FortranParser`` via multiple inheritance.
"""

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any, List, Optional, cast
from src.lexer.lexer import TokenKind, is_defined_operator
from src.kind_defaults import KIND_SINGLE_REAL
from src.parser.production_cursor import ProductionCursor
from src.ast_nodes import (
    BinaryOp, UnaryOp, Literal, Identifier, ArrayRef, FunctionCall,
    SubstringRef, ArrayConstructor, MemberAccess,
    ASTNode, VariableInfo, TypeMember,
)
from src.parser.production_values import (
    SelectorProductionResult, SyntaxActualArgumentSequence, SyntaxNameSyntax,
    SyntaxTokenValue,
)

if TYPE_CHECKING:
    from src.lexer.lexer import Token
    from src.hir.semantic_values import GuardID
    from src.parser.production_machine import ActivationAnchor, SourceArmPathEntry
    from src.parser.production_cursor import BranchCursor
    from src.parser.production_values import ExpressionProductionResult, SyntaxChoice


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


@dataclass(frozen=True, slots=True)
class NativeExpressionSlot:
    """Exact wrapper boundary linking a projected expression to its source value.

    The activation and guarded source paths come from the machine invocation;
    ``projected`` is the exact object returned by that invocation. Consumers
    may use this transient record to associate a native subtree with its outer
    AST carrier without rediscovering that relationship from spelling or
    traversal order.
    """

    activation: "ActivationAnchor"
    projected: "ASTNode | dict[str, Any] | SyntaxChoice"
    native_result: "ExpressionProductionResult"
    start_cursor: "BranchCursor"
    cursor: "BranchCursor"
    active_guard: "GuardID"
    source_paths: "tuple[tuple[SourceArmPathEntry, ...], ...]"
    owner: ASTNode | VariableInfo | TypeMember | dict[str, Any] | None = None
    field_key: str | None = None
    field_path: tuple[str | int, ...] = ()


@dataclass(frozen=True, slots=True)
class NativeExpressionListSlot:
    """Exact transient pairing of a projected AST list and its native items."""

    activation: "ActivationAnchor"
    projected: list[Any]
    native_result: SyntaxActualArgumentSequence
    start_cursor: "BranchCursor"
    cursor: "BranchCursor"
    active_guard: "GuardID"
    source_paths: "tuple[tuple[SourceArmPathEntry, ...], ...]"
    owner: ASTNode | dict[str, Any] | None = None
    field_key: str | None = None


@dataclass(frozen=True, slots=True)
class NativeTypeSelectorSlot:
    """Exact transient pairing of a type-selector result and legacy tuple."""

    activation: "ActivationAnchor"
    projected: tuple[int, str, str | bool, object | None]
    native_result: SelectorProductionResult
    start_cursor: "BranchCursor"
    cursor: "BranchCursor"
    active_guard: "GuardID"
    source_paths: "tuple[tuple[SourceArmPathEntry, ...], ...]"
    owner: ASTNode | VariableInfo | TypeMember | None = None
    field_key: str | None = None
    site_anchor: SyntaxNameSyntax | None = None

    def __post_init__(self) -> None:
        if type(self.projected) is not tuple or len(self.projected) != 4:
            raise TypeError("native selector slot requires its exact projected tuple")
        if (type(self.projected[0]) is not int
                or type(self.projected[1]) is not str
                or type(self.projected[2]) not in (str, bool)):
            raise TypeError("native selector tuple has invalid compatibility values")
        if type(self.native_result) is not SelectorProductionResult:
            raise TypeError("native selector slot requires a typed production result")
        if self.owner is not None and not isinstance(
                self.owner, (ASTNode, VariableInfo, TypeMember)):
            raise TypeError("native selector owner must be its exact AST/source carrier")
        if self.field_key is not None and type(self.field_key) is not str:
            raise TypeError("native selector field key must be registered text")
        if (self.owner is None) != (self.field_key is None):
            raise ValueError("native selector owner and field key must be paired")
        if self.site_anchor is not None and type(self.site_anchor) is not SyntaxNameSyntax:
            raise TypeError("native selector site anchor must preserve source name syntax")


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
    _production_cursor: ProductionCursor

    def _expression_machine_context(self) -> tuple[Any, Any, Any, Any]:
        """Create a scoped kernel driver for either AST-only or canonical input."""
        from src.hir.guards import GuardArena
        from src.parser.production_cursor import (
            AstOnlyTokenInput,
            BranchCursor,
            CanonicalSourceInput,
            ProductionCursor,
            ReadToken,
        )
        from src.parser.production_machine import (
            ActivationAnchor,
            FrameTable,
            MachineScopeRef,
            MachineStackTable,
            ParserScopeKind,
            ParserScopeTable,
            ProductionMachine,
        )

        branch_cursor = getattr(self, "_production_branch_cursor", None)
        token_input = (branch_cursor.current.input if branch_cursor is not None
                       else self._production_cursor.input)
        if isinstance(token_input, CanonicalSourceInput):
            first_token = next((item for item in token_input.items
                                if isinstance(item, ReadToken)), None)
            source_path = self.source_file or (
                first_token.source_file if first_token is not None else
                f"<source:{token_input.source_id.key!r}>")
            source_id = token_input.source_id
            machine_scope = MachineScopeRef(source_id, source_path, 0)
            guards = GuardArena.from_snapshot(token_input.owner.guard_domain)
            active_guard = getattr(self, "_production_active_guard", None)
            if active_guard is None:
                active_guard = guards.true()
                for entry in token_input.inherited_arm_path:
                    active_guard = guards.and_(active_guard, entry.guard)
            active_paths = getattr(self, "_production_active_source_paths", None)
            if active_paths is None:
                active_paths = (token_input.inherited_arm_path,)
            cursor = branch_cursor or BranchCursor(self._production_cursor)
        elif isinstance(token_input, AstOnlyTokenInput):
            source_path = self.source_file or (
                self.tokens[0].source_file if self.tokens else "<ast-only>")
            source_id = None
            machine_scope = MachineScopeRef(None, source_path, 0)
            guards = GuardArena()
            active_guard = getattr(self, "_production_active_guard", None)
            if active_guard is None:
                active_guard = guards.true()
            active_paths = getattr(self, "_production_active_source_paths", None)
            if active_paths is None:
                active_paths = ((),)
            if token_input.source_path != source_path:
                cursor = BranchCursor(ProductionCursor(
                    AstOnlyTokenInput(token_input.tokens, source_path), self.pos))
            else:
                cursor = branch_cursor or BranchCursor(self._production_cursor)
        else:
            raise TypeError("expression kernel requires a registered token input")

        lexical_scopes = ParserScopeTable(machine_scope)
        lexical_scope = lexical_scopes.intern(
            None,
            ParserScopeKind.FILE,
            ActivationAnchor(source_id, ("file", source_path)),
        )
        frames = FrameTable(machine_scope)
        stacks = MachineStackTable(machine_scope, frames)
        machine = ProductionMachine(
            frames, stacks, guards, initial_source_paths=active_paths)
        return machine, cursor, lexical_scope, active_guard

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
        """Parse through the registered native production machine."""
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_machine import activation_for_cursor
        from src.parser.production_values import (
            ExpressionProductionResult, SyntaxAbsent, SyntaxChoice,
        )
        self._last_native_expression_result = None
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        activation = activation_for_cursor(cursor.current)
        results = ExpressionKernel().parse(
            machine,
            cursor,
            lexical_scope,
            active_guard,
            stop_at_logical=stop_at_logical,
            min_precedence=min_prec,
        )
        if len(results) != 1:
            raise ValueError("ordinary expression parsing produced guarded branches")
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        native_result = results[0].result
        if (type(native_result) is ExpressionProductionResult
                and type(cast(ExpressionProductionResult, native_result).expression)
                is SyntaxChoice):
            result = cast(ExpressionProductionResult, native_result).expression
        else:
            result = machine.project_completed_result(results[0])
        if (result is not None and not isinstance(result, ASTNode)
                and not (isinstance(result, dict)
                         and result.get("__type__") == "MemberArrayRef")
                and type(result) is not SyntaxChoice):
            raise TypeError("expression production projected a non-expression result")
        if (result is not None and type(native_result) is ExpressionProductionResult
                and type(cast(ExpressionProductionResult, native_result).expression)
                is not SyntaxAbsent):
            native_result = cast(ExpressionProductionResult, native_result)
            self._last_native_expression_result = native_result
            native_results = getattr(self, "_native_expression_results", None)
            if native_results is None:
                native_results = []
                self._native_expression_results = native_results
            native_results.append(native_result)
            native_slots = getattr(self, "_native_expression_slots", None)
            if native_slots is None:
                native_slots = []
                self._native_expression_slots = native_slots
            native_slots.append(NativeExpressionSlot(
                activation,
                result,
                native_result,
                start_cursor,
                results[0].cursor,
                results[0].active_guard,
                results[0].source_paths,
            ))
        return cast(Optional[ASTNode], result)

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
        """Parse a primary through the registered expression kernel."""
        from src.parser.expression_kernel import ExpressionKernel
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        results = ExpressionKernel().parse_primary(
            machine, cursor, lexical_scope, active_guard)
        if len(results) != 1:
            raise ValueError("ordinary primary parsing produced guarded branches")
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        result = machine.project_completed_result(results[0])
        if result is not None and not isinstance(result, ASTNode):
            raise TypeError("primary production projected a non-expression result")
        return result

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
        """Parse through the separately registered literal production."""
        from src.parser.expression_kernel import ExpressionKernel
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        results = ExpressionKernel().parse_literal(
            machine, cursor, lexical_scope, active_guard)
        if len(results) != 1:
            raise ValueError("ordinary literal parsing produced guarded branches")
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        value = machine.project_completed_result(results[0])
        if not isinstance(value, Literal):
            raise ValueError("literal production did not return a Literal node")
        return value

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
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        selector_slot_start = len(selector_slots) if selector_slots is not None else 0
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
        selector_slots = getattr(self, "_native_type_selector_slots", None)
        if selector_slots is not None:
            from src.parser.production_values import SelectorResultKind
            for index in range(selector_slot_start, len(selector_slots)):
                slot = selector_slots[index]
                field_key = (
                    "length_selector"
                    if slot.native_result.selector is SelectorResultKind.CHARACTER_LENGTH
                    else "kind_selector")
                selector_slots[index] = replace(
                    slot, owner=decl, field_key=field_key)
        return decl

    def _parse_expression_list(self, implied_do: bool = False,
                               keywords: Optional[List[Any]] = None,
                               keyword_offset: int = 0,
                               parens: Optional[List[int]] = None,
                               *, capture_native_slot: bool = True) -> list:
        """Parse expression-list items through the registered list kernel."""
        from src.parser.expression_kernel import ExpressionKernel
        from src.parser.production_machine import activation_for_cursor
        from src.parser.production_values import (
            SyntaxAbsent, SyntaxActualArgumentSequence,
        )
        from src.parser.syntax_projection import project_syntax

        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        activation = activation_for_cursor(cursor.current)
        results = ExpressionKernel().parse_expression_list(
            machine, cursor, lexical_scope, active_guard,
            allow_implied_do=implied_do,
            allow_keywords=keywords is not None,
            keyword_offset=keyword_offset,
        )
        if len(results) != 1:
            raise ValueError("ordinary expression-list parsing produced guarded branches")
        result = results[0].result
        if type(result) is not SyntaxActualArgumentSequence:
            raise TypeError("expression-list kernel returned an unregistered result")

        expressions: list[Any] = []
        keyword_updates: list[tuple[str, int]] = []
        parenthesized_updates: list[int] = []
        for index, actual in enumerate(result.items):
            expressions.append(
                None if type(actual.expression) is SyntaxAbsent
                else project_syntax(actual.expression))
            if isinstance(actual.keyword, SyntaxNameSyntax):
                keyword_updates.append((actual.keyword.token.value,
                                        keyword_offset + index))
            if actual.parenthesized:
                parenthesized_updates.append(keyword_offset + index)

        if capture_native_slot:
            list_slots = getattr(self, "_native_expression_list_slots", None)
            if list_slots is None:
                list_slots = []
                self._native_expression_list_slots = list_slots
            list_slots.append(NativeExpressionListSlot(
                activation,
                expressions,
                result,
                start_cursor,
                results[0].cursor,
                results[0].active_guard,
                results[0].source_paths,
            ))

        # Publish cursor and caller side effects only after the complete result
        # has been validated and projected successfully.
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        if keywords is not None:
            keywords.extend(keyword_updates)
        if parens is not None:
            parens.extend(parenthesized_updates)
        return expressions

    def _bind_native_expression_list_slot(
        self,
        projected: list[Any],
        owner: ASTNode | dict[str, Any],
        field_key: str,
    ) -> None:
        """Bind a list slot at the exact AST field construction site."""
        slots = getattr(self, "_native_expression_list_slots", None)
        if slots is None:
            raise ValueError("native expression-list slot collector is unavailable")
        matches = [index for index, slot in enumerate(slots)
                   if slot.projected is projected]
        if len(matches) != 1:
            raise ValueError("expression-list owner binding requires one exact list slot")
        index = matches[0]
        slot = slots[index]
        if slot.owner is not None or slot.field_key is not None:
            raise ValueError("expression-list slot was already bound to an AST field")
        if type(owner) not in (dict,) and not isinstance(owner, ASTNode):
            raise TypeError("expression-list owner must be an AST node or registered carrier")
        if type(field_key) is not str or not field_key:
            raise ValueError("expression-list field key must be a concrete name")
        accepted_port = (
            isinstance(owner, ArrayRef) and field_key == "indices"
            or isinstance(owner, FunctionCall) and field_key == "args"
            or type(owner) is dict
            and owner.get("__type__") == "MemberArrayRef"
            and field_key == "indices"
        )
        if not accepted_port:
            raise ValueError("expression-list owner and field differ from registered ports")
        slots[index] = replace(slot, owner=owner, field_key=field_key)
