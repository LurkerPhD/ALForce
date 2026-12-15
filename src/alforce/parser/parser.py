"""
Fortran 77/90 recursive-descent parser.

Takes a token stream from the lexer and produces an AST
using the node types defined in ast_nodes.py.
"""

from copy import deepcopy
from dataclasses import dataclass, replace
from typing import (Any, Dict, Iterator, List, Optional, Tuple, cast,
                    TYPE_CHECKING, Literal as TypingLiteral)

if TYPE_CHECKING:
    from alforce.diagnostics import DiagnosticCollector, SourceLocation

from alforce.lexer.lexer import Token, TokenKind
from alforce.ast_nodes import ASTNode, FunctionCall, Identifier, ImpliedDo, Literal


from alforce.parser._expr_mixin import (
    _ExprMixin, NativeExpressionSlot, NativeTypeSelectorSlot,
)
from alforce.parser.errors import ParseError as ParseError
from alforce.parser.production_cursor import (
    AstOnlyTokenInput, BranchCursor, CanonicalTokenChoice, ProductionCursor, ReadToken,
)
from alforce.diagnostics import Diagnostic, DiagnosticCollector

IfBranchPhase = TypingLiteral["THEN", "ELSEIF", "ELSE"]


@dataclass(frozen=True, slots=True)
class ParserContinuation:
    """Grammar context captured at a completed production boundary.

    The token stream is supplied separately when a continuation is restored,
    allowing guarded alternatives to share one production parser while
    retaining only the unit-scoped parser facts that affect later grammar.
    Previously completed scope units are immutable after registration and
    are shared by identity; all mutable lookup containers are copied.
    """

    token_position: int
    param_values: tuple[tuple[str, int], ...]
    host_param_names: frozenset[str]
    namelist_groups: frozenset[str]
    interface_prefix_kind: int
    interface_prefix_kind_name: str | None
    interface_result: str
    pending_decls: tuple[ASTNode, ...] | None
    pending_directives: tuple[ASTNode, ...]
    scope_units: tuple[tuple[str, ASTNode], ...]
    errors: tuple[str, ...]
    diagnostics: tuple[Diagnostic, ...]
    open_construct_stack: tuple[str, ...]
    if_branch_stack: tuple[IfBranchPhase, ...]
    production_closed: bool
    native_expression_result_count: int = 0
    native_expression_slot_count: int = 0
    native_expression_list_slot_count: int = 0
    native_type_selector_slot_count: int = 0


def star_suffix_kind(var_type: str, size: int) -> int:
    """The ``kind`` a ``*N`` suffix denotes, given the type it is attached to.

    ``COMPLEX`` is the one type whose ``*N`` counts something other than the
    kind: the suffix is TOTAL storage bytes (``COMPLEX*16`` = two 8-byte
    components), while the kind every consumer reads — and ``type_mapping``'s
    ``COMPLEX`` row — is the COMPONENT width.  ``REAL*8`` and ``INTEGER*8``
    need no adjustment: there the two coincide.

    The rule lives here, once, because it has two callers — the declaration
    path (:meth:`_parse_kind_suffix`) and the FUNCTION return-type path
    (:meth:`_parse_return_type_suffix`) — and they had drifted: only the
    declaration side divided, so ``COMPLEX*16 FUNCTION ZBEG(...)`` carried a
    byte count (16) into a kind consumer and produced the 32-byte quad
    ``f2c_c32`` where ``f2c_c16`` was meant::

        zblat2.cpp:2588: error: no match for 'operator+' (operand types are
          'f2c_c32' and 'f2c_c16')

    Two parsers of one syntax is what made the drift possible; a single
    authority is what makes this instance unrepeatable.
    """
    if var_type == "COMPLEX":
        return size // 2
    return size


def char_token_value(token_text: str) -> str:
    """The VALUE of a raw character-literal source token.

    F2018 7.4.4 (R724): ``char-literal-constant`` is ``[kind-param _] '...'``
    or ``[kind-param _] "..."``.  The literal is therefore delimited by ONE
    quote character — whose interior is the value — and a DOUBLED delimiter
    inside that interior stands for one delimiter character, so ``'don''t'``
    is ``don't`` and ``'"'`` is the one-character string ``"``.  The rule is
    "remove exactly the two delimiters, then fold each doubled delimiter into
    one".

    ``str.strip("'\\"")`` is never that rule: it removes every leading and
    trailing quote CHARACTER, whatever their kind, so it eats a quote that is
    part of the value (``'"'`` → ``''``) and leaves a doubled delimiter
    unfolded (``'don''t'`` → ``don''t``).

    Needed because the lexer hands the parser the token's SOURCE TEXT with its
    delimiters and doubling intact (``src/lexer/lexer.py``:
    ``str_val = text[i:j + 1]``), so a site that turns such a token into a
    VALUE — rather than passing the raw text on to a consumer that decodes it,
    as FMT/FILE do in lowering — must apply this rule.
    """
    s = str(token_text)
    if len(s) >= 2 and s[0] in "'\"" and s[-1] == s[0]:
        quote = s[0]
        return s[1:-1].replace(quote * 2, quote)
    return s


class FortranParser(_ExprMixin):
    """Recursive descent parser for Fortran 77/90.
    
    Expression parsing is delegated to ``_ExprMixin`` (in ``_expr_mixin.py``)
    via multiple inheritance.  All other parsing methods remain on this class.
    """

    def __init__(self, tokens: List[Token], source_file: str = "",
                 diagnostics: Optional['DiagnosticCollector'] = None) -> None:
        self._tokens = tokens
        self.source_file = source_file
        self._production_cursor = ProductionCursor(
            AstOnlyTokenInput(tokens, source_file))
        self._production_branch_cursor: Optional[BranchCursor] = None
        self._production_active_guard: Any = None
        self._production_active_source_paths: Any = None
        self._native_expression_results: list = []
        self._native_expression_slots: list = []
        self._native_expression_list_slots: list = []
        self._native_type_selector_slots: list = []
        self.pos = 0
        self.errors: list = []  # non-fatal parse errors from error recovery
        self._production_closed = False
        self._open_construct_stack: list[str] = []
        self._if_branch_stack: list[IfBranchPhase] = []
        # Lazy import to avoid circular dependency
        if diagnostics is None:
            from alforce.diagnostics import DiagnosticCollector
            diagnostics = DiagnosticCollector()
        self.diagnostics = diagnostics
        # Accumulated PARAMETER values: name.lower() -> int
        self._param_values: Dict[str, int] = {}
        # Names in ``_param_values`` declared by a HOST of the unit being
        # parsed, i.e. reachable only by host association.  See
        # ``_param_value`` for why such a name must not be folded into a
        # declaration of the inner unit.
        self._host_param_names: set = set()
        # Accumulated NAMELIST group names: group_name.lower() -> bool
        self._namelist_groups: set = set()
        # Top-level cpp directives met BEFORE a unit, waiting for the unit
        # that follows (see :meth:`_flush_directives`).  A directive is not a
        # Fortran statement, so it must not start an implied program.
        self._pending_directives: list = []
        # The MODULE / SUBMODULE units parsed in this file, by lowercased
        # name.  A SUBMODULE's specification part extends its ancestors'
        # (F2018 11.2.1), and which ancestor declares a ``module procedure``
        # its body implements is answered by walking this registry — the
        # chain is spelled by the units' own SUBMODULE headers, so no side
        # table of scopes is kept (see ``_submodule_ancestors``).
        self._scope_units: Dict[str, ASTNode] = {}
        # Populated only by the guarded SourceTokenDAG driver. The internal
        # marker token is consumed by the existing dummy-argument production;
        # ordinary lexer/parser entry points never create these values.
        self._guarded_field_values: Dict[str, object] = {}
        self._guarded_alt_return_counts: Dict[str, int] = {}
        self._guarded_alt_return_offset = 0

    @property
    def tokens(self) -> List[Token]:
        return self._tokens

    @tokens.setter
    def tokens(self, tokens: List[Token]) -> None:
        self._tokens = tokens
        self._production_branch_cursor = None
        if hasattr(self, "_production_cursor"):
            self._production_cursor = ProductionCursor(
                AstOnlyTokenInput(tokens, self.source_file), self.pos)

    @property
    def pos(self) -> int:
        branch = self._normalized_branch_cursor()
        if branch is not None:
            return branch.current.position
        if hasattr(self, "_production_cursor"):
            return self._production_cursor.position
        return self._pos

    @pos.setter
    def pos(self, position: int) -> None:
        branch = getattr(self, "_production_branch_cursor", None)
        current = branch.current if branch is not None else getattr(
            self, "_production_cursor", None)
        if current is not None and position < current.position:
            self._rollback_native_expression_results(position, current.input)
            self._rollback_native_type_selector_slots(position, current.input)
        if branch is not None:
            current = ProductionCursor(branch.current.input, position)
            self._production_branch_cursor = BranchCursor(current, branch.returns)
            self._production_cursor = current
            return
        if hasattr(self, "_production_cursor"):
            self._production_cursor = ProductionCursor(
                self._production_cursor.input, position)
        else:
            self._pos = position

    def _rollback_native_expression_results(self, position: int, token_input: Any) -> None:
        """Discard wrapper observations from a parser cursor transaction rollback."""
        list_slots = getattr(self, "_native_expression_list_slots", None)
        if list_slots:
            last_list_slot = list_slots[-1].start_cursor.current
            if not (last_list_slot.input is token_input
                    and last_list_slot.position < position):
                while list_slots:
                    tail = list_slots[-1].start_cursor.current
                    if tail.input is token_input and tail.position >= position:
                        list_slots.pop()
                    else:
                        break
                if any(slot.start_cursor.current.input is token_input
                       and slot.start_cursor.current.position >= position
                       for slot in list_slots):
                    list_slots[:] = [slot for slot in list_slots if not (
                        slot.start_cursor.current.input is token_input
                        and slot.start_cursor.current.position >= position)]
        slots = getattr(self, "_native_expression_slots", None)
        results = getattr(self, "_native_expression_results", None)
        if slots is None or results is None or not slots:
            return
        last_slot = slots[-1].start_cursor.current
        if last_slot.input is token_input and last_slot.position < position:
            return
        kept = [slot for slot in slots if not (
            slot.start_cursor.current.input is token_input
            and slot.start_cursor.current.position >= position)]
        if len(kept) == len(slots):
            return
        slots[:] = kept
        results[:] = [slot.native_result for slot in kept]
        last = getattr(self, "_last_native_expression_result", None)
        if last is not None and all(slot.native_result is not last for slot in kept):
            self._last_native_expression_result = (
                kept[-1].native_result if kept else None)

    def _rollback_native_type_selector_slots(
        self, position: int, token_input: Any,
    ) -> None:
        slots = getattr(self, "_native_type_selector_slots", None)
        if not slots:
            return
        last_slot = slots[-1].start_cursor.current
        if last_slot.input is token_input and last_slot.position < position:
            return
        slots[:] = [slot for slot in slots if not (
            slot.start_cursor.current.input is token_input
            and slot.start_cursor.current.position >= position)]

    def _normalized_branch_cursor(self) -> Optional[BranchCursor]:
        branch = getattr(self, "_production_branch_cursor", None)
        if branch is None:
            return None
        normalized = branch._normalized()
        while normalized.returns is not None:
            item = normalized.current.peek()
            if not (isinstance(item, ReadToken) and item.kind is TokenKind.EOF):
                break
            normalized = BranchCursor(
                normalized.returns.cursor,
                normalized.returns.parent,
            )._normalized()
        self._production_branch_cursor = normalized if normalized.returns else None
        self._production_cursor = normalized.current
        return normalized if normalized.returns else None

    def continuation_checkpoint(self) -> ParserContinuation:
        """Capture parser grammar context at a production boundary.

        Call only after a complete grammar production returns. The token
        array and lexer configuration are supplied separately when forking.
        Registered scope-unit ASTs are read-only parser context; mutable
        lookup containers and diagnostics are copied.
        """
        pending_decls = getattr(self, "_pending_decls", None)
        return ParserContinuation(
            self.pos,
            tuple(sorted(self._param_values.items())),
            frozenset(self._host_param_names),
            frozenset(self._namelist_groups),
            int(getattr(self, "_iface_prefix_kind", 0)),
            getattr(self, "_iface_prefix_kind_name", None),
            str(getattr(self, "_iface_result", "")),
            (None if pending_decls is None else tuple(pending_decls)),
            tuple(self._pending_directives),
            tuple(sorted(self._scope_units.items())),
            tuple(self.errors),
            tuple(deepcopy(self.diagnostics.diagnostics)),
            tuple(self._open_construct_stack),
            tuple(self._if_branch_stack),
            self._production_closed,
            len(getattr(self, "_native_expression_results", ())),
            len(getattr(self, "_native_expression_slots", ())),
            len(getattr(self, "_native_expression_list_slots", ())),
            len(getattr(self, "_native_type_selector_slots", ())),
        )

    def restore_continuation(self, checkpoint: ParserContinuation) -> None:
        """Restore an explicit grammar checkpoint into this parser."""
        self.pos = checkpoint.token_position
        native_results = getattr(self, "_native_expression_results", None)
        if native_results is not None:
            del native_results[checkpoint.native_expression_result_count:]
        native_slots = getattr(self, "_native_expression_slots", None)
        if native_slots is not None:
            del native_slots[checkpoint.native_expression_slot_count:]
        native_list_slots = getattr(self, "_native_expression_list_slots", None)
        if native_list_slots is not None:
            del native_list_slots[checkpoint.native_expression_list_slot_count:]
        type_selector_slots = getattr(self, "_native_type_selector_slots", None)
        if type_selector_slots is not None:
            del type_selector_slots[checkpoint.native_type_selector_slot_count:]
        if native_results is not None:
            self._last_native_expression_result = (
                native_results[-1] if native_results else None)
        self._param_values = dict(checkpoint.param_values)
        self._host_param_names = set(checkpoint.host_param_names)
        self._namelist_groups = set(checkpoint.namelist_groups)
        self._iface_prefix_kind = checkpoint.interface_prefix_kind
        self._iface_prefix_kind_name = checkpoint.interface_prefix_kind_name
        self._iface_result = checkpoint.interface_result
        if checkpoint.pending_decls is None:
            self.__dict__.pop("_pending_decls", None)
        else:
            self.__dict__["_pending_decls"] = list(checkpoint.pending_decls)
        self._pending_directives = list(checkpoint.pending_directives)
        self._scope_units = dict(checkpoint.scope_units)
        self.errors = list(checkpoint.errors)
        self._open_construct_stack = list(checkpoint.open_construct_stack)
        self._if_branch_stack = list(checkpoint.if_branch_stack)
        self._production_closed = checkpoint.production_closed
        self.diagnostics = DiagnosticCollector(
            list(deepcopy(checkpoint.diagnostics)))

    def fork_at_checkpoint(
        self, tokens: List[Token], checkpoint: ParserContinuation, *,
        position: int | None = None, source_file: str | None = None,
    ) -> "FortranParser":
        """Create an independent parser for one guarded token alternative."""
        parser = FortranParser(
            tokens, self.source_file if source_file is None else source_file)
        parser.restore_continuation(checkpoint)
        parser.tokens = tokens
        if position is not None:
            parser.pos = position
        return parser


    def peek(self) -> Token:
        branch = self._normalized_branch_cursor()
        item = branch.peek() if branch is not None else self._production_cursor.peek()
        if isinstance(item, ReadToken):
            if isinstance(item.token, Token):
                return item.token
            from alforce.parser.production_cursor import CanonicalLexicalToken
            if isinstance(item.token, CanonicalLexicalToken):
                return Token(
                    item.token.kind, item.token.value, item.token.line,
                    item.token.col, item.token.source_file,
                )
            raise TypeError("parser cursor returned an unregistered lexical token")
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
        from alforce.diagnostics import SourceLocation
        return SourceLocation(
            file=self.source_file,
            line=token.line,
            col=token.col,
        )

    def _emit_parse_error(self, message: str, token: Token) -> None:
        """Emit a parse error to the DiagnosticCollector."""
        from alforce.diagnostics import Diagnostic
        loc = self._token_location(token)
        self.diagnostics.emit(Diagnostic.error("E010", message, loc))

    def match(self, kind: TokenKind, value: Optional[str] = None) -> bool:
        tok = self.peek()
        if tok.kind != kind:
            return False
        if value is not None and tok.value.upper() != value.upper():
            return False
        return True


    def parse(self) -> List[ASTNode]:
        """Parse the token stream into a list of top-level program units."""
        from alforce.hir.guards import GuardArena
        from alforce.parser.production_cursor import (
            AstOnlyTokenInput, BranchCursor, CanonicalSourceInput, ProductionCursor,
        )
        from alforce.parser.production_machine import (
            ActivationAnchor, FrameTable, MachineScopeRef, MachineStackTable,
            ParserScopeKind, ParserScopeTable, ProductionMachine,
        )
        from alforce.parser.syntax_projection import (
            SyntaxProjectionError, project_guarded_syntax,
        )
        from alforce.parser.unit_kernel import UnitKernel

        scope_path = self.source_file or (
            self._tokens[0].source_file
            if self._tokens and self._tokens[0].source_file
            else "<ast-only>"
        )
        cur_input = getattr(getattr(self, "_production_cursor", None), "input", None)
        if isinstance(cur_input, CanonicalSourceInput):
            arena = GuardArena.from_snapshot(cur_input.owner.guard_domain)
            source_id = cur_input.owner.source_id
            cursor = BranchCursor(self._production_cursor)
            scope = MachineScopeRef(source_id, scope_path, 0)
            root_activation = ActivationAnchor(source_id, ("file", scope_path))
            lexical_anchor = root_activation
        else:
            arena = GuardArena()
            cursor = BranchCursor(ProductionCursor(
                AstOnlyTokenInput(tuple(self._tokens), scope_path)))
            scope = MachineScopeRef(None, scope_path, 0)
            root_activation = ActivationAnchor(None, ("file", scope_path))
            lexical_anchor = root_activation
        scopes = ParserScopeTable(scope)
        lexical_scope = scopes.intern(
            None, ParserScopeKind.FILE, lexical_anchor)
        frames = FrameTable(scope)
        stacks = MachineStackTable(scope, frames)
        machine = ProductionMachine(frames, stacks, arena)
        try:
            completed = UnitKernel().parse_program_file(
                machine, cursor, lexical_scope, arena.true())
        except (ValueError, NotImplementedError, TypeError) as exc:
            raise ParseError(str(exc)) from exc
        if len(completed) != 1 or not completed[0].completed or completed[0].result is None:
            raise ParseError("UnitKernel did not produce a completed program")
        self._production_cursor = completed[0].cursor.current

        def _slot_sink(
            kind: str,
            projected: Any,
            native: Any,
            guard: Any,
            arm_path_tuples: tuple[Any, ...],
            owner: Any,
            field_key: str | None,
            field_path: tuple[str | int, ...] = (),
            site_anchor: Any = None,
            source_paths: Any = None,
        ) -> None:
            g = arena.true() if guard is None else guard
            spaths = ((),) if source_paths is None else source_paths
            if kind == "expr":
                from alforce.parser.production_values import ExpressionProductionResult
                self._native_expression_slots.append(NativeExpressionSlot(
                    root_activation, projected, ExpressionProductionResult(native),
                    cursor, cursor, g, spaths,
                    owner=owner, field_key=field_key, field_path=field_path,
                ))
            elif kind == "type_selector":
                self._native_type_selector_slots.append(NativeTypeSelectorSlot(
                    root_activation, projected, native,
                    cursor, cursor, g, spaths,
                    owner=owner, field_key=field_key, site_anchor=site_anchor,
                ))
            elif kind == "expr_list":
                from alforce.parser._expr_mixin import NativeExpressionListSlot
                self._native_expression_list_slots.append(NativeExpressionListSlot(
                    root_activation, projected, native,
                    cursor, cursor, g, ((),),
                    owner=owner, field_key=field_key,
                ))

        def _make_choice_or_reject(key: Any, arms: Any) -> Any:
            if isinstance(cur_input, CanonicalSourceInput):
                from alforce.parser.guarded import GuardedSyntaxAlternative, GuardedSyntaxChoice
                return GuardedSyntaxChoice(
                    key,
                    tuple(GuardedSyntaxAlternative(g, items, diag) for g, items, diag in arms),
                )
            raise ParseError(f"unexpected guarded choice in unguarded parse: {key}")

        try:
            projected = project_guarded_syntax(
                completed[0].result,
                choice_factory=_make_choice_or_reject,
                source_file=self.source_file,
                slot_sink=_slot_sink,
                record_expr_slots=isinstance(cur_input, CanonicalSourceInput),
                guard_arena=arena,
            )
        except (SyntaxProjectionError, ValueError, TypeError) as exc:
            raise ParseError(str(exc)) from exc
        if isinstance(projected, tuple):
            return list(projected)
        if isinstance(projected, list):
            return projected
        return [projected]


    def _peek_next_kind(self) -> Optional[TokenKind]:
        """Peek at the token after the current one."""
        item = self._peek_next_read_token()
        return item.kind if item is not None else None

    def _peek_next_read_token(self) -> Optional[ReadToken]:
        """Read one token ahead on the active cursor without losing returns."""
        branch = self._normalized_branch_cursor()
        current = branch.current if branch is not None else self._production_cursor
        if isinstance(current.peek(), CanonicalTokenChoice):
            return None
        lookahead = BranchCursor(
            current.fork(current.position + 1),
            branch.returns if branch is not None else None)
        item = lookahead.peek()
        return item if isinstance(item, ReadToken) else None

    def _peek_next_value(self) -> Optional[str]:
        """Peek at the value of the token after the current one."""
        item = self._peek_next_read_token()
        return item.value if item is not None else None

    def skip_eol(self) -> None:
        """Skip EOL tokens and semicolons (statement separators)."""
        while self.peek().kind == TokenKind.EOL or \
              (self.peek().kind == TokenKind.DELIMITER and self.peek().value == ";"):
            self.advance()


    def _parse_character_length(
        self, var_type: str, *, _capture_selector_slot: bool = True,
    ) -> tuple:
        """Parse a CHARACTER length suffix through the native selector kernel.

        Returns ``(length, length_name, length_inquiry, length_expr,
        kind, kind_name)``.  A length that cannot be folded at parse time (a
        USE-imported named constant, a ``LEN(sym)`` inquiry, or a
        specification expression over such names) is carried forward in
        ``length_name`` / ``length_inquiry`` / ``length_expr`` for
        CharLenResolutionPass — never silently turned into an assumed-length
        (``-1``) marker.

        ``kind`` / ``kind_name`` are CHARACTER's KIND type parameter — a type
        parameter of its own, distinct from the LEN the other three fields
        carry (``CHARACTER(KIND=ISO_10646, LEN=10)``).  Dropping it made two
        specifics of one generic interface that differ only by CHARACTER KIND
        indistinguishable, so ``operator(//)`` over ``ck``/``cdk`` strings
        resolved to whichever specific was declared first.
        """
        from alforce.parser.expression_kernel import ExpressionKernel
        from alforce.parser.production_machine import activation_for_cursor
        from alforce.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxActualArgumentSequence, SyntaxChoice, SyntaxNameSyntax,
            SyntaxNode, SyntaxSequence, SyntaxTokenValue,
        )
        from alforce.parser.syntax_projection import project_syntax

        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        activation = activation_for_cursor(cursor.current)
        results = ExpressionKernel().parse_character_length(
            machine, cursor, lexical_scope, active_guard)
        if len(results) != 1 or type(results[0].result) is not SelectorProductionResult:
            raise ValueError("character-length production returned an unjoined result")
        result = cast(SelectorProductionResult, results[0].result)
        if result.selector is not SelectorResultKind.CHARACTER_LENGTH:
            raise ValueError("character-length production returned another selector")
        completed = results[0]
        self._production_cursor = completed.cursor.current
        self._production_branch_cursor = (
            completed.cursor if completed.cursor.returns is not None else None)

        if type(result.expression) is not SyntaxSequence or len(result.expression.items) != 2:
            raise ValueError("character-length result lost its fixed length/kind ports")
        length_value, kind_value = result.expression.items
        syntax = result.syntax

        def compatibility_value(value: Any) -> Any:
            if type(value) is SyntaxAbsent:
                return None
            if type(value) is SyntaxTokenValue:
                if value.kind is TokenKind.INTEGER_LIT:
                    return int(value.value)
                if value.kind in (TokenKind.IDENTIFIER, TokenKind.KEYWORD):
                    return Identifier(name=value.value)
                return value.value
            if has_guarded_syntax(value):
                # The native selector slot owns the full branch-aware value.
                # The AST compatibility tuple has no choice port, so its
                # placeholder must not select one arm or invoke a second
                # projection grammar.
                return None
            return project_syntax(value)

        def has_guarded_syntax(value: Any) -> bool:
            if type(value) is SyntaxChoice:
                return True
            if type(value) is SyntaxSequence:
                return any(has_guarded_syntax(item) for item in value.items)
            if type(value) is SyntaxNode:
                return any(has_guarded_syntax(field.value) for field in value.fields)
            if type(value) is SyntaxActualArgumentSequence:
                return any(has_guarded_syntax(item.expression) for item in value.items)
            return False

        length = compatibility_value(length_value)
        kind = compatibility_value(kind_value)
        length_name = ""
        length_inquiry = False
        length_expr = None
        char_kind = 0
        char_kind_name = ""
        if type(length) is int:
            pass
        elif isinstance(length, Literal) and length.lit_type == "INTEGER":
            # A directly written decimal integer is syntax, not a PARAMETER
            # lookup or selector constant-folding step.
            length = int(length.value)
        elif isinstance(length, Identifier):
            length_name = length.name
            length = 0
        elif isinstance(length, FunctionCall) and length.name.upper() == "LEN":
            if (len(length.args) == 1 and isinstance(length.args[0], Identifier)
                    and not length.keyword_args
                    and not getattr(length, "parenthesized", False)):
                length_name = length.args[0].name
                length_inquiry = True
                length = 0
            else:
                length_expr = length
                length = 0
        elif length is not None:
            length_expr = length
            length = 0
        if type(kind) is int:
            char_kind = kind
        elif isinstance(kind, Literal) and kind.lit_type == "INTEGER":
            char_kind = int(kind.value)
        elif isinstance(kind, Identifier):
            char_kind_name = kind.name
        elif kind is not None:
            # The compatibility AST has no expression field for a CHARACTER
            # KIND selector. The unfurled expression remains in the native
            # slot and is consumed by SourceProgram.
            pass
        def written_tokens(value: Any) -> Iterator[SyntaxTokenValue]:
            if type(value) is SyntaxTokenValue:
                yield value
            elif isinstance(value, SyntaxNameSyntax):
                if value.token is not None:
                    yield value.token
            elif type(value) is SyntaxSequence:
                for child in value.items:
                    yield from written_tokens(child)

        syntax_items = tuple(written_tokens(syntax))
        marker = None
        token_values = tuple(item.value.upper() for item in syntax_items)
        if (len(token_values) >= 3 and token_values[0] == "*"
                and "*" in token_values[1:]):
            marker = "*"
        elif (len(token_values) >= 3 and token_values[0] == "("
              and token_values[1] in ("*", ":")):
            # F2018 R722's positional type-param-value is assumed length for
            # ``*`` and deferred length for ``:``. The compatibility tuple
            # carries that grammar marker; it does not evaluate a selector.
            marker = token_values[1]
        else:
            for index, value in enumerate(token_values[:-2]):
                if (value == "LEN" and token_values[index + 1] == "="
                        and token_values[index + 2] in ("*", ":")):
                    marker = token_values[index + 2]
                    break
        if length is None and marker is not None:
            length = -1 if marker == "*" else -2
        if type(length) is not int:
            length = 0
        legacy = (length, length_name, length_inquiry, length_expr)
        slots = getattr(self, "_native_type_selector_slots", None)
        if slots is None:
            slots = []
            self._native_type_selector_slots = slots
        if (_capture_selector_slot and type(syntax) is SyntaxSequence
                and syntax.items):
            selector_projection = (length, length_name, length_inquiry, length_expr)
            slots.append(NativeTypeSelectorSlot(
                activation, selector_projection, result, start_cursor, completed.cursor,
                completed.active_guard, completed.source_paths))
        return (*legacy, char_kind, char_kind_name)


    def _parse_len_value(self) -> tuple:
        """Parse a ``LEN=`` value: a CHARACTER length specification expression.

        Handles ``*`` (assumed length), ``LEN(sym)`` inquiry, a literal, a
        single named constant, or an arithmetic specification expression over
        literals and named constants (e.g. ``10*JCARD_LEN``).  Whatever
        cannot be folded at parse time is carried forward instead of being
        silently dropped.

        Returns ``(char_len, length_name, length_inquiry, length_expr)``:
          - ``char_len``       — folded integer length (0 = unresolved/absent,
                                 -1 = assumed length, -2 = deferred length
                                 ``LEN=:`` / ``*(:)``)
          - ``length_name``    — single unresolved length symbol
          - ``length_inquiry`` — True when the value is ``LEN(sym)``
          - ``length_expr``    — unresolved specification expression (an AST
                                 expression node) folded at resolution time
                                 by CharLenResolutionPass
        """
        from alforce.parser.expression_kernel import ExpressionKernel
        from alforce.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxSequence, SyntaxTokenValue,
        )
        from alforce.parser.syntax_projection import project_syntax
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        results = ExpressionKernel().parse_len_value(
            machine, cursor, lexical_scope, active_guard)
        if len(results) != 1 or type(results[0].result) is not SelectorProductionResult:
            raise ValueError("length-value production returned an unjoined result")
        result = cast(SelectorProductionResult, results[0].result)
        if result.selector is not SelectorResultKind.LENGTH_VALUE:
            raise ValueError("length-value production returned another selector kind")
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        if type(result.expression) is SyntaxAbsent:
            syntax = result.syntax
            if type(syntax) is SyntaxSequence and syntax.items:
                marker = syntax.items[0]
                if type(marker) is SyntaxTokenValue and marker.value == "*":
                    return -1, "", False, None
                if type(marker) is SyntaxTokenValue and marker.value == ":":
                    return -2, "", False, None
            return 0, "", False, None
        expression = project_syntax(result.expression)
        if isinstance(expression, Literal) and expression.lit_type == "INTEGER":
            try:
                return int(expression.value), "", False, None
            except (TypeError, ValueError):
                pass
        if isinstance(expression, Identifier):
            return 0, expression.name, False, None
        if (isinstance(expression, FunctionCall)
                and (expression.name or "").casefold() == "len"
                and not expression.keyword_args and len(expression.args) == 1
                and isinstance(expression.args[0], Identifier)
                and not getattr(expression, "parenthesized", False)):
            return 0, expression.args[0].name, True, None
        return 0, "", False, expression




    def _parse_type_kind_native(self, var_type: str) -> Any:
        """Return the unfurled type-kind selector syntax from the kernel."""
        from alforce.parser.expression_kernel import ExpressionKernel
        from alforce.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxAbsent,
            SyntaxChoice, SyntaxSequence,
        )
        if var_type.startswith("TYPE("):
            return SelectorProductionResult(
                SelectorResultKind.TYPE_KIND, SyntaxSequence(()), SyntaxAbsent())
        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        from alforce.parser.production_machine import activation_for_cursor
        activation = activation_for_cursor(cursor.current)
        results = ExpressionKernel().parse_type_kind(
            machine, cursor, lexical_scope, active_guard, var_type)
        if len(results) != 1 or type(results[0].result) is not SelectorProductionResult:
            raise ValueError("type-kind production returned an unjoined selector result")
        selector_result = cast(SelectorProductionResult, results[0].result)
        if selector_result.selector is not SelectorResultKind.TYPE_KIND:
            raise ValueError("type-kind production returned another selector category")
        self._production_cursor = results[0].cursor.current
        self._production_branch_cursor = (
            results[0].cursor if results[0].cursor.returns is not None else None)
        selector: Any = selector_result.expression
        projected_selector: Any = None
        if type(selector) is not SyntaxAbsent:
            from alforce.parser.production_values import SyntaxChoice
            if type(selector) is SyntaxChoice:
                projected_selector = selector
            else:
                from alforce.parser.syntax_projection import project_syntax
                projected_selector = project_syntax(selector)
        projected = (0, "", "", projected_selector)
        slots = getattr(self, "_native_type_selector_slots", None)
        if slots is None:
            slots = []
            self._native_type_selector_slots = slots
        if (type(selector_result.syntax) is SyntaxChoice
                or (type(selector_result.syntax) is SyntaxSequence
                    and cast(SyntaxSequence, selector_result.syntax).items)):
            slots.append(NativeTypeSelectorSlot(
                activation, projected, selector_result, start_cursor,
                results[0].cursor, results[0].active_guard, results[0].source_paths))
        return selector_result

    def _parse_type_kind(self, var_type: str) -> Tuple[int, str, str, Any]:
        """Parse the selector and adapt it to the ordinary parser tuple."""
        from alforce.parser.production_values import (
            SelectorProductionResult, SelectorResultKind, SyntaxTokenValue,
        )
        slots_before = len(getattr(self, "_native_type_selector_slots", ()))
        selector_result = self._parse_type_kind_native(var_type)
        if type(selector_result) is not SelectorProductionResult:
            raise TypeError("type-kind wrapper returned an unregistered selector")
        if selector_result.selector is not SelectorResultKind.TYPE_KIND:
            raise ValueError("type-kind wrapper returned another selector kind")
        kind = 0
        kind_name = ""
        kind_inquiry = ""
        kind_expr: Any = None
        selector = selector_result.expression
        slots = getattr(self, "_native_type_selector_slots", None)
        slot = (slots[slots_before]
                if slots is not None and len(slots) > slots_before else None)
        projected_selector = (
            selector.value if type(selector) is SyntaxTokenValue
            else slot.projected[3] if slot is not None else None
        )
        if type(selector) is SyntaxTokenValue:
            # Preserve the star suffix's written token for a later type pass.
            kind_expr = selector.value
        elif projected_selector is not None and isinstance(projected_selector, Identifier):
            kind_name = projected_selector.name
        elif projected_selector is not None:
            if (isinstance(projected_selector, Literal)
                    and projected_selector.lit_type == "INTEGER"):
                # A direct integer literal is syntax carrying its own value;
                # this does not consult parameter or kind-resolution state.
                kind = int(projected_selector.value)
            elif (isinstance(projected_selector, FunctionCall)
                    and projected_selector.name.upper() in {"KIND", "LEN"}):
                kind_inquiry = projected_selector.name.upper()
                if (len(projected_selector.args) == 1
                        and isinstance(projected_selector.args[0], Identifier)):
                    kind_name = projected_selector.args[0].name
                else:
                    kind_expr = projected_selector
            else:
                kind_expr = projected_selector
        projected = (kind, kind_name, kind_inquiry, kind_expr)
        if slots is not None and slot is not None:
            slots[slots_before] = replace(slot, projected=projected)
        return projected



    def _try_parse_implied_do(self) -> Optional[ImpliedDo]:
        """Try to parse (expr-list, var=start, end [, step]) as implied-DO.
        Assumes '(' already matched. Returns None if not an implied-DO."""
        if not self.match(TokenKind.DELIMITER, "("):
            return None
        from alforce.parser.expression_kernel import ExpressionKernel
        from alforce.parser.production_values import SyntaxNode

        machine, cursor, lexical_scope, active_guard = self._expression_machine_context()
        start_cursor = cursor
        start_branch = self._production_branch_cursor
        results = ExpressionKernel().parse_implied_do(
            machine, cursor, lexical_scope, active_guard)
        if len(results) == 1:
            native = results[0].result
            if (type(native) is SyntaxNode
                    and native.syntax_class.value == "ImpliedDo"):
                completed = results[0]
                self._production_cursor = completed.cursor.current
                self._production_branch_cursor = (
                    completed.cursor if completed.cursor.returns is not None else None)
                projected = machine.project_completed_result(completed)
                if isinstance(projected, ImpliedDo):
                    return projected
                raise TypeError("implied-do kernel projected another AST type")
        # Speculative grammar failure owns no parser cursor mutation. The
        # caller will parse the parenthesized value through its own kernel
        # path from this exact branch cursor.
        self._production_cursor = start_cursor.current
        self._production_branch_cursor = start_branch
        return None




    def _spec_has_paren(self) -> bool:
        """True when the token after the KEYWORD at the cursor is a ``(``."""
        return (self._peek_next_kind() is TokenKind.DELIMITER
                and self._peek_next_value() == "(")


    def _parse_star_length(self) -> Optional[tuple]:
        """Parse a ``*N`` / ``*(LEN=...)`` / ``*(*)`` suffix.

        Returns ``(length, length_name, length_inquiry, length_expr,
        kind, kind_name)``, or ``None`` when there is no ``*`` suffix.  A
        length that cannot be folded at parse time (a USE-imported named
        constant, a ``LEN(sym)`` inquiry, or a specification expression over
        such names) is carried forward in ``length_name`` / ``length_inquiry``
        / ``length_expr`` for CharLenResolutionPass — never silently turned
        into an assumed-length (``-1``) marker, matching the parenthesized
        ``(LEN=...)`` path.  The ``*`` spelling states no KIND, so the last two
        elements are always the default kind.
        """
        if not self.match(TokenKind.OPERATOR, "*"):
            return None
        # Shared production path for legacy callers that only request the
        # star spelling. The selector is intentionally not attached to an
        # owner here; source-owning declaration/function callers use
        # `_parse_character_length` directly.
        return self._parse_character_length(
            "CHARACTER", _capture_selector_slot=False)

    def _parse_paren_length(self) -> Optional[tuple]:
        """Parse a ``(LEN=..., KIND=...)`` suffix.

        Returns ``(char_len, length_name, length_inquiry, length_expr,
        char_kind, char_kind_name)``:
          - ``char_len``        — resolved integer length (0 = unresolved/absent)
          - ``length_name``     — symbol the length depends on ("" when literal)
          - ``length_inquiry``  — True when the specifier is ``LEN(sym)`` (the
                                  CHARACTER length of *sym*), False when *sym*
                                  is an integer named constant used as length.
          - ``length_expr``     — unresolved specification expression (e.g.
                                  ``10*JCARD_LEN``) the length depends on.
          - ``char_kind``       — the KIND selector's resolved value (0 when it
                                  is absent or a symbol; see below)
          - ``char_kind_name``  — the KIND selector's symbol when it could not
                                  be folded here (``CHARACTER(KIND=CK)`` with
                                  ``CK`` a USE-imported parameter), resolved by
                                  KindResolutionPass exactly like the kind of
                                  every other intrinsic type.

        ``None`` when there is no ``(`` suffix.  A length that cannot be
        folded at parse time is carried forward as ``length_name`` /
        ``length_expr`` instead of being dropped to an assumed-length
        (``-1``) marker.
        """
        if not self.match(TokenKind.DELIMITER, "("):
            return None
        # Keep the legacy tuple adapter, but parse and preserve selector
        # grammar through the registered machine without PARAMETER folding.
        # Source-owning declaration/function callers enter through the
        # full-character-selector wrapper instead.
        return self._parse_character_length(
            "CHARACTER", _capture_selector_slot=False)

