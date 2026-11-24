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


_EXPRESSION_KERNEL: Any = None


def _get_expression_kernel() -> Any:
    global _EXPRESSION_KERNEL
    if _EXPRESSION_KERNEL is None:
        from src.parser.expression_kernel import ExpressionKernel
        _EXPRESSION_KERNEL = ExpressionKernel()
    return _EXPRESSION_KERNEL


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
        from src.parser.production_machine import activation_for_cursor
        from src.parser.production_values import (
            ExpressionProductionResult, SyntaxAbsent, SyntaxChoice,
        )
        self._last_native_expression_result = None
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        activation = activation_for_cursor(cursor.current)
        results = _get_expression_kernel().parse(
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





    def parse_primary(self) -> Optional[ASTNode]:
        """Parse a primary through the registered expression kernel."""
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        results = _get_expression_kernel().parse_primary(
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








    def parse_literal(self) -> Literal:
        """Parse through the separately registered literal production."""
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        results = _get_expression_kernel().parse_literal(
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




    def _parse_expression_list(self, implied_do: bool = False,
                               keywords: Optional[List[Any]] = None,
                               keyword_offset: int = 0,
                               parens: Optional[List[int]] = None,
                               *, capture_native_slot: bool = True) -> list:
        """Parse expression-list items through the registered list kernel."""
        from src.parser.production_machine import activation_for_cursor
        from src.parser.production_values import (
            SyntaxAbsent, SyntaxActualArgumentSequence,
        )
        from src.parser.syntax_projection import project_syntax

        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        activation = activation_for_cursor(cursor.current)
        results = _get_expression_kernel().parse_expression_list(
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
